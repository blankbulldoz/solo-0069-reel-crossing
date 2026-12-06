"""卷体巡检的申请、读数存储与执行。

巡检只保存坐标、核验状态和必要证据，不占用暂存配额：它不发布任何可下载
字节。已核验的卷体坐标作为后续归架判断的依据，坏字节只把所在的已读片断
标成失败，不会波及其他无关坐标。
"""
import json

from ..errors import Rejected
from ..fields import label_id, number, obj, sequence, unique
from ..journal import note
from ..library import drives, reels
from . import plan

def parse_interval(value, index, length):
    data = obj(value, f'第 {index} 个巡检区间')
    start = number(data.get('start'), f'第 {index} 个巡检区间起点', 0, length - 1)
    end = number(data.get('end'), f'第 {index} 个巡检区间终点', start + 1, length)
    weight = number(data.get('weight', 1), f'第 {index} 个巡检区间权重', 1, 1000)
    required = data.get('required', False)
    if not isinstance(required, bool):
        raise Rejected('shape', f'第 {index} 个巡检区间必查标记应为布尔值')
    return {'id': label_id(data.get('id', f'span-{index}'), f'第 {index} 个巡检区间编号'),
            'start': start, 'end': end, 'weight': weight, 'required': required}


def parse(value, run, reels_map, drives_map):
    data = obj(value, '巡检申请')
    reel = label_id(data.get('reel'), '巡检卷标')
    if reel not in reels_map:
        raise Rejected('unknown_reel', '巡检引用了未提供映像的卷')
    drive = label_id(data.get('drive'), '巡检驱动')
    if drive not in drives_map:
        raise Rejected('unknown_drive', '巡检引用了未提供的驱动')
    finish = number(data.get('finish'), '巡检结束刻', run['tick'] + 1, 10**12)
    length = len(reels_map[reel]['image'])
    intervals = unique([parse_interval(row, index, length)
                        for index, row in enumerate(sequence(data.get('intervals'), '巡检区间', 1, 24))],
                       'id', '巡检区间')
    return {'reel': reel, 'drive': drive, 'finish': finish, 'intervals': intervals}


def _media(db, run):
    reel_rows = db.execute('SELECT id,length(image) AS recorded FROM reels WHERE run=?', (run,))
    drive_rows = db.execute('SELECT id FROM drives WHERE run=?', (run,))
    return ({row['id']: {'image': b' ' * row['recorded']} for row in reel_rows},
            {row['id']: True for row in drive_rows})


def _faults(db, run, reel):
    row = db.execute('SELECT faults FROM reels WHERE run=? AND id=?', (run, reel)).fetchone()
    return json.loads(row['faults'])


def mount_plan(db, run, reel, drive, finish):
    """按驱动当前所在卷与带头推算装卷、卸卷、定位和读带的起点。

    换卷时先卸旧卷再装目标卷；已挂同一卷则从实际带头出发，且不重复计装卷。
    """
    motor = drives.get(db, run['id'], drive)
    reel_row = reels.get(db, run['id'], reel)
    blocked = []
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND drive=?', (run['id'], drive)).fetchone():
        blocked.append('drive_busy')
    if db.execute("SELECT 1 FROM inspections WHERE run=? AND drive=? AND state='planned'",
                  (run['id'], drive)).fetchone():
        blocked.append('inspection_planned')
    if reel_row['stock'] == 'isolated':
        blocked.append('reel_isolated')
    others = drives.occupants(db, run['id'], reel) - {drive}
    if others:
        blocked.append('reel_claimed')
    warm = motor['reel'] == reel
    initial = motor['head'] if warm else 0
    unload = motor['unload'] if motor['reel'] and not warm else 0
    load = 0 if warm else motor['load']
    params = {'initial_head': initial, 'begin': run['tick'], 'budget': finish,
              'unload': unload, 'load': load,
              'drive': {'forward': motor['forward'], 'reverse': motor['reverse'],
                        'read_rate': motor['read_rate']},
              'faults': _faults(db, run['id'], reel)}
    return motor, reel_row, blocked, params


