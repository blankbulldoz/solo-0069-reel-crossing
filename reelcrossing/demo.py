def manifest():
    def drive(name, load, unload, forward, reverse, read_rate):
        return dict(id=name, load=load, unload=unload, forward=forward, reverse=reverse, read_rate=read_rate)

    return {
        'title': '夜班取回 · 三卷双驱动', 'staging_bytes': 30,
        'drives': [drive('D1', 3, 2, 12, 4, 4), drive('D2', 2, 3, 8, 2, 8)],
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


def _reel(rid, size=80):
    return {'id': rid, 'capacity': size, 'image_hex': bytes((index * 7) % 256 for index in range(size)).hex()}


def trial_manifest():
    """短窗试排专用样例：同构三驱动、小暂存区与多卷急件。"""
    drive = {'load': 1, 'unload': 1, 'forward': 10, 'reverse': 10, 'read_rate': 10}
    return {
        'title': '短窗试排 · 同构三驱动', 'staging_bytes': 40,
        'drives': [dict(drive, id=name) for name in ('D1', 'D2', 'D3')],
        'reels': [_reel('R-S'), _reel('R-A'), _reel('R-B'), _reel('R-C'), _reel('R-E'), _reel('R-F')],
        'items': [
            # 场景 A：先到先做的大件占用同卷唯一驱动，急件失约；急件先做则两笔都赶上。
            {'id': 'slow-big', 'reel': 'R-S', 'start': 40, 'size': 30},
            {'id': 'rush-small', 'reel': 'R-S', 'start': 0, 'size': 2},
            # 场景 B：单独都可做，合在一起要么抢同一卷，要么把暂存占满。
            {'id': 'same-reel-1', 'reel': 'R-S', 'start': 20, 'size': 6},
            {'id': 'same-reel-2', 'reel': 'R-S', 'start': 26, 'size': 6},
            {'id': 'staging-x', 'reel': 'R-A', 'start': 0, 'size': 12},
            {'id': 'staging-y', 'reel': 'R-B', 'start': 0, 'size': 12},
            {'id': 'staging-z', 'reel': 'R-C', 'start': 0, 'size': 12},
            # 场景 C：释放恰在分派刻可行、晚一刻则越过观察窗。
            {'id': 'late-item', 'reel': 'R-F', 'start': 30, 'size': 33},
            # 场景 C 的在途副本来源：在另一卷上跑，在 3 刻发布，占去一部分暂存。
            {'id': 'future-copy', 'reel': 'R-E', 'start': 0, 'size': 8},
            # 预算未判定用：分散在不同卷、目标刻宽松，需要展开较多排列才能定论。
            {'id': 'loose-a', 'reel': 'R-A', 'start': 24, 'size': 4},
            {'id': 'loose-b', 'reel': 'R-B', 'start': 24, 'size': 4},
            {'id': 'loose-c', 'reel': 'R-C', 'start': 24, 'size': 4},
        ],
    }
