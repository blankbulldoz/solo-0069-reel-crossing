import json

from ..errors import Rejected
from ..journal import note
from ..library import catalog, drives, media
from . import arm, offers, staging


def assign(db, run, recall, drive):
    response = offers.candidates(db, run, recall)
    chosen = next((row for row in response['candidates'] if row['drive'] == drive), None)
    if chosen is None:
        raise Rejected('drive_missing', '未找到驱动', 404)
    rid = run['id']
    if arm.enabled(run):
        # 共享臂模式：reel_claimed 等臂可化解的阻塞不拒绝，路线在
        # arm.prepare 中做硬性冲突复核；旧模式仍按候选阻塞直接拒绝。
        specs = arm.prepare(db, run, recall, drive)
    elif chosen['blocked']:
        raise Rejected(chosen['blocked'][0], '当前驱动无法执行这笔取回，请刷新候选', 409)
    plan = chosen['plan']
    staging.reserve(db, run, recall, response['bytes'])
    if arm.enabled(run):
        arm.attach(db, run, recall, drive, specs)
        if not specs:
            # 目标卷已挂在本驱动（温卷）：读带立即开始，不占用机械臂。
            arm.start_tape(db, run, recall, run['tick'])
        return {'mode': 'shared_arm', 'until': plan['until'], 'plan': plan, 'route': specs}
    db.execute('INSERT INTO tasks(run,drive,recall,target,until,plan) VALUES(?,?,?,?,?,?)',
               (rid, drive, recall, response['reel'], plan['until'], json.dumps(plan)))
    db.execute("UPDATE recalls SET state='running', drive=? WHERE run=? AND id=?",
               (drive, rid, recall))
    note(db, rid, run['tick'], 'dispatched', recall=recall, drive=drive, reel=response['reel'], plan=plan)
    return plan


def eject(db, run, drive):
    if arm.enabled(run):
        return arm.request_eject(db, run, drive)
    rid = run['id']
    motor = drives.get(db, rid, drive)
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND drive=?', (rid, drive)).fetchone():
        raise Rejected('drive_busy', '驱动正忙，不能卸卷', 409)
    if motor['reel'] is None:
        raise Rejected('drive_empty', '驱动当前没有卷', 409)
    until = run['tick'] + motor['unload']
    if until > 10**12:
        raise Rejected('clock_limit', '逻辑钟已达上限', 409)
    db.execute('INSERT INTO tasks(run,drive,recall,target,until,plan) VALUES(?,?,NULL,NULL,?,?)',
               (rid, drive, until, '{}'))
    note(db, rid, run['tick'], 'ejecting', drive=drive, reel=motor['reel'], until=until)
    return until


def complete_recall(db, run, task, tick):
    rid = run['id']
    drive, recall, target = task['drive'], task['recall'], task['target']
    plan = json.loads(task['plan'])
    row = db.execute('SELECT item,deadline FROM recalls WHERE run=? AND id=?', (rid, recall)).fetchone()
    item = catalog.get(db, rid, row['item'])
    body, failure = media.read(db, rid, item)
    db.execute('UPDATE drives SET reel=?,head=? WHERE run=? AND id=?', (target, plan['end'], rid, drive))
    if failure is None:
        staging.publish(db, rid, recall, body)
        state = 'ready'
    else:
        staging.discard(db, rid, recall)
        state = 'failed'
    db.execute('UPDATE recalls SET state=?,finished=?,failure=? WHERE run=? AND id=?',
               (state, tick, json.dumps(failure) if failure else None, rid, recall))
    note(db, rid, tick, state, recall=recall, drive=drive, reel=target, head=plan['end'],
         issue=failure, late=row['deadline'] is not None and tick > row['deadline'])


def finish(db, run, task):
    rid = run['id']
    drive, recall = task['drive'], task['recall']
    tick = task['until']
    db.execute('DELETE FROM tasks WHERE run=? AND drive=?', (rid, drive))
    if recall is None:
        db.execute('UPDATE drives SET reel=NULL,head=0 WHERE run=? AND id=?', (rid, drive))
        note(db, rid, tick, 'ejected', drive=drive)
        return
    complete_recall(db, run, task, tick)


def finish_tape(db, run, task):
    """Arm-mode parallel read phase completion (seek/read already elapsed)."""
    rid = run['id']
    tick = task['until']
    db.execute('DELETE FROM tasks WHERE run=? AND drive=?', (rid, task['drive']))
    complete_recall(db, run, task, tick)
