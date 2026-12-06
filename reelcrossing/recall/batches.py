import json

from ..errors import Rejected
from ..fields import label_id, number, obj, sequence
from ..journal import note
from ..library import catalog, drives, reels
from ..library.spans import first_fault, intersects, union
from . import motion


ENTRY_LIMIT = 32


def _entry(db, run, raw, reel_id, item_cache):
    data = obj(raw, '范围请求')
    item_id = label_id(data.get('item'), '范围对象')
    if item_id not in item_cache:
        item = catalog.get(db, run, item_id)
        if item['reel'] != reel_id:
            raise Rejected('range_reel', '一批范围必须位于同一卷')
        item_cache[item_id] = item
    item = item_cache[item_id]
    start = number(data.get('start'), '范围起点', 0, item['size'] - 1)
    end = number(data.get('end'), '范围终点', start + 1, item['size'])
    boundaries = {block['start'] for block in catalog.block_map(item)} | {item['size']}
    if start not in boundaries or end not in boundaries:
        raise Rejected('block_alignment', '范围只能由完整校验块组成，起止必须落在校验块边界上')
    return {'item': item_id, 'start': start, 'end': end,
            'physical_start': item['start'] + start, 'physical_end': item['start'] + end}


def open_batch(db, run, data):
    rid, tick = run['id'], run['tick']
    payload = obj(data, '批量范围请求')
    reel_id = label_id(payload.get('reel'), '批量卷标')
    reel = reels.get(db, rid, reel_id)
    drive_id = label_id(payload.get('drive'), '批量驱动')
    drives.get(db, rid, drive_id)
    budget = number(payload.get('read_budget'), '物理读字节上限', 1, 262144)
    raw_entries = sequence(payload.get('ranges'), '范围清单', 1, ENTRY_LIMIT)
    cache = {}
    entries = [_entry(db, rid, row, reel_id, cache) for row in raw_entries]
    faults = json.loads(db.execute('SELECT faults FROM reels WHERE run=? AND id=?',
                                   (rid, reel_id)).fetchone()['faults'])
    created = db.execute(
        "INSERT INTO range_batches(run,reel,drive,budget,created,state) VALUES(?,?,?,?,?,'queued')",
        (rid, reel_id, drive_id, budget, tick))
    batch = created.lastrowid
    for seq, entry in enumerate(entries):
        bad = first_fault(faults, entry['physical_start'], entry['physical_end'])
        if bad is None:
            state, failure = 'pending', None
        else:
            state, failure = 'blocked', json.dumps({'code': 'unreadable', 'offset': bad})
        db.execute('''INSERT INTO batch_entries(run,batch,seq,item,start,end,state,failure)
                      VALUES(?,?,?,?,?,?,?,?)''',
                   (rid, batch, seq, entry['item'], entry['start'], entry['end'], state, failure))
    note(db, rid, tick, 'range_queued', batch=batch, reel=reel_id, drive=drive_id,
         budget=budget, ranges=len(entries),
         blocked=sum(1 for entry in entries if first_fault(faults, entry['physical_start'], entry['physical_end']) is not None))
    return batch


def _entries(db, rid, batch):
    return db.execute('SELECT * FROM batch_entries WHERE run=? AND batch=? ORDER BY seq', (rid, batch)).fetchall()


def _batch(db, rid, batch):
    row = db.execute('SELECT * FROM range_batches WHERE run=? AND id=?', (rid, batch)).fetchone()
    if row is None:
        raise Rejected('batch_missing', '未找到批量范围取回', 404)
    return row


def _strategy(drive, reel_id, kind, windows, tick, budget, faults):
    plan = motion.window_plan(drive, reel_id, windows, tick)
    physical = plan['physical_read']
    crossed = union([(left, right) for left, right in faults if intersects(windows, left, right)])
    return {'kind': kind, 'feasible': physical <= budget and not crossed,
            'physical_read': physical, 'crosses_fault': bool(crossed), 'faults': crossed, 'plan': plan}


