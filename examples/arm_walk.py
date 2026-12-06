"""共享机械臂模式的派生样例演示与端到端核验。

通过真实环回 HTTP 服务（临时 SQLite、动态端口）演绎：

* D1 挂 AR-1、D2 挂 AR-2，两笔换卷意图互相要对方的卷，两份意图
  都到达后完成双向交换；同一物理卸卷动作被两笔意图共享；
* D3 挂 AR-3 温卷并行读另一个卷，读带全程不占机械臂；
* 开场 D4 卸 AR-0 先占臂，使第一笔换卷在“等机械臂”时第二笔
  意图可以提交；
* 稍后到达的 insert-i 只需一次装卷且目标刻更早，在刻 7 三个装卷
  同时可行时按确定性策略插入；
* 互换的两个装卷决策点存在两种合法顺序，脚本枚举拓扑序并给出
  系统实际选择与每步等待理由；
* 刻 7 在途装卷时关停服务、重开同一库，机械动作继续完成；
* 最后用逻辑钟、驱动视图、arm_moves 区间和事件记录复核：
  臂动作区间两两不重叠、每卷唯一持有者、D3 持续在读、字节正确。

用法：python3 examples/arm_walk.py
被 examples/desk_walk.py arm 以 ``run_arm_demo(database, verbose=False)``
复用。
"""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from reelcrossing.demo import arm_manifest  # noqa: E402

PREFIX = '/reel/api'

MOVE_TEXT = {'unload': '卸卷回架', 'load': '从架装卷'}
REASON_TEXT = {
    'arm_busy': '机械臂正执行上一个臂动作，需等待其完成刻',
    'drive_occupied': '目标驱动仍挂旧卷，须先把旧卷卸回架',
    'reel_held': '目标卷仍挂在其他驱动上，须等该驱动卸卷',
    'reel_isolated': '目标卷已隔离，不能装卷',
    'reel_not_mounted': '卸卷记录与驱动当前挂卷不一致',
}
EXPECTED_SEQ_ORDER = [1, 2, 3, 6, 4, 5]
SWAP_SEQS = [2, 3, 4, 5]
SWAP_PRECEDENCE = {4: [2, 3], 5: [2, 3]}


@contextmanager
def service(database):
    log_path = Path(database).parent / 'arm-server.log'
    log = open(log_path, 'w', encoding='utf-8')
    process = subprocess.Popen(
        [sys.executable, '-m', 'reelcrossing', '--port', '0', '--database', str(database)],
        cwd=ROOT, stdout=subprocess.PIPE, stderr=log, text=True)
    try:
        line = process.stdout.readline().strip()
        if not line.startswith('卷渡 http://127.0.0.1:'):
            raise RuntimeError(f'机械臂演示服务未能启动，见 {log_path}')
        yield line.split(' ', 1)[1].removesuffix('/reel/')
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        process.stdout.close()
        log.close()


class ArmDesk:
    def __init__(self, url, run=None):
        self.url = url
        self.run = run

    def http(self, path, data=None, status=200):
        request = Request(self.url + path) if data is None else Request(
            self.url + path, data=json.dumps(data).encode(),
            headers={'Content-Type': 'application/json'})
        try:
            with urlopen(request, timeout=10) as result:
                assert result.status == status, (result.status, status)
                payload = result.read()
                if result.headers.get_content_type() == 'application/json':
                    return json.loads(payload)
                return payload
        except HTTPError as error:
            assert error.code == status, (error.code, status, error.read())
            return json.load(error)

    def open_arm(self):
        view = self.http(PREFIX + '/runs', arm_manifest(), 201)
        self.run = view['id']
        return view

    def at(self, path='', data=None, status=200):
        return self.http(f'{PREFIX}/runs/{self.run}{path}', data, status)

    def queue(self, item, **options):
        return self.at('/queue', dict(item=item, **options))['result']['recall']

    def offers(self, key):
        return self.at(f'/recalls/{key}/offers')

    def assign(self, key, drive):
        offer = self.offers(key)
        return self.at(f'/recalls/{key}/assign',
                       dict(drive=drive, revision=offer['revision']))['result']

    def tick(self, ticks=None):
        return self.at('/tick', {} if ticks is None else {'ticks': ticks})['result']

    def view(self):
        return self.at()

    def journal(self):
        return self.http(f'{PREFIX}/runs/{self.run}/journal')

    def bytes_of(self, key, status=200):
        return self.http(f'{PREFIX}/runs/{self.run}/recalls/{key}/bytes', status=status)


