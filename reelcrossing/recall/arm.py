"""共享机械臂模式（可选）。

旧清单（``runs.arm_mode=0``）仍由 :mod:`reelcrossing.recall.execution`
把分派到完结当作一个不可中断任务。开启本模式后，一笔换卷被拆成：

1. 机械臂动作（卸旧卷回架 / 从架上装目标卷）——全局只有一只机械臂，
   同一刻至多一个 ``kind='arm'`` 的 tasks 行在途，动作区间半开
   ``[start, until)``，后一个动作只能在前一个完成刻启动；
2. 驱动读带（定位 + 读取）——``kind='tape'`` 任务，各驱动并行，
   不占用机械臂。

物理移动以 ``arm_moves`` 为持久队列；同一物理移动（例如互换中
D2 卸下 AR-2）会被两笔意图共享，只生成一条 move，挂在多个 recall
的 route 上。调度器是 work-conserving 的：每次有动作完成或新意图
到达都按确定性键 ``(有无目标刻, 目标刻, 优先级, seq)`` 在当前
**可行**动作中选择，不会为某条换卷链长期预留机械臂。
"""
import json

from ..errors import Rejected
from ..journal import note
from ..library import catalog, drives, reels
from . import motion, requests, staging

POLICY = 'deadline,priority,seq'
# 这些阻塞理由在共享臂模式下可由机械臂路线化解，分派时不直接拒绝。
ROUTABLE_BLOCKERS = {'reel_claimed'}


def enabled(run):
    return bool(run['arm_mode'])


def move_key(move):
    deadline = move['deadline']
    return (1 if deadline is None else 0,
            deadline if deadline is not None else 10**18,
            move['priority'], move['seq'])


def next_seq(db, rid):
    return db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM arm_moves WHERE run=?', (rid,)).fetchone()[0]


def build_route(db, rid, drive_id, target):
    """Return ``(specs, conflicts)`` for assigning ``target`` to ``drive_id``.

    ``specs`` is an ordered list of physical arm moves
    ``(kind, drive, reel)`` the route needs; ``conflicts`` lists hard
    rejection codes (drive busy, isolated reel, another load claim).
    """
    conflicts = []
    motor = drives.get(db, rid, drive_id)
    target_row = reels.get(db, rid, target)
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND drive=?', (rid, drive_id)).fetchone():
        conflicts.append('drive_busy')
    if db.execute("SELECT 1 FROM recalls WHERE run=? AND drive=? AND state='running'",
                 (rid, drive_id)).fetchone():
        conflicts.append('drive_busy')
    if target_row['stock'] == 'isolated':
        conflicts.append('reel_isolated')
    other_load = db.execute(
        "SELECT seq FROM arm_moves WHERE run=? AND reel=? AND kind='load' AND status<> 'done' AND drive<>?",
        (rid, target, drive_id)).fetchone()
    if other_load is not None:
        conflicts.append('reel_claimed')
    specs = []
    mounted = motor['reel']
    if mounted is not None and mounted != target:
        # 释放前旧卷仍由原驱动持有；这条卸卷是本驱动自己的机械动作。
        specs.append(('unload', drive_id, mounted))
    holder = db.execute('SELECT id FROM drives WHERE run=? AND reel=?', (rid, target)).fetchone()
    if holder is not None and holder['id'] != drive_id:
        # 目标卷还挂在别的驱动上：必须先由机械臂卸回架，装卷才可能。
        specs.append(('unload', holder['id'], target))
    if mounted != target:
        specs.append(('load', drive_id, target))
    if not specs and db.execute(
            "SELECT 1 FROM arm_moves WHERE run=? AND drive=? AND status<> 'done' LIMIT 1",
            (rid, drive_id)).fetchone():
        # 温卷立即开读，但该驱动还有未完成的臂动作（如手动卸卷排队），
        # 读带任务与随后启动的臂任务会争用同一驱动任务位。
        conflicts.append('drive_busy')
    return specs, conflicts


def prepare(db, run, recall, drive_id):
    rid = run['id']
    request = requests.require(db, rid, recall, 'queued')
    item = catalog.get(db, rid, request['item'])
    specs, conflicts = build_route(db, rid, drive_id, item['reel'])
    if conflicts:
        code = conflicts[0]
        message = {'drive_busy': '驱动正忙，不能再分派取回',
                   'reel_isolated': '目标卷已隔离',
                   'reel_claimed': '目标卷已被其他换卷路线预留'}.get(code, '当前路线无法安排')
        raise Rejected(code, message, 409)
    return specs


