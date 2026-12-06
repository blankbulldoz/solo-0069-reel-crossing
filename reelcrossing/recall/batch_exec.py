import json
from hashlib import sha256

from ..errors import Rejected
from ..journal import note
from ..library import catalog, drives, reels
from ..library.spans import first_fault
from . import batches, staging


def _reel_holders(db, rid, reel_id, drive_id):
    owners = drives.occupants(db, rid, reel_id)
    if db.execute('SELECT 1 FROM range_batches WHERE run=? AND drive=? AND state IN (\'queued\',\'running\')',
                  (rid, drive_id)).fetchone():
        owners.add(drive_id)
    return owners


def offer_blockers(db, run, proposal):
    rid = run['id']
    selected = proposal['selected']
    drive = next(row for row in drives.layout(db, rid) if row['id'] == proposal['drive'])
    reel = reels.get(db, rid, proposal['reel'])
    blocked = []
    if drive['until'] is not None:
        blocked.append('drive_busy')
    if reel['stock'] == 'isolated':
        blocked.append('reel_isolated')
    if _reel_holders(db, rid, reel['id'], drive['id']) - {drive['id']}:
        blocked.append('reel_claimed')
    if proposal['staging_bytes'] > staging.usage(db, run)['free']:
        blocked.append('staging_full')
    if selected['plan']['until'] > 10**12:
        blocked.append('clock_limit')
    return blocked


def assign(db, run, batch):
    rid = run['id']
    row = batches._batch(db, rid, batch)
    if row['state'] != 'queued':
        raise Rejected('batch_state', '批量范围取回当前状态不允许分派', 409)
    proposal = batches.build_plan(db, run, row)
    if proposal['infeasible'] is not None:
        raise Rejected(proposal['infeasible']['code'],
                       proposal['infeasible']['message'], 409)
    selected = proposal['selected']
    blockers = offer_blockers(db, run, proposal)
    if blockers:
        raise Rejected(blockers[0], '当前驱动无法执行这批范围，请刷新计划', 409)
    staging.reserve_batch(db, run, batch, proposal['staging_bytes'])
    db.execute('INSERT INTO tasks(run,drive,target,until,plan,batch) VALUES(?,?,?,?,?,?)',
               (rid, proposal['drive'], proposal['reel'], selected['plan']['until'],
                json.dumps(selected['plan']), batch))
    db.execute("UPDATE range_batches SET state='running' WHERE run=? AND id=?", (rid, batch))
    note(db, rid, run['tick'], 'range_dispatched', batch=batch, drive=proposal['drive'],
         reel=proposal['reel'], strategy=selected['kind'], physical_read=selected['physical_read'],
         plan=selected['plan'])
    return selected


def _image_slice(db, rid, reel_id, physical_start, physical_end):
    row = db.execute('SELECT substr(image,?,?) AS body FROM reels WHERE run=? AND id=?',
                     (physical_start + 1, physical_end - physical_start, rid, reel_id)).fetchone()
    return row['body']


def _entry_blocks(db, rid, entry, item, faults):
    """返回条目覆盖的校验块与读出的物理字节；坏段或摘要不符按块报错。"""
    absolute_start = item['start'] + entry['start']
    absolute_end = item['start'] + entry['end']
    bad = first_fault(faults, absolute_start, absolute_end)
    if bad is not None:
        return None, [{'code': 'unreadable', 'offset': bad}]
    blocks = [block for block in catalog.block_map(item)
              if block['start'] < entry['end'] and entry['start'] < block['end']]
    failures = []
    pieces = []
    for block in blocks:
        left = max(block['start'], entry['start'])
        right = min(block['end'], entry['end'])
        body = _image_slice(db, rid, item['reel'], item['start'] + left, item['start'] + right)
        if sha256(body).hexdigest() != block['sha256']:
            failures.append({'code': 'digest_mismatch', 'block': [
                item['start'] + block['start'], item['start'] + block['end']]})
        pieces.append(body)
    if failures:
        return None, failures
    return b''.join(pieces), None


def finish(db, rid, task):
    batch, drive, target, tick = task['batch'], task['drive'], task['target'], task['until']
    db.execute('DELETE FROM tasks WHERE run=? AND drive=?', (rid, drive))
    plan = json.loads(task['plan'])
    reels.get(db, rid, target)
    faults = json.loads(db.execute('SELECT faults FROM reels WHERE run=? AND id=?',
                                   (rid, target)).fetchone()['faults'])
    entries = batches._entries(db, rid, batch)
    item_cache = {}
    ready_count = 0
    failed = []
    db.execute('UPDATE staging SET bytes=0 WHERE run=? AND batch=?', (rid, batch))
    for entry in entries:
        if entry['state'] == 'blocked':
            failed.append(entry['seq'])
            continue
        item = item_cache.setdefault(entry['item'], catalog.get(db, rid, entry['item']))
        body, failures = _entry_blocks(db, rid, entry, item, faults)
        if failures is None:
            db.execute("UPDATE batch_entries SET state='ready',body=? WHERE run=? AND batch=? AND seq=?",
                       (body, rid, batch, entry['seq']))
            db.execute('UPDATE staging SET bytes=bytes+? WHERE run=? AND batch=?',
                       (len(body), rid, batch))
            ready_count += 1
        else:
            db.execute("UPDATE batch_entries SET state='failed',failure=? WHERE run=? AND batch=? AND seq=?",
                       (json.dumps(failures[0]), rid, batch, entry['seq']))
            failed.append(entry['seq'])
    db.execute('UPDATE drives SET reel=?,head=? WHERE run=? AND id=?',
               (target, plan['end'], rid, drive))
    state = 'ready' if ready_count else 'failed'
    if ready_count:
        db.execute("UPDATE staging SET body=x'' WHERE run=? AND batch=?", (rid, batch))
    else:
        db.execute('DELETE FROM staging WHERE run=? AND batch=?', (rid, batch))
    db.execute('UPDATE range_batches SET state=?,finished=? WHERE run=? AND id=?',
               (state, tick, rid, batch))
    note(db, rid, tick, 'range_ready' if ready_count else 'range_failed',
         batch=batch, drive=drive, reel=target, head=plan['end'],
         ready=ready_count, failed=failed, physical_read=plan['physical_read'])
