"""Derive discriminating control cases from a contract-valid manifest.

The derivation never inspects reel-crossing modules. It copies the target
item's raw bytes out of ``image_hex`` and builds fresh synthetic reels whose
expected outcomes :mod:`verification.reference` can recompute from the
generated manifest alone.

Each family is one small self-contained manifest holding the pair of inputs,
so a family never needs a per-permutation snapshot. Cases name one item of
that manifest plus the expected physical coordinates and digest.

Families per readable target item:

``cross_reel_equal``     equal-length identical content on a second reel.
                         Pair discriminates: which reel was mounted.
``same_reel_gap``        identical content twice on one reel, one gap apart.
                         Pair discriminates: which absolute offset was read.
``fault_adjacent``       a span ending exactly at a fault, and the same bytes
                         one byte later so they intersect it.
                         Pair discriminates: half-open boundary vs one-byte
                         offset across a bad segment.
``catalog_digest``       same reel bytes and coordinates, one item's external
                         digest altered. Pair discriminates: digest gate.
``coordinate_translation`` identical content moved by an absolute-coordinate
                         delta; one translation stays clear, one lands on a
                         fault. Pair discriminates: absolute-coordinate
                         semantics (success vs positioning failure).

Cases state whether their evidence proves physical position or only delivered
content, computed from exact duplicate-window search over every supplied reel.
Families that cannot be built record the missing physical conditions.
"""

from . import reference
from .fixtures import (IMAGE_LIMIT, ITEM_LIMIT, REEL_LIMIT, STAGING_LIMIT,
                       valid_label, stream, reel_entry, case_manifest, hexdigest)


def _free_label(used, base, prefix):
    stem = base if valid_label(base) else 'x'
    stem = stem[:24]
    for index in range(1, 100):
        candidate = f'{prefix}-{stem}-{index}'
        if valid_label(candidate) and candidate not in used:
            return candidate
    raise RuntimeError('no free synthetic label')


class _Manifest:
    """Build one small manifest while keeping labels and limits valid."""

    def __init__(self, title, staging_hint):
        self.title = title
        self.staging_hint = staging_hint
        self.reels = []
        self.items = []

    def reel(self, base, image, faults=None, capacity=None):
        reel_id = _free_label({row['id'] for row in self.reels}, base, 'VR')
        self.reels.append(reel_entry(reel_id, image, capacity=capacity, faults=faults))
        return reel_id

    def item(self, base, reel_id, start, size, declared=None):
        item_id = _free_label({row['id'] for row in self.items}, base, 'it')
        row = {'id': item_id, 'reel': reel_id, 'start': start, 'size': size}
        if declared is not None:
            row['sha256'] = declared
        self.items.append(row)
        return item_id

    def manifest(self):
        staging = min(STAGING_LIMIT,
                      max(self.staging_hint,
                          max((row['size'] for row in self.items), default=1)))
        return case_manifest(self.reels, self.items, self.title, staging=staging)


def _skeleton(target_id, kind, description, staging_hint):
    return {'id': f'{kind}:{target_id}', 'kind': kind, 'target': target_id,
            'description': description, 'staging_hint': staging_hint,
            'cases': [], 'pairs': [], 'missing': []}


def _case(family, index, manifest, item_id, role, description):
    item = next(row for row in manifest['items'] if row['id'] == item_id)
    outcome = reference.expected(manifest, item)
    proof = reference.evidence(manifest, outcome)
    return {'id': f"{family['id']}.c{index}", 'family': family['kind'],
            'role': role, 'description': description,
            'manifest': manifest, 'item': item_id, 'reel': item['reel'],
            'coordinates': {'reel': item['reel'], 'start': item['start'],
                            'size': item['size'],
                            'end': item['start'] + item['size'],
                            'fault_offset': outcome.get('offset')},
            'expect': {key: value for key, value in outcome.items() if key != 'body'},
            'evidence': proof}


def _pair(family, left, right, discriminates, same_expected, note):
    index = len(family['pairs'])
    family['pairs'].append({'id': f"{family['id']}.pair{index}",
                            'cases': [left['id'], right['id']],
                            'discriminates': discriminates,
                            'same_expected': same_expected,
                            'note': note})
    return index


