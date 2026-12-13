"""Tests of Depravity (reviews/final-round-2026-11-13-14.md section 4): Misfortune v2's arm_tbl core, cap B,
hold_split from e >= 8, the k = 0 stun-save arm and the "first 8/2 dir-open" settled split.

DepravityRefTest: unit test of sim/cells_ref.depravity; the view is faked, the 64-byte memory is real.  The expected
actions follow from the rules in the docstrings of cells_ref.make_depravity and cells/gen_depravity.py.
DepravityGenTest: unit test of cells/gen_depravity.py: the committed asm is the generator's output, the reference
shares its side / beyond squares and HOLD_MIN, paste rules, legacy SSE only.
DepravityMatchTest: integration test, real engine + Depravity + real bots, nothing faked.
(The asm against this reference, under Unicorn, is cells/check_cells.py's job: check_depravity in Buck2.)
"""

import os
import unittest

from .helpers import E
import cells_ref
from .test_vex import CELLS_DIR, EM, FR, EN, View, load

UP, RIGHT, DOWN, LEFT = 0, 1, 2, 3
SLOT0 = cells_ref.MISFORTUNE_SLOT0


def armed_after_bite(te, e0=20):
    """Bite an enemy UP (energy te) at energy e0 with fresh memory: (action, memory after the call)."""
    mem = bytearray(64)
    v = View(e0, (EN, FR, FR, FR), pat=(te, 20, 20, 20))
    return cells_ref.make_depravity()(v, mem), mem


class DepravityRefTest(unittest.TestCase):
    def test_bite_arms_the_slots(self):
        """The bite costs 17 and arms EAT + d at e0, e0 - 2, e0 - 4 and, for k = 1..5 ((te + 1) // 2 - 1), the
        even offsets up to e0 + 2k; the next call at an armed energy bites in 2 instructions."""
        for te, top in ((1, 0), (2, 0), (3, 2), (4, 2), (5, 4), (6, 4), (11, 10), (40, 10)):
            (act, n, t), mem = armed_after_bite(te)
            self.assertEqual((act, n, t), (E.ACT_EAT + UP, 17, 16), te)
            armed = sorted(s - 20 for s in range(51) if mem[SLOT0 + s])
            self.assertEqual(armed, list(range(-4, top + 1, 2)), te)
            p = cells_ref.make_depravity()
            for s in armed:
                v = View(20 + s, (EM, EM, EM, EM))               # any view: the armed slot decides
                self.assertEqual(p(v, bytearray(mem)), (E.ACT_EAT + UP, 2, 1), (te, s))

    def test_settled_split_takes_the_open_side(self):
        """No enemy in sight, e 10 (below gate 1): of the empty neighbours, the one with the fewest friends on its
        side plus a non-empty square beyond it.  UP's side full of friends, DOWN's open: DOWN, 2 steps (not the
        bearing, so a short walk)."""
        v = View(10, (EM, FR, EM, FR))
        for i in cells_ref.DEPRAVITY_SIDE[UP]:
            v.cells[i] = FR
        mem = bytearray(64)
        act = cells_ref.make_depravity()(v, mem)[0]
        self.assertEqual(act, E.ACT_SPLIT + DOWN)
        self.assertEqual((mem[0], mem[1]), (DOWN, 2))

    def test_settled_split_ties_go_forward_8_steps(self):
        """All four sides equally open: the bearing (UP, fresh memory) wins the tie and a first child that goes
        forward walks 8 steps."""
        mem = bytearray(64)
        act = cells_ref.make_depravity()(View(10, (EM, EM, EM, EM)), mem)[0]
        self.assertEqual(act, E.ACT_SPLIT + UP)
        self.assertEqual((mem[0], mem[1]), (UP, 8))

    def test_beyond_square_counts_against_a_side(self):
        """UP and DOWN both empty with empty sides; a wall beyond UP (square 2) makes DOWN the open one."""
        v = View(10, (EM, FR, EM, FR))
        v.cells[2] = E.CELL_WALL
        mem = bytearray(64)
        self.assertEqual(cells_ref.make_depravity()(v, mem)[0], E.ACT_SPLIT + DOWN)

    def test_boxed_cap_b_from_tick_0(self):
        """Boxed (no empty or enemy neighbour) at tick 0: the same action as Misfortune v2's cap B (no T_FEED gate)."""
        for e in (5, 16, 30, 49, 50):
            for pat in ((20, 20, 20, 20), (47, 48, 49, 10), (5, 30, 49, 49)):
                v = View(e, (FR, FR, FR, FR), pat=pat)
                got = cells_ref.make_depravity()(v, bytearray(64))[0]
                want = cells_ref.make_misfortune2()(v, bytearray(64))[0]
                self.assertEqual(got, want, (e, pat))


class DepravityGenTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.check = load('check_cells')
        cls.gen = load('gen_depravity')
        cls.src = cls.gen.generate()

    def test_source_matches_the_committed_asm(self):
        with open(os.path.join(CELLS_DIR, 'depravity.asm'), newline='') as f:
            self.assertEqual(f.read(), self.src)

    def test_reference_shares_the_generators_constants(self):
        self.assertEqual(cells_ref.DEPRAVITY_SIDE, self.gen.SIDE)
        self.assertEqual(cells_ref.DEPRAVITY_BEYOND, self.gen.BEYOND)
        self.assertEqual(cells_ref.DEPRAVITY_HOLD_MIN, self.gen.HOLD_MIN)

    def test_paste_rules_and_isa(self):
        ops = self.check.mnemonics(self.src)
        self.assertLess(len(self.src.encode()), 64 * 1024)
        self.assertEqual(ops - self.check.ALLOWED, set())
        self.assertFalse(any(o.startswith('v') for o in ops))
        self.assertNotIn('popcnt', ops)                       # popcount by pop8_tbl (SSE2 only)


class DepravityMatchTest(unittest.TestCase):
    def test_plays_a_match(self):
        import bots
        eng = E.Engine([cells_ref.make_depravity(), cells_ref.schism, bots.hunter], width=64, height=64, seed=3,
                       max_ticks=300)
        eng.run()
        for c in range(2):
            self.assertEqual(eng.faults[c], {})
            self.assertGreater(eng.pop[c], 20)


if __name__ == '__main__':
    unittest.main()
