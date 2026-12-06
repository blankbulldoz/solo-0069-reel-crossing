"""暂存配额：预留、发布、可下载字节与归还。

The one published copy of a recall occupies its bytes exactly once no matter
how many consumers hold a download lease on it.  ``projected_free`` is the
conservative planning view used by holds and by deferred staging promises:
it never credits a manual release that has not happened yet.
"""
from ..errors import Rejected
from ..journal import note
from . import requests


def usage(db, run):
    row = db.execute('''SELECT COALESCE(SUM(CASE WHEN body IS NULL THEN bytes END),0) AS reserved,
                        COALESCE(SUM(CASE WHEN body IS NOT NULL THEN bytes END),0) AS ready
                        FROM staging WHERE run=?''', (run['id'],)).fetchone()
    committed = db.execute("SELECT COALESCE(SUM(bytes),0) FROM commitments "
                           "WHERE run=? AND state='held'", (run['id'],)).fetchone()[0]
    return {**dict(row), 'capacity': run['capacity'], 'committed': committed,
            'free': run['capacity'] - row['reserved'] - row['ready']}


def projected_free(db, run, at, extra_hold=None, extra_reservation=0, extra_promise=None,
                   reserve_staging=True, skip_pending=None):
    """Free bytes at logical tick ``at`` under conservative assumptions.

    Reserved (still in-flight) staging is treated as occupied indefinitely in
    forward projections: it has no confirmed hold yet, so only a future manual
    release could free it, and that is never presumed.  A published
    copy is treated as occupied until the latest confirmed hold expiry; a
    legacy copy without holds is treated as occupied indefinitely (only a
    manual release would free it, and that is never presumed).  Pending
    staging promises become occupied from their start tick.  ``extra_hold``
    models a proposed ``(recall, expires)`` lease and ``extra_promise`` a
    proposed ``(start, bytes)`` promise.
    """
    rid = run['id']
    tick = run['tick']
    hold_end = {}
    for row in db.execute("SELECT recall,expires FROM holds WHERE run=? AND state='active'", (rid,)):
        if row['expires'] > tick:
            hold_end[row['recall']] = max(hold_end.get(row['recall'], 0), row['expires'])
    if extra_hold is not None:
        recall, expires = extra_hold
        if expires > tick:
            hold_end[recall] = max(hold_end.get(recall, 0), expires)
    total = extra_reservation
    for row in db.execute('SELECT recall,bytes,body FROM staging WHERE run=?', (rid,)):
        if row['body'] is None:
            if reserve_staging:
                total += row['bytes']
        else:
            end = hold_end.get(row['recall'])
            if end is None or end > at:
                total += row['bytes']
    total += db.execute('''SELECT COALESCE(SUM(bytes),0) FROM commitments
                           WHERE run=? AND state='pending' AND start<=?''', (rid, at)).fetchone()[0]
    if extra_promise is not None:
        start, size = extra_promise
        if at >= start:
            total += size
    return run['capacity'] - total


def pending_starts(db, run):
    return [row[0] for row in db.execute(
        "SELECT start FROM commitments WHERE run=? AND state='pending'", (run['id'],))]


def dispatch_fits(db, run, bytes_needed, until=None):
    """A new dispatch must not eat room a pending promise needs at its start.

    The dispatch's bytes occupy the pool until ``until``; they are only
    counted at a promise start when the plan runs past that tick.  When no
    completion tick is given, the conservative answer always counts them.
    """
    if usage(db, run)['free'] < bytes_needed:
        return False
    ticks = [at for at in pending_starts(db, run) if at >= run['tick']]
    return all(projected_free(db, run, at, extra_reservation=bytes_needed) >= 0
               for at in ticks if until is None or until > at)


def promise_fits(db, run, start, size, moving=None):
    """A new or moved promise must fit at its start and keep later promises intact."""
    others = [at for at in pending_starts(db, run) if at >= start]
    return all(projected_free(db, run, at, extra_promise=(start, size), skip_pending=moving) >= 0
               for at in others + [start])


def reserve(db, run, recall, bytes_needed):
    row = db.execute('SELECT bytes,body FROM staging WHERE run=? AND recall=?', (run['id'], recall)).fetchone()
    if row is not None:
        if row['bytes'] != bytes_needed or row['body'] is not None:
            raise Rejected('staging_state', '该取回已有不符的暂存记录', 409)
        return
    if usage(db, run)['free'] < bytes_needed:
        raise Rejected('staging_full', '可用暂存字节不足', 409)
    db.execute('INSERT INTO staging(run,recall,bytes) VALUES(?,?,?)', (run['id'], recall, bytes_needed))


def discard(db, run, recall):
    db.execute('DELETE FROM staging WHERE run=? AND recall=?', (run, recall))


def publish(db, run, recall, body):
    db.execute('UPDATE staging SET body=? WHERE run=? AND recall=?', (body, run, recall))


def download(db, run, recall):
    from . import holds
    request = requests.require(db, run, recall, 'ready')
    holds.ensure_live(db, {'id': run}, recall)
    row = db.execute('SELECT body FROM staging WHERE run=? AND recall=?', (run, recall)).fetchone()
    return request['item'], row['body']


def lapse(db, run, recall, tick, reason):
    """Close a managed copy after its last active hold ended."""
    request = requests.get(db, run['id'], recall)
    if request['state'] != 'ready':
        return
    requests.close(db, run['id'], recall, 'ready', 'released', tick, quiet=True)
    discard(db, run['id'], recall)
    note(db, run['id'], tick, 'released', recall=recall, reason=reason)


def reclaimable(db, run, recall, tick, reason='holds_ended'):
    """A ready copy whose last hold is gone loses download eligibility."""
    from . import holds
    request = requests.get(db, run['id'], recall)
    if request['state'] != 'ready' or holds.active_count(db, run['id'], recall) > 0:
        return False
    lapse(db, run, recall, tick, reason)
    return True


def release(db, run, recall):
    from . import holds
    request = requests.require(db, run['id'], recall, 'ready')
    if holds.active_count(db, run['id'], recall) > 0:
        leases = holds.active(db, run['id'], recall)
        raise Rejected('holds_active', '仍有消费方在保留期内，不能整体释放', 409,
                       {'holds': leases, 'latest_expiry': max(row['expires'] for row in leases)})
    if db.execute("SELECT 1 FROM commitments WHERE run=? AND recall=? AND state IN ('pending','held')",
                  (run['id'], recall)).fetchone():
        raise Rejected('commitment_live', '该副本的暂存承诺尚未兑现，不能整体释放', 409)
    requests.close(db, run['id'], recall, 'ready', 'released', run['tick'])
    discard(db, run['id'], recall)
