"""顺序写入（跨卷追加）演练：通过真实环回 HTTP 接口验证追加、跨卷、重启恢复与处置。"""
import argparse
from contextlib import contextmanager
import hashlib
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

    def open(self, config):
        view = self.http('/reel/api/runs', config, 201)
        self.run = view['id']
        return view

    def at(self, path='', data=None, status=200):
        return self.http(f'/reel/api/runs/{self.run}{path}', data, status)

    def drain(self):
        for _ in range(60):
            view = self.at()
            if all(drive['until'] is None for drive in view['drives']):
                return view
            self.at('/tick', {})
        raise RuntimeError('逻辑钟未能排空在途动作')

    def submit_write(self, item, content, reels, digest=None, status=201):
        payload = {'item': item, 'content_hex': content.hex(), 'reels': reels}
        if digest is not None:
            payload['sha256'] = digest
        return self.at('/writes', payload, status)['result']['write']

    def assign_write(self, write_id, drive=None):
        offer = self.at(f'/writes/{write_id}/offers')
        chosen = drive or next(row['drive'] for row in offer['candidates'] if not row['blocked'])
        return self.at(f'/writes/{write_id}/assign', {'drive': chosen, 'revision': offer['revision']})

    def write(self, write_id):
        return next(row for row in self.at()['writes'] if row['write'] == write_id)

    def reel(self, reel_id):
        return next(row for row in self.at()['reels'] if row['id'] == reel_id)

    def recall_bytes(self, item, drive=None):
        key = self.at('/queue', {'item': item})['result']['recall']
        offer = self.at(f'/recalls/{key}/offers')
        chosen = drive or next(row['drive'] for row in offer['candidates'] if not row['blocked'])
        self.at(f'/recalls/{key}/assign', {'drive': chosen, 'revision': offer['revision']})
        self.drain()
        return self.at(f'/recalls/{key}/bytes')


def fresh(desk):
    sample = desk.sample()
    # 暂存放大到 128，便于整件取回；卷容量沿用样例（RC-71/RC-82 各 128，RC-96 96）。
    sample['staging_bytes'] = 128
    return desk.open(sample)


def crossing(database):
    """首卷正好写满、第二卷隔离、重开数据库续写，按原序取回并核对整件摘要。"""
    with service(database) as url:
        desk = Desk(url)
        fresh(desk)
        # RC-71 已写 96、容量 128：32 字节正好写满，余下 18 字节跨到 RC-82。
        content = bytes((i * 13 + 5) % 256 for i in range(50))
        digest = hashlib.sha256(content).hexdigest()
        order = desk.submit_write('drill-cross', content, ['RC-71', 'RC-82'], digest)
        wid = order['write']
        assert order['parts'] == [
            {'ordinal': 0, 'reel': 'RC-71', 'start': 96, 'size': 32, 'offset': 0, 'state': 'planned'},
            {'ordinal': 1, 'reel': 'RC-82', 'start': 96, 'size': 18, 'offset': 32, 'state': 'planned'}], order
        # 单件不能在目录里部分出现：提交后尚无目录对象。
        assert all(item['id'] != 'drill-cross' for item in desk.at()['items'])
        desk.assign_write(wid, 'D1')
        desk.at('/tick', {})
        order = desk.write(wid)
        assert order['state'] == 'running' and order['written_bytes'] == 32 and order['planned_bytes'] == 18
        first = desk.reel('RC-71')
        assert first['recorded'] == 128 and first['free_tail'] == 0 and first['held'] == []
        # 目录仍不可见，第二片段预约仍占 RC-82 卷尾。
        assert all(item['id'] != 'drill-cross' for item in desk.at()['items'])
        assert desk.write(wid)['held_reels'] == ['RC-82']
        # 第二卷在下一片段开写前被隔离：所有写入候选都被硬阻塞，处置结果可复查。
        desk.at('/reels/RC-82/isolate', {})
        blocked_offer = desk.at(f'/writes/{wid}/offers')
        assert blocked_offer['part']['ordinal'] == 1
        assert all('reel_isolated' in row['blocked'] for row in blocked_offer['candidates'])
        assert desk.at(f'/writes/{wid}/assign', {'drive': 'D1', 'revision': blocked_offer['revision']},
                       409)['code'] == 'reel_isolated'
        # 其他卷上的取回照常：field-h 在 RC-96 上，不受 RC-82 隔离影响。
        assert desk.recall_bytes('field-h') == bytes(range(196, 208))
        # 原有目录对象照常：ridge-a 在 RC-71 上（已写满但仍可读）。
        assert desk.recall_bytes('ridge-a') == bytes(range(8, 20))
        desk.at('/reels/RC-82/return', {})
        run = desk.run
    # 重开数据库：介质字节、片段状态和写入单都要保留，且没有重复在途动作。
    with service(database) as url:
        desk = Desk(url, run)
        view = desk.at()
        assert all(drive['until'] is None for drive in view['drives'])
        order = desk.write(wid)
        assert order['state'] == 'running' and order['written_bytes'] == 32
        assert desk.reel('RC-71')['recorded'] == 128
        # 重复恢复不能写出重复片段：第一段已是 written，候选直接指向第二段。
        offer = desk.at(f'/writes/{wid}/offers')
        assert offer['part']['ordinal'] == 1 and offer['part']['size'] == 18
        desk.assign_write(wid, 'D1')
        desk.at('/tick', {})
        order = desk.write(wid)
        assert order['state'] == 'committed' and order['written_bytes'] == 50 and order['shortfall'] == 0
        item = next(row for row in desk.at()['items'] if row['id'] == 'drill-cross')
        assert [part['reel'] for part in item['parts']] == ['RC-71', 'RC-82']
        assert item['digest'] == digest
        # 按原序跨卷取回，整件摘要通过（media 层逐片段读取并整体校验）。
        assert desk.recall_bytes('drill-cross') == content
        # 已写入卷尾不能靠回滚目录重新变成可用容量。
        assert desk.reel('RC-71')['recorded'] == 128 and desk.reel('RC-71')['free_tail'] == 0
        assert desk.reel('RC-82')['recorded'] == 114
    print('crossing：跨卷写入、隔离、重启续写与原序取回通过')


