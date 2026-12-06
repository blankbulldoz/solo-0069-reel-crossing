from ..errors import Rejected
from ..fields import number
from ..journal import note
from . import arm, execution


def settle_task(db, run, task):
    kind = task['kind'] if 'kind' in task.keys() else 'recall'
    if kind == 'arm':
        arm.finish_move(db, run, task)
    elif kind == 'tape':
        execution.finish_tape(db, run, task)
    else:
        # 旧模式的整笔任务与旧版卸卷任务（kind 缺省为 recall，recall 为空）。
        execution.finish(db, run, task)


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
    # 按完成刻、驱动号稳定归集；共享臂模式下一个臂动作完成会在同一推进内
    # 链式启动后续阶段（新动作完成刻严格更晚），每一步仍记录各自完成刻。
    settled = 0
    while True:
        due = db.execute(
            'SELECT * FROM tasks WHERE run=? AND until<=? ORDER BY until,drive,rowid',
            (rid, target)).fetchall()
        if not due:
            break
        for task in due:
            settle_task(db, run, task)
            settled += 1
    db.execute('UPDATE runs SET tick=? WHERE id=?', (target, rid))
    note(db, rid, target, 'clock', previous=tick, settled=settled)
    return {'tick': target, 'settled': settled}
