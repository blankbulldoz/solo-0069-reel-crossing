import json

from ..errors import Rejected
from ..journal import note
from ..library import catalog, drives, reels
from . import motion, requests, staging


def running_task(db, rid, recall):
    row = db.execute('SELECT * FROM tasks WHERE run=? AND recall=?', (rid, recall)).fetchone()
    if row is None:
        raise Rejected('recall_state', '当前取回状态不允许此动作', 409)
    return row


def pending(db, rid, recall):
    return db.execute('SELECT * FROM withdrawals WHERE run=? AND recall=?', (rid, recall)).fetchone()


def preview(db, run, recall):
    """计算执行中撤回可承诺的安全点。"""
    requests.require(db, run['id'], recall, 'running')
    task = running_task(db, run['id'], recall)
    plan = json.loads(task['plan'])
    point = motion.safe_point(plan, run['tick'])
    if point is None:
        raise Rejected('no_safe_point', '动作已到自然完成刻，无法再登记撤回', 409)
    return task, plan, point


def projected_motor(motor, reel, head):
    view = dict(motor)
    view['reel'], view['head'] = reel, head
    return view


def check_successor(db, run, recall, successor, drive_id, motor, reel_at_point, head, at_tick):
    """接替请求必须仍是正常排队取回，并按安全点上的条件重算卷与配额规则。"""
    rid = run['id']
    row = requests.get(db, rid, successor)
    if row['state'] != 'queued':
        return False, 'successor_not_queued'
    item = catalog.get(db, rid, row['item'])
    reel = reels.get(db, rid, item['reel'])
    if reel['stock'] == 'isolated':
        return False, 'reel_isolated'
    if drives.occupants(db, rid, reel['id']) - {drive_id}:
        return False, 'reel_claimed'
    plan = motion.recall_plan(projected_motor(motor, reel_at_point, head), item, at_tick)
    if plan['until'] > 10**12:
        return False, 'clock_limit'
    # 安全点生效时原任务预留会先回收，预判可用额度须加回该笔预留。
    held = db.execute('SELECT bytes FROM staging WHERE run=? AND recall=?', (rid, recall)).fetchone()
    free_at_point = staging.usage(db, run)['free'] + (held['bytes'] if held else 0)
    if item['size'] > free_at_point:
        return False, 'staging_full'
    return True, None


def register(db, run, recall, successor):
    rid = run['id']
    task, _plan, (at_tick, point, _ignored, head) = preview(db, run, recall)
    drive_id, target = task['drive'], task['target']
    successor_id, blocked = None, None
    if successor is not None:
        if type(successor) is not int or successor == recall:
            raise Rejected('successor', '接替请求须是另一笔已排队取回', 400)
        requests.get(db, rid, successor)
    if pending(db, rid, recall) is not None:
        raise Rejected('withdraw_pending', '该取回已登记撤回，等待安全点生效', 409)
    if successor is not None:
        motor = drives.get(db, rid, drive_id)
        reel_at_point = None if point == 'unloaded' else target
        eligible, blocked = check_successor(db, run, recall, successor, drive_id, motor,
                                            reel_at_point, head, at_tick)
        if eligible:
            successor_id = successor
    db.execute('INSERT INTO withdrawals VALUES(?,?,?,?,?,?,?)',
               (rid, recall, successor_id, point, at_tick, target, head))
    note(db, rid, run['tick'], 'withdraw_registered', recall=recall, drive=drive_id,
         reel=target, point=point, at_tick=at_tick, head=head,
         successor=successor_id, blocked=blocked)
    return {'point': point, 'at_tick': at_tick, 'reel': target, 'head': head,
            'successor': successor_id, 'blocked': blocked}


def reclaim(db, run, recall):
    rid = run['id']
    row = pending(db, rid, recall)
    if row is None:
        requests.require(db, rid, recall, 'running')
        raise Rejected('withdraw_missing', '该取回没有等待生效的撤回', 409)
    task = running_task(db, rid, recall)
    db.execute('DELETE FROM withdrawals WHERE run=? AND recall=?', (rid, recall))
    note(db, rid, run['tick'], 'withdraw_reclaimed', recall=recall, drive=task['drive'])
    return {'recall': recall}


