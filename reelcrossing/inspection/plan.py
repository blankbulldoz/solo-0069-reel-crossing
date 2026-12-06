"""卷体巡检的区间选择与机械轨迹规划。

输入是一组半开区间、一个绝对结束刻和一台驱动的机械参数。规划先最大化
“能在预算内完整读取的必查区间数”，再最大化按字节加权的有效覆盖。区间真正
重叠时只按并集计一次，重叠字节取覆盖它的区间中的最大权重；相邻但不相交的
区间保留为两次独立读取，使一段坏字节不会吞掉无关区间。

小清单穷举所有区间子集，并同时比较升序、降序两条扫读轨迹；超过搜索上限时
退回有界贪心，结果只声明该方案自身已证实的覆盖，不再声明全局最优。
"""

EXACT_INTERVAL_LIMIT = 14
SEARCH_NODE_LIMIT = 20000


def ticks_for(distance, rate):
    return (distance + rate - 1) // rate


def merge_spans(intervals):
    """只合并真正重叠的区间；相邻区间保留两次独立读取。"""
    spans = []
    for item in sorted(intervals, key=lambda row: (row['start'], row['end'])):
        if spans and item['start'] < spans[-1][1]:
            spans[-1][1] = max(spans[-1][1], item['end'])
        else:
            spans.append([item['start'], item['end']])
    return [tuple(span) for span in spans]


def read_regions(spans, faults):
    """每个合并区间从自身起点读一次，遇到第一段坏字节即在该坐标停下。

    停下之后没有实际读取的坐标不算已查；相邻但无关的区间会重新定位，
    因此不会被前一段的坏字节拖成读取失败。
    """
    regions = []
    for left, right in spans:
        stop = next((bad_left for bad_left, bad_right in faults
                     if left <= bad_left < right), right)
        if left < stop:
            regions.append((left, stop))
    return regions


def fully_covered(interval, spans):
    return any(left <= interval['start'] and interval['end'] <= right for left, right in spans)


def route_pieces(pieces, initial, drive):
    """逐条轨迹模拟装卷后的定位与读带，返回满足预算且较早完成的一条。

    “两条轨迹”指从带头出发的升序扫读和从卷尾附近倒序扫读：同一驱动、
    同一组区间，方向定位费率不同，完成刻和覆盖顺序随之不同。
    """
    if not pieces:
        return {'legs': [], 'seek': 0, 'read': 0, 'final_head': initial, 'order': 'none'}
    best = None
    for order in ('ascending', 'descending'):
        ordered = pieces if order == 'ascending' else list(reversed(pieces))
        legs = []
        position = initial
        seek = 0
        read = 0
        for start, end in ordered:
            if start != position:
                distance = abs(start - position)
                direction = 'forward' if start > position else 'reverse'
                rate = drive['forward'] if direction == 'forward' else drive['reverse']
                ticks = ticks_for(distance, rate)
                legs.append({'action': 'seek', 'from': position, 'to': start,
                             'direction': direction, 'ticks': ticks})
                seek += ticks
            ticks = ticks_for(end - start, drive['read_rate'])
            legs.append({'action': 'read', 'start': start, 'end': end, 'ticks': ticks})
            read += ticks
            position = end
        candidate = {'legs': legs, 'seek': seek, 'read': read,
                     'final_head': position, 'order': order}
        key = (seek + read, order)
        if best is None or key < (best['seek'] + best['read'], best['order']):
            best = candidate
    return best


def partial_routes(pieces, initial, drive):
    """两条轨迹在预算内各自能完成的顺序；用于报告每个轨迹的已证实部分。"""
    result = {}
    for order in ('ascending', 'descending'):
        ordered = pieces if order == 'ascending' else list(reversed(pieces))
        position = initial
        traveled = 0
        done = []
        for start, end in ordered:
            if start != position:
                rate = drive['forward'] if start > position else drive['reverse']
                traveled += ticks_for(abs(start - position), rate)
            traveled += ticks_for(end - start, drive['read_rate'])
            done.append([start, end])
            position = end
        result[order] = {'pieces': done, 'ticks': traveled}
    return result


def segments_of(intervals, known=(), faults=()):
    """按区间、已核验读数和坏段的全部端点切分坐标轴。

    每段因此要么整段已读、要么整段未读，计数不会把坏段或未读缝隙算进覆盖。
    """
    known = list(known)
    points = {edge for item in intervals for edge in (item['start'], item['end'])}
    points.update(edge for left, right in known for edge in (left, right))
    points.update(edge for left, right in faults for edge in (left, right))
    points = sorted(points)
    result = []
    for start, end in zip(points, points[1:]):
        covering = [(index, item['weight']) for index, item in enumerate(intervals)
                    if item['start'] < end and start < item['end']]
        if covering:
            result.append({'start': start, 'end': end, 'covering': covering,
                           'mask': sum(1 << index for index, _ in covering),
                           'known': any(left <= start and end <= right for left, right in known)})
    return result


