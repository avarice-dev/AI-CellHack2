"""Tests of cells/gen_dysphoria.py and the generated cells/dysphoria.asm (plan Task 3).  Unit tests of the
generator text plus one integration test that runs cells/check_cells.py on the committed file's NASM outputs in
cells/build/ (it also runs the Dysphoria parity sweeps and mutants).  Assemble first:
`cells/check.sh --only dysphoria`.

    uv run python cells/test_gen_dysphoria.py -v
"""

import importlib
import os
import re
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(ROOT, 'sim'))
import cells_ref  # noqa: E402

ASM = os.path.join(HERE, 'dysphoria.asm')
SYNC = ('K_ROOT', 'K_LONG', 'K_SHORT', 'K_MAX', 'REFILL_MIN', 'THREAT_MIN', 'HOLD_MIN', 'T_NOFEED',
        'FEED_MIN', 'FEED_CEIL', 'FEED_MARGIN', 'LIFT_DONOR_MIN', 'LIFT_LO', 'LIFT_HI', 'HOLD_FLOOR')


class GenDysphoriaTest(unittest.TestCase):
    def gen(self):
        try:
            return importlib.import_module('gen_dysphoria')
        except ModuleNotFoundError as ex:
            if ex.name != 'gen_dysphoria':
                raise
            self.fail('cells/gen_dysphoria.py does not exist yet')

    def test_generate_is_deterministic_and_small(self):
        g = self.gen()
        src = g.generate()
        self.assertEqual(src, g.generate())
        self.assertLess(len(src.encode()), 65536)                    # REQ-001 source limit

    def test_constants_match_reference(self):
        g = self.gen()
        for name in SYNC:
            self.assertEqual(getattr(g, name), getattr(cells_ref, 'DYSPHORIA_' + name), name)

    def test_committed_asm_is_generator_output(self):
        g = self.gen()
        self.assertTrue(os.path.exists(ASM), 'cells/dysphoria.asm has not been generated')
        with open(ASM, newline='') as f:
            self.assertEqual(f.read(), g.generate())

    def test_assembles_within_limits_with_allowed_mnemonics(self):
        self.gen()
        self.assertTrue(os.path.exists(ASM), 'cells/dysphoria.asm has not been generated')
        r = subprocess.run([sys.executable, os.path.join(HERE, 'check_cells.py'), 'check', '--only', 'dysphoria'],
                           cwd=ROOT, capture_output=True, text=True,
                           env=dict(os.environ, PYTHONPATH=os.pathsep.join(sys.path)))  # this interpreter's packages
        out = r.stdout + r.stderr
        self.assertEqual(r.returncode, 0, out[-3000:])
        self.assertIn('ALL CHECKS PASSED', out)
        m = re.search(r'binary (\d+) bytes', out)
        self.assertIsNotNone(m, out[-3000:])
        self.assertLessEqual(int(m.group(1)), 32768)                 # REQ-001 binary limit


if __name__ == '__main__':
    unittest.main()
