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


def inspect(desk):
    config = desk.sample()
    near = {'id':'near','start':24,'end':32,'weight':6,'required':True}
    far = {'id':'far','start':62,'end':72,'weight':4,'required':False}
    base = {'reel':'RC-71','drive':'D1','intervals':[near,far]}
    tight = desk.at('/inspect_preview', {**base,'finish':11})['result']
    roomy = desk.at('/inspect_preview', {**base,'finish':20})['result']
    assert tight['solution']['required_done'] == ['near']
    assert tight['solution']['weighted_coverage'] == 48
    assert roomy['solution']['required_done'] == ['near']
    assert roomy['solution']['read_intervals'] == ['near','far']
    assert roomy['solution']['weighted_coverage'] == 88
    assert roomy['trajectory']['until'] <= 20
    # 安排近端单段巡检，等待期间卷和驱动都有明确归属
    plan = desk.at('/inspect', {**base,'finish':11,'intervals':[near]})['result']
    key = plan['inspection']
    view = desk.at()
    assert view['inspection_owners']['reels']['RC-71']['inspection'] == key
    assert view['inspection_owners']['drives']['D1']['inspection'] == key
    queued = desk.queue('ridge-a')
    assert 'inspection_planned' in next(x for x in desk.offers(queued)['candidates'] if x['drive']=='D1')['blocked']
    desk.at(f'/inspections/{key}/start', {})
    view = desk.at('/tick', {'ticks':11})['workspace']
    done = view['inspections'][0]
    assert done['state'] == 'done'
    assert done['evidence']['marks'][0]['read'] == [24,32]
    assert view['drives'][0]['head'] == 32
    # 巡检只用坐标与证据，不占暂存配额
    assert view['staging'] == {'ready':0,'reserved':0,'free':30,'capacity':30}
    # 第二次巡检可复用已核验的近端，只补读远端
    second = desk.at('/inspect_preview', {**base,'finish':40, 'intervals':[near,far]})['result']
    assert second['solution']['prior_intervals'] == ['near']
    assert second['solution']['read_intervals'] == ['far']
    # 只读到的坐标才进入已知集合，未读远端不入账
    assert [(row['start'],row['end']) for row in done['known']] == [(24,32)]
    # 坏段只把所在区间标成坏读，不拖累无关区间，也不成为归架依据
    faulted = desk.at('/inspect', {'reel':'RC-71','drive':'D1','finish':60,'intervals':[
        {'id':'across','start':86,'end':92,'weight':2,'required':True}]})['result']['inspection']
    desk.at(f'/inspections/{faulted}/start', {})
    view = desk.at('/tick', {'ticks':60})['workspace']
    evidence = view['inspections'][-1]['evidence']['marks'][0]
    assert evidence['read'] == [86,88] and evidence['issue'] == 88 and evidence['state']=='fault'
    assert view['inspection_gates'] == {'RC-71':'0/1'}
    assert desk.at(f'/recalls/{queued}/offers')['gate']['gated']
    desk.at('/drives/D1/eject', {})
    desk.at('/tick', {'ticks':10})
    desk.at('/reels/RC-71/isolate', {})
    assert desk.at('/reels/RC-71/return', {}, 409)['code'] == 'inspection_gate'
    # 只报告有界方案已证实部分
    big = [{'id':f's{i}','start':i*3,'end':i*3+2,'weight':1+(i%3),'required':i%2==0} for i in range(18)]
    preview = desk.at('/inspect_preview', {'reel':'RC-82','drive':'D2','finish':200,'intervals':big})['result']
    assert preview['solution']['search']['optimal'] is False
    assert preview['solution']['search']['subsets'] > preview['solution']['search']['limit']
    assert preview['solution']['search']['evaluated'] < preview['solution']['search']['subsets']
    assert preview['solution']['coverage_bytes'] <= 36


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


WALKS = {fn.__name__:fn for fn in (workspace,intake,queue,offer,assign,settle,faults,download,withdraw,cartridge,budget,inspect,recovery)}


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
