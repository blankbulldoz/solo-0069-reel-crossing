from hashlib import sha256


def _drive(name, load, unload, forward, reverse, read_rate):
    return dict(id=name, load=load, unload=unload, forward=forward, reverse=reverse, read_rate=read_rate)


def manifest():
    return {
        'title': '夜班取回 · 三卷双驱动', 'staging_bytes': 30,
        'drives': [_drive('D1', 3, 2, 12, 4, 4), _drive('D2', 2, 3, 8, 2, 8)],
        'reels': [
            {'id': 'RC-71', 'capacity': 128, 'image_hex': bytes(range(96)).hex(), 'faults': [[44, 46], [88, 90]]},
            {'id': 'RC-82', 'capacity': 128, 'image_hex': bytes(range(96, 192)).hex()},
            {'id': 'RC-96', 'capacity': 96, 'image_hex': bytes(range(192, 248)).hex()},
        ],
        'items': [
            {'id': 'ridge-a', 'reel': 'RC-71', 'start': 8, 'size': 12},
            {'id': 'ridge-b', 'reel': 'RC-71', 'start': 20, 'size': 8},
            {'id': 'track-d', 'reel': 'RC-71', 'start': 40, 'size': 12},
            {'id': 'track-e', 'reel': 'RC-71', 'start': 54, 'size': 14},
            {'id': 'shore-f', 'reel': 'RC-82', 'start': 0, 'size': 18},
            {'id': 'shore-g', 'reel': 'RC-82', 'start': 36, 'size': 16},
            {'id': 'field-h', 'reel': 'RC-96', 'start': 4, 'size': 12},
        ],
    }


def range_manifest(tamper_block=None):
    """从 RC-71 派生的批量范围演练：外部校验块、共享块与坏段相邻。

    卷映像沿用 RC-71 的 96 字节与两段坏段 [44,46)、[88,90)。head-a 按 4 字节
    提供外部校验块边界与摘要；tamper_block 指定一块的预期摘要被外部目录改写，
    用于演示摘要不符只阻止涉及该块的下载。
    """
    image = bytes(range(96))

    def digest(start, end):
        return sha256(image[start:end]).hexdigest()

    head_blocks = [{'start': start, 'end': start + 4, 'sha256': digest(start, start + 4)}
                   for start in range(0, 40, 4)]
    if tamper_block is not None:
        for block in head_blocks:
            if block['start'] == tamper_block:
                block['sha256'] = '00' * 32
    return {
        'title': 'RC-71 批量范围派生', 'staging_bytes': 80,
        'drives': [
            _drive('D1', 5, 2, 3, 3, 4),
            _drive('D2', 2, 3, 8, 2, 8),
        ],
        'reels': [
            {'id': 'RC-71', 'capacity': 128, 'image_hex': image.hex(), 'faults': [[44, 46], [88, 90]]},
        ],
        'items': [
            {'id': 'head-a', 'reel': 'RC-71', 'start': 0, 'size': 40, 'blocks': head_blocks},
            {'id': 'cross-e', 'reel': 'RC-71', 'start': 40, 'size': 12, 'blocks': [
                {'start': 0, 'end': 4, 'sha256': digest(40, 44)},
                {'start': 4, 'end': 8, 'sha256': digest(44, 48)},
                {'start': 8, 'end': 12, 'sha256': digest(48, 52)}]},
            {'id': 'tail-g', 'reel': 'RC-71', 'start': 52, 'size': 20, 'blocks': [
                {'start': 0, 'end': 10, 'sha256': digest(52, 62)},
                {'start': 10, 'end': 20, 'sha256': digest(62, 72)}]},
            {'id': 'plain-f', 'reel': 'RC-71', 'start': 72, 'size': 8},
        ],
    }
