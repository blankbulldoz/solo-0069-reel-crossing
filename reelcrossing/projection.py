from .journal import recent
from .library import catalog, drives, reels
from .recall import commitments, holds, requests, staging


def index(db):
    return [dict(row) for row in db.execute('SELECT id,title,tick FROM runs ORDER BY rowid DESC')]


def workspace(db, run):
    rid = run['id']
    requests_ = []
    for row in requests.layout(db, rid):
        leases = holds.layout(db, rid, row['id'])
        requests_.append({**row, 'holds': leases, 'latest_expiry': max(
            (lease['expires'] for lease in leases if lease['state'] == 'active'), default=None)})
    return {'id': rid, 'title': run['title'], 'tick': run['tick'], 'revision': run['revision'],
            'drives': drives.layout(db, rid), 'reels': reels.layout(db, rid), 'items': catalog.layout(db, rid),
            'recalls': requests_, 'staging': staging.usage(db, run),
            'commitments': commitments.layout(db, rid), 'journal': recent(db, rid)}
