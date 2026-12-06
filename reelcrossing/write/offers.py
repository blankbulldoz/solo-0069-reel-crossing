from ..errors import Rejected
from ..library import drives, reels
from ..recall import motion
from . import orders


def candidates(db, run, write_id):
    rid = run['id']
    orders.require(db, rid, write_id, orders.ACTIVE_STATES)
    part = orders.next_part(db, rid, write_id)
    if part is None:
        raise Rejected('write_state', '写入单已没有待写片段', 409)
    reel = reels.get(db, rid, part['reel'])
    owners = drives.occupants(db, rid, part['reel'])
    result = []
    for drive in drives.layout(db, rid):
        plan = motion.write_plan(drive, part['reel'], part['start'], part['size'], run['tick'])
        plan['ordinal'] = part['ordinal']
        blocked = []
        if drive['until'] is not None:
            blocked.append('drive_busy')
        if reel['stock'] == 'isolated':
            blocked.append('reel_isolated')
        if owners - {drive['id']}:
            blocked.append('reel_claimed')
        if plan['until'] > 10**12:
            blocked.append('clock_limit')
        result.append({'drive': drive['id'], 'blocked': blocked, 'plan': plan})
    result.sort(key=lambda row: (bool(row['blocked']), row['plan']['until'], row['drive']))
    return {'revision': run['revision'], 'write': write_id, 'part': dict(part),
            'reel': part['reel'], 'bytes': part['size'], 'candidates': result}
