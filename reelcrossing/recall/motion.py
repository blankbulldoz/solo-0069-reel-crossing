def ticks_for(distance, rate):
    return (distance + rate - 1) // rate


def _leg_costs(drive, reel, start, size, tick, read=True):
    warm = drive['reel'] == reel
    initial = drive['head'] if warm else 0
    distance = start - initial
    seek_rate = drive['reverse'] if distance < 0 else drive['forward']
    costs = {'unload': drive['unload'] if drive['reel'] and not warm else 0,
             'load': 0 if warm else drive['load'],
             'seek': ticks_for(abs(distance), seek_rate),
             'read' if read else 'write': ticks_for(size, drive['read_rate'])}
    return costs, initial


def read_plan(drive, item_parts, tick):
    """逐片段计划；换卷时旧卷占用保留到整个动作完成，每段独立计装、卸、定位和读带。"""
    legs = []
    cursor = tick
    for part in item_parts:
        costs, initial = _leg_costs(drive, part['reel'], part['start'], part['size'], cursor, read=True)
        end = part['start'] + part['size']
        legs.append({'reel': part['reel'], 'start': part['start'], 'end': end,
                     'from_head': initial, 'cost': costs})
        cursor += sum(costs.values())
    last = legs[-1]
    plan = {'cost': {key: sum(leg['cost'][key] for leg in legs)
                     for key in ('unload', 'load', 'seek', 'read')},
            'from_head': legs[0]['from_head'], 'start': legs[0]['start'],
            'end': last['end'], 'begin': tick, 'until': cursor, 'legs': legs}
    if len(legs) == 1:
        plan['reel'] = last['reel']
    return plan


def recall_plan(drive, item, tick):
    part = {'reel': item['reel'], 'start': item['start'], 'size': item['size']}
    return read_plan(drive, [part], tick)


def write_plan(drive, reel, start, size, tick):
    """追加写入只从卷的已写前缀向后写，带头起点即当前已写位置。"""
    costs, initial = _leg_costs(drive, reel, start, size, tick, read=False)
    return {'cost': costs, 'reel': reel, 'from_head': initial, 'start': start,
            'end': start + size, 'begin': tick, 'until': tick + sum(costs.values())}