def pending_on_drive(db, run, drive):
    return db.execute("SELECT id,reel FROM inspections WHERE run=? AND drive=? "
                      "AND state IN ('planned','running')", (run, drive)).fetchone()


def pending_on_reel(db, run, reel):
    return db.execute("SELECT id,drive FROM inspections WHERE run=? AND reel=? AND state='planned'",
                      (run, reel)).fetchone()


def latest_done(db, run, reel):
    row = db.execute("SELECT * FROM inspections WHERE run=? AND reel=? AND state='done' "
                     "ORDER BY id DESC LIMIT 1", (run, reel)).fetchone()
    return row


def shelving(db, run, reel):
    """归架判断：最近一次完成的巡检必须把全部必查区间读完。"""
    row = latest_done(db, run, reel)
    if row is None:
        return {'gated': False, 'inspection': None}
    solution = json.loads(row['plan'])['solution']
    if not solution['required_total']:
        return {'gated': False, 'inspection': row['id']}
    done = solution['required_done']
    return {'gated': len(done) < solution['required_total'], 'inspection': row['id'],
            'required_done': done, 'required_total': solution['required_total']}


def known(db, run, reel):
    """该卷已经通过巡检实际读到的坐标及其结果。"""
    rows = db.execute('''SELECT start,end,outcome,bad,inspection FROM reel_reads
                          WHERE run=? AND reel=? ORDER BY start, end, inspection''', (run, reel))
    return [dict(row) for row in rows]


def verified_spans(db, run, reel):
    """只返回已核验的已读区间；坏读停在坏字节，不算核验。"""
    rows = db.execute('''SELECT start,end FROM reel_reads WHERE run=? AND reel=? AND outcome='read'
                        ORDER BY start,end''', (run, reel))
    return [(row['start'], row['end']) for row in rows]


def required_status(db, run, reel, intervals):
    """依据已有读数判断每个必查区间是否已完整核验。"""
    spans = verified_spans(db, run, reel)
    result = []
    for item in intervals:
        done = any(left <= item['start'] and item['end'] <= right for left, right in spans)
        result.append({'id': item['id'], 'done': done, 'required': item['required'],
                       'weight': item['weight'], 'start': item['start'], 'end': item['end']})
    return result


def preview(db, run, value):
    reels_map, drives_map = _media(db, run['id'])
    data = parse(value, run, reels_map, drives_map)
    motor, reel_row, blocked, params = mount_plan(db, run, data['reel'], data['drive'], data['finish'])
    params['known'] = verified_spans(db, run['id'], data['reel'])
    solution = plan.solve(data['intervals'], params)
    if solution is None:
        raise Rejected('infeasible', '到达结束刻前无法完成任何读取', 409)
    return {'reel': data['reel'], 'drive': data['drive'], 'finish': data['finish'],
            'head': motor['head'], 'warm': motor['reel'] == data['reel'],
            'begin': params['begin'], 'blocked': blocked,
            'intervals': data['intervals'], 'solution': solution,
            'trajectory': trajectory(solution, params),
            'known': required_status(db, run['id'], data['reel'], data['intervals']),
            'recorded': known(db, run['id'], data['reel'])}


def trajectory(solution, params):
    """把选定方案的机械步骤累计到结束刻，标出每一步是否仍在预算内。"""
    tick = params['begin']
    steps = []
    for label, ticks in (('装卷', params['load']),):
        tick += ticks
        steps.append({'step': label, 'to': tick})
    for leg in solution['legs']:
        tick += leg['ticks']
        steps.append({'step': leg['action'], 'from': leg.get('from'), 'to': leg.get('to'),
                      'start': leg.get('start'), 'end': leg.get('end'),
                      'direction': leg.get('direction'), 'tick': tick})
    return {'steps': steps, 'until': solution['until'], 'finish': params['budget'],
            'fits': solution['until'] <= params['budget']}