def build_plan(db, run, batch_row):
    rid = run['id']
    drive = drives.get(db, rid, batch_row['drive'])
    reels.get(db, rid, batch_row['reel'])
    faults = json.loads(db.execute('SELECT faults FROM reels WHERE run=? AND id=?',
                                   (rid, batch_row['reel'])).fetchone()['faults'])
    entries = _entries(db, rid, batch_row['id'])
    items = {item_id: catalog.get(db, rid, item_id) for item_id in {entry['item'] for entry in entries}}
    survivors = [entry for entry in entries if entry['state'] == 'pending']
    blocked = [{'seq': entry['seq'], 'item': entry['item'], 'start': entry['start'], 'end': entry['end'],
                'failure': json.loads(entry['failure'])} for entry in entries if entry['state'] == 'blocked']
    if not survivors:
        return {'revision': run['revision'], 'batch': batch_row['id'], 'reel': batch_row['reel'],
                'drive': batch_row['drive'], 'budget': batch_row['budget'], 'blocked': blocked,
                'strategies': [], 'selected': None,
                'infeasible': {'code': 'media', 'message': '所有范围自身跨越坏段，没有可核验项'}}
    spans = union([(items[entry['item']]['start'] + entry['start'],
                    items[entry['item']]['start'] + entry['end']) for entry in survivors])
    split = _strategy(drive, batch_row['reel'], 'split', spans, run['tick'], batch_row['budget'], faults)
    merged_span = [(spans[0][0], spans[-1][1])]
    if len(spans) == 1:
        strategies = [split]
    else:
        merged = _strategy(drive, batch_row['reel'], 'merged', merged_span, run['tick'],
                           batch_row['budget'], faults)
        strategies = [split, merged]
    feasible = [row for row in strategies if row['feasible']]
    selected = min(feasible, key=lambda row: row['plan']['until']) if feasible else None
    infeasible = None
    if selected is None:
        if split['physical_read'] > batch_row['budget']:
            infeasible = {'code': 'read_budget', 'message': '物理读预算不足',
                          'required': split['physical_read'], 'budget': batch_row['budget']}
        else:
            infeasible = {'code': 'media', 'message': '可行读法都会跨越已知坏段'}
    requested = sum(entry['end'] - entry['start'] for entry in survivors)
    return {'revision': run['revision'], 'batch': batch_row['id'], 'reel': batch_row['reel'],
            'drive': batch_row['drive'], 'budget': batch_row['budget'],
            'requested_bytes': requested, 'staging_bytes': requested, 'blocked': blocked,
            'strategies': strategies, 'selected': selected, 'infeasible': infeasible}


def plan(db, run, batch):
    row = _batch(db, run['id'], batch)
    if row['state'] != 'queued':
        raise Rejected('batch_state', '批量范围取回当前状态不允许预览计划', 409)
    return build_plan(db, run, row)


def cancel(db, run, batch):
    row = _batch(db, run['id'], batch)
    if row['state'] != 'queued':
        raise Rejected('batch_state', '只有待分派的批量取回可以撤回', 409)
    db.execute("UPDATE range_batches SET state='cancelled',finished=? WHERE run=? AND id=?",
               (run['tick'], run['id'], batch))
    note(db, run['id'], run['tick'], 'range_cancelled', batch=batch)


def release(db, run, batch):
    row = _batch(db, run['id'], batch)
    if row['state'] not in ('ready', 'failed'):
        raise Rejected('batch_state', '批量取回尚未完结，不能释放暂存', 409)
    db.execute("UPDATE range_batches SET state='released' WHERE run=? AND id=?", (run['id'], batch))
    db.execute('DELETE FROM staging WHERE run=? AND batch=?', (run['id'], batch))
    note(db, run['id'], run['tick'], 'range_released', batch=batch)


def download(db, run, batch, seq):
    _batch(db, run['id'], batch)
    entry = db.execute('SELECT * FROM batch_entries WHERE run=? AND batch=? AND seq=?',
                       (run['id'], batch, seq)).fetchone()
    if entry is None:
        raise Rejected('entry_missing', '未找到该范围条目', 404)
    if entry['state'] != 'ready':
        raise Rejected('entry_state', '该范围未通过校验，不能下载', 409)
    return entry['item'], entry['body']


def layout(db, run):
    rid = run['id']
    batches = db.execute('SELECT * FROM range_batches WHERE run=? ORDER BY id', (rid,)).fetchall()
    result = []
    for row in batches:
        record = dict(row)
        entries = []
        for entry in _entries(db, rid, row['id']):
            item = {'failure': json.loads(entry['failure']) if entry['failure'] else None,
                    'download_bytes': len(entry['body']) if entry['body'] is not None else None}
            entries.append({**{key: entry[key] for key in ('seq', 'item', 'start', 'end', 'state')}, **item})
        record['entries'] = entries
        result.append(record)
    return result