def ensure_move(db, rid, kind, drive_id, reel, recall_id, priority, deadline, tick):
    """Insert or merge the persistent physical move, returning its seq."""
    existing = db.execute(
        "SELECT * FROM arm_moves WHERE run=? AND kind=? AND drive=? AND reel=? AND status<> 'done' "
        'ORDER BY seq LIMIT 1', (rid, kind, drive_id, reel)).fetchone()
    if existing is not None:
        owners = json.loads(existing['recalls'])
        if recall_id not in owners:
            owners.append(recall_id)
        priority = min(existing['priority'], priority)
        old_deadline = existing['deadline']
        if deadline is not None:
            deadline = deadline if old_deadline is None else min(old_deadline, deadline)
        else:
            deadline = old_deadline
        db.execute('UPDATE arm_moves SET recalls=?, priority=?, deadline=? WHERE run=? AND seq=?',
                   (json.dumps(owners), priority, deadline, rid, existing['seq']))
        return existing['seq'], False
    seq = next_seq(db, rid)
    db.execute('''INSERT INTO arm_moves(run,seq,kind,drive,reel,recalls,priority,deadline,status,created)
                  VALUES(?,?,?,?,?,?,?,?, 'waiting',?)''',
               (rid, seq, kind, drive_id, reel, json.dumps([recall_id]), priority, deadline, tick))
    return seq, True


def attach(db, run, recall, drive_id, specs):
    """Persist the assignment, its route and the deduplicated arm moves."""
    rid, tick = run['id'], run['tick']
    request = requests.get(db, rid, recall)
    item = catalog.get(db, rid, request['item'])
    route = []
    for kind, move_drive, reel in specs:
        seq, _created = ensure_move(db, rid, kind, move_drive, reel, recall,
                                    request['priority'], request['deadline'], tick)
        route.append(seq)
    db.execute("UPDATE recalls SET state='running', drive=?, route=? WHERE run=? AND id=?",
               (drive_id, json.dumps(route), rid, recall))
    note(db, rid, tick, 'dispatched', recall=recall, drive=drive_id, reel=item['reel'],
         bytes=item['size'], shared_arm=True, route=route,
         arm_moves=[{'seq': seq, 'move': kind, 'drive': d, 'reel': r}
                    for seq, (kind, d, r) in zip(route, specs)])
    pump(db, run, tick)
    return route


def wait_reasons(db, run, move):
    """Dynamic blocking codes for a waiting move (empty means startable)."""
    rid = run['id']
    reasons = []
    # 防御：该驱动已有在途任务（读带或臂动作）时不能再为它启动臂任务，
    # 避免 tasks 主键 (run,drive) 冲突。
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND drive=?', (rid, move['drive'])).fetchone():
        reasons.append('drive_busy')
    if move['kind'] == 'unload':
        motor = drives.get(db, rid, move['drive'])
        if motor['reel'] != move['reel']:
            reasons.append('reel_not_mounted')
        return reasons
    motor = drives.get(db, rid, move['drive'])
    if motor['reel'] is not None:
        reasons.append('drive_occupied')
    holder = db.execute('SELECT id FROM drives WHERE run=? AND reel=?',
                        (rid, move['reel'])).fetchone()
    if holder is not None:
        reasons.append('reel_held')
    reel_row = reels.get(db, rid, move['reel'])
    if reel_row['stock'] == 'isolated':
        reasons.append('reel_isolated')
    return reasons


def _start(db, run, move, now, feasible, blocked):
    rid = run['id']
    motor = drives.get(db, rid, move['drive'])
    duration = motor['unload'] if move['kind'] == 'unload' else motor['load']
    until = now + duration
    if until > 10**12:
        raise Rejected('clock_limit', '逻辑钟已达上限', 409)
    db.execute("UPDATE arm_moves SET status='running', start_tick=?, until=? WHERE run=? AND seq=?",
               (now, until, rid, move['seq']))
    owners = json.loads(move['recalls'])
    plan = {'phase': 'arm', 'seq': move['seq'], 'move': move['kind'],
            'drive': move['drive'], 'reel': move['reel'], 'duration': duration,
            'begin': now, 'until': until, 'owners': owners}
    db.execute('''INSERT INTO tasks(run,drive,recall,target,until,plan,kind)
                  VALUES(?,?,?,?,?,?, 'arm')''',
               (rid, move['drive'], owners[0] if owners else None, move['reel'],
                until, json.dumps(plan, ensure_ascii=False)))
    note(db, rid, now, 'arm_start', seq=move['seq'], move=move['kind'],
         drive=move['drive'], reel=move['reel'], duration=duration, until=until,
         policy=POLICY, chosen=move_key(move),
         feasible=[row['seq'] for row in feasible], blocked=blocked)
    return until


