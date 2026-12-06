"""短窗试排：在只读快照上验算“现在提交候选”后受保护取回是否仍有共同可行计划。

试排不写库、不占用任何资源；只把值班员明确列出的释放计划计入暂存容量，
沿用 motion 中的装卷、卸卷、定位、读取取整规则与卷归属规则。
"""
import json

from ..errors import Rejected
from ..fields import label_id, number, obj
from ..library import catalog, drives, reels
from . import motion, offers, requests

DEFAULT_BUDGET = 2000
MAX_BUDGET = 100000
SOLO_BUDGET = 256
MAX_ADJUST = 16


def examine(db, run, recall_id, data):
    data = obj(data, '试排参数')
    rid = run['id']
    now = run['tick']
    requests.require(db, rid, recall_id, 'queued')
    observe = number(data.get('observe'), '观察结束刻', now + 1, 10**12)
    budget = number(data.get('budget', DEFAULT_BUDGET), '试排预算', 1, MAX_BUDGET)
    protected = _protected(db, rid, recall_id, data.get('protect', []))
    release_plan = _releases(db, rid, now, observe, data.get('releases', []))
    eject_plan = _ejects(db, rid, now, observe, data.get('ejects', []))
    live = offers.candidates(db, run, recall_id)
    chosen = _chosen_drive(data.get('drive'), live)
    ctx = _context(db, run, observe, release_plan, eject_plan)
    base_world = _initial_world(ctx)

    baseline = _search(ctx, _clone(base_world), protected, budget)
    chosen_row = next(row for row in live['candidates'] if row['drive'] == chosen)
    committed_world, forced = _force_commit(ctx, _clone(base_world), recall_id, chosen_row,
                                            release_plan, now)
    if forced is None:
        candidate_recall = ctx['recalls'][recall_id]
        candidate_item = ctx['items'][candidate_recall['item']]
        reason_codes = chosen_row['blocked'] or ['staging_full']
        committed = {
            'verdict': 'infeasible', 'schedule': None,
            'conflicts': [{'recall': recall_id, 'item': candidate_recall['item'],
                           'reel': candidate_item['reel'], 'deadline': candidate_recall['deadline'],
                           'earliest_until': None, 'solo_until': None,
                           'reasons': [{'code': code, 'detail': {}} for code in reason_codes]}],
            'nodes': 0, 'exhausted': False}
    else:
        result = _search(ctx, committed_world, protected, budget)
        result['schedule'] = [_step(ctx, forced, 0)] + (result['schedule'] or [])
        committed = result
    return {
        'revision': run['revision'], 'tick': now, 'recall': recall_id,
        'drive': chosen, 'observe': observe, 'protected': protected,
        'budget': {'given': budget,
                   'used': {'with_commit': committed['nodes'], 'without_commit': baseline['nodes']},
                   'exhausted': committed['exhausted'] or baseline['exhausted']},
        'releases': release_plan, 'ejects': eject_plan,
        'with_commit': _public(committed),
        'without_commit': _public(baseline),
        'verdict': committed['verdict'],
    }


def _public(result):
    return {'verdict': result['verdict'], 'schedule': result['schedule'],
            'conflicts': result['conflicts'], 'exhausted': result['exhausted']}


def _protected(db, rid, candidate, raw):
    if not isinstance(raw, list):
        raise Rejected('shape', '受保护取回应为编号列表', 400)
    result = []
    for value in raw:
        key = number(value, '受保护取回', 1, 2**63 - 1)
        requests.require(db, rid, key, 'queued')
        if key != candidate and key not in result:
            result.append(key)
    return result


def _releases(db, rid, now, observe, raw):
    if not isinstance(raw, list):
        raise Rejected('shape', '释放计划应为副本与时刻的列表', 400)
    plan, seen = [], set()
    for value in raw:
        entry = obj(value, '释放条目')
        key = number(entry.get('recall'), '释放副本', 1, 2**63 - 1)
        if key in seen:
            raise Rejected('duplicate_release', '同一副本只能列出一次释放时刻', 409)
        seen.add(key)
        recall = requests.get(db, rid, key)
        held = db.execute('SELECT bytes FROM staging WHERE run=? AND recall=?', (rid, key)).fetchone()
        if held is None or recall['state'] not in ('ready', 'running'):
            raise Rejected('release_copy', '释放计划只能引用已发布或在途的具体副本', 409)
        if recall['state'] == 'ready':
            earliest, status = now, 'ready'
        else:
            task = db.execute('SELECT until FROM tasks WHERE run=? AND recall=?', (rid, key)).fetchone()
            earliest, status = task['until'], 'publishing'
        tick = number(entry.get('tick'), '释放时刻', earliest, observe)
        item = catalog.get(db, rid, recall['item'])
        plan.append({'recall': key, 'item': recall['item'], 'reel': item['reel'],
                     'tick': tick, 'bytes': held['bytes'], 'status': status,
                     'publish_at': earliest if status == 'publishing' else None})
    return sorted(plan, key=lambda row: (row['tick'], row['recall']))


