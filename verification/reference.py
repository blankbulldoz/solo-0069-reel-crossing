"""Reference model for reel media, independent of the service under test.

Only an import manifest is consulted: ``reels[].image_hex``,
``reels[].faults`` and ``items[].start/size/sha256``.  Nothing here imports
``reelcrossing``.

Conventions mirrored from the manifest contract (stated here so the
expectation can be audited on its own):

* An item occupies the half-open absolute reel interval
  ``[start, start + size)``.
* A fault occupies the half-open absolute interval ``[a, b)``.
* A read first checks whether the item interval intersects any fault.  The
  reported coordinate is ``max(fault_start, item_start)`` for the left-most
  intersecting fault.
* Only when no fault intersects is ``sha256`` of the sliced bytes compared
  with the item digest.  An omitted digest means the digest of the sliced
  image bytes; an explicit digest is an external catalog claim and may
  disagree with the recorded media.
"""

from hashlib import sha256 as _hashlib_sha
import json

_MASK = (1 << 64) - 1
_BASE = 257


def manifest_id(manifest):
    """Stable content address, so reports can refer to a manifest once."""
    canonical = json.dumps(manifest, sort_keys=True, separators=(',', ':'),
                           ensure_ascii=True)
    return _hashlib_sha(canonical.encode()).hexdigest()[:20]


def reel_image(reel):
    return bytes.fromhex(reel['image_hex'])


def reel_faults(reel):
    return sorted((int(a), int(b)) for a, b in reel.get('faults', []))


def declared_digest(item, image):
    explicit = item.get('sha256')
    if explicit is None:
        return _hashlib_sha(image[item['start']:item['start'] + item['size']]).hexdigest()
    return explicit


def first_fault(faults, start, end):
    """Left-most fault intersecting the half-open interval, or ``None``."""
    for left, right in sorted(faults):
        if left < end and start < right:
            return max(left, start)
    return None


def find_reel(manifest, reel_id):
    for reel in manifest['reels']:
        if reel['id'] == reel_id:
            return reel
    raise KeyError(reel_id)


def find_item(manifest, item_id):
    for item in manifest['items']:
        if item['id'] == item_id:
            return item
    raise KeyError(item_id)


def observed_outcome(manifest, reel_id, start, size, digest=None):
    """Reference outcome for an arbitrary span.

    ``digest=None`` means "digest of the sliced bytes" (the normal implicit
    catalog case).
    """
    reel = find_reel(manifest, reel_id)
    image = reel_image(reel)
    end = start + size
    body = image[start:end]
    declared = digest if digest is not None else _hashlib_sha(body).hexdigest()
    bad = first_fault(reel_faults(reel), start, end)
    common = {'reel': reel_id, 'start': start, 'size': size, 'end': end,
              'body_sha256': _hashlib_sha(body).hexdigest(), 'declared_sha256': declared}
    if bad is not None:
        return {'kind': 'unreadable', 'offset': bad, **common}
    if len(body) != size:
        return {'kind': 'shape', 'offset': None, **common}
    if _hashlib_sha(body).hexdigest() != declared:
        return {'kind': 'digest_mismatch', 'offset': None, **common}
    return {'kind': 'ok', 'offset': None, 'body': body, **common}


def expected(manifest, item):
    return observed_outcome(manifest, item['reel'], item['start'], item['size'],
                            item.get('sha256'))


# ---------------------------------------------------------------------------
# Exact duplicate-window search.  A 64-bit polynomial prefix hash finds
# candidate windows in O(length); every candidate is confirmed by comparing
# the bytes, so the result is exact (no probabilistic evidence).

_WINDOW_CACHE = {}


def _window_offsets(image, size, body_sha, body_bytes):
    """Exact offsets of ``size``-byte windows matching the digest."""
    length = len(image)
    if size > length:
        return []
    span = 1
    for _ in range(size):
        span = (span * _BASE) & _MASK
    prefix = [0] * (length + 1)
    for index, value in enumerate(image):
        prefix[index + 1] = (prefix[index] * _BASE + value) & _MASK
    target = 0
    for value in body_bytes:
        target = (target * _BASE + value) & _MASK
    found = []
    for start in range(length - size + 1):
        candidate = (prefix[start + size] - prefix[start] * span) & _MASK
        if candidate != target:
            continue
        if _hashlib_sha(image[start:start + size]).hexdigest() == body_sha:
            found.append(start)
    return found


def matching_windows(manifest, size, body_sha, body_bytes):
    """Exact spans of ``size`` bytes whose bytes hash to ``body_sha``."""
    key = (size, body_sha,
           tuple((reel['id'], len(reel_image(reel)), _hashlib_sha(reel_image(reel)).hexdigest())
                 for reel in manifest['reels']))
    cached = _WINDOW_CACHE.get(key)
    if cached is not None:
        return cached
    rows = []
    for reel in manifest['reels']:
        image = reel_image(reel)
        for start in _window_offsets(image, size, body_sha, body_bytes):
            rows.append({'reel': reel['id'], 'start': start, 'size': size})
    _WINDOW_CACHE[key] = rows
    return rows


def same_content_positions(manifest, outcome):
    """Spans other than the target that contain the same bytes of same size."""
    if outcome['kind'] == 'shape':
        return []
    reel = find_reel(manifest, outcome['reel'])
    image = reel_image(reel)
    body = image[outcome['start']:outcome['end']]
    body_sha = _hashlib_sha(body).hexdigest()
    target = (outcome['reel'], outcome['start'])
    return [row for row in matching_windows(manifest, outcome['size'], body_sha, body)
            if (row['reel'], row['start']) != target]


_PROOF_NOTES = {
    'position': 'expected bytes / fault coordinate occur at no other supplied span',
    'content': 'identical bytes also occur at another supplied span; delivery alone cannot prove the physical segment',
    'digest': 'failure identifies the digest gate only; physical position needs a companion unique span',
}


def evidence(manifest, outcome):
    """Classify what a matching observation proves.

    ``position``: the delivered bytes or the reported fault coordinate cannot
    arise from another supplied span.
    ``content``: identical bytes exist elsewhere, so a delivered copy proves
    content only.
    ``digest``: only a digest-gate failure is observable.
    """
    if outcome['kind'] == 'ok':
        collisions = same_content_positions(manifest, outcome)
        readable = [row for row in collisions
                    if observed_outcome(manifest, row['reel'], row['start'],
                                        outcome['size'], outcome['declared_sha256'])['kind'] == 'ok']
        kind = 'content' if readable else 'position'
    elif outcome['kind'] == 'unreadable':
        collisions = same_content_positions(manifest, outcome)
        ambiguous = False
        for row in collisions:
            alt = observed_outcome(manifest, row['reel'], row['start'], outcome['size'],
                                   outcome['declared_sha256'])
            if alt['kind'] == 'unreadable' and alt['offset'] == outcome['offset']:
                ambiguous = True
                break
        kind = 'content' if ambiguous else 'position'
    else:
        kind = 'digest'
    collisions = same_content_positions(manifest, outcome)
    return {'proof': kind,
            'same_content_positions': collisions,
            'note': _PROOF_NOTES[kind]}
