from ..library import catalog, drives, reels
from . import motion, requests, staging


def candidates(db, run, recall):
    rid = run['id']
    request = requests.require(db, rid, recall, 'queued')
    item = catalog.get(db, rid, request['item'])
    pieces = catalog.parts(db, rid, item['id'])
    target_reels = {piece['reel'] for piece in pieces}
    reel_rows = {reel_id: reels.get(db, rid, reel_id) for reel_id in target_reels}
    isolated = {reel_id for reel_id, row in reel_rows.items() if row['stock'] == 'isolated'}
    owners = {}
    for reel_id in target_reels:
        owners[reel_id] = drives.occupants(db, rid, reel_id)
    free = staging.usage(db, run)['free']
    result = []
    for drive in drives.layout(db, rid):
        plan = motion.read_plan(drive, pieces, run['tick'])
        blocked = []
        if drive['until'] is not None:
            blocked.append('drive_busy')
        if isolated:
            blocked.append('reel_isolated')
        claimed = set()
        for reel_id, holders in owners.items():
            if holders - {drive['id']}:
                claimed.add(reel_id)
        if claimed:
            blocked.append('reel_claimed')
        if item['size'] > free:
            blocked.append('staging_full')
        if plan['until'] > 10**12:
            blocked.append('clock_limit')
        result.append({'drive': drive['id'], 'blocked': blocked,
                       'claimed_reels': sorted(claimed), 'isolated_reels': sorted(isolated),
                       'plan': plan,
                       'late': request['deadline'] is not None and plan['until'] > request['deadline']})
    result.sort(key=lambda row: (bool(row['blocked']), row['plan']['until'], row['drive']))
    return {'revision': run['revision'], 'recall': recall, 'reel': item['reel'],
            'reels': sorted(target_reels), 'bytes': item['size'], 'candidates': result}
