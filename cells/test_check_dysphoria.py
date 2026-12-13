"""Integration test of the Dysphoria block of cells/check_cells.py (plan Task 4): runs
`check_cells.py check --only dysphoria` (Unicorn) on the NASM outputs in cells/build/ and asserts the REQ-001 /
REQ-007 evidence it prints.  Assemble first: `cells/check.sh --only dysphoria`.

    uv run python cells/test_check_dysphoria.py -v
"""

import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


class CheckDysphoriaTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        r = subprocess.run([sys.executable, os.path.join(HERE, 'check_cells.py'), 'check', '--only', 'dysphoria'],
                           cwd=ROOT, capture_output=True, text=True,
                           env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path)))  # this interpreter's packages
        cls.code, cls.out = r.returncode, r.stdout + r.stderr

    def test_checker_passes(self):
        self.assertEqual(self.code, 0, self.out[-3000:])
        self.assertIn('ALL CHECKS PASSED', self.out)

    def test_static_checks_ran(self):
        self.assertRegex(self.out, r'esi-indexed operands: \d+, all 0x67')

    def test_unicorn_parity_at_least_40000_cases_no_mismatch(self):
        m = re.search(r'dysphoria unicorn diff: (\d+) cases, (\d+) mismatches', self.out)
        self.assertIsNotNone(m, 'no "dysphoria unicorn diff" line')
        self.assertGreaterEqual(int(m.group(1)), 40000)
        self.assertEqual(int(m.group(2)), 0)

    def test_every_path_under_150_instructions(self):
        m = re.search(r'max count per sweep: (.*)', self.out)
        self.assertIsNotNone(m, 'no "max count per sweep" line')
        counts = [int(v) for v in re.findall(r' (\d+)(?=,|$)', ' ' + m.group(1).strip())]
        self.assertTrue(counts)
        self.assertLess(max(counts), 150)

    def test_planted_mutants_all_caught(self):
        res = re.findall(r'^  mutant (.+?)\s*: (CAUGHT|NOT CAUGHT) \(', self.out, re.M)
        self.assertGreaterEqual(len(res), 4, 'fewer than 4 planted mutants ran')
        self.assertEqual([n for n, v in res if v != 'CAUGHT'], [])


if __name__ == '__main__':
    unittest.main()
