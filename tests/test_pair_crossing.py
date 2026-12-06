"""Regression: a pair of recalls crossing the same completion boundary.

The checklist the suite enforces for every observation style:

* reservation: both dispatches hold the whole object, nothing else is free;
* unpublished bytes: ``/bytes`` refuses before the recall's completion tick;
* delivered bytes: the successful recall returns the exact image slice;
* event tick: the journal entry records the true completion tick, not the tick
  the operator happened to observe;
* drive head: the planned end position survives, with the reel still mounted;
* failure release: a failed recall returns its whole reservation;
* recovered quota: after the successful copy is released the freed space
  accepts the next dispatch;
* cross-style agreement: attribution, bytes and completion ticks match across
  one jump, per-tick stepping, a stop before the boundary, a restart just
  before the boundary and a restart just after it.

The two fixtures differ only in one item's offset, which delays its failure by
exactly one tick.  Expected values are derived from the fixture input and the
public contract, never from the code under test.
"""
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import crossing_harness as harness


MODES = ('jump', 'step', 'continuous', 'restart_before', 'restart_after')
SCENARIOS = {
    'bad': '失败件与成功件同刻完成',
    'late': '失败件比成功件晚一刻完成',
}
FIXTURE = 'pair.json'
ASSIGNMENT = {'ok': 'D1', 'bad': 'D2'}


def roles_for(failing):
    return {'ok': 'ok', 'bad': failing}


def run_one(mode, failing):
    import tempfile
    directory = tempfile.TemporaryDirectory(prefix='reel-pair-')
    database = directory.name + '/desk.sqlite3'
    try:
        return harness.run_mode(mode, FIXTURE, database, failing=failing)
    finally:
        directory.cleanup()


class PairCrossingTest(unittest.TestCase):
    """Each scenario is a fixture whose expected facts are fully derivable."""

    @classmethod
    def setUpClass(cls):
        cls.traces = {}
        for failing in SCENARIOS:
            cls.traces[failing] = {mode: run_one(mode, failing) for mode in MODES}

    def manifest(self):
        return harness.load_fixture(FIXTURE)

    def test_reservation_holds_both_objects(self):
        for failing, modes in self.traces.items():
            roles = roles_for(failing)
            for mode, run in modes.items():
                with self.subTest(scenario=failing, mode=mode):
                    required = harness.before_contract(self.manifest(), ASSIGNMENT, roles)
                    harness.require(run['before'], required, f'{failing}/{mode} 分派后')

    def test_unpublished_bytes_stay_blocked(self):
        for failing, modes in self.traces.items():
            roles = roles_for(failing)
            manifest = self.manifest()
            first = min(harness.completion(manifest, ASSIGNMENT[name], roles[name])
                        for name in ('ok', 'bad'))
            for mode, run in modes.items():
                with self.subTest(scenario=failing, mode=mode):
                    if run['between'] is not None:
                        required = harness.between_contract(manifest, ASSIGNMENT, roles, first)
                        harness.require(run['between'], required, f'{failing}/{mode} 首个完成刻')
                    if run.get('restored') is not None and run.get('restored_from') is None:
                        required = harness.before_contract(manifest, ASSIGNMENT, roles)
                        # A restart after completion legitimately sees final facts.
                        if run['restored']['recalls']['ok']['state'] != 'running':
                            continue
                        harness.require(run['restored'], required, f'{failing}/{mode} 重开后')

    def test_failure_returns_reservation_but_keeps_delivery(self):
        """The pair ends with one whole object reservable again, one published."""
        for failing, modes in self.traces.items():
            manifest = self.manifest()
            roles = roles_for(failing)
            size_ok, size_bad = (harness.item_of(manifest, roles[name])['size'] for name in ('ok', 'bad'))
            for mode, run in modes.items():
                with self.subTest(scenario=failing, mode=mode):
                    before = run['before']['staging']
                    self.assertEqual(before['reserved'], size_ok + size_bad)
                    self.assertEqual(before['free'], 0)
                    self.assertEqual(run['after']['staging']['reserved'], 0)
                    self.assertEqual(run['after']['staging']['ready'], size_ok)
                    self.assertEqual(run['after']['staging']['free'], manifest['staging_bytes'] - size_ok)
                    self.assertEqual(len(run['after']['events']), 2)

    def test_restart_restores_same_progress(self):
        for failing, modes in self.traces.items():
            for mode, run in modes.items():
                if mode != 'restart_before':
                    continue
                with self.subTest(scenario=failing, mode=mode):
                    required = harness.before_contract(self.manifest(), ASSIGNMENT, roles_for(failing))
                    harness.require(run['restored'], required, f'{failing}/{mode} 完成前重开')

    def test_final_facts_match_contract(self):
        for failing, modes in self.traces.items():
            roles = roles_for(failing)
            for mode, run in modes.items():
                with self.subTest(scenario=failing, mode=mode):
                    required = harness.contract(self.manifest(), ASSIGNMENT, roles)
                    harness.require(run['after'], required, f'{failing}/{mode} 完成')

    def test_traces_agree_across_styles(self):
        for failing, modes in self.traces.items():
            reference = modes['jump']['after']
            for mode, run in modes.items():
                with self.subTest(scenario=failing, mode=mode):
                    harness.require(run['after'], reference, f'{failing}/{mode} 与 jump 对照')

    def test_recovered_quota_accepts_next_dispatch(self):
        for failing, modes in self.traces.items():
            for mode, run in modes.items():
                with self.subTest(scenario=failing, mode=mode):
                    expected = harness.next_expected(self.manifest(), ASSIGNMENT, run['follow']['begin'])
                    self.assertEqual(run['follow']['until'], expected['until'])
                    self.assertEqual(run['follow']['begin'], expected['begin'])
                    self.assertEqual(run['follow']['eject'], expected['eject'])
                    self.assertEqual(run['follow']['staging'], expected['staging'])
                    self.assertEqual(run['follow']['offer'], expected['offer'])
                    self.assertEqual(run['follow']['recall'], expected['recall'])

    def test_observation_actions_do_not_change_facts(self):
        """The observer's own choices must not move ticks, bytes or attribution."""
        for failing, modes in self.traces.items():
            for mode in ('step', 'continuous', 'restart_before'):
                with self.subTest(scenario=failing, mode=mode):
                    run = modes[mode]
                    reference = modes['jump']
                    self.assertEqual(run['after']['recalls'], reference['after']['recalls'])
                    self.assertEqual(run['after']['bytes'], reference['after']['bytes'])
                    self.assertEqual(run['after']['events'], reference['after']['events'])


if __name__ == '__main__':
    unittest.main()
