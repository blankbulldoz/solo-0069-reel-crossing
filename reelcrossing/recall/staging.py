from ..errors import Rejected
from . import requests


def usage(db, run):
    row = db.execute('''SELECT COALESCE(SUM(CASE WHEN body IS NULL THEN bytes END),0) AS reserved,
                        COALESCE(SUM(CASE WHEN body IS NOT NULL THEN bytes END),0) AS ready
                        FROM staging WHERE run=?''', (run['id'],)).fetchone()
    return {**dict(row), 'capacity': run['capacity'], 'free': run['capacity'] - row['reserved'] - row['ready']}


def reserve(db, run, recall, bytes_needed):
    if usage(db, run)['free'] < bytes_needed:
        raise Rejected('staging_full', '可用暂存字节不足', 409)
    db.execute('INSERT INTO staging(run,recall,bytes) VALUES(?,?,?)', (run['id'], recall, bytes_needed))


def reserve_batch(db, run, batch, bytes_needed):
    if usage(db, run)['free'] < bytes_needed:
        raise Rejected('staging_full', '可用暂存字节不足', 409)
    db.execute('INSERT INTO staging(run,batch,bytes) VALUES(?,?,?)', (run['id'], batch, bytes_needed))


def discard(db, run, recall):
    db.execute('DELETE FROM staging WHERE run=? AND recall=?', (run, recall))


def publish(db, run, recall, body):
    db.execute('UPDATE staging SET body=? WHERE run=? AND recall=?', (body, run, recall))


def download(db, run_id, recall):
    request = requests.get(db, run_id, recall)
    if request['state'] != 'ready':
        raise Rejected('recall_state', '当前取回状态不允许下载', 409)
    row = db.execute('SELECT body FROM staging WHERE run=? AND recall=?', (run_id, recall)).fetchone()
    return request['item'], row['body']


def release(db, run, recall):
    requests.close(db, run, recall, 'ready', 'released')
    discard(db, run['id'], recall)
