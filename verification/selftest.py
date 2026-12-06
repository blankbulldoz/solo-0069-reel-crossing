"""Oracle self-check: prove the comparator catches the target failure modes.

This runs no service. It takes the derived families, feeds a *correct*
synthetic observation (which must pass) and a deliberately wrong one (which
must fail), so the acceptance logic itself is shown to distinguish:

* reading the wrong reel while returning the expected bytes,
* landing one byte away from the planned span,
* publishing bytes whose catalog digest did not match.

The correct observations use the same shape as :func:`verification.harness.
run_case` produces.
"""

from hashlib import sha256

from . import derive, fixtures, reference
from .compare import evaluate_family

DRIVE = 'DV-1'


def _workspace(case, *, reel, head):
    item = case['coordinates']
    return {'drives': [{'id': DRIVE, 'reel': reel, 'head': head}],
            'staging': {'capacity': 64, 'reserved': 0, 'ready': item['size'],
                        'free': 64 - item['size']}}


def _settled(case, *, state, failure=None, download=None, reel=None, head=None,
             download_status=None):
    coords = case['coordinates']
    if download_status is None:
        download_status = 200 if download is not None else (409 if state == 'failed' else None)
    return {'stage': 'settled', 'run': 'synthetic-run', 'recall': 1,
            'drive': DRIVE, 'plan': {'end': coords['end']},
            'state': {'state': state, 'finished': 1, 'failure': failure},
            'failure': failure, 'download_status': download_status,
            'download': download if download_status == 200 else None,
            'drive_row': {'id': DRIVE, 'reel': reel or coords['reel'],
                          'head': head if head is not None else coords['end']},
            'staging': {'capacity': 64, 'reserved': 0,
                        'ready': 0, 'free': 64},
            'refusal': ({'code': 'recall_state'} if download_status not in (200, None)
                        else None)}


def _correct(case):
    expect = case['expect']
    coords = case['coordinates']
    manifest = case['manifest']
    reel = reference.find_reel(manifest, coords['reel'])
    image = reference.reel_image(reel)
    body = image[coords['start']:coords['end']]
    if expect['kind'] == 'ok':
        return _settled(case, state='ready', download=body,
                        reel=coords['reel'], head=coords['end'])
    failure = ({'code': 'unreadable', 'offset': expect['offset']}
               if expect['kind'] == 'unreadable'
               else {'code': expect['kind']})
    return _settled(case, state='failed', failure=failure,
                    reel=coords['reel'], head=coords['end'])


def _other_span(case):
    """Another supplied span of the same size with different bytes."""
    coords = case['coordinates']
    size = coords['size']
    manifest = case['manifest']
    for reel in manifest['reels']:
        image = reference.reel_image(reel)
        for start in range(0, max(0, len(image) - size + 1)):
            if (reel['id'], start) == (coords['reel'], coords['start']):
                continue
            body = image[start:start + size]
            if sha256(body).hexdigest() != case['expect']['body_sha256']:
                return reel['id'], start, body
    return None


def _mutations(case, family):
    """Observations a defective implementation could produce."""
    coords = case['coordinates']
    expect = case['expect']
    kind = family['kind']
    mutants = []
    if kind == 'cross_reel_equal':
        other = next(reel for reel in case['manifest']['reels']
                     if reel['id'] != coords['reel'])
        image = reference.reel_image(other)
        # Wrong reel selected: byte-identical body and end head, wrong mounted
        # reel. This is the historical "same length, same prefix" failure.
        mutants.append(('wrong_reel', _settled(
            case, state='ready', download=image[coords['start']:coords['end']],
            reel=other['id'], head=coords['end'])))
    if kind == 'same_reel_gap':
        # Offset landed on the second copy; identical bytes, wrong end head.
        second_start = coords['end'] + 8
        mutants.append(('wrong_offset', _settled(
            case, state='ready',
            download=reference.reel_image(reference.find_reel(
                case['manifest'], coords['reel']))[second_start:second_start + coords['size']],
            reel=coords['reel'], head=second_start + coords['size'])))
    if kind == 'fault_adjacent':
        if expect['kind'] == 'ok':
            # Adjacent half-open span wrongly treated as touching the fault.
            mutants.append(('boundary_treated_as_overlap', _settled(
                case, state='failed',
                failure={'code': 'unreadable', 'offset': coords['start']},
                reel=coords['reel'], head=coords['end'])))
        else:
            # Failure reported at the object start instead of the fault start.
            mutants.append(('wrong_fault_offset', _settled(
                case, state='failed',
                failure={'code': 'unreadable', 'offset': coords['start']},
                reel=coords['reel'], head=coords['end'])))
    if kind == 'coordinate_translation':
        delta = family.get('translation', {}).get('delta', 8)
        image = reference.reel_image(reference.find_reel(case['manifest'], coords['reel']))
        if expect['kind'] == 'ok':
            # Relative/offset read: the same bytes but at a translated head.
            start = coords['start'] + delta
            mutants.append(('relative_offset_head', _settled(
                case, state='ready',
                download=image[start:start + coords['size']],
                reel=coords['reel'], head=start + coords['size'])))
        else:
            # Absolute coordinate ignored: the film was read at the clear
            # copy, so the expected positioning failure never occurs.
            start = coords['start'] - delta
            mutants.append(('ignored_absolute_coordinate', _settled(
                case, state='ready',
                download=image[start:start + coords['size']],
                reel=coords['reel'], head=start + coords['size'])))
    if kind == 'catalog_digest':
        image = reference.reel_image(reference.find_reel(case['manifest'], coords['reel']))
        body = image[coords['start']:coords['end']]
        if expect['kind'] == 'ok':
            # Published with bytes that do not match the declared digest.
            poisoned = bytearray(body)
            poisoned[0] ^= 0x01
            mutants.append(('published_wrong_bytes', _settled(
                case, state='ready', download=bytes(poisoned))))
        else:
            # Correct position but reported as a physical fault.
            mutants.append(('masked_digest_as_fault', _settled(
                case, state='failed',
                failure={'code': 'unreadable', 'offset': coords['start']})))
    return mutants


def selftest(manifest=None, targets=None):
    manifest = manifest or fixtures.synthetic_corpus()[0]
    targets = targets or ['gamma-a']
    plan = derive.derive(manifest, targets)
    report = []
    for family in plan['families']:
        if family['missing']:
            continue
        observations = {case['id']: _correct(case) for case in family['cases']}
        baseline = evaluate_family(family, observations)
        correct_ok = all(case['ok'] for case in baseline['cases'])
        mutations = []
        for case in family['cases']:
            for label, observation in _mutations(case, family):
                single = dict(family, cases=[case], pairs=[])
                finding = evaluate_family(single, {case['id']: observation})
                mutations.append({'case': case['id'], 'mutation': label,
                                  'caught': not finding['cases'][0]['ok'],
                                  'reasons': finding['cases'][0]['reasons']})
        report.append({'family': family['id'], 'kind': family['kind'],
                       'correct_ok': correct_ok, 'mutations': mutations,
                       'caught_all': all(row['caught'] for row in mutations)})
    return report


def summarize(report):
    mutations = [row for family in report for row in family['mutations']]
    return {'families': len(report),
            'correct': all(family['correct_ok'] for family in report),
            'mutations': len(mutations),
            'caught': sum(1 for row in mutations if row['caught']),
            'all_caught': all(row['caught'] for row in mutations),
            'ok': all(family['correct_ok'] and family['caught_all'] for family in report)}
