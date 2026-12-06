def ticks_for(distance, rate):
    return (distance + rate - 1) // rate


def recall_plan(drive, item, tick):
    warm = drive['reel'] == item['reel']
    initial = drive['head'] if warm else 0
    distance = item['start'] - initial
    seek_rate = drive['reverse'] if distance < 0 else drive['forward']
    costs = {'unload': drive['unload'] if drive['reel'] and not warm else 0,
             'load': 0 if warm else drive['load'],
             'seek': ticks_for(abs(distance), seek_rate),
             'read': ticks_for(item['size'], drive['read_rate'])}
    return {'cost': costs, 'from_head': initial, 'start': item['start'],
            'end': item['start'] + item['size'], 'begin': tick, 'until': tick + sum(costs.values())}


def _sweep(drive, initial, windows, tick, fixed):
    """按固定顺序遍历一组读窗，返回机械成本与逐窗读量。"""
    seek_ticks = 0
    read_ticks = 0
    head = initial
    for start, end in windows:
        distance = start - head
        rate = drive['reverse'] if distance < 0 else drive['forward']
        seek_ticks += ticks_for(abs(distance), rate)
        read_ticks += ticks_for(end - start, drive['read_rate'])
        head = end
    cost = {**fixed, 'seek': seek_ticks, 'read': read_ticks}
    return {'cost': cost, 'from_head': initial, 'order': [[start, end] for start, end in windows],
            'end': head, 'begin': tick, 'until': tick + sum(cost.values())}


def window_plan(drive, reel_id, windows, tick):
    """从驱动当前带头出发的读窗计划；升降两种遍历取预计完工最早者。"""
    warm = drive['reel'] == reel_id
    initial = drive['head'] if warm else 0
    fixed = {'unload': drive['unload'] if drive['reel'] and not warm else 0,
             'load': 0 if warm else drive['load']}
    ascending = list(windows)
    descending = list(reversed(windows))
    options = [_sweep(drive, initial, ascending, tick, fixed),
               _sweep(drive, initial, descending, tick, fixed)]
    chosen = min(options, key=lambda row: (row['until'], row['cost']['seek']))
    physical = sum(end - start for start, end in windows)
    return {**chosen, 'physical_read': physical,
            'windows': [[start, end] for start, end in ascending], 'warm': warm}
