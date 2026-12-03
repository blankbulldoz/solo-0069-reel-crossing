import re

from .errors import Rejected


def obj(value, label):
    if not isinstance(value, dict):
        raise Rejected('shape', f'{label}应为一组键值')
    return value


def number(value, label, low, high):
    if type(value) is not int or not low <= value <= high:
        raise Rejected('number', f'{label}应为 {low} 到 {high} 之间的整数')
    return value


def text(value, label, limit=128):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise Rejected('text', f'{label}应为 1 到 {limit} 个字符')
    return value.strip()


def label_id(value, label):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._-]{0,31}', value):
        raise Rejected('label', f'{label}应使用 1 到 32 位字母、数字、点、下划线或短横')
    return value


def sequence(value, label, low, high):
    if not isinstance(value, list) or not low <= len(value) <= high:
        raise Rejected('list', f'{label}应包含 {low} 到 {high} 项')
    return value


def unique(rows, key, label):
    if len({row[key] for row in rows}) != len(rows):
        raise Rejected('duplicate', f'{label}存在重复标识')
    return rows