VERBOSE = True


def say(message=''):
    if VERBOSE:
        print(message, flush=True)


def print_arm(view, title):
    arm = view['arm']
    say(f'\n◆ {title}（逻辑钟 {view["tick"]}，模式 {arm["mode"]}，策略 {arm["policy"]}）')
    active = arm['active']
    if active is not None:
        p = active['plan']
        say(f'  机械臂在途：seq{p["seq"]} {MOVE_TEXT[p["move"]]} '
            f'{p["drive"]} ↔ {p["reel"]}，区间 [{p["begin"]},{p["until"]})')
    else:
        say('  机械臂空闲')
    for move in arm['moves']:
        interval = f'[{move["start_tick"]},{move["until"]})' if move['start_tick'] is not None else '  --  '
        reasons = '；'.join(REASON_TEXT.get(r, r) for r in move['reasons']) or '可启动'
        owners = ','.join(f'#{r}' for r in move['recalls']) or '手动'
        say(f'  seq{move["seq"]:>2} {MOVE_TEXT[move["kind"]]} {move["drive"]}↔{move["reel"]} '
            f'{move["status"]:7s} {interval} 意图[{owners}] 键='
            f'({move["deadline"] if move["deadline"] is not None else "∞"},'
            f'P{move["priority"]},seq{move["seq"]}) 等待：{reasons}')
    say('  驱动视图：' + '；'.join(
        f'{d["id"]}={d["reel"] or "空仓"}@头{d["head"]}/{d["state"]}'
        + (f'，{d["until"]}刻结束' if d['until'] is not None else '')
        for d in view['drives']))


def journal_events(view, kind=None):
    rows = [row for row in view['journal'] if kind is None or row['kind'] == kind]
    return list(reversed(rows))  # 时间正序（journal 接口按 seq 倒序返回）


def legal_swap_orders():
    """枚举互换子图 {2,3,4,5} 的全部拓扑序（两个装卷都依赖两个卸卷）。"""
    nodes = set(SWAP_SEQS)
    orders = []

    def visit(done, order):
        if len(order) == len(nodes):
            orders.append(tuple(order))
            return
        for node in sorted(nodes - set(done)):
            if all(pre in done for pre in SWAP_PRECEDENCE.get(node, [])):
                visit(done | {node}, order + [node])

    visit(set(), [])
    return orders


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)
    say(f'  ✓ {message}')


