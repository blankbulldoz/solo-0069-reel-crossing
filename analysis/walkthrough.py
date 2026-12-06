"""Walk the five comparison scenarios through the real workbench.

Two independent instances are opened from the same manifest, one per order.
Each instance is advanced through its own mount/head state before the second
recall is offered, so the candidate cost starts from the actual reel and head.
Nothing is written back to the project; each run uses its own temporary SQLite
database.

Run: python3 -I analysis/walkthrough.py > analysis/walkthrough.json
"""
import copy
import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reelcrossing.application import Workbench              # noqa: E402
from reelcrossing.demo import manifest                     # noqa: E402
from reelcrossing.store import Store                       # noqa: E402


class Instance:
    def __init__(self, cfg, database):
        self.wb = Workbench(Store(database))
        self.run = self.wb.open(cfg)['id']

    def cmd(self, action, data=None, key=None):
        return self.wb.command(self.run, action, data or {}, key)['result']

    def view(self):
        return self.wb.view(self.run)

    def queue(self, item):
        return self.cmd('queue', {'item': item})['recall']

    def offers(self, recall):
        return self.wb.offers(self.run, recall)

    def assign(self, recall, drive):
        offer = self.offers(recall)
        return self.cmd('assign', {'drive': drive, 'revision': offer['revision']}, recall)

    def tick(self):
        return self.cmd('tick', {})

    def state(self, recall):
        return next(row for row in self.view()['recalls'] if row['id'] == recall)

    def release(self, recall):
        if self.state(recall)['state'] == 'ready':
            self.cmd('release', {}, recall)

    def drive(self, drive):
        return next(row for row in self.view()['drives'] if row['id'] == drive)


def play(cfg, first, second, anchor=None, drive='D1', hold=None):
    """Open one instance, build the anchor/first state, then offer the second recall.

    `hold` assigns one long recall to D2 and never advances past it, so D2 is
    genuinely busy at decision time; this is the only regime where the order of
    two cross-reel recalls matters, because otherwise they are dispatched in
    parallel to different drives.
    """
    with tempfile.TemporaryDirectory(prefix='reel-analysis-') as tmp:
        inst = Instance(copy.deepcopy(cfg), Path(tmp) / 'desk.sqlite3')
        result = {'order': [first, second], 'anchor': anchor, 'drive': drive}
        if hold:
            key = inst.queue(hold)
            result['hold'] = {'item': hold, 'plan': inst.assign(key, 'D2')}
        if anchor:
            key = inst.queue(anchor)
            result['anchor_plan'] = inst.assign(key, drive)
            inst.tick()
            result['anchor_end'] = {'drive': inst.drive(drive)['id'],
                                    'reel': inst.drive(drive)['reel'],
                                    'head': inst.drive(drive)['head']}
            inst.release(key)
        key = inst.queue(first)
        result['first_plan'] = inst.assign(key, drive)
        inst.tick()
        result['first_end'] = {'reel': inst.drive(drive)['reel'],
                               'head': inst.drive(drive)['head'],
                               'tick': inst.view()['tick']}
        result['hold_running'] = ({'drive': inst.drive('D2')['id'],
                                   'state': inst.drive('D2')['state']}
                                  if hold else None)
        inst.release(key)
        key = inst.queue(second)
        offer = inst.offers(key)
        result['offer_tick'] = inst.view()['tick']
        result['candidates'] = [{'drive': row['drive'], 'blocked': row['blocked'],
                                'cost': row['plan']['cost'], 'from_head': row['plan']['from_head'],
                                'until': row['plan']['until']} for row in offer['candidates']]
        result['second_item'] = second
        return result


def variant(base, **changes):
    cfg = copy.deepcopy(base)
    cfg.update(changes)
    return cfg


def main():
    base = manifest()
    one_drive = variant(base, drives=[d for d in base['drives'] if d['id'] == 'D1'])
    # A long recall held on D2 keeps the second drive out of the decision; the
    # extra reel exists only to make that hold long enough to outlive both orders.
    busy_cfg = variant(base, staging_bytes=8192)
    busy_cfg['reels'].append({'id': 'RC-90',
                              'image_hex': (bytes(range(256)) * 16).hex()})
    busy_cfg['items'].append({'id': 'hold-x', 'reel': 'RC-90', 'start': 0, 'size': 4000})

    out = {}
    out['S1_a_then_b'] = play(base, 'ridge-a', 'ridge-b')
    out['S1_b_then_a'] = play(base, 'ridge-b', 'ridge-a')
    out['S2_a_then_b'] = play(base, 'ridge-a', 'ridge-b', anchor='track-d')
    out['S2_b_then_a'] = play(base, 'ridge-b', 'ridge-a', anchor='track-d')
    out['S3_a_then_b'] = play(base, 'ridge-a', 'track-d', anchor='track-e')
    out['S3_b_then_a'] = play(base, 'track-d', 'ridge-a', anchor='track-e')
    # cross-reel with both drives free: parallel dispatch is available
    out['S5_two_drive_a_then_b'] = play(base, 'ridge-a', 'shore-f')
    out['S5_two_drive_b_then_a'] = play(base, 'shore-f', 'ridge-a')
    # cross-reel with D2 genuinely occupied, plus one-drive controls
    out['S4_d2_held_a_then_b'] = play(busy_cfg, 'ridge-a', 'shore-f',
                                      anchor='ridge-b', hold='hold-x')
    out['S4_d2_held_b_then_a'] = play(busy_cfg, 'shore-f', 'ridge-a',
                                      anchor='ridge-b', hold='hold-x')
    out['S4_one_drive_a_then_b'] = play(one_drive, 'ridge-a', 'shore-f', anchor='ridge-b')
    out['S4_one_drive_b_then_a'] = play(one_drive, 'shore-f', 'ridge-a', anchor='ridge-b')
    out['S5_one_drive_a_then_b'] = play(one_drive, 'ridge-a', 'shore-f')
    out['S5_one_drive_b_then_a'] = play(one_drive, 'shore-f', 'ridge-a')
    json.dump(out, sys.stdout, ensure_ascii=False, indent=1)
    sys.stdout.write('\n')


if __name__ == '__main__':
    main()