def _fail(family, conditions):
    family['missing'].append({'family': family['kind'],
                              'target': family['target'],
                              'physical_conditions': list(conditions) or ['unspecified']})
    family['description'] += '｜无法构造：' + '；'.join(family['missing'][-1]['physical_conditions'])
    return family


def _source_bytes(manifest, target):
    reel = reference.find_reel(manifest, target['reel'])
    image = reference.reel_image(reel)
    body = image[target['start']:target['start'] + target['size']]
    return reel, image, body


def derive(manifest, targets, gap=8):
    """Return constructed control families for each target item id."""
    families = []
    missing = []
    for target_id in targets:
        target = next((row for row in manifest['items'] if row['id'] == target_id), None)
        if target is None:
            missing.append({'family': '*', 'target': target_id,
                            'physical_conditions': ['target item absent from manifest']})
            continue
        outcome = reference.expected(manifest, target)
        if outcome['kind'] != 'ok':
            missing.append({'family': '*', 'target': target_id,
                            'physical_conditions': [
                                'target must read cleanly with a matching digest '
                                'to derive success controls',
                                f"reference outcome is {outcome['kind']}"]})
            continue
        reel, image, body = _source_bytes(manifest, target)
        size = target['size']
        hint = manifest.get('staging_bytes', size)
        base = target['id']
        families.append(_cross_reel(base, body, size, gap, hint, families))
        families.append(_same_reel(base, body, size, gap, hint, families))
        families.append(_fault_adjacent(base, body, size, hint, families))
        # Digest controls need only the recorded prefix through the item, so
        # a large source reel does not force large derived manifests.
        prefix_image = image[:target['start'] + size]
        families.append(_catalog_digest(base, prefix_image, target, hint, families))
        families.append(_coordinate_translation(base, body, size, gap, hint, families))
    return {'families': families, 'missing': missing}


# ---------------------------------------------------------------------------


def _cross_reel(base, body, size, gap, hint, existing):
    family = _skeleton(base, 'cross_reel_equal',
                       '等长、同内容，分置另一卷（共享前缀）', hint)
    # Two reels of identical total length that share a byte-for-byte prefix
    # through the item. A service that reads the other physical reel delivers
    # exactly the same bytes at the same coordinates, so only the mounted
    # reel distinguishes the two. This reproduces the historical acceptance:
    # same length, same prefix, same delivered bytes.
    length = 8 + size + gap + 4
    if length > IMAGE_LIMIT:
        return _fail(family, [f'卷映像上限 {IMAGE_LIMIT} 字节，无法放置等长副本'])
    prefix = bytearray(stream(f'common-{base}', 8 + size))
    prefix[8:8 + size] = body
    tail_a = bytearray(stream(f'tail-a-{base}', length - len(prefix)))
    tail_b = bytearray(stream(f'tail-b-{base}', length - len(prefix)))
    source = prefix + tail_a
    duplicate = prefix + tail_b
    book = _Manifest('异卷同内容', hint)
    original_reel = book.reel(f'orig-{base}', source, capacity=length)
    duplicate_reel = book.reel(f'dup-{base}', duplicate, capacity=length)
    original_item = book.item(f'orig-{base}', original_reel, 8, size)
    duplicate_item = book.item(f'dup-{base}', duplicate_reel, 8, size)
    manifest = book.manifest()
    family['manifest'] = manifest
    family['geometry'] = {'length': length, 'prefix_through': 8 + size,
                          'item_span': [8, 8 + size],
                          'reels': [original_reel, duplicate_reel]}
    left = _case(family, 0, manifest, original_item, 'original',
                 '原始卷与坐标上的原始字节')
    right = _case(family, 1, manifest, duplicate_item, 'duplicate',
                  '总长度相同、共享前缀的异卷，在相同坐标上放置相同字节')
    family['cases'] = [left, right]
    _pair(family, left, right, ['wrong_reel'], True,
          '两卷总长度相同、对象之前与对象本身的前缀逐字节相同，'
          '交付字节与终点带头完全一致；只有驱动最终挂载的卷号能区分，'
          '验收必须核对卷号而不能只比字节。')
    return family