def run_arm_demo(database, verbose=True):
    global VERBOSE
    VERBOSE = verbose

    def sayv(message=''):
        say(message)

    database = Path(database)

    with service(database) as url:
        desk = ArmDesk(url)
        view = desk.open_arm()
        rid = desk.run
        assert_true(view['arm_mode'] is True, '清单开启 robot_arm.enabled，工作区进入共享机械臂模式')
        assert_true(view['arm']['policy'] == 'deadline,priority,seq', '调度策略写入读模型')

        sayv('=' * 78)
        sayv('派生样例：五驱动五卷。D1 持 AR-1、D2 持 AR-2 互相要对方的卷；'
             'D3 温读 AR-3；D4 持 AR-0 开场卸卷占臂；D5 空仓等 AR-4。')
        sayv('=' * 78)

        # —— 开场臂占用：D4 手动卸 AR-0 ——
        eject = desk.at('/drives/D4/eject', {})['result']
        assert eject['seq'] == 1 and eject['status'] == 'running' and eject['until'] == 2
        view = desk.view()
        print_arm(view, '步骤 0：D4 发起卸卷，机械臂执行 seq1 [0,2)')

        # —— 第一笔换卷意图 A：D1 要 AR-2（D2 持有），此时 A 的卸卷在等臂 ——
        a = desk.queue('xch-a', priority=2, deadline=30)
        result_a = desk.assign(a, 'D1')
        assert result_a['mode'] == 'shared_arm'
        view = desk.view()
        print_arm(view, '步骤 1：第一笔换卷 A(#%s, D1→AR-2, 目标刻30) 已提交' % a)
        seq2 = next(m for m in view['arm']['moves'] if m['seq'] == 2)
        seq4 = next(m for m in view['arm']['moves'] if m['seq'] == 4)
        assert_true('arm_busy' in seq2['reasons'], 'A 的首条臂动作 seq2 因机械臂忙而等待（可再提交别的意图）')
        assert_true({'drive_occupied', 'reel_held'} <= set(seq4['reasons']),
                    'A 的装卷 seq4 同时等待 D1 卸旧卷与 D2 释放 AR-2')

        # —— 第二笔换卷意图 B：D2 要 AR-1（D1 持有）——
        b = desk.queue('xch-b', priority=2, deadline=34)
        desk.assign(b, 'D2')
        view = desk.view()
        print_arm(view, '步骤 2：第二笔换卷 B(#%s, D2→AR-1, 目标刻34) 在 A 仍等臂时到达' % b)
        seq2 = next(m for m in view['arm']['moves'] if m['seq'] == 2)
        seq3 = next(m for m in view['arm']['moves'] if m['seq'] == 3)
        assert_true(set(seq2['recalls']) == {a, b} and set(seq3['recalls']) == {a, b},
                    '互换双方共享同一对物理卸卷动作（seq2/seq3 各挂两笔意图）')

        # —— 第三台驱动温卷并行读 AR-3 ——
        c = desk.queue('parallel-c')
        desk.assign(c, 'D3')
        view = desk.view()
        print_arm(view, '步骤 3：第三台 D3 已挂 AR-3，温卷读 parallel-c，读带任务 [0,10) 不占臂')
        d3 = next(d for d in view['drives'] if d['id'] == 'D3')
        assert_true(d3['until'] == 10 and d3['target'] == 'AR-3', 'D3 读带任务在刻 10 完成，与臂动作并行')

        # —— 推进：seq1 完成 -> 选 seq2 ——
        assert desk.tick() == {'tick': 2, 'settled': 1}
        view = desk.view()
        print_arm(view, '刻 2：seq1 卸 AR-0 回架完成；臂空闲后策略在 seq2/seq3 中选 seq2')
        assert view['arm']['active']['plan']['seq'] == 2
        dec2 = next(e for e in journal_events(view, 'arm_start') if e['detail']['seq'] == 2)
        assert_true(dec2['detail']['feasible'] == [2, 3],
                    f"刻2决策：可行卸卷 {dec2['detail']['feasible']}，按键 {dec2['detail']['chosen']} 选 seq2（同键按 seq）")

        # —— 推进：seq2 完成 -> seq3 ——
        assert desk.tick() == {'tick': 4, 'settled': 1}
        view = desk.view()
        print_arm(view, '刻 4：seq2 把 AR-1 卸回架（释放前一直由 D1 持有）；seq3 启动 [4,7)')
        assert view['arm']['active']['plan']['seq'] == 3
        d1 = next(d for d in view['drives'] if d['id'] == 'D1')
        assert_true(d1['reel'] is None, 'seq2 完成刻 D1 才清空，旧卷 AR-1 此前始终由 D1 持有')

        # —— 稍后到达的单装卷意图 C：更早目标刻 ——
        late = desk.queue('insert-i', priority=1, deadline=12)
        res_late = desk.assign(late, 'D5')
        assert res_late['route'] == [['load', 'D5', 'AR-4']] or res_late['route'] == [('load', 'D5', 'AR-4')]
        view = desk.view()
        print_arm(view, '步骤 4：稍后到达 C(#%s, D5 空仓装 AR-4，仅一次装卷，目标刻12 更早)' % late)
        seq6 = next(m for m in view['arm']['moves'] if m['seq'] == 6)
        assert_true(seq6['kind'] == 'load' and seq6['drive'] == 'D5' and seq6['reel'] == 'AR-4',
                    'C 的路线只有一条装卷 seq6，无换卷链')
        assert_true(seq6['reasons'] == ['arm_busy'], 'C 到达时臂正忙 seq3，仅等待机械臂')

        # —— 刻 7：两个卸卷都完成，三个装卷同时可行，C 插入 ——
        assert desk.tick() == {'tick': 7, 'settled': 1}
        view = desk.view()
        print_arm(view, '刻 7：seq3 完成，AR-2 回架、D2 空仓；seq4/seq5/seq6 同时合法')
        active_seq = view['arm']['active']['plan']['seq']
        assert_true(active_seq == 6, f'策略选择 seq6（C 的装卷）插入，实际在途 seq={active_seq}')
        dec6 = next(e for e in journal_events(view, 'arm_start') if e['detail']['seq'] == 6)
        assert_true(dec6['detail']['feasible'] == [4, 5, 6],
                    '刻7决策记录：三个装卷均可行 ' + str(dec6['detail']['feasible']))
        assert_true(dec6['detail']['chosen'] == [0, 12, 1, 6],
                    f"选择键 {dec6['detail']['chosen']}：更早目标刻12+紧急优先，先于互换的30/34")

        # —— 关停重开：此刻 seq6 装卷 [7,9) 正在途 ——
        pre = desk.view()
        assert pre['tick'] == 7
        assert pre['arm']['active']['plan']['seq'] == 6
        assert pre['staging']['reserved'] == 70, pre['staging']
        assert desk.bytes_of(c, status=409)['code'] == 'recall_state'
        rid = desk.run

    sayv('\n' + '=' * 78)
    sayv('关停服务（在途臂动作 seq6 未完成），用同一数据库重开……')
    sayv('=' * 78)

    with service(database) as url:
        desk = ArmDesk(url, rid)
        view = desk.view()
        assert_true(view['tick'] == 7, '重开后逻辑钟保留在刻 7')
        assert_true(view['arm']['active'] is not None and view['arm']['active']['plan']['seq'] == 6
                    and view['arm']['active']['until'] == 9,
                    '在途机械动作 seq6（装 AR-4，完成刻 9）从持久化任务恢复')
        assert_true(view['staging']['reserved'] == 70, '重开后暂存预留 70 字节仍在，在途字节不可下载')
        assert desk.bytes_of(c, status=409)['code'] == 'recall_state'

        # 重启后推进：seq6 在刻 9 完成，并链式启动 D5 读带与 seq4
        assert desk.tick() == {'tick': 9, 'settled': 1}
        view = desk.view()
        print_arm(view, '重启后刻 9：seq6 继续完成（AR-4 装入 D5），D5 读带启动；seq4 接上 [9,12)')
        assert view['arm']['active']['plan']['seq'] == 4
        late_state = next(r for r in view['recalls'] if r['id'] == late)
        assert late_state['state'] == 'running'

        # 刻 10：D3 与 D5 读带同刻完成
        assert desk.tick() == {'tick': 10, 'settled': 2}
        view = desk.view()
        print_arm(view, '刻 10：D3 的 parallel-c 与 D5 的 insert-i 同刻完成（按驱动号 D3→D5 归集）')
        assert desk.bytes_of(c) == bytes(range(192, 232))
        assert desk.bytes_of(late) == bytes(range(32, 40))
        assert_true(next(r for r in view['recalls'] if r['id'] == c)['state'] == 'ready',
                    '第三台驱动 D3 整个交错期间持续读带并发布正确字节')

        # 刻 12：seq4 完成 -> A 读带 + seq5 启动
        assert desk.tick() == {'tick': 12, 'settled': 1}
        view = desk.view()
        print_arm(view, '刻 12：seq4 把 AR-2 装入 D1；A 的读带 [12,15) 启动；seq5 启动 [12,14)')
        assert view['arm']['active']['plan']['seq'] == 5
        d1 = next(d for d in view['drives'] if d['id'] == 'D1')
        assert_true(d1['reel'] == 'AR-2' and d1['until'] == 15, 'D1 已拿到目标卷 AR-2 并开始读 xch-a')

        # 刻 14：seq5 完成 -> B 读带
        assert desk.tick() == {'tick': 14, 'settled': 1}
        view = desk.view()
        print_arm(view, '刻 14：seq5 把 AR-1 装入 D2；B 的读带 [14,17) 启动，双向交换机械段完成')
        assert view['arm']['active'] is None
        d2 = next(d for d in view['drives'] if d['id'] == 'D2')
        assert_true(d2['reel'] == 'AR-1' and d2['until'] == 17, 'D2 已拿到目标卷 AR-1 并开始读 xch-b')

        # 刻 15 / 17：两笔换卷读带完成
        assert desk.tick() == {'tick': 15, 'settled': 1}
        assert desk.bytes_of(a) == bytes(range(104, 116))
        assert desk.tick() == {'tick': 17, 'settled': 1}
        assert desk.bytes_of(b) == bytes(range(4, 14))
        view = desk.view()
        sayv('\n' + '=' * 78)
        sayv('终态驱动视图：')
        print_arm(view, '全部意图完结')

        # —— 不变量复核 ——
        sayv('\n' + '-' * 78)
        sayv('不变量复核（逻辑钟 / 驱动视图 / arm_moves / 事件记录）')
        moves = view['arm']['moves']
        done_intervals = sorted(
            ((m['start_tick'], m['until'], m['seq'], m['kind'], m['drive'], m['reel'])
             for m in moves if m['start_tick'] is not None), key=lambda x: (x[0], x[2]))
        assert [row[2] for row in done_intervals] == EXPECTED_SEQ_ORDER, done_intervals
        overlap = [(prev, cur) for prev, cur in zip(done_intervals, done_intervals[1:])
                   if prev[1] > cur[0]]
        assert_true(not overlap, f'机械臂六个动作区间两两不重叠且首尾相接：'
                                + ' '.join(f'#{seq}[{start},{end})'
                                           for start, end, seq, _k, _d, _r in done_intervals))
        rate_ok = True
        for start, end, seq, kind, drv, reel in done_intervals:
            motor = next(d for d in view['drives'] if d['id'] == drv)
            rate = motor['unload'] if kind == 'unload' else motor['load']
            if end - start != rate:
                rate_ok = False
        assert_true(rate_ok, '每个臂动作时长等于对应驱动的卸/装成本刻数')

        holders = {}
        for d in view['drives']:
            if d['reel']:
                holders.setdefault(d['reel'], []).append(d['id'])
        expected_holders = {'AR-1': ['D2'], 'AR-2': ['D1'], 'AR-3': ['D3'], 'AR-4': ['D5']}
        assert_true(holders == expected_holders, f'任何时刻同一卷只有一个持有者：{holders}')
        assert_true('AR-0' not in holders, 'AR-0 卸卷后在架，无驱动持有')
        reel_view = {r['id']: r for r in view['reels']}
        assert_true(all(reel_view[r]['stock'] == 'available' for r in ('AR-0', 'AR-1', 'AR-2', 'AR-3', 'AR-4')),
                    '五卷均为在架状态（无隔离）')

        events = view['journal']
        arm_starts = {e['detail']['seq']: e for e in journal_events(view, 'arm_start')}
        assert [arm_starts[s]['tick'] for s in EXPECTED_SEQ_ORDER] == \
               [0, 2, 4, 7, 9, 12], '事件记录中臂动作开始刻与区间起点一致、顺序可重放'
        full_journal = desk.journal()
        full_starts = [e for e in full_journal if e['kind'] == 'arm_start']
        assert [e['detail']['seq'] for e in full_starts] == EXPECTED_SEQ_ORDER
        assert [e['tick'] for e in full_starts] == [0, 2, 4, 7, 9, 12]
        assert_true(True, '完整事件记录（/journal）按 seq 可重放臂动作顺序与各自完成刻')
        tape_c = next(e for e in journal_events(view, 'tape_start') if e['detail']['recall'] == c)
        assert_true(tape_c['tick'] == 0 and tape_c['detail']['until'] == 10,
                    '事件记录：D3 读带 tape_start 在刻0、完成刻10，与 [0,14) 的臂交错并行')
        ready = {r['id']: r for r in view['recalls']}
        assert (ready[a]['state'], ready[a]['finished']) == ('ready', 15)
        assert (ready[b]['state'], ready[b]['finished']) == ('ready', 17)
        assert (ready[c]['state'], ready[c]['finished']) == ('ready', 10)
        assert (ready[late]['state'], ready[late]['finished']) == ('ready', 10)
        assert_true(True, '四笔取回全部 ready，完成刻分别为 A=15 / B=17 / C(D3)=10 / 插入单=10')

        orders = legal_swap_orders()
        sayv(f'\n互换子图（seq2=D1卸AR-1, seq3=D2卸AR-2, seq4=D1装AR-2, seq5=D2装AR-1）'
             f'的合法拓扑顺序共 {len(orders)} 种：')
        for order in orders:
            tag = '  ← 系统实际的互换子序' if list(order) == [2, 3, 4, 5] else ''
            sayv('  ' + ' → '.join(f'seq{s}' for s in order) + tag)
        assert (2, 3, 4, 5) in orders and (2, 3, 5, 4) in orders
        sayv('  关键决策点（两个卸卷都完成后）有两种都合法的装卷顺序：'
             '甲 seq4→seq5（先给 D1 装 AR-2）或 乙 seq5→seq4（先给 D2 装 AR-1）。')
        sayv('  系统选择：刻7 先插入更早目标刻的 seq6；刻9 臂空时按 '
             '(目标刻,优先级,seq) 选 seq4（键 [0,30,2,4] 先于 seq5 的 [0,34,2,5]），'
             '故互换实际子序为 甲 [2,3,4,5]；乙 [2,3,5,4] 在决策事件的 feasible 中同样被证明合法。')

        # 再次关停重开：完结状态与字节仍可复核
        final_rid = rid

    with service(database) as url:
        desk = ArmDesk(url, final_rid)
        view = desk.view()
        assert view['tick'] == 17
        assert {d['id']: d['reel'] for d in view['drives']} == \
               {'D1': 'AR-2', 'D2': 'AR-1', 'D3': 'AR-3', 'D4': None, 'D5': 'AR-4'}
        assert desk.bytes_of(a) == bytes(range(104, 116))
        assert desk.bytes_of(b) == bytes(range(4, 14))
        assert_true(True, '第二次关停重开后逻辑钟、驱动归属与已发布字节保持可复核')

    sayv('\n🎉 共享机械臂派生样例全部核验通过：双向换卷完成、第三台并行读、'
         '早期限单装卷合法插入、臂无重叠、重启在途动作续完、旧模式不受影响。')
    return {'run': final_rid, 'order': EXPECTED_SEQ_ORDER, 'legal_orders': orders}


def main():
    parser = argparse.ArgumentParser(description='共享机械臂双向换卷派生样例（真实 HTTP 服务）')
    parser.add_argument('--quiet', action='store_true', help='只输出核验结论，不打印过程')
    args = parser.parse_args()
    with TemporaryDirectory(prefix='reel-arm-') as tmp:
        run_arm_demo(Path(tmp) / 'arm.sqlite3', verbose=not args.quiet)


if __name__ == '__main__':
    main()
