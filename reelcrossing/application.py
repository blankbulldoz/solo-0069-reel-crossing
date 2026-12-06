from . import projection
from .errors import Rejected
from .fields import number, obj
from .library import intake, stock
from .recall import batch_exec, batches, clock, execution, offers, requests, staging
from .store import run_row


class Workbench:
    def __init__(self, store):
        self.store = store

    def runs(self):
        with self.store.transaction() as db:
            return projection.index(db)

    def open(self, data):
        with self.store.transaction(write=True) as db:
            rid = intake.open_run(db, data)
            return projection.workspace(db, run_row(db, rid))

    def view(self, rid):
        with self.store.transaction() as db:
            return projection.workspace(db, run_row(db, rid))

    def offers(self, rid, recall):
        with self.store.transaction() as db:
            return offers.candidates(db, run_row(db, rid), recall)

    def batch_plan(self, rid, batch):
        with self.store.transaction() as db:
            return batches.plan(db, run_row(db, rid), batch)

    def download(self, rid, recall):
        with self.store.transaction() as db:
            run_row(db, rid)
            return staging.download(db, rid, recall)

    def download_range(self, rid, batch, seq):
        with self.store.transaction() as db:
            run_row(db, rid)
            return batches.download(db, run_row(db, rid), batch, seq)

    def command(self, rid, action, data, key=None):
        data = obj(data, '操作参数')
        with self.store.transaction(write=True) as db:
            run = run_row(db, rid)
            action_result = apply(db, run, action, data, key)
            db.execute('UPDATE runs SET revision=revision+1 WHERE id=?', (rid,))
            return {'result': action_result, 'workspace': projection.workspace(db, run_row(db, rid))}


def apply(db, run, action, data, key):
    if action == 'queue':
        return {'recall': requests.enqueue(db, run, data)}
    if action == 'ranges':
        return {'batch': batches.open_batch(db, run, data)}
    if action == 'tick':
        return clock.advance(db, run, data.get('ticks'))
    if action == 'assign':
        revision = number(data.get('revision'), '候选修订', 0, 2**63 - 1)
        if revision != run['revision']:
            raise Rejected('stale_offer', '演练已变化，请重新预览候选', 409)
        return execution.assign(db, run, key, data.get('drive'))
    if action == 'range_assign':
        revision = number(data.get('revision'), '候选修订', 0, 2**63 - 1)
        if revision != run['revision']:
            raise Rejected('stale_offer', '演练已变化，请重新预览计划', 409)
        return batch_exec.assign(db, run, key)
    if action == 'cancel':
        return requests.close(db, run, key, 'queued', 'cancelled')
    if action == 'range_cancel':
        return batches.cancel(db, run, key)
    if action == 'release':
        return staging.release(db, run, key)
    if action == 'range_release':
        return batches.release(db, run, key)
    if action == 'eject':
        return {'until': execution.eject(db, run, key)}
    if action in ('isolate', 'return'):
        return stock.change(db, run, key, action == 'isolate')
    raise Rejected('action', '未找到该操作', 404)
