"""下一单暂存承诺。

A promise is a queued recall's staging slot reserved ahead of time with an
explicit start tick.  It is granted only when the conservative projection at
that start tick still has room for the requested bytes, so later dispatches
and confirmed download leases can never eat into it.  At its start tick the
promise either claims real staging bytes (``held``) or fails; a held promise
is honoured by the dispatch that consumes it.
"""
from ..errors import Rejected
from ..fields import number
from ..journal import note
from . import staging


FIELDS = 'id,run,recall,bytes,start,created,claimed,state'


def layout(db, run):
    rid = run if isinstance(run, str) else run['id']
    rows = db.execute(f'SELECT {FIELDS} FROM commitments WHERE run=? ORDER BY start,id', (rid,))
    return [dict(row) for row in rows]


def for_recall(db, run, recall):
    row = db.execute(f'SELECT {FIELDS} FROM commitments WHERE run=? AND recall=?', (run, recall)).fetchone()
    return None if row is None else dict(row)


def _bytes(db, rid, recall):
    from ..library import catalog
    from . import requests
    request = requests.get(db, rid, recall)
    return dict(catalog.get(db, rid, request['item']))


def _evidence(db, run, recall, bytes_needed, start):
    """Show an operator where the room comes from, per projected start tick."""
    ticks = sorted({start, run['tick']} | set(staging.pending_starts(db, run)))
    rows = [{'at': at, 'free': staging.projected_free(db, run, at), 'needed': bytes_needed}
            for at in ticks if at >= run['tick']]
    return {'recall': recall, 'bytes': bytes_needed, 'start': start, 'capacity': run['capacity'],
            'projection': rows}


def plan(db, run, recall, start):
    """Dry run a promise; never mutates state."""
    if start is None:
        raise Rejected('promise_start', '暂存承诺需要起始刻')
    item = _bytes(db, run['id'], recall)
    bytes_needed = item['size']
    free = staging.projected_free(db, run, start)
    evidence = _evidence(db, run, recall, bytes_needed, start)
    return {'recall': recall, 'bytes': bytes_needed, 'start': start, 'free': free,
            'grantable': free >= bytes_needed, 'capacity': run['capacity'],
            'projection': evidence['projection']}


def promise(db, run, recall, start, retry=False):
    rid, tick = run['id'], run['tick']
    request = db.execute('SELECT item,state,deadline FROM recalls WHERE run=? AND id=?', (rid, recall)).fetchone()
    if request is None:
        raise Rejected('recall_missing', '未找到取回请求', 404)
    if start is None:
        raise Rejected('promise_start', '暂存承诺需要起始刻')
    start = number(start, '承诺起始刻', tick, 10**12)
    item = _bytes(db, rid, recall)
    existing = for_recall(db, rid, recall)
    if request['state'] == 'queued' and existing is not None and existing['state'] in ('pending', 'held'):
        if retry and existing['start'] == start:
            return existing
        raise Rejected('promise_duplicate', '该取回已有未兑现的暂存承诺', 409, {'commitment': existing})
    if request['state'] == 'running' and existing is not None and existing['state'] in ('held', 'consumed'):
        return existing
    if request['state'] != 'queued':
        raise Rejected('recall_state', '只有待分派取回可以设下一单暂存承诺', 409)
    evidence = _evidence(db, run, recall, item['size'], start)
    evidence['free'] = evidence['projection'][-1]['free']
    if not staging.promise_fits(db, run, start, item['size'], moving=recall):
        raise Rejected('commitment_infeasible', '承诺起始刻投影后没有足够暂存空间', 409, evidence)
    free = evidence['free']
    if existing is not None and existing['state'] in ('cancelled', 'failed'):
        db.execute('DELETE FROM commitments WHERE run=? AND recall=?', (rid, recall))
    db.execute('''INSERT INTO commitments(run,recall,bytes,start,created,state)
                  VALUES(?,?,?,?,?, 'pending')''', (rid, recall, item['size'], start, tick))
    note(db, rid, tick, 'promised', recall=recall, bytes=item['size'], start=start,
         free=free, capacity=run['capacity'])
    row = for_recall(db, rid, recall)
    if start <= tick:
        claim(db, run, row)
    return for_recall(db, rid, recall)


def cancel(db, run, recall):
    """Withdraw an unclaimed promise; harmless when there is nothing to cancel."""
    rid, tick = run['id'], run['tick']
    row = for_recall(db, rid, recall)
    if row is None or row['state'] not in ('pending', 'held'):
        return row
    if row['state'] == 'held':
        db.execute('DELETE FROM staging WHERE run=? AND recall=?', (rid, recall))
    db.execute("UPDATE commitments SET state='cancelled' WHERE run=? AND recall=?", (rid, recall))
    note(db, rid, tick, 'promise_cancelled', recall=recall,
         released=row['bytes'] if row['state'] == 'held' else None)
    return for_recall(db, rid, recall)


