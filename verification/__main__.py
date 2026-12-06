"""Independent acceptance entry point for synthetic reel media.

Usage::

    python3 -m verification suite [--manifest FILE] [--items ID ...] [--json]
    python3 -m verification derive [--manifest FILE] [--items ID ...] [--out DIR]
    python3 -m verification check --manifest FILE --item ID

``suite`` runs the built-in synthetic corpus (or a supplied manifest) by
deriving control families, importing each family manifest through the public
HTTP contract, settling every recall, and comparing the delivered bytes or
the read failure against expectations recomputed from the import manifest by
:mod:`verification.reference`.

``derive`` writes the derived control manifests and expectations as JSON, one
file per family, so permutations never need hand-maintained snapshots.

``check`` runs one family pair for a given item and prints a compact verdict.
"""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from . import contract, derive, fixtures, harness, reference
from .compare import evaluate_family
from .selftest import selftest, summarize as summarize_selftest


def _load(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _resolve_targets(manifest, requested):
    if requested:
        return list(requested)
    readable = []
    for item in manifest['items']:
        if reference.expected(manifest, item)['kind'] == 'ok':
            readable.append(item['id'])
    return readable[:3]


def _plan(manifest, targets):
    return derive.derive(manifest, targets)


def _run(manifest, targets, verbose):
    plan = _plan(manifest, targets)
    reports = []
    for family in plan['families']:
        observations = {}
        if not family['missing']:
            for case in family['cases']:
                observations[case['id']] = harness.run_case(case['manifest'],
                                                            case['item'])
        reports.append(evaluate_family(family, observations))
        if verbose:
            _print_family(reports[-1])
    return {'families': reports, 'missing': plan['missing'],
            'targets': list(targets)}


def _run_check(manifest, target):
    """Run one target's families; return per-family reports."""
    plan = _plan(manifest, [target])
    output = []
    for family in plan['families']:
        observations = {}
        if not family['missing']:
            for case in family['cases']:
                observations[case['id']] = harness.run_case(case['manifest'],
                                                            case['item'])
        output.append(evaluate_family(family, observations))
    return output, plan['missing']


def _print_family(report):
    print(f"\n{report['family']}")
    print(f"  {report['description']}")
    if report['missing']:
        for row in report['missing']:
            print('  无法构造：' + '；'.join(row['physical_conditions']))
        return
    for case in report['cases']:
        flag = '通过' if case['ok'] else '不符'
        expect = case['expected']
        where = f"{expected_location(case)}"
        print(f"  {case['case']} [{case['role']}] {flag} 预期 {expect['kind']}"
              + (f" 坐标 {where}" if where else ''))
        for reason in case['reasons']:
            print(f"     - {reason}")
    for pair in report['pairs']:
        print(f"  对照 {pair['id']} 可分辨 {pair['discriminates']} "
              f"一致={pair['consistent']}")
    print('  证据强度：' + '；'.join(sorted({
        row['evidence']['proof'] for row in report['cases']})))


def expected_location(case):
    coords = case['coordinates']
    text = f"{coords['reel']}[{coords['start']},{coords['end']})"
    if coords.get('fault_offset') is not None:
        text += f" 坏段@{coords['fault_offset']}"
    return text


def _summary(report):
    cases = [case for family in report['families'] for case in family['cases']]
    ok = sum(1 for case in cases if case['ok'])
    constructed = sum(1 for family in report['families'] if not family['missing'])
    return {'ok': ok, 'cases': len(cases), 'constructed_families': constructed,
            'families': len(report['families']),
            'failures': [case['case'] for case in cases if not case['ok']],
            'missing': [row for family in report['families']
                        for row in family['missing']] + report['missing']}


def _write_plan(plan, directory):
    """One compact JSON per family (not one large snapshot per permutation).

    Each file carries the family's own derived manifest(s), its pair of inputs
    and the reference expectations, so it can be re-run or audited alone.
    """
    out = Path(directory)
    out.mkdir(parents=True, exist_ok=True)
    index = []
    for family in plan['families']:
        name = family['id'].replace(':', '_') + '.json'
        payload = {'family': family['id'], 'kind': family['kind'],
                   'target': family['target'], 'description': family['description'],
                   'cases': family['cases'], 'pairs': family['pairs'],
                   'missing': family['missing'],
                   'manifests': family.get('manifests')}
        (out / name).write_text(json.dumps(payload, ensure_ascii=False, indent=2),
                                encoding='utf-8')
        index.append({'family': family['id'], 'file': name,
                      'kind': family['kind'], 'target': family['target'],
                      'cases': [case['id'] for case in family['cases']],
                      'constructible': not family['missing']})
    (out / 'index.json').write_text(json.dumps(
        {'families': index, 'missing': plan['missing']},
        ensure_ascii=False, indent=2), encoding='utf-8')
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python3 -m verification',
                                     description='卷渡合成介质独立验收')
    commands = parser.add_subparsers(dest='command', required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument('--manifest', help='满足卷渡导入合同的 JSON 清单')
    common.add_argument('--items', nargs='+', help='待核验对象编号')

    suite = commands.add_parser('suite', parents=[common],
                                help='运行内置或外部清单的全部对照')
    suite.add_argument('--json', action='store_true', dest='as_json')
    suite.add_argument('--quiet', action='store_true')

    derive_cmd = commands.add_parser('derive', parents=[common],
                                     help='导出派生对照与预期为 JSON')
    derive_cmd.add_argument('--out', default='derive-out')

    check = commands.add_parser('check', parents=[common], help='核验单个对象族')
    check.add_argument('--item', required=True)
    check.add_argument('--json', action='store_true', dest='as_json')

    oracle = commands.add_parser('oracle', parents=[common],
                                 help='不启动服务，验证对照逻辑能抓到三类误读')
    oracle.add_argument('--json', action='store_true', dest='as_json')

    options = parser.parse_args(argv)
    if options.manifest:
        manifest = _load(options.manifest)
        found = contract.problems(manifest)
        if found:
            print('清单不满足导入合同：', file=sys.stderr)
            for row in found:
                print('  - ' + row, file=sys.stderr)
            return 2
        targets = _resolve_targets(manifest, options.items)
    else:
        manifest, default_targets = fixtures.synthetic_corpus()
        targets = options.items or default_targets

    if options.command == 'derive':
        plan = _plan(manifest, targets)
        out = _write_plan(plan, options.out)
        missing = plan['missing'] + [row for family in plan['families']
                                     for row in family['missing']]
        print(f'已写出 {len(plan["families"])} 个对照到 {out}')
        if missing:
            print('缺失物理条件：')
            for row in missing:
                print(f"  {row['family']} / {row['target']}: "
                      + '；'.join(row['physical_conditions']))
        return 0

    if options.command == 'oracle':
        chosen = options.items or targets[:1]
        report = selftest(manifest, chosen)
        summary = summarize_selftest(report)
        if options.as_json:
            print(json.dumps({'summary': summary, 'families': report},
                             ensure_ascii=False, indent=2))
        else:
            for family in report:
                flag = '通过' if family['caught_all'] and family['correct_ok'] else '不符'
                print(f"{family['family']}：{flag}")
                for row in family['mutations']:
                    mark = '抓到' if row['caught'] else '漏过'
                    reasons = '、'.join(reason['code'] for reason in row['reasons'])
                    print(f"  {mark} {row['mutation']}（{row['case']}）"
                          + (f"：{reasons}" if reasons else ''))
            print(f"\n对照逻辑：{summary['caught']}/{summary['mutations']} 个误读被抓到，"
                  f"正确输入全部通过={summary['correct']}")
        return 0 if summary['ok'] else 1

    if options.command == 'check':
        target = options.item
        output, missing = _run_check(manifest, target)
        cases = [case for family in output for case in family['cases']]
        summary = {'ok': all(case['ok'] for case in cases),
                   'cases': len(cases), 'target': target,
                   'missing': missing + [row for family in output
                                         for row in family['missing']]}
        if options.as_json:
            print(json.dumps({'summary': summary, 'families': output},
                             ensure_ascii=False, indent=2))
        else:
            for family in output:
                _print_family(family)
            print(f"\n{target}: {'全部通过' if summary['ok'] else '存在不符'}")
        return 0 if summary['ok'] and not summary['missing'] else 1

    report = _run(manifest, targets, verbose=not options.quiet and not options.as_json)
    summary = _summary(report)
    if options.as_json:
        print(json.dumps({'summary': summary, 'families': report['families']},
                         ensure_ascii=False, indent=2))
    else:
        if not options.quiet:
            for family in report['families']:
                _print_family(family)
        print(f"\n对象 {'、'.join(report['targets'])}："
              f"{summary['ok']}/{summary['cases']} 个用例通过，"
              f"{summary['constructed_families']}/{summary['families']} 个对照族已构造")
        if summary['missing']:
            print('缺失物理条件：')
            for row in summary['missing']:
                print(f"  {row['family']} / {row['target']}: "
                      + '；'.join(row['physical_conditions']))
    return 0 if summary['ok'] == summary['cases'] and not summary['missing'] else 1


if __name__ == '__main__':
    sys.exit(main())
