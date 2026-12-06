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


def arm_manifest():
    """派生样例：五驱动五卷的共享机械臂交错演练。

    D1 初始挂 AR-1、D2 初始挂 AR-2，两笔换卷意图互相要对方的卷
    （xch-a 取 AR-2、xch-b 取 AR-1）；D3 挂 AR-3 温卷并行读
    parallel-c；D4 挂 AR-0，开场安排一次手动卸卷占用机械臂，使
    第一笔换卷在等待机械臂时第二笔意图可以到达；D5 空仓、AR-4
    在架，稍后到达的 insert-i 只需要一次装卷且带更早目标刻。
    """
    def drive(name, load, unload, forward, reverse, read_rate, reel=None):
        row = dict(id=name, load=load, unload=unload, forward=forward,
                   reverse=reverse, read_rate=read_rate)
        if reel is not None:
            row['reel'] = reel
        return row

    def reel(rid, source, faults=None):
        row = {'id': rid, 'capacity': len(source), 'image_hex': source.hex()}
        if faults:
            row['faults'] = faults
        return row

    return {
        'title': '共享机械臂 · 双向换卷交错演练',
        'staging_bytes': 128,
        'robot_arm': {'enabled': True, 'policy': 'deadline,priority,seq'},
        'drives': [
            drive('D1', load=3, unload=2, forward=12, reverse=4, read_rate=8, reel='AR-1'),
            drive('D2', load=2, unload=3, forward=8, reverse=2, read_rate=8, reel='AR-2'),
            drive('D3', load=2, unload=2, forward=10, reverse=5, read_rate=4, reel='AR-3'),
            drive('D4', load=2, unload=2, forward=10, reverse=5, read_rate=8, reel='AR-0'),
            drive('D5', load=2, unload=2, forward=10, reverse=5, read_rate=8),
        ],
        'reels': [
            reel('AR-0', bytes(range(0, 32))),
            reel('AR-1', bytes(range(0, 64))),
            reel('AR-2', bytes(range(96, 160))),
            reel('AR-3', bytes(range(192, 256))),
            reel('AR-4', bytes(range(32, 96))),
        ],
        'items': [
            {'id': 'xch-a', 'reel': 'AR-2', 'start': 8, 'size': 12},
            {'id': 'xch-b', 'reel': 'AR-1', 'start': 4, 'size': 10},
            {'id': 'parallel-c', 'reel': 'AR-3', 'start': 0, 'size': 40},
            {'id': 'insert-i', 'reel': 'AR-4', 'start': 0, 'size': 8},
        ],
    }
