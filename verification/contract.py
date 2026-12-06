"""Minimal import-contract check for an external manifest.

This is a shape check only — it never decides whether the media agrees with
the catalog. That comparison belongs to the service and to
:mod:`verification.reference`; this module only keeps ``derive`` from
building synthetics on top of an obviously malformed input.
"""

from hashlib import sha256
import re

LIMITS = {'reels': 12, 'items': 128, 'drives': 6, 'faults': 64,
          'image': 65536, 'staging': 262144}
LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,31}')


def problems(manifest):
    found = []
    if not isinstance(manifest, dict):
        return ['manifest is not an object']
    if not isinstance(manifest.get('title'), str) or not manifest['title'].strip():
        found.append('title must be a non-empty string')
    staging = manifest.get('staging_bytes')
    if type(staging) is not int or not 1 <= staging <= LIMITS['staging']:
        found.append('staging_bytes must be an integer in [1, 262144]')
    reels = manifest.get('reels')
    if not isinstance(reels, list) or not 1 <= len(reels) <= LIMITS['reels']:
        found.append('reels must be 1..12 entries')
        reels = []
    seen = set()
    for index, reel in enumerate(reels):
        label = _label(reel.get('id'))
        if label is None:
            found.append(f'reel[{index}].id is not a valid label')
        elif label in seen:
            found.append(f'reel[{index}].id repeats {label}')
        else:
            seen.add(label)
        try:
            image = bytes.fromhex(reel.get('image_hex', ''))
        except ValueError:
            found.append(f'reel[{index}].image_hex is not hex')
            continue
        if not 1 <= len(image) <= LIMITS['image']:
            found.append(f'reel[{index}] image length outside [1, 65536]')
        capacity = reel.get('capacity', len(image))
        if type(capacity) is not int or not len(image) <= capacity <= 262144:
            found.append(f'reel[{index}].capacity must be >= written length')
        ordered, previous = [], None
        for fault in reel.get('faults', []):
            if not isinstance(fault, list) or len(fault) != 2:
                found.append(f'reel[{index}] fault is not a pair')
                continue
            left, right = fault
            if type(left) is not int or type(right) is not int:
                found.append(f'reel[{index}] fault coordinates must be integers')
                continue
            if not 0 <= left < right <= len(image):
                found.append(f'reel[{index}] fault {fault} outside image')
                continue
            if previous is not None and left < previous:
                found.append(f'reel[{index}] faults overlap or are unordered')
            previous = right
            ordered.append((left, right))
    reels_by_id = {reel.get('id'): reel for reel in reels if _label(reel.get('id'))}
    items = manifest.get('items')
    if not isinstance(items, list) or not 1 <= len(items) <= LIMITS['items']:
        found.append('items must be 1..128 entries')
        items = []
    item_ids, spans = set(), {}
    for index, item in enumerate(items):
        label = _label(item.get('id'))
        if label is None:
            found.append(f'items[{index}].id is not a valid label')
        elif label in item_ids:
            found.append(f'items[{index}].id repeats {label}')
        else:
            item_ids.add(label)
        reel_id = item.get('reel')
        if reel_id not in reels_by_id:
            found.append(f'items[{index}] references unknown reel {reel_id!r}')
            continue
        image = bytes.fromhex(reels_by_id[reel_id]['image_hex'])
        start, size = item.get('start'), item.get('size')
        if type(start) is not int or not 0 <= start < len(image):
            found.append(f'items[{index}].start outside recorded image')
            continue
        if type(size) is not int or not 1 <= size <= len(image) - start:
            found.append(f'items[{index}].size outside recorded image')
            continue
        digest = item.get('sha256', sha256(image[start:start + size]).hexdigest())
        if not isinstance(digest, str) or len(digest) != 64 or any(
                char not in '0123456789abcdef' for char in digest):
            found.append(f'items[{index}].sha256 must be 64 lowercase hex digits')
        spans.setdefault(reel_id, []).append((start, start + size))
    for reel_id, pairs in spans.items():
        ordered = sorted(pairs)
        for (_, end), (start, _) in zip(ordered, ordered[1:]):
            if start < end:
                found.append(f'reel {reel_id} has overlapping items')
    drives = manifest.get('drives')
    if not isinstance(drives, list) or not 1 <= len(drives) <= LIMITS['drives']:
        found.append('drives must be 1..6 entries')
    return found


def _label(value):
    if not isinstance(value, str) or not LABEL.fullmatch(value):
        return None
    return value
