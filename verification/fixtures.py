"""Synthetic media and small, contract-valid manifests.

Nothing here calls the service. A control case is a complete import manifest
plus exactly one item to recall; its expected outcome is recomputed by
:mod:`verification.reference` from that manifest alone.
"""

from hashlib import sha256
import re

from . import reference

LABEL = re.compile(r'[A-Za-z0-9][A-Za-z0-9._-]{0,31}')
IMAGE_LIMIT = 65536
REEL_LIMIT = 12
ITEM_LIMIT = 128
STAGING_LIMIT = 262144

DEFAULT_DRIVE = {'id': 'DV-1', 'load': 2, 'unload': 1,
                 'forward': 64, 'reverse': 64, 'read_rate': 64}


def stream(tag, length, offset=0):
    """Deterministic, offset-sensitive filler; windows rarely repeat."""
    return bytes(sha256(f'{tag}|{offset + i}'.encode()).digest()[0]
                 for i in range(length))


def hexdigest(body):
    return sha256(body).hexdigest()


def valid_label(value):
    return isinstance(value, str) and LABEL.fullmatch(value) is not None


def reel_entry(reel_id, image, capacity=None, faults=None):
    length = len(image)
    capacity = min(max(length, capacity or 0), 262144)
    return {'id': reel_id, 'capacity': capacity, 'image_hex': bytes(image).hex(),
            'faults': sorted([int(a), int(b)] for a, b in (faults or []))}


def case_manifest(reels, items, title, staging=None, drives=None):
    """Assemble a small manifest. One drive, staging sized for the item."""
    longest = max((item['size'] for item in items), default=1)
    if staging is None:
        staging = min(STAGING_LIMIT, max(1, longest + 16))
    return {'title': title, 'staging_bytes': staging,
            'drives': [dict(row) for row in (drives or [DEFAULT_DRIVE])],
            'reels': [dict(row) for row in reels],
            'items': [dict(row) for row in items]}


def item_at(item_id, reel_id, start, size, declared=None):
    row = {'id': item_id, 'reel': reel_id, 'start': start, 'size': size}
    if declared is not None:
        row['sha256'] = declared
    return row


def overlay(image, start, body):
    image[start:start + len(body)] = body
    return image


def synthetic_corpus():
    """Small one-reel exercise covering the three required physical shapes.

    Layout of ``AL-01`` (160 bytes)::

        0 .. 8     filler
        8 .. 20    alpha  (target; the same bytes recur at 24 .. 36)
        24 .. 36   alpha  (same reel, separated by a 4-byte gap)
        40 .. 52   beta   (ends exactly where the fault starts)
        52 .. 54   fault
        56 .. 68   gamma  (unique payload)

    ``alpha-a`` and ``alpha-repeat`` therefore prove delivered content only;
    ``beta-a`` sits flush against the fault and ``gamma-a`` is a unique span
    that can prove the physical segment.
    """
    image = bytearray(stream('AL-filler', 160))
    alpha = stream('alpha', 12)
    beta = stream('beta', 12)
    gamma = stream('gamma', 12)
    overlay(image, 8, alpha)
    overlay(image, 24, alpha)
    overlay(image, 40, beta)
    overlay(image, 56, gamma)
    reel = reel_entry('AL-01', image, capacity=176, faults=[[52, 54]])
    items = [
        item_at('alpha-a', 'AL-01', 8, 12),
        item_at('alpha-repeat', 'AL-01', 24, 12),
        item_at('beta-a', 'AL-01', 40, 12),
        item_at('gamma-a', 'AL-01', 56, 12),
    ]
    return case_manifest([reel], items, '合成介质 · 单卷对照',
                         staging=32), ['alpha-a', 'beta-a', 'gamma-a']
