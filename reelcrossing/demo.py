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
        'inspections': [
            {'reel': 'RC-71', 'drive': 'D1', 'finish': 11, 'intervals': [
                {'id': 'near', 'start': 24, 'end': 32, 'weight': 6, 'required': True},
                {'id': 'far', 'start': 62, 'end': 72, 'weight': 4, 'required': False},
            ]},
            {'reel': 'RC-71', 'drive': 'D1', 'finish': 20, 'intervals': [
                {'id': 'near', 'start': 24, 'end': 32, 'weight': 6, 'required': True},
                {'id': 'far', 'start': 62, 'end': 72, 'weight': 4, 'required': False},
            ]},
        ],
    }
