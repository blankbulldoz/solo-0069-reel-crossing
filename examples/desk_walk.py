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
    running_cancel = desk.at(f'/recalls/{small}/cancel', {})['result']
    assert running_cancel['point'] == 'read' and running_cancel['at_tick'] > desk.at()['tick']
    desk.at(f'/recalls/{small}/reclaim', {})
    assert desk.state(small)['state'] == 'running' and not desk.state(small).get('withdrawal')


def settle(desk):
    first = desk.queue('ridge-a')
    second = desk.queue('shore-f')
    assert desk.assign(first, 'D1')['result']['until'] == 7
    assert desk.assign(second, 'D2')['result']['until'] == 5
    assert desk.at('/tick', {'ticks':4})['result'] == {'tick':4,'settled':0,'withdrawn':0}
    assert desk.at('/tick', {})['result'] == {'tick':5,'settled':1,'withdrawn':0}
    assert desk.state(second)['state'] == 'ready' and desk.state(first)['state'] == 'running'
    assert desk.at('/tick', {'ticks':6})['result'] == {'tick':11,'settled':1,'withdrawn':0}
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


def swap_withdraw(desk):
    """已挂卷驱动换卷途中撤回：卸卷安全点生效，急件从空仓重新装目标卷起算。"""
    first = desk.queue('ridge-a')
    desk.assign(first, 'D2')
    desk.at('/tick', {})
    desk.at(f'/recalls/{first}/release', {})
    cold = desk.queue('shore-f')
    urgent = desk.queue('ridge-b')
    plan = desk.assign(cold, 'D2')['result']
    assert plan['cost']['unload'] == 3 and plan['phases'][0] == {'phase': 'unload', 'start': 5, 'end': 8}
    registered = desk.at(f'/recalls/{cold}/cancel', {'successor': urgent})['result']
    assert registered == {'point': 'unloaded', 'at_tick': 8, 'reel': 'RC-82', 'head': 0,
                          'successor': urgent, 'blocked': None}
    # 安全点之前撤回未生效，驱动仍持有旧卷
    desk.at('/tick', {'ticks': 2})
    assert desk.state(cold)['state'] == 'running'
    assert desk.at('/reels/RC-71/isolate', {}, 409)['code'] == 'reel_claimed'
    # 到达卸卷安全点：旧卷已归还、目标卷未挂载，接替随即分派
    desk.at('/tick', {'ticks': 1})
    view = desk.at()
    drive = next(row for row in view['drives'] if row['id'] == 'D2')
    assert drive['reel'] is None and drive['head'] == 0
    assert desk.state(cold)['state'] == 'cancelled' and desk.state(cold)['finished'] == 8
    assert desk.state(urgent)['state'] == 'running'
    assert view['staging'] == {'reserved': 8, 'ready': 0, 'free': 22, 'capacity': 30}
    desk.at(f'/recalls/{cold}/bytes', status=409)
    # 急件承诺刻从空仓重装 RC-71、带头 0 起算，不借用原任务刻 13 的完成头位
    urgent_until = next(row for row in view['drives'] if row['id'] == 'D2')['until']
    assert urgent_until == 14
    desk.at('/tick', {})
    assert desk.state(urgent)['state'] == 'ready' and desk.state(urgent)['finished'] == 14
    assert next(row for row in desk.at()['drives'] if row['id'] == 'D2')['head'] == 28
    assert desk.at(f'/recalls/{urgent}/bytes') == bytes(range(20, 28))


def read_withdraw(desk):
    """同卷反向/正向定位后读到一半撤回：读带安全点由已读物理字节计算带头。"""
    first = desk.queue('ridge-a')
    desk.assign(first, 'D1')
    desk.at('/tick', {})
    desk.at(f'/recalls/{first}/release', {})
    assert next(row for row in desk.at()['drives'] if row['id'] == 'D1')['head'] == 20
    normal = desk.queue('track-d')
    urgent = desk.queue('track-e')
    plan = desk.assign(normal, 'D1')['result']
    assert plan['cost'] == {'unload': 0, 'load': 0, 'seek': 2, 'read': 3}
    # 定位段登记：定位段内不设安全点，落到第一个读带边界（已读 4 物理字节）
    registered = desk.at(f'/recalls/{normal}/cancel', {'successor': urgent})['result']
    assert registered == {'point': 'read', 'at_tick': 10, 'reel': 'RC-71', 'head': 44,
                          'successor': urgent, 'blocked': None}
    desk.at('/tick', {'ticks': 2})
    assert desk.state(normal)['state'] == 'running'
    desk.at('/tick', {'ticks': 1})
    view = desk.at()
    assert desk.state(normal)['state'] == 'cancelled' and desk.state(normal)['finished'] == 10
    drive = next(row for row in view['drives'] if row['id'] == 'D1')
    assert drive['reel'] == 'RC-71' and drive['head'] == 44 and drive['state'] == 'occupied'
    assert desk.state(urgent)['state'] == 'running'
    assert view['staging'] == {'reserved': 14, 'ready': 0, 'free': 16, 'capacity': 30}
    desk.at(f'/recalls/{normal}/bytes', status=409)
    # 急件从挂载卷的实际带头 44 起算，承诺刻与安全点选择对齐
    urgent_until = next(row for row in view['drives'] if row['id'] == 'D1')['until']
    desk.at('/tick', {})
    assert desk.state(urgent)['state'] == 'ready' and desk.state(urgent)['finished'] == urgent_until
    assert next(row for row in desk.at()['drives'] if row['id'] == 'D1')['head'] == 68
    assert desk.at(f'/recalls/{urgent}/bytes') == bytes(range(54, 68))
    # 同刻稳定规则：重启撤回登记后任务可自然完结，不会既发布又按取消回收
    again = desk.queue('ridge-b')
    desk.assign(again, 'D1')
    desk.at(f'/recalls/{again}/cancel', {})
    desk.at(f'/recalls/{again}/reclaim', {})
    assert 'withdrawal' not in desk.state(again)
    desk.at('/tick', {})
    assert desk.state(again)['state'] == 'ready'


WALKS = {fn.__name__: fn for fn in (
    workspace, intake, queue, offer, assign, settle, faults, download, withdraw,
    cartridge, budget, recovery, swap_withdraw, read_withdraw)}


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
