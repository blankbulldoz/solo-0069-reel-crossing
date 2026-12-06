"""Shared harness for the paired-recall regression.

Everything here drives the product only through the public loopback HTTP
surface.  ``observed()`` records what the workbench published; ``contract()``
independently derives what the fixture and the public rules require.  The two
never share an implementation path: expectations come from the input image,
rates, faults and staging capacity.

Observation styles differ in how the operator advances the clock (one jump
across several completions, one tick at a time, a stop just before the
completion tick followed by reopening the same database, a stop after it).
Traces are normalized so the observer's own bookkeeping (chosen tick, journal
ordinals, revisions, clock events) is ignored, while recall attribution,
delivered bytes and the true completion tick are compared exactly.
"""
import json
from contextlib import contextmanager
from pathlib import Path
import subprocess
import sys
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / 'fixtures'
RETURN_CODES = ('ready', 'failed', 'released')


@contextmanager
def service(database):
    process = subprocess.Popen([sys.executable, '-m', 'reelcrossing', '--port', '0', '--database', str(database)],
                               cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    try:
        line = process.stdout.readline().strip()
        if not line.startswith('卷渡 http://127.0.0.1:'):
            raise RuntimeError(f'工作台未能启动: {line!r}')
        yield line.split(' ', 1)[1].removesuffix('/reel/')
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=5)
        process.stdout.close()


class Failure(AssertionError):
    """A contract mismatch, located at the first differing recall and tick."""

    def __init__(self, message, where):
        super().__init__(f'{where}: {message}')
        self.where = where


class Desk:
    def __init__(self, url, run=None):
        self.url = url
        self.run = run

    def http(self, path, data=None, status=200):
        request = Request(self.url + path)
        if data is not None:
            request.data = json.dumps(data).encode()
            request.add_header('Content-Type', 'application/json')
            request.add_header('Origin', self.url)
        try:
            with urlopen(request, timeout=10) as result:
                if result.status != status:
                    raise Failure(f'期望 HTTP {status}，实际 {result.status}', path)
                payload = result.read()
                if result.headers.get_content_type() == 'application/json':
                    return json.loads(payload)
                return payload
        except HTTPError as error:
            if error.code != status:
                raise Failure(f'期望 HTTP {status}，实际 {error.code}: {error.read()!r}', path)
            payload = error.read()
            try:
                return json.loads(payload)
            except ValueError:
                return payload

    def open(self, config):
        view = self.http('/reel/api/runs', config, 201)
        self.run = view['id']
        return view

    def path(self, suffix):
        return f'/reel/api/runs/{self.run}{suffix}'

    def post(self, suffix, data=None, status=200):
        return self.http(self.path(suffix), {} if data is None else data, status)

    def get(self, suffix='', status=200):
        return self.http(self.path(suffix), None, status)

    def queue(self, item, **options):
        return self.post('/queue', dict(item=item, **options))['result']['recall']

    def offers(self, key):
        return self.get(f'/recalls/{key}/offers')

    def assign(self, key, drive):
        offer = self.offers(key)
        return self.post(f'/recalls/{key}/assign', dict(drive=drive, revision=offer['revision']))['result']

    def tick(self, ticks=None):
        return self.post('/tick', {} if ticks is None else {'ticks': ticks})['result']

    def bytes_for(self, key, status=200):
        return self.get(f'/recalls/{key}/bytes', status)

    def unpublished(self, key):
        error = self.bytes_for(key, 409)
        if error != {'code': 'recall_state'} and error.get('code') != 'recall_state':
            raise Failure(f'未发布字节的拒绝码 {error!r} 应为 recall_state', f'/recalls/{key}/bytes')
        return None

    def key_of(self, item):
        return next(row['id'] for row in self.get()['recalls'] if row['item'] == item)


def load_fixture(name):
    with open(FIXTURES / name, encoding='utf-8') as source:
        return json.load(source)


def item_of(manifest, name):
    return next(row for row in manifest['items'] if row['id'] == name)


def drive_of(manifest, name):
    return next(row for row in manifest['drives'] if row['id'] == name)


