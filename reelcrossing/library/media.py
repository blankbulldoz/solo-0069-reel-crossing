import json
from hashlib import sha256

from . import catalog
from .spans import first_fault


def read_part(db, run, part):
    start, size = part['start'], part['size']
    row = db.execute('SELECT faults,substr(image,?,?) AS body FROM reels WHERE run=? AND id=?',
                     (start + 1, size, run, part['reel'])).fetchone()
    bad = first_fault(json.loads(row['faults']), start, start + size)
    if bad is not None:
        return None, {'code': 'unreadable', 'offset': bad, 'reel': part['reel']}
    body = row['body']
    if len(body) != size:
        return None, {'code': 'unreadable', 'offset': start, 'reel': part['reel']}
    return body, None


def read(db, run, item):
    pieces = catalog.parts(db, run, item['id'])
    body = b''
    for part in pieces:
        chunk, failure = read_part(db, run, part)
        if failure is not None:
            if len(pieces) == 1:
                failure.pop('reel', None)
            return None, failure
        body += chunk
    if len(body) != item['size'] or sha256(body).hexdigest() != item['digest']:
        return None, {'code': 'digest_mismatch'}
    return body, None
