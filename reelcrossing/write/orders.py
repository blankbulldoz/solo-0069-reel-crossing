import json
import re
from hashlib import sha256

from ..errors import Rejected
from ..fields import label_id, obj, sequence
from ..journal import note
from ..library import media, reels
from . import offers

ACTIVE_STATES = ('queued', 'running')


def _content(payload):
    raw = payload.get('content_hex')
    if not isinstance(raw, str) or not re.fullmatch(r'(?:[0-9a-fA-F]{2})+', raw):
        raise Rejected('content', '写入内容应为连续十六进制文本')
    body = bytes.fromhex(raw)
    if not 1 <= len(body) <= 262144:
        raise Rejected('content', '写入内容应为 1 到 262144 字节')
    digest = payload.get('sha256')
    if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r'[0-9a-f]{64}', digest)):
        raise Rejected('digest', '预期摘要应为 64 位小写十六进制文本')
    actual = sha256(body).hexdigest()
    if digest is not None and digest != actual:
        raise Rejected('digest_mismatch', '预期摘要与提交内容不符', 409)
    return body, digest or actual


def get(db, run, write_id):
    row = db.execute('SELECT * FROM writes WHERE run=? AND id=?', (run, write_id)).fetchone()
    if row is None:
        raise Rejected('write_missing', '未找到写入单', 404)
    return row


def require(db, run, write_id, states):
    order = get(db, run, write_id)
    if order['state'] not in states:
        raise Rejected('write_state', '当前写入单状态不允许此动作', 409)
    return order


def next_part(db, run, write_id):
    return db.execute('''SELECT ordinal,reel,start,size,offset FROM write_parts
                         WHERE run=? AND write_id=? AND state='planned'
                         ORDER BY ordinal LIMIT 1''', (run, write_id)).fetchone()


def submit(db, run, data):
    rid, tick = run['id'], run['tick']
    payload = obj(data, '写入请求')
    item = label_id(payload.get('item'), '对象编号')
    body, digest = _content(payload)
    reel_ids = [label_id(value, '备选卷') for value in sequence(payload.get('reels'), '备选卷', 1, 12)]
    if len(set(reel_ids)) != len(reel_ids):
        raise Rejected('duplicate', '备选卷存在重复卷标')
    if db.execute('SELECT 1 FROM items WHERE run=? AND id=?', (rid, item)).fetchone():
        raise Rejected('duplicate_item', '目录中已存在该对象编号', 409)
    if db.execute('SELECT 1 FROM writes WHERE run=? AND item=?', (rid, item)).fetchone():
        raise Rejected('duplicate_item', '该对象编号已被写入单使用', 409)
    if db.execute("SELECT 1 FROM writes WHERE run=? AND state IN ('queued','running')", (rid,)).fetchone():
        raise Rejected('write_active', '已有一笔顺序写入尚未完结', 409)
    # 只能从各卷已写前缀之后追加；按备选卷输入顺序切分，一卷装不下再跨到下一卷。
    planned, cursors, remaining, offset = [], {}, len(body), 0
    for reel_id in reel_ids:
        if remaining == 0:
            break
        row = reels.get(db, rid, reel_id)
        free = reels.tail(db, rid, reel_id)
        if free <= 0:
            continue
        take = min(free, remaining)
        start = cursors.get(reel_id, row['recorded'])
        planned.append({'reel': reel_id, 'start': start, 'size': take, 'offset': offset})
        cursors[reel_id] = start + take
        offset += take
        remaining -= take
    if not planned:
        raise Rejected('no_tail', '备选卷没有可追加的卷尾容量', 409)
    cursor = db.execute('''INSERT INTO writes(run,item,size,digest,content,state)
                           VALUES(?,?,?,?,?,'queued')''', (rid, item, len(body), digest, body))
    write_id = cursor.lastrowid
    db.executemany('''INSERT INTO write_parts(run,write_id,ordinal,reel,start,size,offset)
                      VALUES(?,?,?,?,?,?,?)''',
                   [(rid, write_id, index, part['reel'], part['start'], part['size'], part['offset'])
                    for index, part in enumerate(planned)])
    note(db, rid, tick, 'write_submitted', write=write_id, item=item, bytes=len(body),
         parts=len(planned), shortfall=remaining,
         reels=sorted({part['reel'] for part in planned}))
    return disposition(db, rid, write_id)