def _same_reel(base, body, size, gap, hint, existing):
    family = _skeleton(base, 'same_reel_gap',
                       '同卷相隔一段出现相同内容', hint)
    needed = 8 + size + gap + size + 8
    if needed > IMAGE_LIMIT:
        return _fail(family, [f'卷映像上限 {IMAGE_LIMIT} 字节，无法容纳相隔 {gap} 字节的两段'])
    image = bytearray(stream(f'gap-{base}', needed))
    image[8:8 + size] = body
    image[8 + size + gap:8 + size + gap + size] = body
    book = _Manifest('同卷相隔同内容', hint)
    reel_id = book.reel(f'gap-{base}', image, capacity=needed)
    first = book.item(f'first-{base}', reel_id, 8, size)
    second = book.item(f'second-{base}', reel_id, 8 + size + gap, size)
    manifest = book.manifest()
    family['manifest'] = manifest
    left = _case(family, 0, manifest, first, 'first', '目录指向先出现的一段')
    right = _case(family, 1, manifest, second, 'second',
                  '目录指向相隔一段后的相同字节')
    family['cases'] = [left, right]
    _pair(family, left, right, ['wrong_offset'], True,
          '卷号、长度与内容相同，仅绝对起点相差一个间隔；'
          '对比驱动终点带头可抓到偏移落到了哪一段。')
    return family


def _fault_adjacent(base, body, size, hint, existing):
    family = _skeleton(base, 'fault_adjacent',
                       '与坏段相邻，再挪一个字节后相交', hint)
    # One reel, two well-separated regions, each with its own one-byte fault.
    # Region A: the object ends exactly at its fault start (half-open =>
    # no contact). Region B: the same bytes start one byte later relative to
    # its fault, so the final object byte lies inside the fault.
    gap = 8
    first_start = 8
    first_fault = first_start + size            # object ends where fault starts
    second_start = first_fault + 1 + gap        # offset by one against its fault
    second_fault = second_start + size - 1      # fault begins one byte before end
    needed = second_fault + 1 + gap
    if needed > IMAGE_LIMIT:
        return _fail(family, [f'卷映像上限 {IMAGE_LIMIT} 字节，无法容纳相邻与相交两段'])
    image = bytearray(stream(f'fault-{base}', needed))
    # The fault is declared by coordinates; the media bytes stay equal to the
    # item content. Whether a span is unreadable is decided by the half-open
    # interval, not by any marker byte, which keeps the pair genuinely
    # "same bytes, different absolute offsets".
    image[first_start:first_start + size] = body
    image[second_start:second_start + size] = body
    faults = [[first_fault, first_fault + 1], [second_fault, second_fault + 1]]
    book = _Manifest('坏段相邻与一字节相交', hint)
    reel_id = book.reel(f'fault-{base}', image, capacity=needed, faults=faults)
    clean_item = book.item(f'clean-{base}', reel_id, first_start, size,
                           declared=hexdigest(body))
    shifted_item = book.item(f'shifted-{base}', reel_id, second_start, size,
                             declared=hexdigest(body))
    manifest = book.manifest()
    family['manifest'] = manifest
    family['geometry'] = {'faults': faults,
                          'adjacent': [first_start, first_start + size],
                          'one_byte_overlap': [second_start, second_start + size]}
    left = _case(family, 0, manifest, clean_item, 'adjacent',
                 '对象终点正好是坏段起点，半开区间不接触坏段')
    right = _case(family, 1, manifest, shifted_item, 'one_byte_overlap',
                  '相同字节序列整体后移一字节，末字节落入坏段，区间与坏段相交')
    family['cases'] = [left, right]
    _pair(family, left, right, ['fault_boundary', 'one_byte_offset'], False,
          '两者内容与摘要相同、仅有绝对起点差一字节：'
          '相邻者成功，后移者定位失败于自己的坏段起点；'
          '失败坐标必须等于坏段起点，可抓到半开边界。')
    return family