def _ejects(db, rid, now, observe, raw):
    if not isinstance(raw, list):
        raise Rejected('shape', '卸卷计划应为驱动与时刻的列表', 400)
    plan, seen = [], set()
    for value in raw:
        entry = obj(value, '卸卷条目')
        drive_id = label_id(entry.get('drive'), '驱动编号')
        motor = drives.get(db, rid, drive_id)
        if drive_id in seen:
            raise Rejected('duplicate_eject', '同一驱动只能列出一次卸卷时刻', 409)
        seen.add(drive_id)
        busy = db.execute('SELECT until,target FROM tasks WHERE run=? AND drive=?',
                          (rid, drive_id)).fetchone()
        earliest = busy['until'] if busy else now
        mounted = busy['target'] if busy else motor['reel']
        if mounted is None:
            raise Rejected('drive_empty', '驱动当前没有卷，无需安排卸卷', 409)
        tick = number(entry.get('tick'), '卸卷时刻', earliest, observe)
        plan.append({'drive': drive_id, 'tick': tick, 'reel': mounted,
                     'unload': motor['unload'], 'ready_at': earliest})
    return sorted(plan, key=lambda row: (row['tick'], row['drive']))


def _chosen_drive(value, live):
    if value is None:
        unblocked = [row for row in live['candidates'] if not row['blocked']]
        first = unblocked[0] if unblocked else live['candidates'][0]
        return first['drive']
    drive = label_id(value, '驱动编号')
    if not any(row['drive'] == drive for row in live['candidates']):
        raise Rejected('drive_missing', '未找到驱动', 404)
    return drive


def _context(db, run, observe, release_plan, eject_plan=()):
    rid = run['id']
    ctx = {'now': run['tick'], 'observe': observe, 'drives': {}, 'items': {}, 'recalls': {},
           'isolated': set(), 'releases': release_plan, 'ejects': eject_plan,
           'capacity': run['capacity']}
    for row in drives.layout(db, rid):
        ctx['drives'][row['id']] = {key: row[key] for key in
                                    ('load', 'unload', 'forward', 'reverse', 'read_rate',
                                     'reel', 'head')}
    for row in reels.layout(db, rid):
        if row['stock'] == 'isolated':
            ctx['isolated'].add(row['id'])
    for row in catalog.layout(db, rid):
        ctx['items'][row['id']] = dict(row)
    for row in requests.layout(db, rid):
        ctx['recalls'][row['id']] = dict(row)
    ctx['fixed'] = _fixed_actions(db, rid)
    ctx['holds'] = _initial_holds(db, rid, release_plan)
    return ctx


def _fixed_actions(db, rid):
    actions = []
    for task in db.execute('SELECT drive,recall,target,until,plan FROM tasks WHERE run=? ORDER BY drive', (rid,)):
        plan = json.loads(task['plan'])
        mounted = db.execute('SELECT reel FROM drives WHERE run=? AND id=?', (rid, task['drive'])).fetchone()[0]
        actions.append({'drive': task['drive'], 'recall': task['recall'], 'reel': task['target'],
                        'old_reel': mounted, 'begin': plan.get('begin', 0), 'until': task['until'],
                        'plan': plan if task['recall'] is not None else None, 'kind': 'running'})
    return actions


def _initial_holds(db, rid, release_plan):
    rows = db.execute('''SELECT s.recall,s.bytes,r.item FROM staging s
                         JOIN recalls r ON r.run=s.run AND r.id=s.recall WHERE s.run=?''', (rid,))
    release_at = {row['recall']: row['tick'] for row in release_plan}
    return [{'recall': row[0], 'item': row[2], 'bytes': row[1],
             'release_at': release_at.get(row[0])} for row in rows]


