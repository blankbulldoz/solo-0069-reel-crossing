import json
from collections import defaultdict
from uuid import uuid4

from ..errors import Rejected
from ..fields import label_id, number, obj, sequence, text, unique
from ..journal import note
from . import catalog, drives, reels
from .spans import disjoint


def arm_enabled(data):
    """Optional shared robot-arm mode.

    Old manifests without any arm marker keep the legacy one-task-per-drive
    behaviour.  Accepted markers: ``robot_arm`` as ``true`` or an object
    with ``enabled``; the ``shared_arm`` / ``shared_robot_arm`` /
    ``arm_mode`` booleans; or an ``arm`` object with ``enabled``.
    """
    def as_bool(value, label):
        if type(value) is bool:
            return value
        if type(value) is int and value in (0, 1):
            return bool(value)
        raise Rejected('arm_config', f'{label} 应为布尔值')

    if 'robot_arm' in data:
        config = data['robot_arm']
        if isinstance(config, bool):
            return config
        config = obj(config, '机械臂配置')
        return as_bool(config.get('enabled', False), 'robot_arm.enabled')
    for key in ('shared_arm', 'shared_robot_arm', 'arm_mode'):
        if key in data:
            return as_bool(data[key], key)
    if 'arm' in data:
        config = data['arm']
        if isinstance(config, bool):
            return config
        config = obj(config, '机械臂配置')
        return as_bool(config.get('enabled', False), 'arm.enabled')
    return False


def open_run(db, value):
    data = obj(value, '演练配置')
    title = text(data.get('title'), '演练名称', 72)
    capacity = number(data.get('staging_bytes'), '暂存区容量', 1, 262144)
    arm_mode = 1 if arm_enabled(data) else 0
    media = unique([reels.parse(row) for row in sequence(data.get('reels'), '卷', 1, 12)], 'id', '卷')
    motor_rows = sequence(data.get('drives'), '驱动', 1, 6)
    motors = unique([drives.parse(row) for row in motor_rows], 'id', '驱动')
    reel_map = {row['id']: row for row in media}
    initial_mounts = {}
    for raw, motor in zip(motor_rows, motors):
        mounted = raw.get('reel')
        if mounted is None:
            continue
        mounted = label_id(mounted, '驱动初始卷标')
        if mounted not in reel_map:
            raise Rejected('unknown_reel', f'驱动 {motor["id"]} 初始挂卷 {mounted} 未提供映像')
        if mounted in initial_mounts.values():
            raise Rejected('duplicate_mount', f'卷 {mounted} 不能同时挂在两台驱动上')
        initial_mounts[motor['id']] = mounted
    contents = unique([catalog.parse(row, reel_map)
                       for row in sequence(data.get('items'), '对象', 1, 128)], 'id', '对象')
    spans = defaultdict(list)
    for row in contents:
        spans[row['reel']].append((row['start'], row['start'] + row['size']))
    for reel, pairs in spans.items():
        disjoint(pairs, f'卷 {reel} 的对象位置重叠')
    run = uuid4().hex
    db.execute('INSERT INTO runs(id,title,capacity,arm_mode) VALUES(?,?,?,?)',
                (run, title, capacity, arm_mode))
    db.executemany('INSERT INTO reels(run,id,capacity,image,faults) VALUES(?,?,?,?,?)',
                   [(run, m['id'], m['capacity'], m['image'], json.dumps(m['faults'])) for m in media])
    db.executemany('''INSERT INTO drives(run,id,load,unload,forward,reverse,read_rate,reel,head)
                      VALUES(:run,:id,:load,:unload,:forward,:reverse,:read_rate,:reel,0)''',
                   [{**row, 'run': run, 'reel': initial_mounts.get(row['id'])} for row in motors])
    db.executemany('INSERT INTO items VALUES(:run,:id,:reel,:start,:size,:digest)',
                   [{**row, 'run': run} for row in contents])
    note(db, run, 0, 'intake', reels=len(media), items=len(contents), drives=len(motors),
         shared_arm=bool(arm_mode), mounted=len(initial_mounts))
    return run
