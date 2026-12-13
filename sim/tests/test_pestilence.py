"""Tests of Pestilence (designs.md 11.2, change 1 only): Schism plus move refills.

PestilenceRefTest: unit test of sim/cells_ref.pestilence; the view is faked.  The rule, stated here on its own: with
no enemy neighbour, a freed empty neighbour (an enemy beside or beyond it, SCOURGE_FREED_BY) and e >= 20, MOVE where
Schism would split; every other action is Schism's, and every path after the bite costs 2 more instructions.
PestilenceGenTest: unit test of cells/gen_pestilence.py: the committed asm is the generator's output, it is Schism's
source plus exactly the move check, the move block and mv_tbl, and mv_tbl holds 20 on the refill masks only.
PestilenceMatchTest: integration test, real engine + Pestilence + real bots, nothing faked.
(The asm against this reference, under Unicorn, is cells/check_cells.py's job: check_pestilence in Buck2.)
"""

import itertools
import os
import unittest

from .helpers import E
import cells_ref
from .test_vex import CELLS_DIR, EM, FR, EN, WA, View, load

UP, RIGHT, DOWN, LEFT = 0, 1, 2, 3
ENERGIES = (0, 5, 11, 12, 15, 16, 19, 20, 21, 35, 50)
FAR = ((), (6,), (8,), (14,), (16,), (10,), (2,), (22,), (6, 18), (0, 24))


def views():
    """Every 4-neighbour pattern x a few enemy spots off the neighbours x energies around the thresholds."""
    for types in itertools.product((EM, FR, EN, WA), repeat=4):
        for far in FAR:
            for e in ENERGIES:
                yield View(e, types, far)


def freed(v):
    c = v.cells
    return [d for d in range(4) if c[cells_ref.VIEW_DIR[d]] == EM
            and any(c[i] == EN for i in cells_ref.SCOURGE_FREED_BY[d])]


class PestilenceRefTest(unittest.TestCase):
    def test_rule_examples(self):
        p = cells_ref.pestilence
        v = View(20, (EM, FR, FR, FR), far=(6,))           # UP empty, an enemy beside it: a refill square
        self.assertEqual(p(v, None)[0], E.ACT_MOVE + UP)
        v = View(19, (EM, FR, FR, FR), far=(6,))           # same square, e < 20: Schism's refill split
        self.assertEqual(p(v, None)[0], E.ACT_SPLIT + UP)
        v = View(40, (EM, FR, FR, FR))                     # empty but not freed: a plain split, never a move
        self.assertEqual(p(v, None)[0], E.ACT_SPLIT + UP)
        v = View(40, (EN, EM, FR, FR), far=(8,))           # an enemy neighbour: the bite comes first
        self.assertEqual(p(v, None)[0] & 0xF0, E.ACT_EAT)

    def test_schism_plus_moves(self):
        nmove = 0
        for v in views():
            got, want = cells_ref.pestilence(v, None), cells_ref.schism(v, None)
            if any(v.cells[i] == EN for i in (7, 13, 17, 11)):
                self.assertEqual(got, want, (v.energy, v.cells))           # bite: unchanged
                continue
            self.assertEqual(got[1:], (want[1] + 2, want[2] + 2), (v.energy, v.cells))
            if freed(v) and v.energy >= cells_ref.PESTILENCE_MOVE_MIN:
                self.assertEqual(want[0] & 0xF0, E.ACT_SPLIT, (v.energy, v.cells))
                self.assertEqual(got[0], want[0] - E.ACT_SPLIT + E.ACT_MOVE, (v.energy, v.cells))
                nmove += 1
            else:
                self.assertEqual(got[0], want[0], (v.energy, v.cells))
        self.assertGreater(nmove, 0)

    def test_move_min(self):
        self.assertEqual(cells_ref.PESTILENCE_MOVE_MIN, load('gen_pestilence').MOVE_MIN)


class PestilenceGenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.check = load('check_cells')
        cls.gen = load('gen_pestilence')
        cls.src = cls.gen.generate()

    def test_source_matches_the_committed_asm(self):
        with open(os.path.join(CELLS_DIR, 'pestilence.asm'), newline='') as f:
            self.assertEqual(f.read(), self.src)

    def test_schism_plus_the_move_parts_only(self):
        g = self.gen
        src = self.src
        self.assertEqual(src.count(g.MOVE_CHECK % g.MOVE_MIN + g.ACT_LOAD), 1)       # check right before the load
        self.assertEqual(src.count(g.MOVE + 'rest:\n'), 1)                          # move block before rest:
        back = (src.replace(g.MOVE_CHECK % g.MOVE_MIN, '').replace(g.MOVE, '').replace(g.HEAD_TO, g.HEAD_FROM)
                .replace(g.COUNTS_TO, '').replace('; refill / split: 13 instructions', '; refill / split: 11 instructions'))
        back = back[:back.index('\n; ---- mv_tbl')].rstrip('\n') + '\n'
        self.assertEqual(back, load('gen_schism').generate().rstrip('\n') + '\n')

    def test_move_table_is_the_refill_masks(self):
        H = load('gen_schism')
        act, thr = load('lib_refill').refill_tables(H.REFILL_MIN, H.THREAT_MIN)
        rmin = min(H.REFILL_MIN, H.THREAT_MIN)
        refill = {m for m in act if act[m] and thr[m] == rmin}
        mt = self.gen.move_table()
        self.assertTrue(refill)
        self.assertEqual(set(mt), refill)
        self.assertEqual(set(mt.values()), {self.gen.MOVE_MIN})
        self.assertIn('mv_tbl:', self.src)

    def test_paste_rules_and_isa(self):
        ops = self.check.mnemonics(self.src)
        self.assertLess(len(self.src.encode()), 64 * 1024)
        self.assertEqual(ops - self.check.ALLOWED, set())
        self.assertFalse(any(o.startswith('v') for o in ops))


class PestilenceMatchTest(unittest.TestCase):
    def test_plays_a_match_and_moves(self):
        import bots
        moves = [0]

        def counted(view, mem):
            r = cells_ref.pestilence(view, mem)
            moves[0] += r[0] & 0xF0 == E.ACT_MOVE
            return r
        eng = E.Engine([counted, cells_ref.schism, bots.hunter], width=64, height=64, seed=3, max_ticks=300)
        eng.run()
        for c in range(2):
            self.assertEqual(eng.faults[c], {})
            self.assertGreater(eng.pop[c], 20)
        self.assertGreater(moves[0], 0)


if __name__ == '__main__':
    unittest.main()
