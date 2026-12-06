"""Self-check for the comparator used by the paired-recall regression.

These cases never touch the product.  They build a trace that matches the
independently derived contract, then inject one defect at a time, proving the
locator reports the first differing recall and tick.  Two classes are covered:

* a defect that every observation style would show (wrong publish tick,
  reservation never released);
* a defect that only one recovery path could produce (swapped action
  attribution in the journal, a drive head lost by the restarting path).

If this module fails, the regression could pass a real defect unnoticed.
"""
import copy
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

import crossing_harness as harness


FIXTURE = 'pair.json'
ASSIGNMENT = {'ok': 'D1', 'bad': 'D2'}


def good_trace(failing='bad'):
    manifest = harness.load_fixture(FIXTURE)
    required = harness.contract(manifest, ASSIGNMENT, {'ok': 'ok', 'bad': failing})
    trace = copy.deepcopy(required)
    trace['bytes'] = {'ok': harness.delivered(manifest, 'ok'), 'bad': None}
    return manifest, trace


class ComparatorTest(unittest.TestCase):
    def assertLocated(self, actual, required, recall, tick):
        message = harness.first_difference(actual, required)
        self.assertIsNotNone(message)
        self.assertIn(f'取回 {recall}', message)
        self.assertIn(f'刻 {tick}', message)

    def test_good_trace_has_no_difference(self):
        _, trace = good_trace()
        self.assertIsNone(harness.first_difference(trace, trace))

    def test_common_defect_publish_tick_drifted(self):
        manifest, trace = good_trace()
        actual = copy.deepcopy(trace)
        actual['recalls']['ok']['finished'] = harness.completion(manifest, 'D1', 'ok') + 1
        self.assertLocated(actual, trace, 'ok', 6)

    def test_common_defect_failure_reservation_kept(self):
        _, trace = good_trace()
        actual = copy.deepcopy(trace)
        actual['staging']['reserved'] = 4
        actual['staging']['free'] = 0
        found = harness.differences(actual, trace)
        self.assertIn('暂存 reserved', found[0][1])
        self.assertEqual(found[0][0], 5)

    def test_common_defect_failure_still_downloadable(self):
        _, trace = good_trace()
        actual = copy.deepcopy(trace)
        actual['bytes']['bad'] = b'\x0a\x0b'
        message = harness.first_difference(actual, trace)
        self.assertIn('取回 bad', message)
        self.assertIn('刻 5', message)

    def test_single_path_defect_swapped_attribution(self):
        _, trace = good_trace()
        actual = copy.deepcopy(trace)
        actual['events'] = [(5, 'ready', 'bad', 'D1', 4), (5, 'failed', 'ok', 'D2', 4)]
        message = harness.first_difference(actual, trace)
        self.assertIn('事件', message)
        self.assertIn('刻 5', message)

    def test_single_path_defect_restart_lost_head(self):
        _, trace = good_trace()
        actual = copy.deepcopy(trace)
        actual['drives']['D2'] = {'reel': None, 'head': 0, 'state': 'parked', 'until': None}
        message = harness.first_difference(actual, trace)
        self.assertIn('驱动 D2', message)

    def test_late_failure_is_placed_at_its_own_tick(self):
        manifest, trace = good_trace('late')
        actual = copy.deepcopy(trace)
        actual['events'] = [trace['events'][0]]
        found = harness.differences(actual, trace)
        self.assertIn('事件数目', found[0][1])
        self.assertEqual(found[0][0], harness.completion(manifest, 'D2', 'late'))

    def test_between_contract_rejects_early_bytes(self):
        manifest, _ = good_trace()
        roles = {'ok': 'ok', 'bad': 'bad'}
        required = harness.between_contract(manifest, ASSIGNMENT, roles, 5)
        actual = copy.deepcopy(required)
        actual['bytes']['ok'] = None  # not yet readable? No: tick 5 is 'ok' completion.
        self.assertIsNotNone(harness.first_difference(actual, required))


if __name__ == '__main__':
    unittest.main()
