from ..errors import Rejected
from ..fields import number, sequence


def faults(raw, size):
    result = []
    for pair in sequence(raw, '坏段', 0, 64):
        start, end = sequence(pair, '坏段坐标', 2, 2)
        start = number(start, '坏段起点', 0, size - 1)
        end = number(end, '坏段终点', start + 1, size)
        result.append((start, end))
    return disjoint(result, '坏段重叠')


def disjoint(pairs, message):
    ordered = sorted(pairs)
    for (_, end), (start, _) in zip(ordered, ordered[1:]):
        if start < end:
            raise Rejected('overlap', message)
    return ordered


def first_fault(faults, start, end):
    return next((max(left, start) for left, right in faults if start < right and left < end), None)