def pump(db, run, now):
    """Start at most one arm action; deterministic choice among feasible moves."""
    rid = run['id']
    if db.execute("SELECT 1 FROM tasks WHERE run=? AND kind='arm'", (rid,)).fetchone():
        return None
    waiting = db.execute(
        "SELECT * FROM arm_moves WHERE run=? AND status='waiting' ORDER BY seq", (rid,)).fetchall()
    feasible, blocked = [], {}
    for move in waiting:
        reasons = wait_reasons(db, run, move)
        if reasons:
            blocked[move['seq']] = reasons
        else:
            feasible.append(move)
    if not feasible:
        return None
    chosen = min(feasible, key=move_key)
    return _start(db, run, chosen, now, feasible, blocked)


def route_complete(db, rid, recall_id):
    row = db.execute('SELECT route FROM recalls WHERE run=? AND id=?', (rid, recall_id)).fetchone()
    seqs = json.loads(row['route'] or '[]') if row else []
    if not seqs:
        return True
    placeholders = ','.join('?' for _ in seqs)
    pending = db.execute(
        f'SELECT COUNT(*) FROM arm_moves WHERE run=? AND seq IN ({placeholders}) AND status<>?',
        [rid, *seqs, 'done']).fetchone()[0]
    return pending == 0


def start_tape(db, run, recall_id, now):
    """Begin the parallel seek/read phase once the mechanical prefix is done."""
    rid = run['id']
    request = requests.get(db, rid, recall_id)
    if request['state'] != 'running':
        return None
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND recall=?', (rid, recall_id)).fetchone():
        return None
    row = db.execute('SELECT drive FROM recalls WHERE run=? AND id=?', (rid, recall_id)).fetchone()
    drive_id = row['drive']
    item = catalog.get(db, rid, request['item'])
    motor = drives.get(db, rid, drive_id)
    plan = motion.recall_plan(motor, item, now)
    until = plan['until']
    db.execute('''INSERT INTO tasks(run,drive,recall,target,until,plan,kind)
                  VALUES(?,?,?,?,?,?, 'tape')''',
               (rid, drive_id, recall_id, item['reel'], until,
                json.dumps({**plan, 'phase': 'tape'}, ensure_ascii=False)))
    note(db, rid, now, 'tape_start', recall=recall_id, drive=drive_id, reel=item['reel'],
         cost=plan['cost'], from_head=plan['from_head'], until=until, end=plan['end'])
    return until


def finish_move(db, run, task):
    """Settle a running arm action at its completion tick and advance the chain."""
    rid = run['id']
    plan = json.loads(task['plan'])
    seq = plan['seq']
    tick = task['until']
    move = db.execute('SELECT * FROM arm_moves WHERE run=? AND seq=?', (rid, seq)).fetchone()
    db.execute('DELETE FROM tasks WHERE run=? AND drive=?', (rid, task['drive']))
    if move is None:
        return
    if move['kind'] == 'unload':
        # 完成刻原子易主：卸卷完成前卷一直挂在原驱动上。
        db.execute('UPDATE drives SET reel=NULL, head=0 WHERE run=? AND id=?',
                   (rid, move['drive']))
        note(db, rid, tick, 'arm_unloaded', seq=seq, drive=move['drive'], reel=move['reel'])
        if json.loads(move['recalls']) == []:
            note(db, rid, tick, 'ejected', drive=move['drive'])
    else:
        db.execute('UPDATE drives SET reel=?, head=0 WHERE run=? AND id=?',
                   (move['reel'], rid, move['drive']))
        note(db, rid, tick, 'arm_loaded', seq=seq, drive=move['drive'], reel=move['reel'])
    db.execute("UPDATE arm_moves SET status='done' WHERE run=? AND seq=?", (rid, seq))
    for recall_id in json.loads(move['recalls']):
        if route_complete(db, rid, recall_id):
            start_tape(db, run, recall_id, tick)
    pump(db, run, tick)