def schedule(db, run, value):
    reels_map, drives_map = _media(db, run['id'])
    data = parse(value, run, reels_map, drives_map)
    reel = data['reel']
    if db.execute("SELECT 1 FROM inspections WHERE run=? AND reel=? AND state IN ('planned','running')",
                  (run['id'], reel)).fetchone():
        raise Rejected('inspection_active', '该卷已有待执行或执行中的巡检', 409)
    if db.execute("SELECT 1 FROM inspections WHERE run=? AND drive=? AND state IN ('planned','running')",
                  (run['id'], data['drive'])).fetchone():
        raise Rejected('inspection_active', '该驱动已有待执行或执行中的巡检', 409)
    motor, reel_row, blocked, params = mount_plan(db, run, reel, data['drive'], data['finish'])
    if blocked:
        raise Rejected(blocked[0], '当前卷或驱动无法执行巡检', 409)
    params['known'] = verified_spans(db, run['id'], reel)
    solution = plan.solve(data['intervals'], params)
    if solution is None:
        raise Rejected('infeasible', '到达结束刻前无法完成任何读取', 409)
    result = db.execute('''INSERT INTO inspections(run,reel,drive,created,finish,state,plan)
                           VALUES(?,?,?,?,?,'planned',?)''',
                        (run['id'], reel, data['drive'], run['tick'], data['finish'],
                         json.dumps({'intervals': data['intervals'], 'solution': solution})))
    key = result.lastrowid
    note(db, run['id'], run['tick'], 'inspection_planned', inspection=key, reel=reel,
         drive=data['drive'], finish=data['finish'],
         solution={'until': solution['until'], 'cost': solution['cost'],
                   'required_done': solution['required_done'],
                   'weighted_coverage': solution['weighted_coverage'],
                   'coverage_bytes': solution['coverage_bytes']})
    return key


def cancel(db, run, key):
    row = db.execute('SELECT * FROM inspections WHERE run=? AND id=?', (run['id'], key)).fetchone()
    if row is None:
        raise Rejected('inspection_missing', '未找到该巡检', 404)
    if row['state'] != 'planned':
        raise Rejected('inspection_state', '只有待执行的巡检可以撤回', 409)
    db.execute("UPDATE inspections SET state='cancelled' WHERE run=? AND id=?", (run['id'], key))
    note(db, run['id'], run['tick'], 'inspection_cancelled', inspection=key, reel=row['reel'])
    return {'inspection': key, 'state': 'cancelled'}


def dispatch(db, run, key):
    """在事务内复核卷与驱动的当前归属，再把巡检变成驱动上的一笔在途动作。"""
    row = db.execute('SELECT * FROM inspections WHERE run=? AND id=?', (run['id'], key)).fetchone()
    if row is None:
        raise Rejected('inspection_missing', '未找到该巡检', 404)
    if row['state'] != 'planned':
        raise Rejected('inspection_state', '该巡检不在待执行状态', 409)
    plan_data = json.loads(row['plan'])
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND drive=?', (run['id'], row['drive'])).fetchone():
        raise Rejected('drive_busy', '驱动正忙，不能开始巡检', 409)
    other = db.execute("SELECT 1 FROM inspections WHERE run=? AND drive=? AND state='planned' AND id<>?",
                       (run['id'], row['drive'], key)).fetchone()
    if other:
        raise Rejected('inspection_planned', '同一驱动已有另一笔待执行巡检', 409)
    if drives.occupants(db, run['id'], row['reel']) - {row['drive']}:
        raise Rejected('reel_claimed', '卷被其他驱动持有', 409)
    if reels.get(db, run['id'], row['reel'])['stock'] == 'isolated':
        raise Rejected('reel_isolated', '卷已隔离，不能巡检', 409)
    payload = {'kind': 'inspection', 'inspection': key, 'reel': row['reel'],
               'solution': plan_data['solution']}
    db.execute('INSERT INTO tasks VALUES(?,?,NULL,?,?,?)',
               (run['id'], row['drive'], row['reel'],
                plan_data['solution']['until'], json.dumps(payload)))
    db.execute("UPDATE inspections SET state='running' WHERE run=? AND id=?", (run['id'], key))
    note(db, run['id'], run['tick'], 'inspection_started', inspection=key, reel=row['reel'],
         drive=row['drive'], until=plan_data['solution']['until'])
    return plan_data['solution']


