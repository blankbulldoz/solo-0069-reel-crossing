import json
from hashlib import sha256

from .spans import first_fault


def read(db, run, item):
    start, size = item['start'], item['size']
    row = db.execute('SELECT faults,substr(image,?,?) AS body FROM reels WHERE run=? AND id=?',
                     (start + 1, size, run, item['reel'])).fetchone()
    bad = first_fault(json.loads(row['faults']), start, start + size)
    if bad is not None:
        return None, {'code': 'unreadable', 'offset': bad}
    body = row['body']
    if len(body) != size or sha256(body).hexdigest() != item['digest']:
        return None, {'code': 'digest_mismatch'}
    return body, None
