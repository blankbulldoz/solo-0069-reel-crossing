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
    row = db.execute('SELECT id,stock,capacity,length(image) AS recorded FROM reels WHERE run=? AND id=?',
                     (run, reel)).fetchone()
    if row is None:
        raise Rejected('reel_missing', '未找到卷', 404)
    return row


def tail(db, run, reel):
    """已写前缀之后仍可追加的字节数；活动写入单已预约但尚未落介质的卷尾一并扣除。"""
    row = get(db, run, reel)
    held = db.execute('''SELECT COALESCE(SUM(wp.size),0) FROM write_parts wp JOIN writes w
                         ON w.run=wp.run AND w.id=wp.write_id
                         WHERE wp.run=? AND wp.reel=? AND wp.state='planned'
                         AND w.state IN ('queued','running')''',
                      (run, reel)).fetchone()[0]
    return row['capacity'] - row['recorded'] - held


def held_spans(db, run):
    rows = db.execute('''SELECT wp.reel,wp.start,wp.size,wp.write_id,w.item FROM write_parts wp
                         JOIN writes w ON w.run=wp.run AND w.id=wp.write_id
                         WHERE wp.run=? AND wp.state='planned' AND w.state IN ('queued','running')
                         ORDER BY wp.reel,wp.ordinal''', (run,))
    return [dict(row) for row in rows]


def layout(db, run):
    rows = db.execute('SELECT id,capacity,length(image) AS recorded,faults,stock FROM reels WHERE run=? ORDER BY id', (run,))
    held = {}
    for span in held_spans(db, run):
        held.setdefault(span['reel'], []).append({'start': span['start'], 'size': span['size'],
                                                  'write': span['write_id'], 'item': span['item']})
    result = []
    for row in rows:
        entry = {**dict(row), 'faults': json.loads(row['faults']), 'held': held.get(row['id'], [])}
        entry['free_tail'] = row['capacity'] - row['recorded'] - sum(x['size'] for x in entry['held'])
        result.append(entry)
    return result
