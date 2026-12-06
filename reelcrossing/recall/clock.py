from ..errors import Rejected
from ..fields import number
from ..journal import note
from . import batch_exec, execution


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
    due = db.execute('SELECT * FROM tasks WHERE run=? AND until<=? ORDER BY until,drive', (rid, target)).fetchall()
    for task in due:
        if task['batch'] is not None:
            batch_exec.finish(db, rid, task)
        else:
            execution.finish(db, rid, task)
    db.execute('UPDATE runs SET tick=? WHERE id=?', (target, rid))
    note(db, rid, target, 'clock', previous=tick, settled=len(due))
    return {'tick': target, 'settled': len(due)}