def dispatch_successor(db, run, drive_id, motor, successor, at_tick):
    """安全点生效后在同一事务分派接替请求，失败则保持排队并回报原因。"""
    rid = run['id']
    row = requests.get(db, rid, successor)
    if row['state'] != 'queued':
        note(db, rid, at_tick, 'successor_blocked', recall=successor, drive=drive_id,
             reel=None, blocked=['successor_not_queued'])
        return None, 'successor_not_queued'
    item = catalog.get(db, rid, row['item'])
    reel = reels.get(db, rid, item['reel'])
    blocked = []
    if reel['stock'] == 'isolated':
        blocked.append('reel_isolated')
    if drives.occupants(db, rid, reel['id']) - {drive_id}:
        blocked.append('reel_claimed')
    plan = motion.recall_plan(motor, item, at_tick)
    if plan['until'] > 10**12:
        blocked.append('clock_limit')
    if staging.usage(db, run)['free'] < item['size']:
        blocked.append('staging_full')
    if blocked:
        note(db, rid, at_tick, 'successor_blocked', recall=successor, drive=drive_id,
             reel=reel['id'], blocked=blocked)
        return None, blocked[0]
    staging.reserve(db, run, successor, item['size'])
    db.execute('INSERT INTO tasks VALUES(?,?,?,?,?,?)',
               (rid, drive_id, successor, reel['id'], plan['until'], json.dumps(plan)))
    db.execute("UPDATE recalls SET state='running' WHERE run=? AND id=?", (rid, successor))
    note(db, rid, at_tick, 'successor_dispatched', recall=successor, drive=drive_id,
         reel=reel['id'], plan=plan)
    return plan, None


def apply_at(db, run, task, tick):
    """在安全点刻归集撤回：更新卷归属与带头，回收预留，并尝试接替分派。"""
    rid = run['id']
    recall = task['recall']
    row = pending(db, rid, recall)
    point, drive_id, target = row['point'], task['drive'], task['target']
    if point == 'unloaded':
        db.execute('UPDATE drives SET reel=NULL,head=0 WHERE run=? AND id=?', (rid, drive_id))
        reel, head = None, 0
    else:
        plan = json.loads(task['plan'])
        head = motion.read_head_at(plan, tick)
        db.execute('UPDATE drives SET reel=?,head=? WHERE run=? AND id=?', (target, head, rid, drive_id))
        reel = target
    db.execute('DELETE FROM tasks WHERE run=? AND drive=?', (rid, drive_id))
    staging.discard(db, run, recall)
    db.execute('UPDATE recalls SET state=?,finished=? WHERE run=? AND id=?',
               ('cancelled', tick, rid, recall))
    db.execute('DELETE FROM withdrawals WHERE run=? AND recall=?', (rid, recall))
    note(db, rid, tick, 'withdrawn', recall=recall, drive=drive_id, reel=reel, head=head, point=point)
    result = {'recall': recall, 'point': point, 'at_tick': tick, 'reel': reel, 'head': head,
              'successor': row['successor'], 'successor_state': None, 'blocked': None}
    if row['successor'] is not None:
        motor = drives.get(db, rid, drive_id)
        plan, blocked = dispatch_successor(db, run, drive_id, motor, row['successor'], tick)
        result['successor_state'] = 'running' if plan is not None else 'queued'
        result['blocked'] = blocked
    return result


def due(db, run, tick):
    return db.execute('SELECT * FROM withdrawals WHERE run=? AND at_tick<=? ORDER BY at_tick,recall',
                      (run, tick)).fetchall()

def layout(db, rid):
    rows = db.execute('SELECT recall,successor,point,at_tick,reel,head FROM withdrawals WHERE run=?',
                      (rid,)).fetchall()
    return {row['recall']: dict(row) for row in rows}
