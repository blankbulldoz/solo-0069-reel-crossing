from .journal import recent
from .library import catalog, drives, reels
from .recall import requests, staging
from .write import orders


def index(db):
    return [dict(row) for row in db.execute('SELECT id,title,tick FROM runs ORDER BY rowid DESC')]


def workspace(db, run):
    rid = run['id']
    return {'id': rid, 'title': run['title'], 'tick': run['tick'], 'revision': run['revision'],
            'drives': drives.layout(db, rid), 'reels': reels.layout(db, rid), 'items': catalog.layout(db, rid),
            'recalls': requests.layout(db, rid), 'writes': orders.layout(db, rid),
            'staging': staging.usage(db, run), 'journal': recent(db, rid)}
