import json
from hashlib import sha256
import re

from ..errors import Rejected
from ..fields import label_id, number, obj, sequence


def parse_blocks(data, size):
    """解析外部提供的校验块边界与摘要；缺省退化为整块对象。"""
    raw = data.get('blocks')
    if raw is None:
        return None
    blocks = []
    for row in sequence(raw, '校验块', 1, 256):
        obj(row, '校验块')
        start = number(row.get('start'), '校验块起点', 0, size - 1)
        end = number(row.get('end'), '校验块终点', start + 1, size)
        digest = row.get('sha256')
        if not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest):
            raise Rejected('digest', '校验块摘要应为 64 位小写十六进制文本')
        blocks.append({'start': start, 'end': end, 'sha256': digest})
    blocks.sort(key=lambda row: row['start'])
    cursor = 0
    for block in blocks:
        if block['start'] != cursor:
            raise Rejected('block_layout', '校验块必须按序恰好覆盖整个对象，不能留间隙或重叠')
        cursor = block['end']
    if cursor != size:
        raise Rejected('block_layout', '校验块必须按序恰好覆盖整个对象，不能留间隙或重叠')
    return blocks


def parse(value, reels):
    data = obj(value, '对象')
    name = label_id(data.get('id'), '对象编号')
    reel = label_id(data.get('reel'), '对象卷标')
    if reel not in reels:
        raise Rejected('unknown_reel', '对象引用了未提供映像的卷')
    image = reels[reel]['image']
    start = number(data.get('start'), '对象位置', 0, len(image) - 1)
    size = number(data.get('size'), '对象长度', 1, len(image) - start)
    expected = data.get('sha256', sha256(image[start:start + size]).hexdigest())
    if not isinstance(expected, str) or not re.fullmatch(r'[0-9a-f]{64}', expected):
        raise Rejected('digest', '目录摘要应为 64 位小写十六进制文本')
    blocks = parse_blocks(data, size)
    return dict(id=name, reel=reel, start=start, size=size, digest=expected,
                blocks=json.dumps(blocks) if blocks is not None else None)


def get(db, run, item):
    row = db.execute('SELECT id,reel,start,size,digest,blocks FROM items WHERE run=? AND id=?',
                     (run, item)).fetchone()
    if row is None:
        raise Rejected('item_missing', '未找到归档对象', 404)
    return row


def block_map(item):
    """返回对象的校验块列表（含隐含整块），坐标为对象内半开区间。"""
    stored = json.loads(item['blocks']) if item['blocks'] else None
    return stored if stored else [{'start': 0, 'end': item['size'], 'sha256': item['digest']}]


def layout(db, run):
    rows = db.execute('SELECT id,reel,start,size,digest,blocks FROM items WHERE run=? ORDER BY reel,start', (run,))
    return [{**dict(row), 'blocks': json.loads(row['blocks'])} for row in rows]
