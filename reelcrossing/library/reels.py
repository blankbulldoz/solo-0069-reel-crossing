import json
import re

from ..errors import Rejected
from ..fields import label_id, number, obj
from .spans import faults


def parse(value):
    data = obj(value, '卷')
    reel = label_id(data.get('id'), '卷标')
    source = data.get('image_hex')
    if not isinstance(source, str) or len(source) > 131072 or not re.fullmatch(r'(?:[0-9a-fA-F]{2})+', source):
        raise Rejected('image', '卷映像应为 1 到 65536 字节的连续十六进制文本')
    image = bytes.fromhex(source)
    capacity = number(data.get('capacity', len(image)), '卷容量', len(image), 262144)
    return dict(id=reel, image=image, capacity=capacity, faults=faults(data.get('faults', []), len(image)))


def get(db, run, reel):
    row = db.execute('SELECT id,stock FROM reels WHERE run=? AND id=?', (run, reel)).fetchone()
    if row is None:
        raise Rejected('reel_missing', '未找到卷', 404)
    return row


def layout(db, run):
    rows = db.execute('SELECT id,capacity,length(image) AS recorded,faults,stock FROM reels WHERE run=? ORDER BY id', (run,))
    return [{**dict(row), 'faults': json.loads(row['faults'])} for row in rows]
