"""多方下载保留。

Several consumers may hold independent leases on the same published copy.
The copy occupies one staging slot; leases are logical-clock half-open
intervals ``[created, expires)`` and the copy stops being downloadable once
no active lease remains.  An unmanaged copy (no lease ever taken) keeps the
legacy behaviour: it stays downloadable until an operator releases it.

Lease creation and renewal refuse to extend a copy past the start of a
pending staging promise that would no longer fit.  The rejection carries
comparable evidence: accepting as requested, shortening the expiry so the
copy closes before the promise claims, or delaying the promise instead.
A confirmed expiry can never be shortened by renewal.
"""
from ..errors import Rejected
from ..fields import number
from ..journal import note


FIELDS = 'run,recall,consumer,expires,created,updated,state,ended'


def layout(db, run, recall):
    rid = run if isinstance(run, str) else run['id']
    rows = db.execute(f'SELECT {FIELDS} FROM holds WHERE run=? AND recall=? ORDER BY expires,consumer',
                      (rid, recall))
    return [dict(row) for row in rows]


def row(db, run, recall, consumer):
    item = db.execute(f'SELECT {FIELDS} FROM holds WHERE run=? AND recall=? AND consumer=?',
                      (run, recall, consumer)).fetchone()
    if item is None:
        raise Rejected('hold_missing', '未找到该消费方的保留', 404)
    return dict(item)


def active_count(db, run, recall):
    return db.execute("SELECT COUNT(*) FROM holds WHERE run=? AND recall=? AND state='active'",
                      (run, recall)).fetchone()[0]


def active(db, run, recall):
    rid = run if isinstance(run, str) else run['id']
    return [dict(r) for r in db.execute(
        f"SELECT {FIELDS} FROM holds WHERE run=? AND recall=? AND state='active' ORDER BY expires,consumer",
        (rid, recall))]


def managed(db, run, recall):
    return db.execute('SELECT 1 FROM holds WHERE run=? AND recall=? LIMIT 1', (run, recall)).fetchone() is not None


def ensure_live(db, run, recall):
    """A managed copy loses download eligibility once no active lease remains."""
    if managed(db, run['id'], recall) and active_count(db, run['id'], recall) == 0:
        raise Rejected('no_active_hold', '该副本已无在期限内的保留，不能再下载', 409)


def requested_expiry(data, run, label='到期刻'):
    if data is None:
        raise Rejected('hold_expiry', f'{label}不能为空')
    expiry = number(data, label, 0, 10**12)
    if expiry <= run['tick']:
        raise Rejected('hold_expiry', '到期刻必须晚于当前逻辑刻')
    return expiry


def _conflicts(db, run, recall, expiry):
    """Pending promises that start inside the proposed lease and lose room."""
    from . import commitments, staging
    result = []
    for promise in commitments.pending(db, run['id']):
        if promise['start'] > expiry:
            continue
        free = staging.projected_free(db, run, promise['start'], extra_hold=(recall, expiry))
        if free < promise['bytes']:
            result.append({'commitment': promise, 'free_at_start': free})
    return result


def _delay_option(db, run, recall, expiry, conflicts):
    """Earliest start tick at which the promise fits with the requested lease."""
    from . import commitments, staging
    promise = conflicts[0]['commitment']
    candidates = {promise['start'], expiry}
    candidates.update(r['expires'] for r in active(db, run, recall))
    candidates.update(p['start'] for p in commitments.pending(db, run['id']))
    for at in sorted(candidates):
        if at < run['tick'] or at < promise['start']:
            continue
        free = staging.projected_free(db, run, at, extra_hold=(recall, expiry))
        if free >= promise['bytes']:
            return {'start': at, 'free': free, 'needed': promise['bytes']}
    # nothing at a known boundary helps; the lease expiry itself always frees the copy
    if expiry >= promise['start']:
        free = staging.projected_free(db, run, expiry, extra_hold=(recall, expiry))
        if free >= promise['bytes']:
            return {'start': expiry, 'free': free, 'needed': promise['bytes']}
    return None


def _conflict_evidence(db, run, recall, expiry, conflicts, floor):
    """Compare accepting, shortening, and delaying against the same numbers."""
    from . import staging
    earliest = max((c['commitment']['start'] for c in conflicts), default=None)
    close_at = earliest - 1 if earliest is not None else expiry
    shortened = min(expiry, close_at)
    short_free = None
    if shortened > run['tick']:
        checks = [c for c in conflicts if c['commitment']['start'] <= shortened]
        short_free = min((staging.projected_free(db, run, c['commitment']['start'],
                                                  extra_hold=(recall, shortened))
                          for c in checks), default=staging.projected_free(db, run, shortened))
    needs = max(c['commitment']['bytes'] for c in conflicts)
    options = [{'verdict': 'as_requested', 'expires': expiry, 'feasible': False,
                'blocked_at': earliest, 'free': min(c['free_at_start'] for c in conflicts)}]
    if shortened > run['tick'] and shortened >= floor:
        feasible = short_free is not None and short_free >= needs
        options.append({'verdict': 'shorten', 'expires': shortened, 'feasible': feasible,
                        'free': short_free, 'needed': needs})
    delay = _delay_option(db, run, recall, expiry, conflicts)
    options.append({'verdict': 'delay', 'feasible': delay is not None,
                    'start': delay['start'] if delay else None,
                    'free': delay['free'] if delay else None, 'needed': needs})
    return {'recall': recall, 'consumer': None, 'requested': expiry, 'blocked_at': earliest,
            'conflicts': [{'recall': c['commitment']['recall'], 'start': c['commitment']['start'],
                           'bytes': c['commitment']['bytes'], 'free': c['free_at_start']}
                          for c in conflicts], 'options': options}


