"""Recompute the reel-crossing model comparison from analysis/model_inputs.json.

Pure arithmetic: no reelcrossing imports, no database, no HTTP. All rates are
integers, as in the project contract (reelcrossing/library/drives.py:12).
The CAL probe substitutes one rate at a time while holding the other two
nominal; the EVT probe adds flat per-event terms.

Run:  python3 -I analysis/model_compare.py
      python3 -I analysis/model_compare.py --scenario S2
"""
import argparse
import json
from itertools import permutations
from pathlib import Path

HERE = Path(__file__).resolve().parent
INPUTS = json.loads((HERE / 'model_inputs.json').read_text(encoding='utf-8'))
DRIVES = {d['id']: d for d in INPUTS['drives']}
ITEMS = {i['id']: i for i in INPUTS['items']}
SCENARIOS = {s['id']: s for s in INPUTS['scenarios']}

RATE_KEY = {'vf': ('forward',), 'vr': ('reverse',), 'rr': ('read_rate',)}


def ceil_div(a, b):
    return -(-a // b)


def cost(drive, item, state, model='M0', vf=None, vr=None, rr=None,
         startstop=0, reversal=0):
    """One recall leg.

    state = (mounted reel or None, head offset, not used)
    M0  = the current candidate cost in reelcrossing/recall/motion.py
    CAL = M0 with the drive's three effective rates substituted
    EVT = M0 plus `startstop` per non-zero seek and `reversal` per reverse seek
          (every read is forward, so a reverse seek always reverses direction)
    """
    d = DRIVES[drive]
    vf = vf if vf is not None else d['forward']
    vr = vr if vr is not None else d['reverse']
    rr = rr if rr is not None else d['read_rate']
    reel, head = state
    warm = reel == item['reel']
    initial = head if warm else 0
    distance = item['start'] - initial
    direction = 'rev' if distance < 0 else ('fwd' if distance > 0 else 'none')

    unload = d['unload'] if (reel is not None and not warm) else 0
    load = 0 if warm else d['load']
    seek = 0 if distance == 0 else ceil_div(abs(distance),
                                            vr if direction == 'rev' else vf)
    read = ceil_div(item['size'], rr)

    h = startstop if (model == 'EVT' and distance != 0) else 0
    rho = reversal if (model == 'EVT' and direction == 'rev') else 0
    total = unload + load + seek + read + h + rho
    after = (item['reel'], item['start'] + item['size'])
    return dict(total=total, load=load, unload=unload, seek=seek, read=read,
                h=h, rho=rho, from_head=initial, distance=distance,
                direction=direction, warm=warm, after=after)


def run(drive, seq, state=(None, 0), model='M0', **kw):
    t = 0
    rows = []
    reel, head = state
    for iid in seq:
        c = cost(drive, ITEMS[iid], (reel, head), model, **kw)
        t += c['total']
        rows.append(dict(id=iid, until=t, **c))
        reel, head = c['after'][0], c['after'][1]
    return rows, t


def anchor_state(drive, anchor, model='M0', **kw):
    if anchor is None:
        return (None, 0), 0
    rows, t = run(drive, [anchor], (None, 0), model, **kw)
    return (rows[-1]['after'][0], rows[-1]['after'][1]), t


def compare(drive, anchor, a, b, model='M0', **kw):
    # The anchor already ran under the nominal model; a what-if rate or event
    # term applies only to the two legs still ahead of the decision.
    state, t0 = anchor_state(drive, anchor, model)
    ra, ta = run(drive, [a, b], state, model, **kw)
    rb, tb = run(drive, [b, a], state, model, **kw)
    return dict(t0=t0, start_head=state, ta=ta, tb=tb, margin=ta - tb,
                first_A=ra[0]['until'], first_B=rb[0]['until'], A=ra, B=rb,
                n_A=sum(1 for r in ra if r['distance'] != 0),
                n_B=sum(1 for r in rb if r['distance'] != 0),
                rev_A=sum(1 for r in ra if r['direction'] == 'rev'),
                rev_B=sum(1 for r in rb if r['direction'] == 'rev'),
                mount_A=sum(r['load'] + r['unload'] for r in ra),
                mount_B=sum(r['load'] + r['unload'] for r in rb),
                fwd_A=sum(max(r['distance'], 0) for r in ra),
                fwd_B=sum(max(r['distance'], 0) for r in rb),
                revd_A=sum(max(-r['distance'], 0) for r in ra),
                revd_B=sum(max(-r['distance'], 0) for r in rb))


def term_break_even(sid):
    """Per-event tick value at which a positive start/stop or reversal cost flips the winner.

    margin(A,B) = T_A - T_B. A positive per-event cost t shifts it by
    t * (count_A - count_B). If that shift moves the margin toward zero, the
    flip value is |margin| / |count difference|; otherwise the term only widens
    the existing winner's lead and no positive value can flip it.
    """
    s = SCENARIOS[sid]
    c = compare(s['drive'], s['anchor'], s['a'], s['b'])
    out = {}
    for term, count in (('startstop', c['n_A'] - c['n_B']),
                        ('reversal', c['rev_A'] - c['rev_B'])):
        if count == 0:
            out[term] = ('insensitive', None)
        elif c['margin'] * count < 0:
            out[term] = ('flips above', abs(c['margin']) / abs(count))
        else:
            out[term] = ('reinforces winner', None)
    return out


def rate_break_even(sid):
    """Nominal value of each rate and the integer ranges with a different outcome."""
    out = {}
    for key, (field,) in RATE_KEY.items():
        nominal = DRIVES[SCENARIOS[sid]['drive']][field]
        out[key] = dict(nominal=nominal)
    return out


def sign_ranges(sid, key):
    """Nominal outcome and all integer ranges carrying another outcome."""
    s = SCENARIOS[sid]
    vals = [compare(s['drive'], s['anchor'], s['a'], s['b'], **{key: v})['margin']
            for v in range(1, 4097)]

    def label(m):
        return 'A' if m < 0 else 'B' if m > 0 else 'tie'

    nominal = label(compare(s['drive'], s['anchor'], s['a'], s['b'])['margin'])
    other, start, cur = {}, 1, label(vals[0])
    for v, m in enumerate(vals[1:], 2):
        lab = label(m)
        if lab != cur:
            other.setdefault(cur, []).append((start, v - 1))
            start, cur = v, lab
    other.setdefault(cur, []).append((start, 4096))
    other.pop(nominal, None)
    return nominal, other


def defer_outcome(sid, key):
    nominal, other = sign_ranges(sid, key)
    text = [f"nominal {nominal} wins"]
    if not other:
        text.append('no other outcome anywhere in 1..4096')
    else:
        for lab in ('A', 'B', 'tie'):
            if lab in other:
                bands = other[lab]
                text.append(f"{lab} at " + ','.join(
                    f"{lo}-{hi}" if lo != hi else str(lo) for lo, hi in bands[:4])
                    + (' ...' if len(bands) > 4 else ''))
    return '; '.join(text)


def deadline_band(sid, model='M0', **kw):
    """For each item, the target ticks for which one order finishes it in time."""
    s = SCENARIOS[sid]
    c = compare(s['drive'], s['anchor'], s['a'], s['b'], model, **kw)
    ta = {r['id']: r['until'] for r in c['A']}
    tb = {r['id']: r['until'] for r in c['B']}
    rows = []
    for iid in (s['a'], s['b']):
        if ta[iid] < tb[iid]:
            rows.append((iid, 'A-evidence', ta[iid], tb[iid]))
        elif tb[iid] < ta[iid]:
            rows.append((iid, 'B-evidence', tb[iid], ta[iid]))
    return rows


def deadline_conflict(sid, model='M0', **kw):
    """The band of absolute rehearsal targets where the total-cost winner misses
    a deadline the losing order would meet.

    'Winner' is the order with the smaller total. A conflict exists for item X
    when the winner finishes X later than the loser. The band is the set of
    absolute integer targets D (run clock, including the anchor) where the loser
    meets D and the winner misses it. `t0` is the anchor's completion tick, the
    tick at which the two compared schedules begin.
    """
    s = SCENARIOS[sid]
    c = compare(s['drive'], s['anchor'], s['a'], s['b'], model, **kw)
    t0 = c['t0']
    ta = {r['id']: r['until'] + t0 for r in c['A']}
    tb = {r['id']: r['until'] + t0 for r in c['B']}
    winner = 'A' if c['ta'] <= c['tb'] else 'B'
    rows = []
    for iid in (s['a'], s['b']):
        late_here = ta[iid] if winner == 'A' else tb[iid]
        early_other = tb[iid] if winner == 'A' else ta[iid]
        if late_here > early_other:
            # the losing order does not always get both items: it gets this one
            # first, and the replay clock for that order is the same t0.
            rows.append((iid, winner, early_other, late_here))
    return rows


def schedule_table(sid, model='M0', **kw):
    """Absolute finish ticks of both orders for both items."""
    s = SCENARIOS[sid]
    c = compare(s['drive'], s['anchor'], s['a'], s['b'], model, **kw)
    t0 = c['t0']
    return {'t0': t0, 'ta': c['ta'], 'tb': c['tb'], 'margin': c['margin'],
            'A': {r['id']: r['until'] + t0 for r in c['A']},
            'B': {r['id']: r['until'] + t0 for r in c['B']}}


def fmt_leg(r, item):
    return (f"{r['id']}: load{r['load']}+unload{r['unload']}+seek{r['seek']}"
            f"({r['from_head']}->{item['start']},{r['direction']})+read{r['read']}"
            f"+h{r['h']}+rho{r['rho']}={r['total']}")


def show(sid):
    s = SCENARIOS[sid]
    c = compare(s['drive'], s['anchor'], s['a'], s['b'])
    print(f"{sid} {s['label']}   [drive {s['drive']}, anchor {s['anchor']}]")
    print(f"  start after anchor: reel={c['start_head'][0]} head={c['start_head'][1]} "
          f"(anchor completes at {c['t0']})")
    print(f"  A = {s['a']} then {s['b']}: first@{c['first_A']}, total {c['ta']}")
    print('    ' + ' | '.join(fmt_leg(r, ITEMS[r['id']]) for r in c['A']))
    print(f"  B = {s['b']} then {s['a']}: first@{c['first_B']}, total {c['tb']}")
    print('    ' + ' | '.join(fmt_leg(r, ITEMS[r['id']]) for r in c['B']))
    print(f"  M0 margin (A-B) = {c['margin']:+g}   "
          f"non-zero seeks A/B = {c['n_A']}/{c['n_B']}   reverse seeks A/B = {c['rev_A']}/{c['rev_B']}   "
          f"mount ticks A/B = {c['mount_A']}/{c['mount_B']}")
    print(f"  forward distance A/B = {c['fwd_A']}/{c['fwd_B']}   "
          f"reverse distance A/B = {c['revd_A']}/{c['revd_B']}")
    be = term_break_even(sid)
    parts = []
    for term, (kind, value) in be.items():
        parts.append(f"{term}: {kind}" + (f" at {value:.2f} tick/event" if value else ""))
    print('  EVT one-term probe: ' + '; '.join(parts))
    for key, v in rate_break_even(sid).items():
        print(f"  CAL {key}: " + defer_outcome(sid, key))
    for iid, winner, early, late in deadline_conflict(sid):
        print(f"  deadline band for {iid}: the losing order still meets target D in "
              f"[{early:g}, {late - 1:g}] (width {late - early:g}) while the winning order misses it; "
              f"outside that band the winner cannot be helped by reordering")
    evt = {rho: compare(s['drive'], s['anchor'], s['a'], s['b'], 'EVT', reversal=rho)
           for rho in (1, 2, 3)}
    print("  EVT models: " + '  '.join(
        f"rho={rho}: margin {r['margin']:+g}, first A/B {r['first_A']}/{r['first_B']}, "
        f"total A/B {r['ta']}/{r['tb']}" for rho, r in evt.items()))
    for rho in (1, 2, 3):
        conflicts = deadline_conflict(sid, 'EVT', reversal=rho)
        for iid, winner, early, late in conflicts:
            print(f"    rho={rho}: {iid} deadline band still [{early:g}, {late - 1:g}] "
                  f"({winner}-first now finishes it at {late:g}, the other order at {early:g})")
    print()


def scan():
    """Classify every two-item schedule the sample can produce, per drive.

    A schedule is (anchor or none, first item, second item) on one drive. The
    class of the schedule is decided by where the items sit relative to each
    other and to the anchor's reel, because that fixes which cost terms can
    differ between the two orders:

      mount      one item changes reel, the other does not
      warm-same  both items are on the reel already mounted after the anchor
      same       both items share a reel that the drive is not mounted on
    """
    print('== exhaustive sample schedules per drive ==')
    for drv in DRIVES:
        counts = {'mount': 0, 'warm-same': 0, 'same': 0}
        ties = {'mount': 0, 'warm-same': 0, 'same': 0}
        changed = {'mount': 0, 'warm-same': 0, 'same': 0}
        for anchor in [None] + list(ITEMS):
            for a, b in permutations(ITEMS, 2):
                if anchor in (a, b):
                    continue
                c = compare(drv, anchor, a, b)
                cls = schedule_class(anchor, a, b)
                counts[cls] += 1
                if c['margin'] == 0:
                    ties[cls] += 1
                if rate_domain_flips(drv, anchor, a, b):
                    changed[cls] += 1
        print(f"  {drv}: {sum(counts.values())} schedules  "
              f"mount {counts['mount']}  warm-same {counts['warm-same']}  same {counts['same']}")
        for cls in counts:
            print(f"    {cls:10s} exact ties {ties[cls]:3d}   "
                  f"winner changes somewhere in 1..4096 tick for a rate: {changed[cls]:3d}")
    print()
    print('== one-event EVT term needed to flip an M0 winner (whole ticks) ==')
    for drv in DRIVES:
        flips = []
        for anchor in [None] + list(ITEMS):
            for a, b in permutations(ITEMS, 2):
                if anchor in (a, b):
                    continue
                c = compare(drv, anchor, a, b)
                for term, count in (('h', c['n_A'] - c['n_B']),
                                    ('rho', c['rev_A'] - c['rev_B'])):
                    if count != 0 and c['margin'] * count < 0:
                        value = abs(c['margin']) / abs(count)
                        if value <= 6:
                            flips.append((round(value, 2), term, schedule_class(anchor, a, b),
                                          anchor, a, b, c['margin']))
        print(f"  {drv}: {len(flips)} schedules flip on a term of at most 6 tick/event")
        for row in sorted(flips)[:10]:
            print('   ', row)
    print()


def schedule_class(anchor, a, b):
    ra, rb = ITEMS[a]['reel'], ITEMS[b]['reel']
    if ra != rb:
        return 'mount'
    if anchor is not None and ITEMS[anchor]['reel'] == ra:
        return 'warm-same'
    return 'same'


def rate_domain_flips(drv, anchor, a, b):
    """True when some single integer rate value reverses the M0 winner."""
    base = compare(drv, anchor, a, b)['margin']
    for key in 'vf', 'vr', 'rr':
        for value in range(1, 4097):
            m = compare(drv, anchor, a, b, **{key: value})['margin']
            if base != 0 and m != 0 and (m > 0) != (base > 0):
                return True
            if base == 0 and m != 0:
                return True
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--scenario', choices=list(SCENARIOS))
    parser.add_argument('--scan', action='store_true')
    args = parser.parse_args()
    for sid in ([args.scenario] if args.scenario else SCENARIOS):
        show(sid)
    if args.scan:
        scan()


if __name__ == '__main__':
    main()
