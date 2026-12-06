import json

from ..errors import Rejected
from ..journal import note
from ..library import catalog, drives, media
from . import offers, staging
from ..write import orders


def assign(db, run, recall, drive):
    response = offers.candidates(db, run, recall)
    chosen = next((row for row in response['candidates'] if row['drive'] == drive), None)
    if chosen is None:
        raise Rejected('drive_missing', '未找到驱动', 404)
    if chosen['blocked']:
        raise Rejected(chosen['blocked'][0], '当前驱动无法执行这笔取回，请刷新候选', 409)
    rid = run['id']
    plan = chosen['plan']
    staging.reserve(db, run, recall, response['bytes'])
    db.execute('''INSERT INTO tasks(run,drive,kind,recall,target,until,plan)
                  VALUES(?,?, 'recall', ?,?,?,?)''',
               (rid, drive, recall, plan['legs'][-1]['reel'], plan['until'], json.dumps(plan)))
    db.execute("UPDATE recalls SET state='running' WHERE run=? AND id=?", (rid, recall))
    note(db, rid, run['tick'], 'dispatched', recall=recall, drive=drive,
         reel=response['reel'], reels=response['reels'], plan=plan)
    return plan


def eject(db, run, drive):
    rid = run['id']
    motor = drives.get(db, rid, drive)
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND drive=?', (rid, drive)).fetchone():
        raise Rejected('drive_busy', '驱动正忙，不能卸卷', 409)
    if motor['reel'] is None:
        raise Rejected('drive_empty', '驱动当前没有卷', 409)
    until = run['tick'] + motor['unload']
    if until > 10**12:
        raise Rejected('clock_limit', '逻辑钟已达上限', 409)
    db.execute('''INSERT INTO tasks(run,drive,kind,target,until,plan)
                  VALUES(?,?,'eject',NULL,?,?)''', (rid, drive, until, '{}'))
    note(db, rid, run['tick'], 'ejecting', drive=drive, reel=motor['reel'], until=until)
    return until


def _finish_recall(db, run, task, tick):
    drive, recall, target = task['drive'], task['recall'], task['target']
    db.execute('DELETE FROM tasks WHERE run=? AND drive=?', (run, drive))
    plan = json.loads(task['plan'])
    row = db.execute('SELECT item,deadline FROM recalls WHERE run=? AND id=?', (run, recall)).fetchone()
    item = catalog.get(db, run, row['item'])
    body, failure = media.read(db, run, item)
    db.execute('UPDATE drives SET reel=?,head=? WHERE run=? AND id=?', (target, plan['end'], run, drive))
    if failure is None:
        staging.publish(db, run, recall, body)
        state = 'ready'
    else:
        staging.discard(db, run, recall)
        state = 'failed'
    db.execute('UPDATE recalls SET state=?,finished=?,failure=? WHERE run=? AND id=?',
               (state, tick, json.dumps(failure) if failure else None, run, recall))
    note(db, run, tick, state, recall=recall, drive=drive, reel=target, head=plan['end'],
         issue=failure, late=row['deadline'] is not None and tick > row['deadline'])


def finish(db, run, task):
    if task['kind'] == 'eject':
        drive, tick = task['drive'], task['until']
        db.execute('DELETE FROM tasks WHERE run=? AND drive=?', (run, drive))
        db.execute('UPDATE drives SET reel=NULL,head=0 WHERE run=? AND id=?', (run, drive))
        note(db, run, tick, 'ejected', drive=drive)
        return
    if task['kind'] == 'write':
        orders.finish_part(db, run, task)
        return
    _finish_recall(db, run, task, task['until'])
