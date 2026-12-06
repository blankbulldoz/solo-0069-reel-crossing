from ..errors import Rejected
from ..fields import number
from ..journal import note
from . import commitments, execution, holds


def advance(db, run, by):
    rid, tick = run['id'], run['tick']
    if by is None:
        target = next_event(db, rid, tick - 1)
        if target is None:
            raise Rejected('no_completion', '当前没有待完成动作', 409)
    else:
        target = tick + number(by, '推进量', 1, 1000000)
    if target > 10**12:
        raise Rejected('clock_limit', '逻辑钟已达上限', 409)
    settled = 0
    cursor = tick - 1  # a lease or promise falling on the observation tick still runs
    while True:
        at = next_event(db, rid, cursor)
        if at is None or at > target:
            break
        due = db.execute('SELECT * FROM tasks WHERE run=? AND until<=? ORDER BY until,drive',
                         (rid, at)).fetchall()
        for task in due:
            execution.finish(db, rid, task)
        settled += len(due)
        # a lease ending at ``at`` frees the copy before the same-tick promise
        holds.expire(db, run, at)
        commitments.due(db, run, at)
        cursor = at
    db.execute('UPDATE runs SET tick=? WHERE id=?', (target, rid))
    note(db, rid, target, 'clock', previous=tick, settled=settled)
    return {'tick': target, 'settled': settled}


def next_event(db, run, after):
    """Smallest logical tick strictly after ``after`` with scheduled work."""
    tasks = db.execute('SELECT MIN(until) FROM tasks WHERE run=? AND until>?',
                       (run, after)).fetchone()[0]
    leases = db.execute("SELECT MIN(expires) FROM holds WHERE run=? AND state='active' AND expires>?",
                        (run, after)).fetchone()[0]
    promises = db.execute("SELECT MIN(start) FROM commitments WHERE run=? AND state='pending' AND start>?",
                          (run, after)).fetchone()[0]
    future = [value for value in (tasks, leases, promises) if value is not None]
    return min(future) if future else None