def _initial_world(ctx):
    free_at, park = {}, {}
    for drive in ctx['drives']:
        fixed = [a for a in ctx['fixed'] if a['drive'] == drive]
        if fixed:
            action = max(fixed, key=lambda a: a['until'])
            free_at[drive] = action['until']
            park[drive] = [action['reel'], action['plan']['end'] if action['plan'] else 0]
        else:
            row = ctx['drives'][drive]
            free_at[drive] = ctx['now']
            park[drive] = [row.get('reel'), row.get('head', 0)]
    world = {'free_at': free_at, 'park': park,
             'actions': [dict(a) for a in ctx['fixed']],
             'holds': [dict(h) for h in ctx['holds']]}
    for eject in ctx['ejects']:
        _apply_eject(ctx, world, eject)
    return world


def _apply_eject(ctx, world, eject):
    drive = eject['drive']
    begin = max(eject['tick'], world['free_at'][drive])
    until = begin + ctx['drives'][drive]['unload']
    action = {'drive': drive, 'recall': None, 'reel': None,
              'old_reel': eject['reel'], 'begin': begin, 'until': until,
              'plan': None, 'kind': 'eject'}
    world['actions'].append(action)
    world['free_at'][drive] = until
    world['park'][drive] = [None, 0]


def _clone(world):
    return {'free_at': dict(world['free_at']), 'park': {k: list(v) for k, v in world['park'].items()},
            'actions': [dict(a) for a in world['actions']],
            'holds': [dict(h) for h in world['holds']]}


def _holder_at(ctx, world, reel, tick):
    """返回 tick 时刻持有（挂载或在途预占）该卷的驱动；试排不主动安排卸卷。"""
    for drive in sorted(ctx['drives']):
        if tick < world['free_at'][drive]:
            for action in world['actions']:
                if action['drive'] != drive or not (action['begin'] <= tick < action['until']):
                    continue
                if reel in (action['old_reel'], action['reel']):
                    return drive
        elif world['park'][drive][0] == reel:
            return drive
    return None


def _claim_end(world, holder, reel, begin):
    for action in world['actions']:
        if action['drive'] != holder or action['until'] <= begin:
            continue
        if reel in (action['old_reel'], action['reel']):
            return action['until']
    return None


def _free_staging(ctx, world, tick):
    used = sum(h['bytes'] for h in world['holds']
               if h['release_at'] is None or h['release_at'] > tick)
    return ctx['capacity'] - used


def _next_release(ctx, world, begin, need):
    for event in ctx['releases']:
        if event['tick'] <= begin:
            continue
        if _free_staging(ctx, world, event['tick']) >= need:
            return event['tick']
    return None


def _drive_view(ctx, world, drive):
    reel, head = world['park'][drive]
    return {'id': drive, 'reel': reel, 'head': head, **ctx['drives'][drive]}


def _try_place(ctx, world, recall_id, drive, begin, ledger):
    recall = ctx['recalls'][recall_id]
    item = ctx['items'][recall['item']]
    begin = max(begin, world['free_at'][drive])
    for _ in range(MAX_ADJUST):
        if item['reel'] in ctx['isolated']:
            ledger.append((recall_id, 'reel_isolated', {'reel': item['reel']}, None))
            return None
        holder = _holder_at(ctx, world, item['reel'], begin)
        if holder is not None and holder != drive:
            release_tick = _claim_end(world, holder, item['reel'], begin)
            if release_tick is None:
                ledger.append((recall_id, 'reel_claimed',
                               {'reel': item['reel'], 'holder': holder}, None))
                return None
            begin = max(begin, release_tick)
            continue
        if _free_staging(ctx, world, begin) < item['size']:
            release_tick = _next_release(ctx, world, begin, item['size'])
            if release_tick is None:
                ledger.append((recall_id, 'staging_full',
                               {'need': item['size'], 'free': _free_staging(ctx, world, begin)}, None))
                return None
            begin = release_tick
            continue
        break
    else:
        ledger.append((recall_id, 'no_slot', {'observe': ctx['observe']}, None))
        return None
    plan = motion.recall_plan(_drive_view(ctx, world, drive), item, begin)
    until = plan['until']
    if until > 10**12:
        ledger.append((recall_id, 'clock_limit', {'until': until}, until))
        return None
    if recall['deadline'] is not None and until > recall['deadline']:
        ledger.append((recall_id, 'deadline_miss',
                       {'until': until, 'deadline': recall['deadline']}, until))
        return None
    if until > ctx['observe']:
        ledger.append((recall_id, 'beyond_observe',
                       {'until': until, 'observe': ctx['observe']}, until))
        return None
    action = {'drive': drive, 'recall': recall_id, 'reel': item['reel'],
              'old_reel': world['park'][drive][0], 'begin': begin, 'until': until,
              'plan': plan, 'kind': 'recall'}
    next_world = _clone(world)
    next_world['free_at'][drive] = until
    next_world['park'][drive] = [item['reel'], plan['end']]
    next_world['actions'].append(action)
    next_world['holds'].append({'recall': recall_id, 'item': recall['item'],
                                'bytes': item['size'], 'release_at': None})
    return next_world, action


