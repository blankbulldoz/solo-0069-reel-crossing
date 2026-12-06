"""Compare reference expectations with observations from the live service.

Every mismatch names the manifest, item, reel, absolute interval and the
expected failure coordinate, and where possible locates the bytes actually
returned so a failure can be reproduced against a specific reel and offset.
"""

from hashlib import sha256

from . import reference


def _locate(manifest, body):
    """Exact reel/offset occurrences of ``body`` in the supplied media."""
    if body is None:
        return []
    digest = sha256(body).hexdigest()
    matches = reference.matching_windows(manifest, len(body), digest, body)
    return [{'reel': row['reel'], 'start': row['start']} for row in matches]


def _check_case(case, observation):
    expect = case['expect']
    reasons = []
    located = []
    if observation['stage'] != 'settled':
        reasons.append({'code': 'not_settled', 'stage': observation['stage'],
                        'payload': observation.get('payload') or observation.get('status')
                        or observation.get('candidates')})
    else:
        state = observation['state']
        drive = observation['drive_row']
        if drive['reel'] != case['reel']:
            reasons.append({'code': 'wrong_reel_mounted', 'expected': case['reel'],
                            'observed': drive['reel']})
        if drive['head'] != expect['end']:
            reasons.append({'code': 'wrong_end_head', 'expected': expect['end'],
                            'observed': drive['head'],
                            'coordinates': copy_coord(case, 'observed_head', drive['head'])})
        if expect['kind'] == 'ok':
            if state['state'] != 'ready':
                reasons.append({'code': 'expected_ready', 'observed': state['state'],
                                'failure': state['failure']})
            elif observation['download_status'] != 200:
                reasons.append({'code': 'download_refused', 'status': observation['download_status'],
                                'payload': observation['refusal']})
            else:
                body = observation['download']
                located = _locate(case['manifest'], body)
                if len(body) != expect['size']:
                    reasons.append({'code': 'wrong_length', 'expected': expect['size'],
                                    'observed': len(body), 'located': located})
                elif sha256(body).hexdigest() != expect['body_sha256']:
                    reasons.append({'code': 'wrong_bytes', 'expected_sha256': expect['body_sha256'],
                                    'observed_sha256': sha256(body).hexdigest(),
                                    'located': located})
        else:
            expected_failure = ({'code': 'unreadable', 'offset': expect['offset']}
                                if expect['kind'] == 'unreadable'
                                else {'code': expect['kind']})
            if state['state'] != 'failed':
                reasons.append({'code': 'expected_failure', 'expected': expected_failure,
                                'observed_state': state['state'],
                                'dry_bytes': sha256(observation['download']).hexdigest()
                                if observation['download'] else None})
                located = _locate(case['manifest'], observation['download'])
            elif state['failure'] != expected_failure:
                reasons.append({'code': 'wrong_failure', 'expected': expected_failure,
                                'observed': state['failure'],
                                'coordinates': copy_coord(case, 'failure',
                                                          state['failure'].get('offset')
                                                          if state['failure'] else None)})
            if observation['download_status'] == 200:
                reasons.append({'code': 'published_after_failure',
                                'sha256': sha256(observation['download']).hexdigest()})
    return {'ok': not reasons, 'reasons': reasons,
            'located_observed_bytes': located,
            'manifest_id': reference.manifest_id(case['manifest']),
            'manifest': case['manifest'],
            'coordinates': case['coordinates'],
            'item': case['item'], 'reel': case['reel'],
            'expected': expect, 'evidence': case['evidence'],
            'observed': _brief(observation)}


def copy_coord(case, field, value):
    return {**case['coordinates'], field: value}


def _brief(observation):
    if observation['stage'] != 'settled':
        return {'stage': observation['stage'], 'code': observation.get('code'),
                'payload': _shrink(observation.get('payload') or observation.get('status'))}
    state = observation['state']
    return {'state': state['state'], 'finished': state['finished'],
            'failure': state['failure'], 'download_status': observation['download_status'],
            'download_sha256': sha256(observation['download']).hexdigest()
            if observation['download'] else None,
            'drive': {'reel': observation['drive_row']['reel'],
                      'head': observation['drive_row']['head']},
            'staging': observation['staging'], 'plan': observation['plan']}


def _shrink(payload):
    if isinstance(payload, dict):
        return {'code': payload.get('code'), 'message': payload.get('message'),
                'detail': {k: payload[k] for k in ('status',) if k in payload}}
    if isinstance(payload, list):
        return [{'drive': row.get('drive'), 'blocked': row.get('blocked')}
                for row in payload]
    if isinstance(payload, bytes):
        return payload[:64]
    return payload


def evaluate_family(family, observations_by_case):
    """Evaluate all cases of a family and the semantics of its pairs."""
    results = []
    for case in family['cases']:
        observation = observations_by_case.get(case['id'])
        if observation is None:
            results.append({'case': case['id'], 'ok': False,
                            'reasons': [{'code': 'not_run'}],
                            'coordinates': case['coordinates']})
            continue
        record = _check_case(case, observation)
        record['case'] = case['id']
        record['role'] = case['role']
        results.append(record)
    by_id = {row['case']: row for row in results}
    pairs = []
    for pair in family['pairs']:
        left = by_id[pair['cases'][0]]
        right = by_id[pair['cases'][1]]
        contrast = _contrast(pair['discriminates'], left, right)
        if pair['same_expected']:
            note = ('expected payloads are identical; the inputs differ only in '
                    'physical coordinates, so proof must come from mounted-reel/head evidence')
            consistent = all(row['ok'] for row in (left, right)) and contrast['separates']
        else:
            note = 'expected outcomes differ; each case must meet its own expectation'
            consistent = all(row['ok'] for row in (left, right))
        pairs.append({'id': pair['id'], 'discriminates': pair['discriminates'],
                      'same_expected': pair['same_expected'],
                      'consistent': consistent,
                      'observable_contrast': contrast, 'note': pair['note'] + '｜' + note,
                      'cases': pair['cases']})
    return {'family': family['id'], 'kind': family['kind'], 'target': family['target'],
            'description': family['description'], 'cases': results,
            'pairs': pairs,
            'missing': family['missing'],
            'translation': family.get('translation'),
            'geometry': family.get('geometry')}


def _contrast(discriminates, left, right):
    """Show that the pair genuinely separates on its stated axis.

    Byte-identical pairs must differ in mounted reel or end head; pairs with
    different expected outcomes must differ in those outcomes.
    """
    observed = (left.get('observed') or {}, right.get('observed') or {})
    payload_same = (observed[0].get('download_sha256') ==
                    observed[1].get('download_sha256'))
    if 'wrong_reel' in discriminates:
        mounted = (observed[0].get('drive', {}).get('reel'),
                   observed[1].get('drive', {}).get('reel'))
        separates = mounted[0] is not None and mounted[0] != mounted[1]
    elif 'wrong_offset' in discriminates:
        heads = (observed[0].get('drive', {}).get('head'),
                 observed[1].get('drive', {}).get('head'))
        separates = heads[0] is not None and heads[0] != heads[1]
    elif 'digest_mismatch' in discriminates:
        separates = (left.get('expected', {}).get('kind') == 'ok' and
                     right.get('expected', {}).get('kind') == 'digest_mismatch')
    else:
        separates = (left.get('expected', {}).get('kind') !=
                     right.get('expected', {}).get('kind'))
    return {'payloads_identical': payload_same, 'separates': separates}