def _reserve(db, run, recall, size):
    row = db.execute('SELECT bytes,body FROM staging WHERE run=? AND recall=?', (run['id'], recall)).fetchone()
    if row is None:
        db.execute('INSERT INTO staging(run,recall,bytes) VALUES(?,?,?)', (run['id'], recall, size))
        return True
    return row['bytes'] == size and row['body'] is None


def claim(db, run, promise_row):
    """At ``start`` move a promise from pending to held; claim real bytes."""
    rid, tick = run['id'], run['tick']
    recall = promise_row['recall']
    state = db.execute('SELECT state FROM recalls WHERE run=? AND id=?', (rid, recall)).fetchone()
    if state is not None and state['state'] in ('failed', 'released', 'cancelled'):
        db.execute("UPDATE commitments SET state='cancelled',claimed=? WHERE run=? AND recall=?",
                   (tick, rid, recall))
        return
    staged = db.execute('SELECT body FROM staging WHERE run=? AND recall=?', (rid, recall)).fetchone()
    if staged is not None and staged['body'] is None:
        db.execute("UPDATE commitments SET state='held',claimed=? WHERE run=? AND recall=?",
                   (tick, rid, recall))
        return
    if staging.usage(db, run)['free'] < promise_row['bytes'] or not _reserve(db, run, recall, promise_row['bytes']):
        free = staging.usage(db, run)['free']
        db.execute("UPDATE commitments SET state='failed',claimed=? WHERE run=? AND recall=?",
                   (tick, rid, recall))
        note(db, rid, tick, 'promise_failed', recall=recall, bytes=promise_row['bytes'], free=free)
        return
    db.execute("UPDATE commitments SET state='held',claimed=? WHERE run=? AND recall=?",
               (tick, rid, recall))
    note(db, rid, tick, 'promise_held', recall=recall, bytes=promise_row['bytes'],
         planned=promise_row['start'])


def move(db, run, recall, start):
    """Delay a pending promise; a confirmed start can never be pulled earlier."""
    rid, tick = run['id'], run['tick']
    start = number(start, '承诺起始刻', tick, 10**12)
    row = for_recall(db, rid, recall)
    if row is None or row['state'] not in ('pending', 'held'):
        raise Rejected('commitment_missing', '该取回没有待兑现的暂存承诺', 404, {'commitment': row})
    if start < row['start']:
        raise Rejected('promise_shrink', '已确认的承诺起始刻不能提前', 409,
                       {'current': row['start'], 'requested': start})
    if start == row['start']:
        return {**row, 'replayed': True}
    if row['state'] == 'held':
        raise Rejected('promise_claimed', '承诺已兑现并占用了暂存字节，不能再改起始刻', 409,
                       {'commitment': row})
    if not staging.promise_fits(db, run, start, row['bytes'], moving=recall):
        raise Rejected('commitment_infeasible', '新起始刻投影后没有足够暂存空间', 409,
                       {'commitment': row, 'start': start, 'free': staging.projected_free(db, run, start)})
    db.execute('UPDATE commitments SET start=? WHERE run=? AND recall=?', (start, rid, recall))
    note(db, rid, tick, 'promise_moved', recall=recall, previous=row['start'], start=start)
    return for_recall(db, rid, recall)


def pending(db, run, at=None):
    rid = run if isinstance(run, str) else run['id']
    if at is None:
        rows = db.execute(f"SELECT {FIELDS} FROM commitments WHERE run=? AND state='pending' ORDER BY start,id",
                          (rid,))
    else:
        rows = db.execute(f"SELECT {FIELDS} FROM commitments WHERE run=? AND state='pending' AND start<=? "
                          'ORDER BY start,id', (rid, at))
    return [dict(row) for row in rows]


def due(db, run, tick):
    """Grant every pending promise whose start tick has been reached."""
    for row in pending(db, run['id'], tick):
        claim(db, run, row)


def consume(db, run, recall):
    """A dispatch honours a promise; the dispatch itself owns the bytes now."""
    row = for_recall(db, run['id'], recall)
    if row is None or row['state'] not in ('pending', 'held'):
        return None
    staged = db.execute('SELECT 1 FROM staging WHERE run=? AND recall=? AND body IS NULL',
                        (run['id'], recall)).fetchone()
    if staged is None:
        db.execute('INSERT INTO staging(run,recall,bytes) VALUES(?,?,?)',
                   (run['id'], recall, row['bytes']))
    db.execute("UPDATE commitments SET state='consumed' WHERE run=? AND recall=?", (run['id'], recall))
    note(db, run['id'], run['tick'], 'promise_consumed', recall=recall, bytes=row['bytes'])
    return row