def coverage(segments, regions):
    """有效覆盖：实际读到的每个字节，区间并集只计一次，取重叠区间的最大权重。"""
    covered = 0
    weighted = 0
    rows = []
    for segment in segments:
        weight = max(weight for _, weight in segment['covering'])
        start, end = segment['start'], segment['end']
        if not segment['known']:
            hits = [(max(start, left), min(end, right)) for left, right in regions
                    if left < end and start < right]
            if not hits:
                continue
            hit_start = min(left for left, _ in hits)
            hit_end = max(right for _, right in hits)
            start, end = hit_start, hit_end
        if start < end:
            covered += end - start
            weighted += (end - start) * weight
            rows.append({'start': start, 'end': end, 'weight': weight})
    return covered, weighted, rows


def findings(spans, regions, faults):
    """逐段说明：实际读到哪里、哪里因坏段停下、哪些坐标仍未读。"""
    rows = []
    for left, right in spans:
        stop = next((bad_left for bad_left, bad_right in faults
                     if left <= bad_left < right), right)
        if left < stop:
            fault_at = stop if stop < right else None
            rows.append({'requested': [left, right], 'read_to': stop, 'fault': fault_at})
        else:
            rows.append({'requested': [left, right], 'read_to': left, 'fault': left})
    return rows


def evaluate(intervals, segments, mask, context):
    selected = [index for index in range(len(intervals)) if mask & (1 << index)]
    spans = merge_spans([intervals[index] for index in selected])
    regions = read_regions(spans, context['faults'])
    route = route_pieces(regions, context['initial_head'], context['drive'])
    cost = {'unload': context['unload'], 'load': context['load'],
            'seek': route['seek'], 'read': route['read']}
    until = context['begin'] + sum(cost.values())
    if until > context['budget']:
        return None
    complete = list(context.get('known', [])) + regions
    required_done = [item['id'] for item in intervals if item['required'] and fully_covered(item, complete)]
    read_now = [item['id'] for item in intervals if fully_covered(item, regions)]
    prior = [item['id'] for item in intervals if fully_covered(item, context.get('known', []))]
    required_total = sum(1 for item in intervals if item['required'])
    covered, weighted, rows = coverage(segments, regions)
    faulted = sum(1 for item in intervals if item['required'] and not fully_covered(item, complete)
                  and any(left <= item['start'] < right for left, right in context['faults']))
    key = (len(required_done), weighted, -faulted, -(until - context['begin']), len(read_now), -mask)
    result = {'selected': selected, 'spans': [list(span) for span in spans],
              'intervals': [{'id': item['id'], 'start': item['start'], 'end': item['end'],
                             'weight': item['weight'], 'required': item['required']}
                            for item in intervals],
              'regions': [list(region) for region in regions],
              'findings': findings(spans, regions, context['faults']),
              'order': route['order'], 'legs': route['legs'], 'cost': cost,
              'routes': partial_routes(regions, context['initial_head'], context['drive']),
              'until': until, 'final_head': route['final_head'],
              'required_done': required_done, 'required_total': required_total,
              'read_intervals': read_now, 'prior_intervals': prior,
              'coverage_bytes': covered, 'weighted_coverage': weighted,
              'coverage_segments': rows}
    return key, result


def solve(intervals, context):
    segments = segments_of(intervals, context.get('known', []), context['faults'])
    count = len(intervals)
    if count <= EXACT_INTERVAL_LIMIT and (1 << count) <= SEARCH_NODE_LIMIT:
        best = None
        evaluated = 0
        for mask in range(1 << count):
            evaluated += 1
            outcome = evaluate(intervals, segments, mask, context)
            if outcome is not None and (best is None or outcome[0] > best[0]):
                best = outcome
        search = {'mode': 'exact', 'optimal': True, 'evaluated': evaluated,
                  'limit': SEARCH_NODE_LIMIT, 'subsets': 1 << count}
    else:
        best, evaluated = bounded(intervals, segments, context)
        search = {'mode': 'bounded', 'optimal': False, 'evaluated': evaluated,
                  'limit': SEARCH_NODE_LIMIT, 'subsets': 1 << count}
    if best is None:
        return None
    plan = best[1]
    plan['search'] = search
    return plan


def bounded(intervals, segments, context):
    """有界贪心：先装必查区间，再按新增覆盖/新增机械刻的比例装可选区间。"""
    base = evaluate(intervals, segments, 0, context)
    if base is None:
        return None, 0
    selected = 0
    best = base
    evaluated = 1
    required = sorted((index for index, item in enumerate(intervals) if item['required']),
                      key=lambda index: (intervals[index]['end'] - intervals[index]['start'], index))
    for index in required:
        if selected & (1 << index):
            continue
        outcome = evaluate(intervals, segments, selected | (1 << index), context)
        evaluated += 1
        if outcome is not None and outcome[0][:2] >= best[0][:2]:
            selected |= 1 << index
            best = outcome
    optional = [index for index, item in enumerate(intervals) if not item['required']]
    while True:
        base = best
        picks = []
        for index in optional:
            if selected & (1 << index):
                continue
            outcome = evaluate(intervals, segments, selected | (1 << index), context)
            evaluated += 1
            if outcome is None:
                continue
            gain = outcome[1]['weighted_coverage'] - base[1]['weighted_coverage']
            extra = max(1, outcome[1]['until'] - base[1]['until'])
            if gain <= 0:
                continue
            picks.append((gain * 1_000_000 // extra, gain, -extra, -index, index, outcome))
        if not picks:
            break
        chosen = max(picks, key=lambda row: row[:4])
        selected |= 1 << chosen[4]
        best = chosen[5]
    return best, evaluated