def blocked(database):
    """第二卷在片段开写前被另一台驱动持有：阻塞可见，卸卷释放后才能写入。"""
    with service(database) as url:
        desk = Desk(url)
        fresh(desk)
        content = bytes((i * 7 + 11) % 256 for i in range(40))  # 32 写满 RC-71，8 字节到 RC-82
        wid = desk.submit_write('drill-held', content, ['RC-71', 'RC-82'])['write']
        desk.assign_write(wid, 'D1')
        desk.at('/tick', {})
        # D1 完成第一段后停在 RC-71；先用 D2 把 RC-82 持有（取回 shore-f）。
        key = desk.at('/queue', {'item': 'shore-f'})['result']['recall']
        offer = desk.at(f'/recalls/{key}/offers')
        chosen = next(row['drive'] for row in offer['candidates']
                      if row['drive'] == 'D2' and not row['blocked'])
        desk.at(f'/recalls/{key}/assign', {'drive': chosen, 'revision': offer['revision']})
        desk.drain()
        write_offer = desk.at(f'/writes/{wid}/offers')
        # 持有 RC-82 的 D2 自己仍可写；另一台驱动 D1 看到卷被持有而阻塞。
        holder = next(row for row in write_offer['candidates'] if row['drive'] == 'D2')
        other = next(row for row in write_offer['candidates'] if row['drive'] == 'D1')
        assert holder['blocked'] == []
        assert 'reel_claimed' in other['blocked']
        assert desk.at(f'/writes/{wid}/assign', {'drive': 'D1', 'revision': write_offer['revision']},
                       409)['code'] == 'reel_claimed'
        # 处置结果说明等待期间仍由写入单占有的卷与空间。
        order = desk.write(wid)
        assert order['held_reels'] == ['RC-82'] and order['planned_bytes'] == 8
        # 持有者卸卷后归属释放，另一台驱动才能接管写入。
        desk.at('/drives/D2/eject', {})
        desk.drain()
        desk.assign_write(wid, 'D1')
        desk.at('/tick', {})
        assert desk.write(wid)['state'] == 'committed'
        assert desk.recall_bytes('drill-held') == content
    print('blocked：卷被其他驱动持有的阻塞与续写通过')