def _order(ctx, remaining):
    return sorted(remaining, key=lambda key: (ctx['recalls'][key]['deadline'] is None,
                                               ctx['recalls'][key]['deadline'] or 0, key))


def _dfs(ctx, world, remaining, budget, state):
    if not remaining:
        return []
    state['nodes'] += 1
    if state['nodes'] > budget:
        state['exhausted'] = True
        return None
    for recall_id in _order(ctx, remaining):
        for drive in sorted(ctx['drives']):
            placed = _try_place(ctx, world, recall_id, drive, ctx['now'], state['ledger'])
            if placed is None:
                continue
            next_world, action = placed
            tail = _dfs(ctx, next_world, [x for x in remaining if x != recall_id], budget, state)
            if tail is not None:
                return [action] + tail
            if state['exhausted']:
                return None
    return None


def _solo_until(ctx, world, recall_id):
    state = {'nodes': 0, 'exhausted': False, 'ledger': []}
    schedule = _dfs(ctx, _clone(world), [recall_id], SOLO_BUDGET, state)
    if schedule:
        return schedule[-1]['until']
    entries = [row for row in state['ledger'] if row[0] == recall_id and row[3] is not None]
    return min((row[3] for row in entries), default=None)


def _summarize(ctx, world, remaining, ledger):
    conflicts = []
    for recall_id in remaining:
        recall = ctx['recalls'][recall_id]
        item = ctx['items'][recall['item']]
        reasons, reason_codes, earliest = [], set(), None
        for key, code, detail, until in ledger:
            if key != recall_id:
                continue
            earliest = until if earliest is None or (until is not None and until < earliest) else earliest
            if code not in reason_codes:
                reason_codes.add(code)
                reasons.append({'code': code, 'detail': detail})
        if not reasons:
            reasons.append({'code': 'no_slot', 'detail': {'observe': ctx['observe']}})
        conflicts.append({'recall': recall_id, 'item': recall['item'], 'reel': item['reel'],
                          'deadline': recall['deadline'], 'earliest_until': earliest,
                          'solo_until': _solo_until(ctx, world, recall_id), 'reasons': reasons})
    return conflicts


def _search(ctx, world, remaining, budget):
    state = {'nodes': 0, 'exhausted': False, 'ledger': []}
    schedule = _dfs(ctx, world, remaining, budget, state)
    if schedule is not None:
        steps = [_step(ctx, action, index + 1) for index, action in enumerate(schedule)]
        return {'verdict': 'feasible', 'schedule': steps, 'conflicts': [],
                'nodes': state['nodes'], 'exhausted': False}
    if state['exhausted']:
        return {'verdict': 'undecided', 'schedule': None,
                'conflicts': _summarize(ctx, world, remaining, state['ledger']),
                'nodes': state['nodes'], 'exhausted': True}
    return {'verdict': 'infeasible', 'schedule': None,
            'conflicts': _summarize(ctx, world, remaining, state['ledger']),
            'nodes': state['nodes'], 'exhausted': False}


def _step(ctx, action, index):
    recall = ctx['recalls'].get(action['recall']) if action['recall'] is not None else None
    item = ctx['items'][recall['item']] if recall else None
    plan = action['plan'] or {}
    return {'step': index, 'kind': action.get('kind', 'recall'),
            'recall': action['recall'], 'item': recall['item'] if recall else None,
            'reel': action['reel'], 'drive': action['drive'],
            'begin': action['begin'], 'until': action['until'],
            'cost': plan.get('cost'), 'from_head': plan.get('from_head'),
            'end': plan.get('end'), 'deadline': recall['deadline'] if recall else None,
            'size': item['size'] if item else None,
            'late': bool(recall and recall['deadline'] is not None and action['until'] > recall['deadline'])}


def _force_commit(ctx, world, recall_id, chosen, release_plan, now):
    """把候选固定为第一件动作；若暂存要等已批准释放，则整体顺延，仍只在试排内生效。"""
    ledger = []
    placed = _try_place(ctx, world, recall_id, chosen['drive'], now, ledger)
    if placed is None:
        return world, None
    next_world, action = placed
    return next_world, action