def assign(db, run, write_id, drive):
    rid = run['id']
    require(db, rid, write_id, ACTIVE_STATES)
    response = offers.candidates(db, run, write_id)
    chosen = next((row for row in response['candidates'] if row['drive'] == drive), None)
    if chosen is None:
        raise Rejected('drive_missing', '未找到驱动', 404)
    if chosen['blocked']:
        raise Rejected(chosen['blocked'][0], '当前驱动无法写入，请刷新候选', 409)
    part, plan = response['part'], chosen['plan']
    db.execute('''INSERT INTO tasks(run,drive,kind,write_id,target,until,plan)
                  VALUES(?,?,'write',?,?,?,?)''',
               (rid, drive, write_id, part['reel'], plan['until'], json.dumps(plan)))
    db.execute("UPDATE writes SET state='running' WHERE run=? AND id=?", (rid, write_id))
    note(db, rid, run['tick'], 'write_dispatched', write=write_id, drive=drive,
         part=part, plan=plan)
    return {'write': write_id, 'part': part, 'plan': plan,
            'disposition': disposition(db, rid, write_id)}


def _fail(db, rid, order, tick, failure):
    db.execute('UPDATE writes SET state=?,finished=?,failure=? WHERE run=? AND id=?',
               ('failed', tick, json.dumps(failure), rid, order['id']))
    note(db, rid, tick, 'write_failed', write=order['id'], item=order['item'], issue=failure)


def finish_part(db, run, task):
    rid = run if isinstance(run, str) else run['id']
    tick, write_id, drive = task['until'], task['write_id'], task['drive']
    order = get(db, rid, write_id)
    plan = json.loads(task['plan'])
    part = next_part(db, rid, write_id)
    db.execute('DELETE FROM tasks WHERE run=? AND drive=?', (rid, drive))
    if part is None or part['ordinal'] != plan.get('ordinal'):
        # 重复恢复：片段已落介质并归集过，不再重复写出。
        note(db, rid, tick, 'write_duplicate_skipped', write=write_id, drive=drive)
        return
    reel = reels.get(db, rid, part['reel'])
    if reel['recorded'] != part['start']:
        _fail(db, rid, order, tick, {'code': 'prefix_moved', 'reel': part['reel'],
                                     'expected': part['start'], 'recorded': reel['recorded']})
        return
    chunk = order['content'][part['offset']:part['offset'] + part['size']]
    # 介质 BLOB 由应用侧读出后追加写回，避免 SQLite || 把含零字节的 BLOB 误判为文本。
    current = db.execute('SELECT image FROM reels WHERE run=? AND id=?', (rid, part['reel'])).fetchone()['image']
    db.execute('UPDATE reels SET image=? WHERE run=? AND id=?',
               (current + chunk, rid, part['reel']))
    media_row = db.execute('SELECT length(image) AS recorded, substr(image,?,?) AS body FROM reels WHERE run=? AND id=?',
                           (part['start'] + 1, part['size'], rid, part['reel'])).fetchone()
    if media_row['recorded'] != part['start'] + part['size'] or media_row['body'] != chunk:
        _fail(db, rid, order, tick, {'code': 'media_verify', 'reel': part['reel'], 'start': part['start']})
        return
    db.execute('''UPDATE write_parts SET state='written'
                  WHERE run=? AND write_id=? AND ordinal=?''', (rid, write_id, part['ordinal']))
    db.execute('UPDATE drives SET reel=?,head=? WHERE run=? AND id=?',
               (part['reel'], plan['end'], rid, drive))
    note(db, rid, tick, 'write_segment', write=write_id, drive=drive, ordinal=part['ordinal'],
         reel=part['reel'], start=part['start'], size=part['size'], head=plan['end'])
    if next_part(db, rid, write_id) is not None:
        return
    pieces = db.execute('''SELECT reel,start,size FROM write_parts
                           WHERE run=? AND write_id=? ORDER BY ordinal''', (rid, write_id)).fetchall()
    on_media = sum(row['size'] for row in pieces)
    if on_media != order['size']:
        _fail(db, rid, order, tick, {'code': 'tail_exhausted', 'shortfall': order['size'] - on_media,
                                     'written': on_media,
                                     'reels': sorted({row['reel'] for row in pieces})})
        return
    body, failure = b'', None
    for row in pieces:
        chunk, failure = media.read_part(db, rid, dict(row))
        if failure is not None:
            break
        body += chunk
    if failure is None and (len(body) != order['size'] or sha256(body).hexdigest() != order['digest']):
        failure = {'code': 'digest_mismatch'}
    if failure is not None:
        _fail(db, rid, order, tick, failure)
        return
    first = pieces[0]
    db.execute('INSERT INTO items(run,id,reel,start,size,digest) VALUES(?,?,?,?,?,?)',
               (rid, order['item'], first['reel'], first['start'], order['size'], order['digest']))
    db.executemany('''INSERT INTO item_parts(run,item,ordinal,reel,start,size) VALUES(?,?,?,?,?,?)''',
                   [(rid, order['item'], index, row['reel'], row['start'], row['size'])
                    for index, row in enumerate(pieces)])
    db.execute("UPDATE writes SET state='committed',finished=? WHERE run=? AND id=?", (tick, rid, write_id))
    note(db, rid, tick, 'write_committed', write=write_id, item=order['item'],
         digest=order['digest'], reels=sorted({row['reel'] for row in pieces}))