def reel_of(manifest, name):
    return next(row for row in manifest['reels'] if row['id'] == name)


def image_of(manifest, item):
    return bytes.fromhex(reel_of(manifest, item_of(manifest, item)['reel'])['image_hex'])


def end_of(manifest, item):
    target = item_of(manifest, item)
    return target['start'] + target['size']


def completion(manifest, drive, item):
    """Independent completion tick for an empty drive loading the object at tick 0."""
    part = drive_of(manifest, drive)
    target = item_of(manifest, item)
    distance = target['start']
    rate = part['reverse'] if distance < 0 else part['forward']
    seek = -(-abs(distance) // rate)
    read = -(-target['size'] // part['read_rate'])
    return part['load'] + seek + read


def fault_of(manifest, item):
    target = item_of(manifest, item)
    low, high = target['start'], end_of(manifest, item)
    faults = reel_of(manifest, target['reel']).get('faults', [])
    hits = [max(left, low) for left, right in faults if low < right and left < high]
    return {'code': 'unreadable', 'offset': min(hits)} if hits else None


def delivered(manifest, item):
    if fault_of(manifest, item) is not None:
        return None
    target = item_of(manifest, item)
    return image_of(manifest, item)[target['start']:end_of(manifest, item)]


def contract(manifest, assignment, roles=None):
    """Required final facts for the ok/failing pair, from fixture and public rules."""
    roles = roles or {'ok': 'ok', 'bad': 'bad'}
    completed = {name: completion(manifest, assignment[name], roles[name]) for name in ('ok', 'bad')}
    size_ok, size_bad = (item_of(manifest, roles[name])['size'] for name in ('ok', 'bad'))
    cap = manifest['staging_bytes']
    return {
        'recalls': {
            name: {'state': 'ready' if name == 'ok' else 'failed',
                   'finished': completed[name],
                   'failure': None if name == 'ok' else fault_of(manifest, roles['bad'])}
            for name in ('ok', 'bad')
        },
        'drives': {
            assignment[name]: {'reel': item_of(manifest, roles[name])['reel'],
                               'head': end_of(manifest, roles[name]),
                               'state': 'parked', 'until': None}
            for name in ('ok', 'bad')
        },
        'staging': {'reserved': 0, 'ready': size_ok, 'free': cap - size_ok, 'capacity': cap},
        'events': sorted([
            (completed['ok'], 'ready', 'ok', assignment['ok'], end_of(manifest, roles['ok'])),
            (completed['bad'], 'failed', 'bad', assignment['bad'], end_of(manifest, roles['bad'])),
        ], key=lambda row: (row[0], row[3])),
        'bytes': {'ok': delivered(manifest, roles['ok']), 'bad': None},
    }


def before_contract(manifest, assignment, roles=None):
    """Facts required while both recalls are dispatched and nothing is published."""
    roles = roles or {'ok': 'ok', 'bad': 'bad'}
    cap = manifest['staging_bytes']
    size_ok, size_bad = (item_of(manifest, roles[name])['size'] for name in ('ok', 'bad'))
    return {
        'recalls': {name: {'state': 'running', 'finished': None, 'failure': None}
                    for name in ('ok', 'bad')},
        'drives': {
            assignment[name]: {'reel': None, 'head': 0, 'state': 'occupied',
                               'until': completion(manifest, assignment[name], roles[name])}
            for name in ('ok', 'bad')
        },
        'staging': {'reserved': size_ok + size_bad, 'ready': 0,
                    'free': cap - size_ok - size_bad, 'capacity': cap},
        'events': [],
        'bytes': {'ok': None, 'bad': None},
    }


def observed(view, keys, bodies=None, roles=None):
    """Normalize one workspace read.  Recall ids are replaced by role names."""
    roles = roles or {'ok': 'ok', 'bad': 'bad'}
    aliases = {value: name for name, value in roles.items()}
    item_for = {row['id']: aliases.get(row['item'], row['item']) for row in view['recalls']}
    recalls = {}
    for name, key in keys.items():
        for row in view['recalls']:
            if row['id'] == key:
                recalls[name] = {'state': row['state'], 'finished': row['finished'],
                                 'failure': row['failure']}
                break
    drives = {row['id']: {'reel': row['reel'], 'head': row['head'], 'state': row['state'],
                          'until': row['until']}
              for row in view['drives']}
    events = [(row['tick'], row['kind'], item_for.get(row['detail'].get('recall')),
               row['detail'].get('drive'), row['detail'].get('head'))
              for row in reversed(view['journal']) if row['kind'] in RETURN_CODES]
    return {
        'recalls': recalls,
        'drives': drives,
        'staging': {key: view['staging'][key] for key in ('reserved', 'ready', 'free', 'capacity')},
        'events': events,
        'bytes': bodies if bodies is not None else {'ok': None, 'bad': None},
    }


def differences(actual, required):
    """All discrepancies, ordered by the tick at which they first appear."""
    found = []

    def add(tick, message):
        found.append((tick if tick is not None else -1, message))

    for name in sorted(required['recalls']):
        got, want = actual['recalls'].get(name), required['recalls'][name]
        if got != want:
            tick = next((value for value in (got and got['finished'], want['finished'])
                         if value is not None), None)
            add(tick, f'取回 {name} 刻 {got and got["finished"]}/{want["finished"]}: {got} 应为 {want}')
    for drive in sorted(required['drives']):
        got, want = actual['drives'].get(drive), required['drives'][drive]
        if got != want:
            tick = next((value for value in (got and got['until'], want.get('until'))
                         if value is not None), None)
            add(tick, f'驱动 {drive} 刻 {tick}: {got} 应为 {want}')
    settled = max((row['finished'] for row in required['recalls'].values()
                   if row['finished'] is not None), default=None)
    for key in ('reserved', 'ready', 'free', 'capacity'):
        got, want = actual['staging'][key], required['staging'][key]
        if got != want:
            add(settled, f'暂存 {key} @刻 {settled}: {got} 应为 {want}')
    for name in sorted(required['bytes']):
        if actual['bytes'].get(name) != required['bytes'][name]:
            tick = actual['recalls'].get(name, {}).get('finished')
            add(tick, f'取回 {name} 刻 {tick} 字节: '
                      f'{actual["bytes"].get(name)!r} 应为 {required["bytes"][name]!r}')
    shared = min(len(actual['events']), len(required['events']))
    for index in range(shared):
        got, want = actual['events'][index], required['events'][index]
        if got != want:
            add(got[0], f'刻 {got[0]} 第 {index + 1} 个完成事件 {got} 应为 {want}')
            return found
    if len(actual['events']) != len(required['events']):
        extra = actual['events'][shared] if len(actual['events']) > shared else required['events'][shared]
        add(extra[0], f'完成事件数目 {len(actual["events"])} 应为 {len(required["events"])}，'
                      f'首个差异 {extra}')
    return found


def first_difference(actual, required):
    found = differences(actual, required)
    return found[0][1] if found else None


def require(actual, required, label):
    diff = first_difference(actual, required)
    if diff is not None:
        raise Failure(f'与输入和公开合同不符，首个分歧 {diff}', label)


class ScenarioFailure(Failure):
    """A failure raised while operating the workbench, before comparison."""

    def __init__(self, message, where, phase):
        super().__init__(message, where)
        self.phase = phase


def run_mode(mode, fixture, database, failing='bad'):
    """Drive one observation style against ``database``; return its trace.

    ``failing`` names the item that must fail: ``bad`` completes on the same
    tick as ``ok``; ``late`` completes exactly one tick after it.
    """
    manifest = load_fixture(fixture)
    roles = {'ok': 'ok', 'bad': failing}
    assignment = {'ok': 'D1', 'bad': 'D2'}
    first, last = sorted(completion(manifest, assignment[name], roles[name]) for name in ('ok', 'bad'))
    settle = last + 1
    stop = first - 1

    def jump(desk, target):
        remaining = target - desk.get()['tick']
        if remaining > 0:
            desk.tick(remaining)

    def start(desk):
        desk.open(manifest)
        keys = {'ok': desk.queue('ok'),
                'bad': desk.queue(roles['bad'], priority=1)}
        for name, drive in assignment.items():
            desk.assign(keys[name], drive)
        before = observed(desk.get(), keys, roles=roles)
        for name in ('ok', 'bad'):
            desk.unpublished(keys[name])
        return keys, before

    def finish(desk, keys):
        bodies = {'ok': desk.bytes_for(keys['ok']), 'bad': desk.unpublished(keys['bad'])}
        return observed(desk.get(), keys, bodies, roles)

    def attempt(phase, action):
        try:
            return action()
        except Failure as failure:
            raise ScenarioFailure(str(failure), failure.where, phase) from failure

    def guard(desk, keys, tick):
        """Bytes stay unreachable until each recall's own completion tick."""
        for name in ('ok', 'bad'):
            done = completion(manifest, assignment[name], roles[name])
            readable = name == 'ok' and tick >= done
            body = desk.bytes_for(keys[name], 200 if readable else 409)
            if not readable and body is None:
                raise Failure('未发布字节在完成刻之前可下载', f'刻 {tick} 取回 {name}')

    def between(desk, keys):
        tick = desk.get()['tick']
        guard(desk, keys, tick)
        bodies = {'ok': desk.bytes_for(keys['ok']), 'bad': desk.unpublished(keys['bad'])}
        return observed(desk.get(), keys, bodies, roles)

    result = {'mode': mode, 'fixture': fixture, 'settle': settle, 'stop': stop, 'first': first,
              'between': None, 'restored': None}
    with service(database) as url:
        desk = Desk(url)
        keys, before = start(desk)
        result['before'] = before
        if mode == 'jump':
            attempt('完成刻一次性推进', lambda: desk.tick(settle))
        elif mode == 'step':
            for _ in range(settle):
                attempt(f'刻 {desk.get()["tick"] + 1} 单步推进', lambda: desk.tick(1))
                tick = desk.get()['tick']
                attempt(f'刻 {tick} 未发布字节', lambda: guard(desk, keys, tick))
                if tick == first:
                    result['between'] = between(desk, keys)
        elif mode == 'continuous':
            attempt(f'刻 {stop} 停下', lambda: jump(desk, stop))
            result['stopped_tick'] = desk.get()['tick']
            for name in ('ok', 'bad'):
                attempt('停下后未发布字节', lambda: desk.unpublished(keys[name]))
            attempt(f'刻 {first} 继续', lambda: jump(desk, first))
            result['between'] = between(desk, keys)
            attempt(f'刻 {settle} 收尾', lambda: jump(desk, settle))
        elif mode in ('restart_before', 'restart_after'):
            if mode == 'restart_before':
                attempt(f'刻 {stop} 退出前', lambda: jump(desk, stop))
                result['stopped_tick'] = desk.get()['tick']
                for name in ('ok', 'bad'):
                    attempt('退出前未发布字节', lambda: desk.unpublished(keys[name]))
            else:
                attempt('完成刻推进', lambda: desk.tick(settle))
            result['run'] = desk.run
        else:
            raise ValueError(mode)
        if mode not in ('restart_before', 'restart_after'):
            result['after'] = attempt('完成归集', lambda: finish(desk, keys))
            result['follow'] = attempt('回收配额再分派',
                                       lambda: follow_up(desk, manifest, assignment, roles, settle))
            return result

    with service(database) as url:
        desk = Desk(url, result['run'])
        if mode == 'restart_before':
            attempt('重开读取', lambda: desk.get())
            result['restored'] = observed(desk.get(), keys, roles=roles)
            for name in ('ok', 'bad'):
                attempt('重开后未发布字节', lambda: desk.unpublished(keys[name]))
            attempt(f'重开后推进到刻 {first}',
                    lambda: jump(desk, first))
            result['between'] = between(desk, keys)
            attempt(f'重开后推进到刻 {settle}', lambda: jump(desk, settle))
        else:
            result['restored'] = observed(desk.get(), keys,
                                         {'ok': desk.bytes_for(keys['ok']),
                                          'bad': desk.unpublished(keys['bad'])}, roles)
            result['restored_from'] = settle
        result['after'] = attempt('完成归集', lambda: finish(desk, keys))
        result['follow'] = attempt('回收配额再分派',
                                   lambda: follow_up(desk, manifest, assignment, roles, settle))
        return result


def follow_up(desk, manifest, assignment, roles, settle):
    """Eject the successful drive and dispatch a third item onto freed quota."""
    desk.post('/drives/D1/eject')
    desk.tick(1)
    after_eject = desk.get()
    begin = after_eject['tick']
    follow_key = desk.queue('next')
    offer = desk.offers(follow_key)
    assigned = desk.assign(follow_key, 'D1')
    view = desk.get()
    return {
        'eject_tick': begin,
        'settled_tick': settle,
        'eject': {key: value for key, value in
                  next(row for row in after_eject['drives'] if row['id'] == 'D1').items()
                  if key in ('reel', 'head', 'state', 'until')},
        'offer': {row['drive']: {'until': row['plan']['until'], 'blocked': row['blocked']}
                  for row in offer['candidates']},
        'until': assigned['until'],
        'begin': assigned['begin'],
        'staging': {key: view['staging'][key] for key in ('reserved', 'ready', 'free', 'capacity')},
        'recall': {key: value for key, value in
                   next(row for row in view['recalls'] if row['id'] == follow_key).items()
                   if key in ('state', 'finished', 'failure')},
    }


def between_contract(manifest, assignment, roles, tick):
    """Facts required at the first completion tick before the later one lands."""
    cap = manifest['staging_bytes']
    size_ok, size_bad = (item_of(manifest, roles[name])['size'] for name in ('ok', 'bad'))
    done = {name: completion(manifest, assignment[name], roles[name]) for name in ('ok', 'bad')}
    reached = {name: done[name] <= tick for name in ('ok', 'bad')}
    recalls = {}
    for name in ('ok', 'bad'):
        if reached[name]:
            recalls[name] = {'state': 'ready' if name == 'ok' else 'failed',
                             'finished': done[name],
                             'failure': None if name == 'ok' else fault_of(manifest, roles['bad'])}
        else:
            recalls[name] = {'state': 'running', 'finished': None, 'failure': None}
    drives = {}
    for name in ('ok', 'bad'):
        if reached[name]:
            drives[assignment[name]] = {'reel': item_of(manifest, roles[name])['reel'],
                                        'head': end_of(manifest, roles[name]), 'state': 'parked',
                                        'until': None}
        else:
            drives[assignment[name]] = {'reel': None, 'head': 0, 'state': 'occupied',
                                        'until': done[name]}
    ready = size_ok if reached['ok'] else 0
    reserved = size_bad if not reached['bad'] else 0
    staging = {'reserved': reserved, 'ready': ready,
               'free': cap - ready - reserved, 'capacity': cap}
    events = []
    for name in ('ok', 'bad'):
        if reached[name]:
            events.append((done[name], 'ready' if name == 'ok' else 'failed', name,
                           assignment[name], end_of(manifest, roles[name])))
    return {
        'recalls': recalls,
        'drives': drives,
        'staging': staging,
        'events': sorted(events, key=lambda row: (row[0], row[3])),
        'bytes': {'ok': delivered(manifest, roles['ok']) if reached['ok'] else None, 'bad': None},
    }


def next_expected(manifest, assignment, begin):
    """Expected follow-up facts, derived from rates and capacity only."""
    cap = manifest['staging_bytes']
    size_ok, size_next = item_of(manifest, 'ok')['size'], item_of(manifest, 'next')['size']
    return {
        'until': begin + completion(manifest, assignment['ok'], 'next'),
        'begin': begin,
        'eject': {'reel': None, 'head': 0, 'state': 'empty', 'until': None},
        'staging': {'reserved': size_next, 'ready': size_ok,
                    'free': cap - size_ok - size_next, 'capacity': cap},
        'offer': {
            'D1': {'until': begin + completion(manifest, 'D1', 'next'), 'blocked': []},
            'D2': {'until': begin + drive_of(manifest, 'D2')['unload']
                   + completion(manifest, 'D2', 'next'), 'blocked': []},
        },
        'recall': {'state': 'running', 'finished': None, 'failure': None},
    }