def exhaustion(database):
    """写不完的清单：已写卷尾保留、对象不可见、缺口与占用在处置结果中可复查。"""
    with service(database) as url:
        desk = Desk(url)
        fresh(desk)
        # 先把三卷的卷尾全部写满：RC-71 余 32、RC-82 余 32、RC-96 余 40，共 104。
        first = bytes((i * 3 + 1) % 256 for i in range(104))
        wid = desk.submit_write('drill-fill', first, ['RC-71', 'RC-82', 'RC-96'])['write']
        for _ in range(3):
            desk.assign_write(wid)
            desk.at('/tick', {})
        assert desk.write(wid)['state'] == 'committed'
        assert {row['id']: row['recorded'] for row in desk.at()['reels']} == {
            'RC-71': 128, 'RC-82': 128, 'RC-96': 96}
        # 再提交一份装不下的清单：无卷尾可追加，提交即被拒，不遗留写入单。
        overflow = b'\x11' * 8
        rejection = desk.at('/writes', {'item': 'drill-noroom', 'content_hex': overflow.hex(),
                                        'reels': ['RC-71', 'RC-82', 'RC-96']}, 409)
        assert rejection['code'] == 'no_tail'
        assert desk.at()['writes'] and all(row['item'] != 'drill-noroom' for row in desk.at()['writes'])
        # 部分装得下的清单：RC-96 无余量，新建一演练只留 14 字节卷尾演示 tail_exhausted。
        sample = desk.sample()
        sample['staging_bytes'] = 128
        # 把 RC-96 映像预填到 82 字节，仅留 14 字节卷尾。
        sample['reels'][2]['image_hex'] = bytes(range(82)).hex()
        sample['reels'][2]['capacity'] = 96
        desk.open(sample)
        partial = bytes((i * 5 + 2) % 256 for i in range(20))
        order = desk.submit_write('drill-short', partial, ['RC-96'])
        assert order['shortfall'] == 6 and order['parts'][0]['size'] == 14
        wid2 = order['write']
        desk.assign_write(wid2)
        desk.at('/tick', {})
        outcome = desk.write(wid2)
        assert outcome['state'] == 'failed'
        assert outcome['failure'] == {'code': 'tail_exhausted', 'shortfall': 6, 'written': 14,
                                      'reels': ['RC-96']}
        # 对象不可见；已写卷尾保留，容量不回滚。
        assert all(item['id'] != 'drill-short' for item in desk.at()['items'])
        reel = desk.reel('RC-96')
        assert reel['recorded'] == 96 and reel['free_tail'] == 0 and reel['held'] == []
        # 失败写入单不占目录编号之外的资源：新写入单可提交，但同样无卷尾。
        assert desk.at('/writes', {'item': 'drill-again', 'content_hex': b'\x22'.hex(),
                                   'reels': ['RC-96']}, 409)['code'] == 'no_tail'
    print('exhaustion：写不完清单的卷尾保留与对象可见性通过')


def abort_walk(database):
    """等待期间中止：落介质字节保留，预约卷尾释放，对象不入目录。"""
    with service(database) as url:
        desk = Desk(url)
        fresh(desk)
        content = bytes((i * 29 + 2) % 256 for i in range(50))
        wid = desk.submit_write('drill-abort', content, ['RC-71', 'RC-82'])['write']
        desk.assign_write(wid)
        desk.at('/tick', {})
        result = desk.at(f'/writes/{wid}/abort', {})['result']['write']
        assert result['state'] == 'aborted' and result['written_bytes'] == 32 and result['planned_bytes'] == 18
        assert result['failure']['code'] == 'aborted'
        assert desk.reel('RC-71')['recorded'] == 128            # 落介质字节保留
        rc82 = desk.reel('RC-82')
        assert rc82['recorded'] == 96 and rc82['free_tail'] == 32 and rc82['held'] == []
        assert all(item['id'] != 'drill-abort' for item in desk.at()['items'])
        # 中止后卷尾可被新的写入单按原前缀继续追加。
        follow = b'\x77' * 10
        wid2 = desk.submit_write('drill-next', follow, ['RC-82'])['write']
        assert desk.write(wid2)['parts'][0]['start'] == 96
        desk.assign_write(wid2)
        desk.at('/tick', {})
        assert desk.write(wid2)['state'] == 'committed'
        assert desk.recall_bytes('drill-next') == follow
        # 片段在途时中止被拒绝，必须等本片段完成。
        wid3 = desk.submit_write('drill-busy', b'\x33' * 4, ['RC-82'])['write']
        desk.assign_write(wid3)
        assert desk.at(f'/writes/{wid3}/abort', {}, 409)['code'] == 'write_busy'
        desk.at('/tick', {})
        assert desk.write(wid3)['state'] == 'committed'
    print('abort：中止处置、卷尾释放与再追加通过')


WALKS = {fn.__name__: fn for fn in (crossing, blocked, exhaustion, abort_walk)}


def main():
    parser = argparse.ArgumentParser(description='通过真实 HTTP 接口演练顺序写入与跨卷恢复')
    parser.add_argument('workflow', choices=[*WALKS, 'all'])
    key = parser.parse_args().workflow
    for name in WALKS if key == 'all' else [key]:
        with TemporaryDirectory(prefix='reel-write-') as tmp:
            WALKS[name](Path(tmp) / 'write.sqlite3')


if __name__ == '__main__':
    main()
