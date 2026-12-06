from ..errors import Rejected
from ..fields import label_id, number, obj


RATES = {'load': '装卷耗时', 'unload': '卸卷耗时', 'forward': '快进速率',
         'reverse': '倒带速率', 'read_rate': '读取速率'}


def parse(value):
    data = obj(value, '驱动')
    return {'id': label_id(data.get('id'), '驱动编号'),
            **{key: number(data.get(key), label, 1, 4096) for key, label in RATES.items()}}


def get(db, run, drive):
    row = db.execute('SELECT * FROM drives WHERE run=? AND id=?', (run, drive)).fetchone()
    if row is None:
        raise Rejected('drive_missing', '未找到驱动', 404)
    return row


def occupants(db, run, reel):
    mounted = db.execute('SELECT id FROM drives WHERE run=? AND reel=?', (run, reel)).fetchone()
    arriving = db.execute('SELECT drive FROM tasks WHERE run=? AND target=?', (run, reel)).fetchone()
    arm_claim = db.execute('SELECT drive FROM arm_moves WHERE run=? AND reel=? AND status<>?',
                           (run, reel, 'done')).fetchone()
    return {row[0] for row in (mounted, arriving, arm_claim) if row is not None}


def layout(db, run):
    rows = db.execute('''SELECT d.id,d.reel,d.head,d.load,d.unload,d.forward,d.reverse,d.read_rate,
                         t.until,t.recall,t.target FROM drives d LEFT JOIN tasks t
                         ON t.run=d.run AND t.drive=d.id WHERE d.run=? ORDER BY d.id''', (run,))
    return [{**dict(row), 'state': 'occupied' if row['until'] is not None else ('parked' if row['reel'] else 'empty')}
            for row in rows]
