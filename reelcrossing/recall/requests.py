import json

from ..errors import Rejected
from ..fields import label_id, number
from ..journal import note
from ..library import catalog


FIELDS = 'id,item,priority,deadline,created,state,finished,failure'


def enqueue(db, run, data):
    run_id, tick = run['id'], run['tick']
    item = label_id(data.get('item'), '取回对象')
    catalog.get(db, run_id, item)
    priority = number(data.get('priority', 2), '优先级', 1, 3)
    deadline = data.get('deadline')
    if deadline is not None:
        deadline = number(deadline, '目标时刻', tick + 1, 10**12)
    exists = db.execute("SELECT 1 FROM recalls WHERE run=? AND item=? AND state IN ('queued','running','ready')",
                        (run_id, item)).fetchone()
    if exists:
        raise Rejected('duplicate_recall', '该对象已有待处理取回或可下载副本', 409)
    result = db.execute("INSERT INTO recalls(run,item,priority,deadline,created,state) VALUES(?,?,?,?,?,'queued')",
                        (run_id, item, priority, deadline, tick))
    note(db, run_id, tick, 'queued', recall=result.lastrowid, item=item)
    return result.lastrowid


def get(db, run, recall):
    row = db.execute(f'SELECT {FIELDS} FROM recalls WHERE run=? AND id=?', (run, recall)).fetchone()
    if row is None:
        raise Rejected('recall_missing', '未找到取回请求', 404)
    return row


def require(db, run, recall, state):
    row = get(db, run, recall)
    if row['state'] != state:
        raise Rejected('recall_state', '当前取回状态不允许此动作', 409)
    return row


def close(db, run, recall, from_state, to_state):
    require(db, run['id'], recall, from_state)
    db.execute('UPDATE recalls SET state=? WHERE run=? AND id=?', (to_state, run['id'], recall))
    if to_state == 'cancelled':
        db.execute('UPDATE recalls SET finished=? WHERE run=? AND id=?', (run['tick'], run['id'], recall))
    note(db, run['id'], run['tick'], to_state, recall=recall)


def layout(db, run, pending=None):
    rows = db.execute(f'''SELECT {FIELDS} FROM recalls WHERE run=?
                         ORDER BY state != 'queued', priority, id''', (run,))
    result = []
    for row in rows:
        item = {**dict(row), 'failure': json.loads(row['failure']) if row['failure'] else None}
        if pending and row['id'] in pending:
            item['withdrawal'] = pending[row['id']]
        result.append(item)
    return result
