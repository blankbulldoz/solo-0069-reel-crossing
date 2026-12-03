import json


def note(db, run, tick, kind, **detail):
    db.execute('INSERT INTO journal(run,tick,kind,detail) VALUES(?,?,?,?)',
               (run, tick, kind, json.dumps(detail, ensure_ascii=False)))


def recent(db, run):
    rows = db.execute('SELECT seq,tick,kind,detail FROM journal WHERE run=? ORDER BY seq DESC LIMIT 60', (run,))
    return [{**dict(row), 'detail': json.loads(row['detail'])} for row in rows]
