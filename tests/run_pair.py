"""Run one paired-crossing scenario through the real HTTP workbench.

The fixture ``fixtures/pair.json`` is the minimal input; this entry point is
kept deliberately small so a single observation style can be replayed in
isolation:

    python3 tests/run_pair.py jump bad
    python3 tests/run_pair.py restart_before late
    python3 tests/run_pair.py all bad

Modes: ``jump`` (one advance across both completions), ``step`` (one tick at
a time), ``continuous`` (stop before the boundary and keep the service up),
``restart_before`` (exit before the boundary and reopen the same database),
``restart_after`` (exit after it and reopen).  Scenarios: ``bad`` finishes
with ``ok`` on the same tick; ``late`` finishes exactly one tick later.

Every command prints the independently derived expectation, the observed
facts and the first divergence (if any), and exits non-zero on disagreement.
"""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import crossing_harness as harness  # noqa: E402


MODES = ('jump', 'step', 'continuous', 'restart_before', 'restart_after')
SCENARIOS = ('bad', 'late')
FIXTURE = 'pair.json'
ASSIGNMENT = {'ok': 'D1', 'bad': 'D2'}


def roles_for(failing):
    return {'ok': 'ok', 'bad': failing}


def check(failing, mode):
    manifest = harness.load_fixture(FIXTURE)
    roles = roles_for(failing)
    with TemporaryDirectory(prefix='reel-pair-') as directory:
        try:
            run = harness.run_mode(mode, FIXTURE, Path(directory) / 'desk.sqlite3', failing=failing)
        except harness.ScenarioFailure as failure:
            located = f'{failure.phase}: {failure}'
            print(json.dumps({'scenario': failing, 'mode': mode, 'step': failure.phase,
                              'first_difference': located}, ensure_ascii=False))
            return located
    required = harness.contract(manifest, ASSIGNMENT, roles)
    diff = harness.first_difference(run['after'], required)
    expected = harness.next_expected(manifest, ASSIGNMENT, run['follow']['begin'])
    follow = {key: run['follow'][key] for key in expected}
    print(json.dumps({
        'scenario': failing, 'mode': mode,
        'completion_ticks': {name: harness.completion(manifest, ASSIGNMENT[name], roles[name])
                             for name in ('ok', 'bad')},
        'expected': {'recalls': required['recalls'], 'events': required['events'],
                     'staging': required['staging']},
        'observed': {'recalls': run['after']['recalls'], 'events': run['after']['events'],
                     'staging': run['after']['staging'],
                     'bytes_ok': run['after']['bytes']['ok']},
        'follow_up': follow,
        'first_difference': diff,
    }, ensure_ascii=False, default=repr))
    return diff


def main():
    if len(sys.argv) != 3 or (sys.argv[1] != 'all' and sys.argv[1] not in MODES) \
            or (sys.argv[2] != 'all' and sys.argv[2] not in SCENARIOS):
        raise SystemExit(__doc__)
    modes = MODES if sys.argv[1] == 'all' else (sys.argv[1],)
    scenarios = SCENARIOS if sys.argv[2] == 'all' else (sys.argv[2],)
    failed = False
    for failing in scenarios:
        for mode in modes:
            diff = check(failing, mode)
            if diff is not None:
                failed = True
                print(f'{failing}/{mode}：首个分歧 {diff}', file=sys.stderr)
    if failed:
        raise SystemExit(1)


if __name__ == '__main__':
    main()