def finish(db, run, task, payload):
    """按实际轨迹逐段读带，并把每个申请区间落到它的实际读段上。

    坏段所在字节没有成功读出，只把 [start, bad) 记为已读；坏段之后到区间
    终点仍未知，不进入已核验集合，也不能作为归架依据。
    """
    key, reel = payload['inspection'], payload['reel']
    solution = payload['solution']
    faults = _faults(db, run, reel)
    spans = [tuple(span) for span in solution['spans']]
    reads = []
    for left, right in spans:
        stop = next((bad_left for bad_left, bad_right in faults
                     if left <= bad_left < right), right)
        if left >= stop:
            reads.append((left, stop, 'unread', None))
            continue
        outcome = 'fault' if stop < right else 'read'
        reads.append((left, stop, outcome, stop if outcome == 'fault' else None))
        db.execute('INSERT OR REPLACE INTO reel_reads'
                   '(run,reel,inspection,start,end,outcome,bad,evidence) VALUES(?,?,?,?,?,?,?,?)',
                   (run, reel, key, left, stop, outcome, stop if outcome == 'fault' else None,
                    json.dumps({'until': solution['until'], 'head': solution['final_head']})))
    prior = db.execute('''SELECT start,end,bad,inspection FROM reel_reads
                          WHERE run=? AND reel=? AND outcome='read' ORDER BY start,end''',
                       (run, reel)).fetchall()
    marks = []
    for item in solution['intervals']:
        hits = [(max(item['start'], left), min(item['end'], end), outcome, bad)
                for left, end, outcome, bad in reads
                if left < item['end'] and item['start'] < end]
        if not hits:
            earlier = [(max(item['start'], row['start']), min(item['end'], row['end']), row['inspection'])
                       for row in prior
                       if row['start'] <= item['start'] and item['end'] <= row['end']]
            if earlier:
                marks.append({'id': item['id'], 'requested': [item['start'], item['end']],
                              'read': [min(left for left, _, _ in earlier), max(right for _, right, _ in earlier)],
                              'state': 'prior', 'issue': None,
                              'inspection': min(which for _, _, which in earlier)})
            else:
                marks.append({'id': item['id'], 'requested': [item['start'], item['end']],
                              'read': None, 'state': 'unread', 'issue': None})
            continue
        start = min(left for left, _, _, _ in hits)
        stop = max(end for _, end, _, _ in hits)
        bad = next((bad for _, _, _, bad in hits if bad is not None), None)
        state = 'fault' if bad is not None else 'read'
        marks.append({'id': item['id'], 'requested': [item['start'], item['end']],
                      'read': [start, stop], 'state': state, 'issue': bad})
    db.execute("UPDATE inspections SET state='done', evidence=? WHERE run=? AND id=?",
               (json.dumps({'marks': marks, 'until': solution['until'],
                            'final_head': solution['final_head']}), run, key))
    note(db, run, task['until'], 'inspection_done', inspection=key, reel=reel,
         drive=task['drive'], head=solution['final_head'], marks=marks,
         required_done=solution['required_done'],
         coverage_bytes=solution['coverage_bytes'],
         weighted_coverage=solution['weighted_coverage'])
    return marks


def layout(db, run):
    rows = db.execute('SELECT id,reel,drive,created,finish,state,plan,evidence FROM inspections '
                      'WHERE run=? ORDER BY id', (run,)).fetchall()
    result = []
    for row in rows:
        plan_data = json.loads(row['plan'])
        evidence = json.loads(row['evidence']) if row['evidence'] else None
        result.append({'id': row['id'], 'reel': row['reel'], 'drive': row['drive'],
                       'created': row['created'], 'finish': row['finish'], 'state': row['state'],
                       'intervals': plan_data['intervals'], 'solution': plan_data['solution'],
                       'evidence': evidence,
                       'known': known(db, run, row['reel'])})
    return result
