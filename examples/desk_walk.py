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

    def api(self, path, data=None, status=200):
        return self.http(f'/reel/api{path}', data, status)

    def queue(self, item, **options):
        return self.at('/queue', dict(item=item, **options))['result']['recall']

    def offers(self, key):
        return self.at(f'/recalls/{key}/offers')

    def assign(self, key, drive):
        offer = self.offers(key)
        return self.at(f'/recalls/{key}/assign', dict(drive=drive, revision=offer['revision']))

    def state(self, key):
        return next(row for row in self.at()['recalls'] if row['id'] == key)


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


def _trial_config(desk):
    return desk.api('/sample/trial')


def _open_trial_run(desk):
    view = desk.api('/runs', _trial_config(desk), 201)
    desk.run = view['id']
    return view


def _trial(desk, recall, payload, status=200):
    return desk.at(f'/recalls/{recall}/trial', payload, status)


def trial(desk):
    _open_trial_run(desk)
    # 先制造一个在途副本 future-copy：2 刻完成后发布 8 字节，暂存初始即被占去一部分。
    running = desk.queue('future-copy')
    desk.assign(running, 'D1')

    candidate = desk.queue('slow-big')
    rush = desk.queue('rush-small', priority=1, deadline=5)
    same1 = desk.queue('same-reel-1', deadline=5)
    same2 = desk.queue('same-reel-2', deadline=5)
    sx = desk.queue('staging-x')
    sy = desk.queue('staging-y')
    sz = desk.queue('staging-z')
    late = desk.queue('late-item', deadline=11)
    loose = [desk.queue('loose-a', deadline=12), desk.queue('loose-b', deadline=12),
             desk.queue('loose-c', deadline=12)]

    # 场景 A：先到先做（先提交大件）会让急件失约；换一个顺序（急件先做）则赶上。
    fifo = _trial(desk, candidate, {'drive': 'D2', 'observe': 12,
                                    'protect': [rush], 'releases': []})
    assert fifo['verdict'] == 'infeasible'
    assert fifo['drive'] == 'D2'
    assert fifo['with_commit']['schedule'][0]['recall'] == candidate
    rush_conflict = next(row for row in fifo['with_commit']['conflicts'] if row['recall'] == rush)
    assert any(reason['code'] == 'deadline_miss' for reason in rush_conflict['reasons'])
    assert any(reason['code'] == 'reel_claimed' for reason in rush_conflict['reasons'])
    assert fifo['without_commit']['verdict'] == 'feasible'
    baseline_order = [step['recall'] for step in fifo['without_commit']['schedule']]
    assert baseline_order == [rush]
    assert all(step['until'] <= (step['deadline'] or 10**18)
               for step in fifo['without_commit']['schedule'])

    # 场景 B-2：逐个检查都有办法，合在一起会抢同一卷。
    reel_conflict = _trial(desk, sx, {'observe': 8, 'protect': [same1, same2], 'releases': []})
    assert reel_conflict['verdict'] == 'infeasible'
    rows = {row['recall']: row for row in reel_conflict['with_commit']['conflicts']}
    assert set(rows) == {same1, same2}
    assert all(row['solo_until'] is not None and row['solo_until'] <= row['deadline']
               for row in rows.values())
    assert all(any(reason['code'] == 'reel_claimed' for reason in row['reasons'])
               for row in rows.values())

    # 场景 B-1：逐个检查都有办法，合在一起会把暂存占满。
    space_conflict = _trial(desk, sy, {'observe': 8, 'protect': [sx, sz], 'releases': []})
    assert space_conflict['verdict'] == 'infeasible'
    space_rows = {row['recall']: row for row in space_conflict['with_commit']['conflicts']}
    assert all(any(reason['code'] == 'staging_full' for reason in row['reasons'])
               for row in space_rows.values())
    assert all(row['solo_until'] is not None for row in space_rows.values())

    # 只把明确列出的释放计入容量：同组任务在释放后出现共同可行计划，未列释放仍冲突。
    freed = _trial(desk, sy, {'observe': 11, 'protect': [sx, sz],
                              'releases': [{'recall': running, 'tick': 3}]})
    assert freed['verdict'] == 'feasible'
    assert len(freed['with_commit']['schedule']) == 3
    assert all(step['until'] <= 11 for step in freed['with_commit']['schedule'])
    no_release = _trial(desk, sy, {'observe': 11, 'protect': [sx, sz], 'releases': []})
    assert no_release['verdict'] == 'infeasible'

    # 场景 C：释放恰在分派刻可行，晚一刻则越过观察窗（候选页据此讲清结果翻转）。
    on_time = _trial(desk, late, {'drive': 'D2', 'observe': 11, 'protect': [],
                                  'releases': [{'recall': running, 'tick': 3}]})
    assert on_time['verdict'] == 'feasible'
    assert on_time['with_commit']['schedule'][0]['begin'] == 3
    assert on_time['with_commit']['schedule'][0]['until'] == 11
    one_late = _trial(desk, late, {'drive': 'D2', 'observe': 11, 'protect': [],
                                   'releases': [{'recall': running, 'tick': 4}]})
    assert one_late['verdict'] == 'infeasible'
    assert any(reason['code'] in ('beyond_observe', 'staging_full')
               for reason in one_late['with_commit']['conflicts'][0]['reasons'])
    assert one_late['releases'][0]['status'] == 'publishing'
    assert one_late['releases'][0]['publish_at'] == 2

    # 释放校验：时刻早于在途副本发布刻被拒；非持有副本不能列入计划。
    bad_timing = _trial(desk, late, {'observe': 11, 'protect': [],
                                     'releases': [{'recall': running, 'tick': 1}]}, 400)
    assert bad_timing['code'] == 'number'
    bad_copy = _trial(desk, late, {'observe': 11, 'protect': [],
                                   'releases': [{'recall': rush, 'tick': 3}]}, 409)
    assert bad_copy['code'] == 'release_copy'

    # 预算只给极少节点时允许返回未判定：宽松目标刻下需要展开较多排列，
    # 一个节点即耗尽预算，顶层返回 undecided，值班员仍可按现有方式人工分派。
    tiny = _trial(desk, candidate,
                  {'drive': 'D2', 'observe': 12, 'protect': loose,
                   'releases': [{'recall': running, 'tick': 3}], 'budget': 1})
    assert tiny['verdict'] == 'undecided'
    assert tiny['budget']['exhausted'] is True
    assert tiny['with_commit']['exhausted'] is True
    assert tiny['without_commit']['exhausted'] is True
    assert set(row['verdict'] for row in (tiny['with_commit'], tiny['without_commit'])) <= {
        'feasible', 'infeasible', 'undecided'}

    # 从过时预览进入提交：写事务仍按当前状态重算并拒绝陈旧修订。
    offer = desk.offers(candidate)
    desk.at('/tick', {'ticks': 1})
    stale = desk.at(f'/recalls/{candidate}/assign',
                    {'drive': 'D2', 'revision': offer['revision']}, 409)
    assert stale['code'] == 'stale_offer'
    # 试排是只读操作：不改变 revision、暂存与队列状态，并按当前时刻重新核对。
    fresh = _trial(desk, candidate, {'drive': 'D2', 'observe': 12,
                                     'protect': [rush], 'releases': []})
    assert fresh['revision'] == offer['revision'] + 1
    assert fresh['tick'] == 1
    assert desk.at()['staging']['reserved'] == 8
    assert desk.state(candidate)['state'] == 'queued'


WALKS = {fn.__name__:fn for fn in (workspace,intake,queue,offer,assign,settle,faults,download,
                                   withdraw,cartridge,budget,recovery,trial)}


def main():
    parser = argparse.ArgumentParser(description='通过真实 HTTP 接口逐段演练卷渡')
    parser.add_argument('workflow', choices=[*WALKS,'all'])
    key = parser.parse_args().workflow
    for name in WALKS if key == 'all' else [key]:
        with TemporaryDirectory(prefix='reel-walk-') as tmp:
            database = Path(tmp) / 'desk.sqlite3'
            if name == 'recovery':
                recovery(database)
            else:
                with service(database) as url:
                    desk = Desk(url)
                    desk.open()
                    WALKS[name](desk)
            print(f'{name}：演练通过')


if __name__ == '__main__':
    main()
