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

    def promise(self, key, start):
        return self.at(f'/recalls/{key}/promise', dict(start=start))['result']

    def hold(self, key, consumer, expires, status=200):
        return self.at(f'/recalls/{key}/hold', dict(consumer=consumer, expires=expires), status)

    def renew(self, key, consumer, expires, status=200):
        return self.at(f'/recalls/{key}/renew', dict(consumer=consumer, expires=expires), status)

    def hand_back(self, key, consumer):
        return self.at(f'/recalls/{key}/return-hold', dict(consumer=consumer))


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
    area = desk.at()['staging']
    assert area['ready'] == 12 and area['reserved'] == 0 and area['free'] == 18 and area['capacity'] == 30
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


HOLD_CONFIG = {
    'title': '双班组保留 · 单驱动', 'staging_bytes': 18,
    'drives': [dict(id='D1', load=2, unload=2, forward=8, reverse=4, read_rate=8)],
    'reels': [dict(id='RC-X', capacity=64, image_hex=bytes(range(64)).hex())],
    'items': [dict(id='obj-a', reel='RC-X', start=0, size=10),
              dict(id='obj-b', reel='RC-X', start=10, size=8),
              dict(id='obj-c', reel='RC-X', start=18, size=9)],
}


def holds(desk):
    desk.open(HOLD_CONFIG)
    a = desk.queue('obj-a')
    c = desk.queue('obj-c')
    desk.assign(a, 'D1')
    assert desk.at('/tick', {})['result'] == {'tick':4,'settled':1}
    desk.hold(a, 'alpha', 12)
    desk.hold(a, 'beta', 13)
    assert desk.at()['staging']['ready'] == 10 and desk.at()['staging']['free'] == 8
    assert desk.at(f'/recalls/{a}/bytes') == bytes(range(10))
    # one copy retains its bytes once, not once per consumer
    assert desk.at(f'/recalls/{a}/release', {}, 409)['code'] == 'holds_active'
    # renewing keeps the other consumer's term intact
    desk.renew(a, 'beta', 14)
    assert desk.state(a)['latest_expiry'] == 14
    # a confirmed expiry cannot be shortened
    assert desk.renew(a, 'beta', 12, 409)['code'] == 'hold_shrink'
    # same-consumer replay is idempotent
    assert desk.hold(a, 'alpha', 12)['result']['replayed']
    desk.hand_back(a, 'beta')
    assert desk.hand_back(a, 'beta')['result']['replayed']
    assert desk.at(f'/recalls/{a}/bytes') == bytes(range(10))
    assert desk.at('/tick', {'ticks':8})['result'] == {'tick':12,'settled':0}
    states = {lease['consumer']: lease['state'] for lease in desk.state(a)['holds']}
    assert states == {'alpha':'expired','beta':'returned'}
    # alpha expired at 12 and beta already returned, so nothing holds the copy
    assert desk.at(f'/recalls/{a}/bytes', status=409)['code'] == 'recall_state'
    assert desk.state(a)['state'] == 'released' and desk.at()['staging']['free'] == 18
    # legacy, unmanaged copies still release manually
    key = desk.queue('obj-b')
    desk.assign(key, 'D1')
    desk.at('/tick', {'ticks':2})
    assert desk.at(f'/recalls/{key}/bytes') == bytes(range(10,18))
    desk.at(f'/recalls/{key}/release', {})
    assert desk.at()['staging']['free'] == 18
    assert desk.at(f'/recalls/{key}/bytes', status=409)