def _apply(db, run, recall, consumer, expiry, renewable, floor=None):
    conflicts = _conflicts(db, run, recall, expiry)
    if conflicts:
        evidence = _conflict_evidence(db, run, recall, expiry, conflicts,
                                      run['tick'] if floor is None else floor)
        evidence['consumer'] = consumer
        code = 'renew_conflicts_commitment' if renewable else 'hold_conflicts_commitment'
        raise Rejected(code, '该到期刻会让下一单暂存承诺落空，请比较证据后缩短期限或延后承诺',
                       409, evidence)


def create(db, run, recall, consumer, expires):
    rid, tick = run['id'], run['tick']
    expiry = requested_expiry(expires, run)
    state = db.execute('SELECT state FROM recalls WHERE run=? AND id=?', (rid, recall)).fetchone()
    if state is None:
        raise Rejected('recall_missing', '未找到取回请求', 404)
    if state['state'] != 'ready':
        raise Rejected('recall_state', '只有已发布副本可以申请下载保留', 409)
    existing = db.execute(f'SELECT {FIELDS} FROM holds WHERE run=? AND recall=? AND consumer=?',
                          (rid, recall, consumer)).fetchone()
    existing = None if existing is None else dict(existing)
    if existing is not None:
        if existing['state'] == 'active':
            if existing['expires'] == expiry:
                return {**existing, 'replayed': True}
            raise Rejected('hold_duplicate', '该消费方已持有此副本的保留', 409,
                           {'hold': existing, 'requested': expiry})
        db.execute('DELETE FROM holds WHERE run=? AND recall=? AND consumer=?', (rid, recall, consumer))
    _apply(db, run, recall, consumer, expiry, renewable=False)
    db.execute('''INSERT INTO holds(run,recall,consumer,expires,created,updated,state)
                  VALUES(?,?,?,?,?,?,'active')''', (rid, recall, consumer, expiry, tick, tick))
    note(db, rid, tick, 'hold_created', recall=recall, consumer=consumer, expires=expiry)
    return row(db, rid, recall, consumer)


def renew(db, run, recall, consumer, expires):
    rid, tick = run['id'], run['tick']
    current = row(db, rid, recall, consumer)
    if current['state'] == 'expired':
        raise Rejected('hold_ended', '该保留已到期，不能再续期', 409, {'hold': current})
    if current['state'] == 'returned':
        raise Rejected('hold_ended', '该保留已归还，不能再续期；可重新申请', 409, {'hold': current})
    expiry = requested_expiry(expires, run)
    if expiry < current['expires']:
        raise Rejected('hold_shrink', '已确认的到期刻不能提前剪短', 409,
                       {'current': current['expires'], 'requested': expiry})
    if expiry == current['expires']:
        return {**dict(current), 'replayed': True}
    _apply(db, run, recall, consumer, expiry, renewable=True, floor=current['expires'])
    db.execute('UPDATE holds SET expires=?,updated=? WHERE run=? AND recall=? AND consumer=?',
               (expiry, tick, rid, recall, consumer))
    note(db, rid, tick, 'hold_renewed', recall=recall, consumer=consumer,
         previous=current['expires'], expires=expiry)
    return row(db, rid, recall, consumer)


def return_hold(db, run, recall, consumer):
    """Voluntary hand-back; repeating the same return is a successful retry."""
    rid, tick = run['id'], run['tick']
    current = row(db, rid, recall, consumer)
    if current['state'] == 'returned':
        return {**dict(current), 'replayed': True}
    if current['state'] == 'expired':
        raise Rejected('hold_ended', '该保留已到期，无需归还', 409, {'hold': current})
    db.execute("UPDATE holds SET state='returned',ended=? WHERE run=? AND recall=? AND consumer=?",
               (tick, rid, recall, consumer))
    note(db, rid, tick, 'hold_returned', recall=recall, consumer=consumer, expires=current['expires'])
    ended(db, run, recall, tick, 'holds_returned')
    return {**row(db, rid, recall, consumer), 'replayed': False}


def ended(db, run, recall, tick, reason):
    """Close the copy once its last lease ended and grant due promises."""
    from . import commitments, staging
    if active_count(db, run['id'], recall) > 0:
        return False
    closed = staging.reclaimable(db, run, recall, tick, reason)
    commitments.due(db, run, tick)
    return closed


def expire(db, run, tick):
    """Expire leases due at ``tick``; returns recalls whose last lease ended."""
    rid = run['id']
    due = db.execute("SELECT recall,consumer,expires FROM holds WHERE run=? AND state='active' "
                     'AND expires<=? ORDER BY recall,consumer', (rid, tick)).fetchall()
    closed = []
    for lease in due:
        db.execute("UPDATE holds SET state='expired',ended=? WHERE run=? AND recall=? AND consumer=?",
                   (tick, rid, lease['recall'], lease['consumer']))
        note(db, rid, tick, 'hold_expired', recall=lease['recall'], consumer=lease['consumer'],
             expires=lease['expires'])
    from . import staging
    for recall in sorted({row['recall'] for row in due}):
        if active_count(db, run['id'], recall) == 0:
            if staging.reclaimable(db, run, recall, tick):
                closed.append(recall)
    return closed


