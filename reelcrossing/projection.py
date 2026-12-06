from .inspection import service as inspections
from .journal import recent
from .library import catalog, drives, reels
from .recall import requests, staging


def index(db):
    return [dict(row) for row in db.execute('SELECT id,title,tick FROM runs ORDER BY rowid DESC')]


def _ownership(db, rid):
    """巡检等待时卷与驱动分别归谁，供工作台解释。"""
    rows = db.execute("SELECT id,reel,drive,state FROM inspections WHERE run=? AND state IN ('planned','running')",
                      (rid,)).fetchall()
    reels_owned, drives_owned = {}, {}
    for row in rows:
        if row['state'] == 'planned':
            reels_owned[row['reel']] = {'inspection': row['id'], 'drive': row['drive']}
            drives_owned[row['drive']] = {'inspection': row['id'], 'reel': row['reel']}
        else:
            drives_owned[row['drive']] = {'inspection': row['id'], 'reel': row['reel']}
            reels_owned[row['reel']] = {'inspection': row['id'], 'drive': row['drive']}
    return reels_owned, drives_owned


def _gates(db, rid):
    rows = db.execute("SELECT id FROM reels WHERE run=?", (rid,))
    gates = {}
    for row in rows:
        gate = inspections.shelving(db, rid, row['id'])
        if gate['gated']:
            gates[row['id']] = f"{len(gate['required_done'])}/{gate['required_total']}"
    return gates


def workspace(db, run):
    rid = run['id']
    reel_owners, drive_owners = _ownership(db, rid)
    return {'id': rid, 'title': run['title'], 'tick': run['tick'], 'revision': run['revision'],
            'drives': drives.layout(db, rid), 'reels': reels.layout(db, rid), 'items': catalog.layout(db, rid),
            'recalls': requests.layout(db, rid), 'staging': staging.usage(db, run),
            'inspections': inspections.layout(db, rid),
            'inspection_owners': {'reels': reel_owners, 'drives': drive_owners},
            'inspection_gates': _gates(db, rid),
            'journal': recent(db, rid)}