def request_eject(db, run, drive_id):
    """Manual eject also goes through the shared arm in arm mode."""
    rid, tick = run['id'], run['tick']
    motor = drives.get(db, rid, drive_id)
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND drive=?', (rid, drive_id)).fetchone():
        raise Rejected('drive_busy', '驱动正忙，不能卸卷', 409)
    if db.execute("SELECT 1 FROM recalls WHERE run=? AND drive=? AND state='running'",
                 (rid, drive_id)).fetchone():
        raise Rejected('drive_busy', '驱动上有在途取回，不能卸卷', 409)
    if db.execute("SELECT 1 FROM arm_moves WHERE run=? AND drive=? AND status<> 'done' LIMIT 1",
                 (rid, drive_id)).fetchone():
        raise Rejected('drive_busy', '该驱动已有排队中的机械臂动作', 409)
    if motor['reel'] is None:
        raise Rejected('drive_empty', '驱动当前没有卷', 409)
    seq = next_seq(db, rid)
    db.execute('''INSERT INTO arm_moves(run,seq,kind,drive,reel,recalls,priority,deadline,status,created)
                  VALUES(?,?, 'unload',?,?, '[]', 2, NULL, 'waiting',?)''',
               (rid, seq, drive_id, motor['reel'], tick))
    note(db, rid, tick, 'ejecting', drive=drive_id, reel=motor['reel'], arm_seq=seq)
    pump(db, run, tick)
    row = db.execute('SELECT * FROM arm_moves WHERE run=? AND seq=?', (rid, seq)).fetchone()
    return {'seq': seq, 'status': row['status'], 'until': row['until']}


def view(db, run):
    """Read model for the arm panel and the walk-through verification."""
    rid = run['id']
    active_task = db.execute("SELECT * FROM tasks WHERE run=? AND kind='arm' ORDER BY until",
                             (rid,)).fetchone()
    active = None
    if active_task is not None:
        active = {**dict(active_task), 'plan': json.loads(active_task['plan'])}
    moves = []
    for row in db.execute('SELECT * FROM arm_moves WHERE run=? ORDER BY seq', (rid,)):
        move = dict(row)
        move['recalls'] = json.loads(row['recalls'])
        move['reasons'] = wait_reasons(db, run, row) if row['status'] == 'waiting' else []
        if row['status'] == 'waiting' and active_task is not None:
            move['reasons'] = ['arm_busy'] + [r for r in move['reasons'] if r != 'arm_busy']
        moves.append(move)
    return {'mode': 'shared_arm' if enabled(run) else 'legacy',
            'policy': POLICY, 'active': active,
            'arm_until': active_task['until'] if active_task is not None else None,
            'moves': moves}


def intervals(db, run):
    """All persisted arm occupancy intervals, for overlap replay checks."""
    rows = db.execute('''SELECT seq,kind,drive,reel,status,start_tick,until
                         FROM arm_moves WHERE start_tick IS NOT NULL ORDER BY start_tick,seq''',
                      (run['id'],)).fetchall()
    return [dict(row) for row in rows]


def candidates(db, run, recall):
    """Arm-mode candidate response with the same contract plus route hints."""
    rid = run['id']
    request = requests.require(db, rid, recall, 'queued')
    item = catalog.get(db, rid, request['item'])
    target = reels.get(db, rid, item['reel'])
    free = staging.usage(db, run)['free']
    result = []
    for motor in drives.layout(db, rid):
        plan = motion.recall_plan(motor, item, run['tick'])
        blocked = []
        if motor['until'] is not None:
            blocked.append('drive_busy')
        if db.execute("SELECT 1 FROM recalls WHERE run=? AND drive=? AND state='running'",
                     (rid, motor['id'])).fetchone() and 'drive_busy' not in blocked:
            blocked.append('drive_busy')
        if target['stock'] == 'isolated':
            blocked.append('reel_isolated')
        owners = drives.occupants(db, rid, target['id'])
        if owners - {motor['id']}:
            blocked.append('reel_claimed')
        if item['size'] > free:
            blocked.append('staging_full')
        if plan['until'] > 10**12:
            blocked.append('clock_limit')
        specs, conflicts = build_route(db, rid, motor['id'], target['id'])
        for code in conflicts:
            if code not in blocked:
                blocked.append(code)
        result.append({'drive': motor['id'], 'blocked': blocked, 'plan': plan,
                       'late': request['deadline'] is not None and plan['until'] > request['deadline'],
                       'arm_route': [{'move': kind, 'drive': d, 'reel': reel}
                                     for kind, d, reel in specs],
                       'arm_conflicts': conflicts,
                       'arm_routable': not conflicts and all(b in ROUTABLE_BLOCKERS for b in blocked)})
    result.sort(key=lambda row: (bool(row['blocked']), row['plan']['until'], row['drive']))
    return {'revision': run['revision'], 'recall': recall, 'reel': item['reel'],
            'bytes': item['size'], 'candidates': result, 'arm': view(db, run)}