def promise(desk):
    desk.open(HOLD_CONFIG)
    a = desk.queue('obj-a')
    b = desk.queue('obj-b')
    c = desk.queue('obj-c')
    desk.assign(a, 'D1')
    desk.at('/tick', {})
    desk.hold(a, 'alpha', 12)
    desk.hold(a, 'beta', 13)
    # only 8 bytes remain, which the in-flight b copy reserves
    desk.assign(b, 'D1')
    assert desk.at('/tick', {})['result'] == {'tick':5,'settled':1}
    desk.hold(b, 'gamma', 8)
    # while a copy is still in flight, promise the later 9-byte copy
    promised = desk.promise(c, 15)
    assert promised['state'] == 'pending' and promised['bytes'] == 9
    desk.at('/tick', {'ticks':3})
    assert desk.state(b)['state'] == 'released'
    assert desk.at()['staging']['free'] == 8
    # a renewal that would still occupy the pool at the promise start is refused
    clash = desk.renew(a, 'beta', 20, 409)
    assert clash['code'] == 'renew_conflicts_commitment'
    options = {row['verdict']: row for row in clash['evidence']['options']}
    assert not options['as_requested']['feasible'] and options['shorten']['feasible']
    assert clash['evidence']['conflicts'][0]['start'] == 15
    # accepting the shorter confirmed expiry keeps both promises intact
    expires = options['shorten']['expires']
    assert desk.renew(a, 'beta', expires)['result']['expires'] == expires
    desk.at('/tick', {'ticks':6})
    assert desk.state(a)['state'] == 'released' and desk.at()['staging']['free'] == 18
    desk.at('/tick', {'ticks':1})
    assert desk.state(c)['state'] == 'queued'
    assert desk.at()['staging']['reserved'] == 9 and desk.at()['staging']['committed'] == 9
    desk.assign(c, 'D1')
    assert desk.at('/tick', {})['result'] == {'tick':17,'settled':1}
    assert desk.at(f'/recalls/{c}/bytes') == bytes(range(18,27))
    assert desk.state(c)['state'] == 'ready'


def resume(database):
    with service(database) as url:
        desk = Desk(url)
        desk.open(HOLD_CONFIG)
        a = desk.queue('obj-a')
        c = desk.queue('obj-c')
        desk.assign(a, 'D1')
        desk.at('/tick', {})
        desk.hold(a, 'alpha', 12)
        desk.hold(a, 'beta', 14)
        desk.promise(c, 15)
        run = desk.run
    with service(database) as url:
        desk = Desk(url, run)
        assert desk.state(a)['state'] == 'ready' and desk.at()['tick'] == 4
        assert desk.state(a)['latest_expiry'] == 14
        assert desk.at()['commitments'][0]['state'] == 'pending'
        # the confirmed term still lets both crews download after restart
        assert desk.at(f'/recalls/{a}/bytes') == bytes(range(10))
        assert desk.at('/tick', {'ticks':8})['result'] == {'tick':12,'settled':0}
        assert desk.at(f'/recalls/{a}/bytes') == bytes(range(10))
        states = {lease['consumer']: lease['state'] for lease in desk.state(a)['holds']}
        assert states == {'alpha':'expired','beta':'active'}
        # the surviving crew blocks a whole-copy release until its own expiry
        assert desk.at(f'/recalls/{a}/release', {}, 409)['code'] == 'holds_active'
        assert desk.at('/tick', {'ticks':2})['result'] == {'tick':14,'settled':0}
        assert desk.state(a)['state'] == 'released'
        assert desk.at()['staging']['free'] == 18
        assert desk.state(c)['holds'] == [] and desk.state(c)['state'] == 'queued'
        # the promise is granted at its start tick and then honoured by dispatch
        assert desk.at('/tick', {'ticks':1})['result'] == {'tick':15,'settled':0}
        assert desk.at()['commitments'][0]['state'] == 'held'
        assert desk.at()['staging']['reserved'] == 9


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


WALKS = {fn.__name__:fn for fn in (workspace,intake,queue,offer,assign,settle,faults,download,withdraw,holds,promise,cartridge,budget,recovery,resume)}
RESTARTS = {'recovery', 'resume'}


def main():
    parser = argparse.ArgumentParser(description='通过真实 HTTP 接口逐段演练卷渡')
    parser.add_argument('workflow', choices=[*WALKS,'all'])
    key = parser.parse_args().workflow
    for name in WALKS if key == 'all' else [key]:
        with TemporaryDirectory(prefix='reel-walk-') as tmp:
            database = Path(tmp) / 'desk.sqlite3'
            if name in RESTARTS:
                WALKS[name](database)
            else:
                with service(database) as url:
                    desk = Desk(url)
                    desk.open()
                    WALKS[name](desk)
            print(f'{name}：演练通过')


if __name__ == '__main__':
    main()
