from hashlib import sha256
import re

from ..errors import Rejected
from ..fields import label_id, number, obj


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
    return dict(id=name, reel=reel, start=start, size=size, digest=expected)


def get(db, run, item):
    row = db.execute('SELECT id,reel,start,size,digest FROM items WHERE run=? AND id=?', (run, item)).fetchone()
    if row is None:
        raise Rejected('item_missing', '未找到归档对象', 404)
    return row


def layout(db, run):
    return [dict(row) for row in db.execute('SELECT id,reel,start,size,digest FROM items WHERE run=? ORDER BY reel,start', (run,))]
