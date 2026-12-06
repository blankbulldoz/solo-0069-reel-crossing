"""Run one bounded walk through the public, loopback HTTP workbench."""
import argparse
from contextlib import contextmanager
import copy
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


@contextmanager
def service(database):
    process = subprocess.Popen([sys.executable, '-m', 'reelcrossing', '--port', '0', '--database', str(database)],
                               cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        line = process.stdout.readline().strip()
        if not line.startswith('卷渡 http://127.0.0.1:'):
            raise RuntimeError('工作台未能启动')
        yield line.split(' ', 1)[1].removesuffix('/reel/')
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        process.stdout.close()


class Desk:
    def __init__(self, url, run=None):
        self.url = url
        self.run = run

    def http(self, path, data=None, status=200):
        request = Request(self.url + path) if data is None else Request(self.url + path,
            data=json.dumps(data).encode(), headers={'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=5) as result:
                assert result.status == status, (result.status, status)
                payload = result.read()
                return json.loads(payload) if result.headers.get_content_type() == 'application/json' else payload
        except HTTPError as error:
            assert error.code == status, (error.code, status, error.read())
            return json.load(error)

    def sample(self):
        return self.http('/reel/api/sample')

    def open(self, config=None):
        view = self.http('/reel/api/runs', self.sample() if config is None else config, 201)
        self.run = view['id']
        return view

    def at(self, path='', data=None, status=200):
        return self.http(f'/reel/api/runs/{self.run}{path}', data, status)

    def queue(self, item, **options):
        return self.at('/queue', dict(item=item, **options))['result']['recall']

    def offers(self, key):
        return self.at(f'/recalls/{key}/offers')

    def assign(self, key, drive):
        offer = self.offers(key)
        return self.at(f'/recalls/{key}/assign', dict(drive=drive, revision=offer['revision']))

    def state(self, key):
        return next(row for row in self.at()['recalls'] if row['id'] == key)

    def ranges(self, payload):
        return self.at('/ranges', payload)['result']['batch']

    def range_plan(self, batch):
        return self.at(f'/range-batches/{batch}/plan')

    def range_assign(self, batch):
        offer = self.range_plan(batch)
        return self.at(f'/range-batches/{batch}/assign', {'revision': offer['revision']})

    def range_view(self, batch):
        return next(row for row in self.at()['range_batches'] if row['id'] == batch)

    def range_bytes(self, batch, seq, status=200):
        return self.at(f'/range-batches/{batch}/entries/{seq}/bytes', status=status)

    def settle(self):
        response = self.at('/tick', {})
        return response['result']


def workspace(desk):
    assert b'<html lang="zh-CN">' in desk.http('/reel/')
    assert b'candidatePanel' in desk.http('/reel/static/desk.js')
    assert desk.http('/reel/api/runs')[0]['id'] == desk.run
    assert desk.at()['items'][0]['id'] == 'ridge-a'
    desk.http('/reel/api/runs/' + '0'*32, status=404)


def intake(desk):
    config = desk.sample()
    bad = copy.deepcopy(config)
    bad['items'][1]['start'] -= 1
    assert desk.http('/reel/api/runs', bad, 400)['code'] == 'overlap'
    assert len(desk.http('/reel/api/runs')) == 1
    config['title'] = '低温卷库'
    view = desk.open(config)
    assert view['title'] == '低温卷库' and view['reels'][0]['faults'] == [[44,46],[88,90]]


def queue(desk):
    first = desk.queue('ridge-a', priority=3)
    second = desk.queue('ridge-b', priority=1, deadline=6)
    assert [x['id'] for x in desk.at()['recalls']] == [second, first]
    assert desk.at('/queue', {'item':'ridge-a'}, 409)['code'] == 'duplicate_recall'
    assert desk.at('/queue', {'item':'missing'}, 404)['code'] == 'item_missing'


def offer(desk):
    one = desk.queue('ridge-b', deadline=3)
    offered = desk.offers(one)
    assert offered['candidates'][0]['drive'] == 'D2'
    assert offered['candidates'][0]['plan']['cost'] == {'unload':0,'load':2,'seek':3,'read':1}
    assert offered['candidates'][0]['late']
    pack = desk.queue('field-h')
    assert desk.at(f'/recalls/{one}/assign', {'drive':'D2','revision':offered['revision']},409)['code']=='stale_offer'
    assert desk.state(pack)['state'] == 'queued'


def assign(desk):
    small = desk.queue('ridge-a')
    other = desk.queue('ridge-b')
    desk.assign(small,'D1')
    assert desk.at()['staging']['reserved'] == 12
    alternate = next(x for x in desk.offers(other)['candidates'] if x['drive'] == 'D2')
    assert alternate['blocked'] == ['reel_claimed']
    assert desk.at(f'/recalls/{small}/cancel', {}, 409)['code'] == 'recall_state'


def settle(desk):
    first = desk.queue('ridge-a')
    second = desk.queue('shore-f')
    assert desk.assign(first, 'D1')['result']['until'] == 7
    assert desk.assign(second, 'D2')['result']['until'] == 5
    assert desk.at('/tick', {'ticks':4})['result'] == {'tick':4,'settled':0}
    assert desk.at('/tick', {})['result'] == {'tick':5,'settled':1}
    assert desk.state(second)['state'] == 'ready' and desk.state(first)['state'] == 'running'
    assert desk.at('/tick', {'ticks':6})['result'] == {'tick':11,'settled':1}
    assert desk.state(first)['finished'] == 7
    assert desk.at('/tick', {}, 409)['code'] == 'no_completion'


def faults(desk):
    bad = desk.queue('track-d')
    desk.assign(bad,'D1')
    desk.at('/tick', {})
    assert desk.state(bad)['failure'] == {'code':'unreadable','offset':44}
    assert desk.at()['drives'][0]['head'] == 52
    assert desk.at()['staging']['free'] == 30
    desk.at(f'/recalls/{bad}/bytes', status=409)
    config = desk.sample()
    config['items'][0]['sha256'] = '0'*64
    desk.open(config)
    wrong = desk.queue('ridge-a')
    desk.assign(wrong,'D1')
    desk.at('/tick', {})
    assert desk.state(wrong)['failure'] == {'code':'digest_mismatch'}


def download(desk):
    key = desk.queue('ridge-a')
    desk.assign(key,'D1')
    desk.at(f'/recalls/{key}/bytes', status=409)
    desk.at('/tick', {})
    assert desk.at(f'/recalls/{key}/bytes') == bytes(range(8,20))
    assert desk.at()['staging'] == {'ready':12,'reserved':0,'free':18,'capacity':30}
    desk.at(f'/recalls/{key}/release', {})
    assert desk.at()['staging']['free'] == 30
    desk.at(f'/recalls/{key}/bytes', status=409)
    assert desk.queue('ridge-a') != key


def withdraw(desk):
    key = desk.queue('ridge-a')
    desk.at(f'/recalls/{key}/cancel', {})
    assert desk.state(key)['state'] == 'cancelled'
    assert desk.at(f'/recalls/{key}/offers', status=409)['code'] == 'recall_state'
    assert desk.queue('ridge-a') != key


def cartridge(desk):
    key = desk.queue('ridge-a')
    desk.assign(key,'D2')
    assert desk.at('/reels/RC-71/isolate', {}, 409)['code'] == 'reel_claimed'
    desk.at('/tick', {})
    desk.at('/drives/D2/eject', {})
    desk.at('/reels/RC-71/isolate', {}, 409)
    desk.at('/tick', {})
    desk.at('/reels/RC-71/isolate', {})
    another = desk.queue('ridge-b')
    assert all('reel_isolated' in x['blocked'] for x in desk.offers(another)['candidates'])
    desk.at('/reels/RC-71/return', {})
    assert not desk.offers(another)['candidates'][0]['blocked']
    assert desk.at(f'/recalls/{key}/bytes') == bytes(range(8,20))


def budget(desk):
    a = desk.queue('ridge-a')
    b = desk.queue('shore-f')
    c = desk.queue('field-h')
    desk.assign(a,'D1')
    desk.assign(b,'D2')
    assert all('staging_full' in row['blocked'] for row in desk.offers(c)['candidates'])
    desk.at('/tick', {'ticks':7})
    assert desk.at()['staging']['ready'] == 30
    assert all('staging_full' in row['blocked'] for row in desk.offers(c)['candidates'])
    desk.at(f'/recalls/{a}/release', {})
    assert not desk.offers(c)['candidates'][0]['blocked']


def range_intake(desk):
    from reelcrossing.demo import range_manifest
    desk.open(range_manifest())
    item = next(row for row in desk.at()['items'] if row['id'] == 'head-a')
    assert [block['start'] for block in item['blocks']] == list(range(0, 40, 4))
    # 非块边界的范围拒绝
    bad = desk.at('/ranges', {'reel': 'RC-71', 'drive': 'D1', 'read_budget': 64,
                              'ranges': [{'item': 'head-a', 'start': 0, 'end': 3}]}, 400)
    assert bad['code'] == 'block_alignment'
    # 无外部块的对象只接受整块
    assert desk.at('/ranges', {'reel': 'RC-71', 'drive': 'D1', 'read_budget': 64,
                               'ranges': [{'item': 'plain-f', 'start': 0, 'end': 4}]}, 400)['code'] == 'block_alignment'
    # 一批必须同卷：清单卷标与对象所在卷不一致时拒绝
    other = desk.http('/reel/api/runs', desk.sample(), 201)['id']
    cross = desk.http(f'/reel/api/runs/{other}/ranges',
                      {'reel': 'RC-71', 'drive': 'D1', 'read_budget': 64,
                       'ranges': [{'item': 'shore-f', 'start': 0, 'end': 18}]}, 400)
    assert cross['code'] == 'range_reel'
    # 块布局必须恰好覆盖对象
    broken = range_manifest()
    broken['items'][0]['blocks'] = broken['items'][0]['blocks'][:-1]
    before = len(desk.http('/reel/api/runs'))
    assert desk.http('/reel/api/runs', broken, 400)['code'] == 'block_layout'
    assert len(desk.http('/reel/api/runs')) == before


def range_windows(desk):
    """同一请求在两档读预算下分别选出分窗与合窗，且两者交付相同字节。

    两档预算各开一个独立演练，使驱动都从当前带头起点 0（冷启）出发，
    对照分窗/合窗的物理读量、完成刻、暂存与下载字节。
    """
    from reelcrossing.demo import range_manifest
    ranges = [
        {'item': 'head-a', 'start': 4, 'end': 12},
        {'item': 'head-a', 'start': 8, 'end': 16},
        {'item': 'head-a', 'start': 28, 'end': 36},
    ]
    expected = [bytes(range(4, 12)), bytes(range(8, 16)), bytes(range(28, 36))]

    def run_once(budget):
        desk.open(range_manifest())
        batch = desk.ranges({'reel': 'RC-71', 'drive': 'D1', 'read_budget': budget, 'ranges': ranges})
        plan = desk.range_plan(batch)
        by_kind = {row['kind']: row for row in plan['strategies']}
        return batch, plan, by_kind

    low_batch, low_plan, low_kind = run_once(20)
    assert low_kind['split']['feasible'] and low_kind['split']['physical_read'] == 20
    assert not low_kind['merged']['feasible'] and low_kind['merged']['physical_read'] == 32
    assert low_plan['selected']['kind'] == 'split'
    split_until = low_plan['selected']['plan']['until']
    result = desk.range_assign(low_batch)['result']
    assert result['physical_read'] == 20 and result['plan']['until'] == split_until
    assert desk.settle()['tick'] == split_until
    assert desk.range_view(low_batch)['state'] == 'ready'
    # 暂存按请求字节预留（重叠部分共读但各自保留下载件）；物理读量仍为 20
    assert desk.at()['staging']['ready'] == 24
    for seq, want in enumerate(expected):
        assert desk.range_bytes(low_batch, seq) == want
    # 读过的间隙字节（16..28）不进入任何下载件
    joined = b''.join(desk.range_bytes(low_batch, seq) for seq in range(3))
    assert bytes(range(16, 28)) not in joined and len(joined) == 24
    desk.at(f'/range-batches/{low_batch}/release', {})
    assert desk.at()['staging']['free'] == 80

    high_batch, high_plan, high_kind = run_once(32)
    assert high_kind['merged']['feasible']
    assert high_plan['selected']['kind'] == 'merged'
    merged = high_plan['selected']
    assert merged['physical_read'] == 32 and merged['plan']['until'] < split_until
    desk.range_assign(high_batch)
    assert desk.settle()['tick'] == merged['plan']['until']
    for seq, want in enumerate(expected):
        assert desk.range_bytes(high_batch, seq) == want
    assert desk.range_view(high_batch)['state'] == 'ready'
    # 合窗读入的间隙字节同样不进入下载件
    assert sum(len(desk.range_bytes(high_batch, seq)) for seq in range(3)) == 24


def range_faults(desk):
    """共享校验块共读、坏段相邻：合窗跨坏段不可行，分窗继续可核验。"""
    from reelcrossing.demo import range_manifest
    desk.open(range_manifest())
    image = bytes(range(96))
    # 条目 0、1 共享块 [8,12)、[12,16)；条目 2 紧邻坏段 [44,46) 左侧，
    # 条目 3 的范围自身跨越坏段，应在计划中列明失败而不拖累其余项；
    # 条目 4 紧邻坏段右侧，使合窗必须越过坏段，分窗则两侧都不碰坏段。
    batch = desk.ranges({'reel': 'RC-71', 'drive': 'D1', 'read_budget': 64, 'ranges': [
        {'item': 'head-a', 'start': 8, 'end': 16},
        {'item': 'head-a', 'start': 12, 'end': 20},
        {'item': 'cross-e', 'start': 0, 'end': 4},
        {'item': 'cross-e', 'start': 4, 'end': 8},
        {'item': 'tail-g', 'start': 0, 'end': 10},
    ]})
    plan = desk.range_plan(batch)
    assert [row['seq'] for row in plan['blocked']] == [3]
    assert plan['blocked'][0]['failure'] == {'code': 'unreadable', 'offset': 44}
    by_kind = {row['kind']: row for row in plan['strategies']}
    assert by_kind['split']['feasible'] and by_kind['split']['physical_read'] == 26
    assert not by_kind['merged']['feasible'] and by_kind['merged']['crosses_fault']
    assert by_kind['merged']['faults'] == [[44, 46]]
    assert plan['selected']['kind'] == 'split'
    desk.range_assign(batch)
    desk.settle()
    view = desk.range_view(batch)
    states = {row['seq']: row['state'] for row in view['entries']}
    assert states == {0: 'ready', 1: 'ready', 2: 'ready', 3: 'blocked', 4: 'ready'}
    assert desk.range_bytes(batch, 0) == image[8:16]
    assert desk.range_bytes(batch, 1) == image[12:20]
    assert desk.range_bytes(batch, 2) == image[40:44]
    assert desk.range_bytes(batch, 4) == image[52:62]
    desk.range_bytes(batch, 3, status=409)
    # 暂存按四个可核验请求的字节合计（8+8+4+10），共享块共读不重复物理读取
    assert desk.at()['staging']['ready'] == 30
    head_after = desk.at()['drives'][0]
    assert head_after['reel'] == 'RC-71' and head_after['head'] == 62


def range_checksum(desk):
    """外部摘要与映像分歧时，只阻止涉及该块的条目下载。"""
    from reelcrossing.demo import range_manifest
    desk.open(range_manifest(tamper_block=12))
    batch = desk.ranges({'reel': 'RC-71', 'drive': 'D1', 'read_budget': 64, 'ranges': [
        {'item': 'head-a', 'start': 8, 'end': 16},
        {'item': 'head-a', 'start': 0, 'end': 8},
        {'item': 'head-a', 'start': 20, 'end': 28},
    ]})
    plan = desk.range_plan(batch)
    assert plan['infeasible'] is None
    desk.range_assign(batch)
    desk.settle()
    view = desk.range_view(batch)
    states = {row['seq']: row for row in view['entries']}
    assert states[0]['state'] == 'failed' and states[0]['failure']['code'] == 'digest_mismatch'
    assert states[1]['state'] == 'ready' and states[2]['state'] == 'ready'
    desk.range_bytes(batch, 0, status=409)
    assert desk.range_bytes(batch, 1) == bytes(range(0, 8))
    assert desk.range_bytes(batch, 2) == bytes(range(20, 28))
    # 失败条目不占暂存，其余两个 8 字节请求仍保留
    assert desk.at()['staging']['ready'] == 16
    desk.at(f'/range-batches/{batch}/cancel', {}, 409)
    desk.at(f'/range-batches/{batch}/release', {})
    assert desk.at()['staging']['free'] == 80


def range_budget(desk):
    """无可行计划时区分读预算不足与介质条件不满足。"""
    from reelcrossing.demo import range_manifest
    desk.open(range_manifest())
    short = desk.ranges({'reel': 'RC-71', 'drive': 'D1', 'read_budget': 4,
                         'ranges': [{'item': 'tail-g', 'start': 0, 'end': 20}]})
    plan = desk.range_plan(short)
    assert plan['selected'] is None
    assert plan['infeasible']['code'] == 'read_budget'
    assert plan['infeasible']['required'] == 20
    desk.at(f'/range-batches/{short}/assign', {'revision': plan['revision']}, 409)
    media = desk.ranges({'reel': 'RC-71', 'drive': 'D1', 'read_budget': 64,
                         'ranges': [{'item': 'cross-e', 'start': 0, 'end': 12}]})
    plan = desk.range_plan(media)
    assert plan['selected'] is None and plan['infeasible']['code'] == 'media'
    assert plan['blocked'][0]['failure']['offset'] == 44
    # 待分派批次可以撤回，撤回后驱动与暂存均无变化
    desk.at(f'/range-batches/{media}/cancel', {})
    assert desk.range_view(media)['state'] == 'cancelled'
    assert desk.at()['staging']['free'] == 80


def range_recovery(database):
    from reelcrossing.demo import range_manifest
    with service(database) as url:
        desk = Desk(url)
        desk.open(range_manifest())
        batch = desk.ranges({'reel': 'RC-71', 'drive': 'D1', 'read_budget': 64, 'ranges': [
            {'item': 'head-a', 'start': 4, 'end': 12},
            {'item': 'tail-g', 'start': 0, 'end': 10}]})
        plan = desk.range_plan(batch)
        desk.at(f'/range-batches/{batch}/assign', {'revision': plan['revision']})
        assert desk.at()['staging']['reserved'] == 18
        run = desk.run
    with service(database) as url:
        desk = Desk(url, run)
        assert desk.at()['staging']['reserved'] == 18
        assert desk.range_view(batch)['state'] == 'running'
        desk.at('/tick', {})
        assert desk.range_bytes(batch, 0) == bytes(range(4, 12))
        assert desk.range_bytes(batch, 1) == bytes(range(52, 62))
        assert [x['kind'] for x in desk.at()['journal']][:3] == [
            'clock', 'range_ready', 'range_dispatched']


def recovery(database):
    with service(database) as url:
        desk = Desk(url)
        desk.open()
        key = desk.queue('ridge-a')
        desk.assign(key,'D1')
        run = desk.run
    with service(database) as url:
        desk = Desk(url, run)
        assert desk.at()['staging']['reserved'] == 12
        desk.at(f'/recalls/{key}/bytes', status=409)
        desk.at('/tick', {})
        assert desk.at(f'/recalls/{key}/bytes') == bytes(range(8,20))
        assert [x['kind'] for x in desk.at()['journal']][:3] == ['clock','ready','dispatched']


WALKS = {fn.__name__: fn for fn in (
    workspace, intake, queue, offer, assign, settle, faults, download, withdraw, cartridge, budget,
    range_intake, range_windows, range_faults, range_checksum, range_budget, range_recovery, recovery)}


def main():
    parser = argparse.ArgumentParser(description='通过真实 HTTP 接口逐段演练卷渡')
    parser.add_argument('workflow', choices=[*WALKS,'all'])
    key = parser.parse_args().workflow
    for name in WALKS if key == 'all' else [key]:
        with TemporaryDirectory(prefix='reel-walk-') as tmp:
            database = Path(tmp) / 'desk.sqlite3'
            if name in ('recovery', 'range_recovery'):
                WALKS[name](database)
            else:
                with service(database) as url:
                    desk = Desk(url)
                    desk.open()
                    WALKS[name](desk)
            print(f'{name}：演练通过')


if __name__ == '__main__':
    main()
