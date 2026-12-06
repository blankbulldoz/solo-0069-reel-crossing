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
            'end': item['start'] + item['size'], 'begin': tick,
            'until': tick + sum(costs.values()), 'read_rate': drive['read_rate'],
            'phases': phase_bounds(costs, tick)}


def phase_bounds(costs, begin):
    """返回每个机械阶段的半开刻区间 [start, end)，便于推导安全点。"""
    bounds, cursor = [], begin
    for name in ('unload', 'load', 'seek', 'read'):
        span = costs[name]
        bounds.append({'phase': name, 'start': cursor, 'end': cursor + span})
        cursor += span
    return bounds


def boundary(plan, name):
    row = next(row for row in plan['phases'] if row['phase'] == name)
    return row['start'], row['end']


def read_boundaries(plan):
    """读带阶段的安全点：每个点对应整数倍 read_rate 的已读物理字节。

    最后一个读段边界即动作自然完成刻，完成与撤回在同刻互斥，故不返回。
    """
    start, end = boundary(plan, 'read')
    return list(range(start + 1, end))


def read_head_at(plan, tick):
    """由已读物理字节反推带头：对象起点加上 read_rate 覆盖的字节数。"""
    start, _ = boundary(plan, 'read')
    elapsed = max(0, tick - start)
    read_bytes = min(elapsed * plan['read_rate'], plan['end'] - plan['start'])
    return plan['start'] + read_bytes


def safe_point(plan, registered_at):
    """登记刻之后最近的可证明安全点；读带边界由已读物理字节推导。

    返回 (at_tick, point, reel, head)。无可用安全点（整段动作已经走完）返回 None。
    """
    _, unload_end = boundary(plan, 'unload')
    if registered_at < unload_end:
        return unload_end, 'unloaded', None, 0
    read_ticks = read_boundaries(plan)
    upcoming = [tick for tick in read_ticks if tick > registered_at]
    if upcoming:
        tick = upcoming[0]
        return tick, 'read', None, read_head_at(plan, tick)
    return None
