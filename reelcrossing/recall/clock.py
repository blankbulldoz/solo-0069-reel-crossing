from ..errors import Rejected
from ..fields import number
from ..journal import note
from ..store import run_row
from . import execution, withdrawals


def events(db, rid, target):
    """统一事件流：自然完成刻与撤回安全点刻按 (刻, 驱动) 排序，同刻完成优先。"""
    stream = [dict(at=row['until'], drive=row['drive'], rank=1, seq=row['rowid'], recall=row['recall'])
              for row in db.execute('SELECT rowid,until,drive,recall FROM tasks WHERE run=? AND until<=?',
                                    (rid, target))]
    for row in withdrawals.due(db, rid, target):
        task = db.execute('SELECT drive FROM tasks WHERE run=? AND recall=?',
                          (rid, row['recall'])).fetchone()
        if task is not None:
            stream.append(dict(at=row['at_tick'], drive=task['drive'], rank=2,
                               seq=row['recall'], recall=row['recall']))
    return sorted(stream, key=lambda row: (row['at'], row['drive'], row['rank'], row['seq']))


def advance(db, run, by):
    rid, tick = run['id'], run['tick']
    if by is None:
        target = db.execute('SELECT MIN(until) FROM tasks WHERE run=?', (rid,)).fetchone()[0]
        if target is None:
            raise Rejected('no_completion', '当前没有待完成动作', 409)
    else:
        target = tick + number(by, '推进量', 1, 1000000)
    if target > 10**12:
        raise Rejected('clock_limit', '逻辑钟已达上限', 409)
    settled, withdrawn = 0, 0
    for event in events(db, rid, target):
        # 任务可能已被同驱动更早的事件归集，按当前在途记录重新定位。
        task = db.execute('SELECT * FROM tasks WHERE run=? AND drive=?', (rid, event['drive'])).fetchone()
        if task is None:
            continue
        if event['rank'] == 1:
            if task['until'] != event['at'] or task['recall'] != event['recall']:
                continue
            execution.finish(db, rid, task)
            settled += 1
        else:
            # 安全点严格早于自然完成刻；任务若已到完成刻则由 rank1 事件优先完结。
            if task['recall'] != event['recall'] or task['until'] <= event['at']:
                continue
            execution.settle(db, run_row(db, rid), task, event['at'])
            withdrawn += 1
    db.execute('UPDATE runs SET tick=? WHERE id=?', (target, rid))
    note(db, rid, target, 'clock', previous=tick, settled=settled, withdrawn=withdrawn)
    return {'tick': target, 'settled': settled, 'withdrawn': withdrawn}