def _catalog_digest(base, image, target, hint, existing):
    family = _skeleton(base, 'catalog_digest',
                       '位置相同而目录外部摘要不符', hint)
    if len(image) > IMAGE_LIMIT:
        return _fail(family, [f'卷映像上限 {IMAGE_LIMIT} 字节'])
    size = target['size']
    start = target['start']
    body = image[start:start + size]
    good_digest = hexdigest(body)
    # Two independent single-item manifests with the *same* reel bytes,
    # reel label and coordinates. Only the declared digest differs, so the
    # digest gate is the only thing that can explain the contrast.
    good_book = _Manifest('目录摘要相符', hint)
    good_reel = good_book.reel(f'digest-{base}', image, capacity=len(image))
    good_item = good_book.item(f'digest-{base}', good_reel, start, size,
                               declared=good_digest)
    good_manifest = good_book.manifest()
    bad_book = _Manifest('目录摘要不符', hint)
    bad_reel = bad_book.reel(f'digest-{base}', image, capacity=len(image))
    bad_item = bad_book.item(f'digest-{base}', bad_reel, start, size,
                             declared=zero_digest())
    bad_manifest = bad_book.manifest()
    left = _case(family, 0, good_manifest, good_item, 'expected_ok',
                 '位置与目录均一致，摘要相符')
    right = _case(family, 1, bad_manifest, bad_item, 'catalog_mismatch',
                  '卷、坐标与介质字节完全相同，但外部目录摘要不同')
    family['cases'] = [left, right]
    family['manifests'] = {'expected_ok': good_manifest, 'catalog_mismatch': bad_manifest}
    _pair(family, left, right, ['digest_mismatch'], False,
          '两个输入的卷、坐标、长度与映像字节相同，仅目录声明的摘要不同；'
          '一个成功一个在摘要闸门失败，可抓到"读到正确位置但目录摘要不符"，'
          '且失败时没有发布字节。')
    return family


def zero_digest():
    return '0' * 64


def _coordinate_translation(base, body, size, gap, hint, existing):
    family = _skeleton(base, 'coordinate_translation',
                       '同内容带绝对坐标平移：一次成功、一次定位失败', hint)
    # One reel holds the content twice. The absolute fault sits just under the
    # tail of the second copy, so translating the same content by ``delta``
    # moves it onto the bad segment.
    needed = 8 + size + 8 + size + 8
    if needed > IMAGE_LIMIT:
        return _fail(family, [f'卷映像上限 {IMAGE_LIMIT} 字节，无法容纳平移后的两段'])
    image = bytearray(stream(f'trans-{base}', needed))
    clear_start = 8
    shifted_start = clear_start + size + gap
    image[clear_start:clear_start + size] = body
    image[shifted_start:shifted_start + size] = body
    fault_start = shifted_start + size - 1
    # As with the adjacent family, the fault is coordinate-only: the image
    # bytes are identical, so the pair differs only by absolute translation.
    fault = [fault_start, fault_start + 1]
    book = _Manifest('绝对坐标平移', hint)
    reel_id = book.reel(f'trans-{base}', image, capacity=needed, faults=[fault])
    clear_item = book.item(f'clear-{base}', reel_id, clear_start, size,
                           declared=hexdigest(body))
    shifted_item = book.item(f'shifted-{base}', reel_id, shifted_start, size,
                             declared=hexdigest(body))
    manifest = book.manifest()
    family['manifest'] = manifest
    family['translation'] = {'delta': shifted_start - clear_start,
                             'clear_start': clear_start,
                             'fault_start': fault_start,
                             'fault': fault}
    left = _case(family, 0, manifest, clear_item, 'translated_clear',
                 '同内容落在平移后仍无坏段的绝对区间，应成功')
    right = _case(family, 1, manifest, shifted_item, 'translated_fault',
                  '同内容再平移同一绝对坐标，落点与坏段相交，应定位失败')
    family['cases'] = [left, right]
    _pair(family, left, right, ['absolute_coordinate'], False,
          '两次输入内容与平移量相同，仅平移后的绝对落点不同：'
          '落点避开坏段则交付，落到坏段则失败；用同一律可解释'
          '为什么同内容有时应成功、有时应定位失败。')
    return family
