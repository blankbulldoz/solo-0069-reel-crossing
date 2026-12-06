import json
from collections import defaultdict
from uuid import uuid4

from ..fields import number, obj, sequence, text, unique
from ..journal import note
from . import catalog, drives, reels
from .spans import disjoint


def open_run(db, value):
    data = obj(value, '演练配置')
    title = text(data.get('title'), '演练名称', 72)
    capacity = number(data.get('staging_bytes'), '暂存区容量', 1, 262144)
    media = unique([reels.parse(row) for row in sequence(data.get('reels'), '卷', 1, 12)], 'id', '卷')
    motors = unique([drives.parse(row) for row in sequence(data.get('drives'), '驱动', 1, 6)], 'id', '驱动')
    reel_map = {row['id']: row for row in media}
    contents = unique([catalog.parse(row, reel_map)
                       for row in sequence(data.get('items'), '对象', 1, 128)], 'id', '对象')
    spans = defaultdict(list)
    for row in contents:
        spans[row['reel']].append((row['start'], row['start'] + row['size']))
    for reel, pairs in spans.items():
        disjoint(pairs, f'卷 {reel} 的对象位置重叠')
    run = uuid4().hex
    db.execute('INSERT INTO runs(id,title,capacity) VALUES(?,?,?)', (run, title, capacity))
    db.executemany('INSERT INTO reels(run,id,capacity,image,faults) VALUES(?,?,?,?,?)',
                   [(run, m['id'], m['capacity'], m['image'], json.dumps(m['faults'])) for m in media])
    db.executemany('''INSERT INTO drives(run,id,load,unload,forward,reverse,read_rate)
                      VALUES(:run,:id,:load,:unload,:forward,:reverse,:read_rate)''',
                   [{**row, 'run': run} for row in motors])
    db.executemany('INSERT INTO items VALUES(:run,:id,:reel,:start,:size,:digest)',
                   [{**row, 'run': run} for row in contents])
    db.executemany('INSERT INTO item_parts(run,item,ordinal,reel,start,size) VALUES(?,?,0,?,?,?)',
                   [(run, row['id'], row['reel'], row['start'], row['size']) for row in contents])
    note(db, run, 0, 'intake', reels=len(media), items=len(contents), drives=len(motors))
    return run
