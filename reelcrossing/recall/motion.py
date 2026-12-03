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
