from ..errors import Rejected
from ..journal import note
from ..inspection import service as inspections
from . import drives, reels


def change(db, run, reel, isolated):
    row = reels.get(db, run['id'], reel)
    target = 'isolated' if isolated else 'available'
    if row['stock'] == target:
        raise Rejected('same_stock', '卷已经处于该状态', 409)
    if drives.occupants(db, run['id'], reel):
        raise Rejected('reel_claimed', '卷仍被驱动持有，卸卷完成后才能隔离', 409)
    if not isolated and inspections.pending_on_reel(db, run['id'], reel):
        raise Rejected('inspection_pending', '该卷有未执行的巡检，先开始或撤回', 409)
    if not isolated:
        gate = inspections.shelving(db, run['id'], reel)
        if gate['gated']:
            raise Rejected('inspection_gate', '巡检仍有必查区间未完整核验，不能归架', 409)
    db.execute('UPDATE reels SET stock=? WHERE run=? AND id=?', (target, run['id'], reel))
    note(db, run['id'], run['tick'], target, reel=reel)
