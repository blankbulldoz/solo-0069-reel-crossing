from ..inspection import service as inspections
from ..library import catalog, drives, reels
from . import motion, requests, staging


def candidates(db, run, recall):
    rid = run['id']
    request = requests.require(db, rid, recall, 'queued')
    item = catalog.get(db, rid, request['item'])
    reel = reels.get(db, rid, item['reel'])
    owners = drives.occupants(db, rid, reel['id'])
    gate = inspections.shelving(db, rid, reel['id'])
    reel = {**reel, 'gated': gate['gated']}
    free = staging.usage(db, run)['free']
    result = []
    for drive in drives.layout(db, rid):
        pending = inspections.pending_on_drive(db, rid, drive['id'])
        drive = {**drive, 'pending': pending['id'] if pending else None}
        plan = motion.recall_plan(drive, item, run['tick'])
        blocked = []
        if drive['until'] is not None:
            blocked.append('drive_busy')
        if drive['pending']:
            blocked.append('inspection_planned')
        if reel['stock'] == 'isolated':
            blocked.append('reel_isolated')
        if owners - {drive['id']}:
            blocked.append('reel_claimed')
        if reel['gated']:
            blocked.append('inspection_gate')
        if item['size'] > free:
            blocked.append('staging_full')
        if plan['until'] > 10**12:
            blocked.append('clock_limit')
        result.append({'drive': drive['id'], 'blocked': blocked, 'plan': plan,
                       'late': request['deadline'] is not None and plan['until'] > request['deadline']})
    result.sort(key=lambda row: (bool(row['blocked']), row['plan']['until'], row['drive']))
    return {'revision': run['revision'], 'recall': recall, 'reel': item['reel'],
            'bytes': item['size'], 'gate': gate, 'candidates': result}