def abort(db, run, write_id):
    rid, tick = run['id'], run['tick']
    order = require(db, rid, write_id, ACTIVE_STATES)
    if db.execute('SELECT 1 FROM tasks WHERE run=? AND write_id=?', (rid, write_id)).fetchone():
        raise Rejected('write_busy', '片段正在写入，待本片段完成后再中止', 409)
    result = disposition(db, rid, write_id)
    failure = {'code': 'aborted', 'written_bytes': result['written_bytes'],
               'planned_bytes': result['planned_bytes'], 'reels': result['committed_reels']}
    db.execute("UPDATE writes SET state='aborted',finished=?,failure=? WHERE run=? AND id=?",
               (tick, json.dumps(failure), rid, write_id))
    note(db, rid, tick, 'write_aborted', write=write_id, item=order['item'], issue=failure)
    return disposition(db, rid, write_id)


def disposition(db, run, write_id):
    order = get(db, run, write_id)
    rows = db.execute('''SELECT ordinal,reel,start,size,offset,state FROM write_parts
                         WHERE run=? AND write_id=? ORDER BY ordinal''', (run, write_id)).fetchall()
    parts = [dict(row) for row in rows]
    written = sum(part['size'] for part in parts if part['state'] == 'written')
    planned = sum(part['size'] for part in parts if part['state'] == 'planned')
    return {'write': write_id, 'item': order['item'], 'state': order['state'],
            'size': order['size'], 'digest': order['digest'],
            'written_bytes': written, 'planned_bytes': planned,
            'shortfall': order['size'] - written - planned,
            'held_reels': sorted({part['reel'] for part in parts if part['state'] == 'planned'}),
            'committed_reels': sorted({part['reel'] for part in parts if part['state'] == 'written'}),
            'parts': parts,
            'failure': json.loads(order['failure']) if order['failure'] else None}


def layout(db, run):
    rows = db.execute('SELECT id FROM writes WHERE run=? ORDER BY id', (run,))
    return [disposition(db, run, row['id']) for row in rows]
