"""Tests of tools/search/opening_search.py (the solo opening search behind Depravity's settled split).

OpeningRuleTest: unit test of make()'s policy; the view is faked.  Regression anchor: "first 8/2 dir-open"
(dir_rule='open') is the rule Depravity ships (cells/gen_depravity.py), so on every settled view (no enemy in sight,
an empty neighbour, 5 <= e < 16, fresh memory) it must pick the same direction and walker length as
sim/cells_ref.depravity, which check_depravity holds to the asm.
RunTest: integration test of run(), the real engine with one colony from a fixed start, nothing faked.
Run from the repo root:  python -m unittest discover -s tools/tests
"""
import itertools
import os
import random
import sys
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
for p in (os.path.join(REPO, 'tools', 'search'), os.path.join(REPO, 'sim')):
    if p not in sys.path:
        sys.path.insert(0, p)
import opening_search as O  # noqa: E402
import cells_ref  # noqa: E402

EM, FR, WA = 0, 1, 3


class View(object):
    def __init__(self, energy, cells, pos=(30, 31), tick=0):
        self.energy, self.cells, self.tick = energy, list(cells), tick
        self.energies = [0] * 25
        self.energies[12] = energy
        self.x, self.y = pos


def settled_views(n=3000, seed=7):
    """Friends, walls and empty squares only (no enemy), at least one empty neighbour, e in 5..15."""
    rnd = random.Random(seed)
    for _ in range(n):
        c = [rnd.choice((EM, EM, FR, FR, WA)) for _ in range(25)]
        c[12] = FR
        if all(c[i] != EM for i in O.IDX):
            c[O.IDX[rnd.randrange(4)]] = EM
        yield View(rnd.randrange(5, 16), c)


class OpeningRuleTest(unittest.TestCase):
    def test_squares_are_depravitys(self):
        self.assertEqual(O.SIDE, cells_ref.DEPRAVITY_SIDE)
        self.assertEqual(O.BEYOND, cells_ref.DEPRAVITY_BEYOND)
        self.assertEqual(O.IDX, tuple(cells_ref.VIEW_DIR[d] for d in range(4)))

    def test_first_8_2_dir_open_is_depravitys_settled_split(self):
        sketch = O.make(dir_rule='open')
        dep = cells_ref.make_depravity()
        dirs = set()
        for v in settled_views():
            m1, m2 = bytearray(64), bytearray(64)
            a1, a2 = sketch(v, m1)[0], dep(v, m2)[0]
            self.assertEqual(a1, a2, (v.energy, v.cells))
            self.assertEqual((m1[0], m1[1]), (m2[0], m2[1]), (v.energy, v.cells))
            dirs.add((a1, m1[1]))
        self.assertEqual({a & 0xF0 for a, _ in dirs}, {O.SPLIT})
        self.assertEqual({k for _, k in dirs}, {2, 8})

    def test_open_side_and_steps(self):
        """UP's side full of friends, DOWN open: dir-open turns DOWN (2 steps); the plain rule keeps the bearing UP
        (8 steps: a first child that goes forward)."""
        c = [EM] * 25
        c[12] = FR
        c[13] = c[11] = FR
        for i in O.SIDE[O.UP]:
            c[i] = FR
        mem = bytearray(64)
        self.assertEqual(O.make(dir_rule='open')(View(10, c), mem)[0], O.SPLIT + O.DOWN)
        self.assertEqual(mem[1], 2)
        mem = bytearray(64)
        self.assertEqual(O.make()(View(10, c), mem)[0], O.SPLIT + O.UP)
        self.assertEqual(mem[1], 8)

    def test_walker_moves_then_stops(self):
        """After a split the child (memory copied, elsewhere) walks its 8 steps along the bearing, then, below the
        split energy, rests."""
        pol = O.make()
        mem = bytearray(64)
        c = [EM] * 25
        c[12] = FR
        pol(View(10, c, pos=(30, 31)), mem)                 # split UP, 8 steps
        acts = [pol(View(3, c, pos=(30, 30 - k)), mem)[0] for k in range(9)]
        self.assertEqual(acts[:8], [O.MOVE + O.UP] * 8)
        self.assertEqual(acts[8], O.REST)                   # steps used up, e < 5: rest
        self.assertEqual(mem[1], 0)

    def test_split_min_and_boxed_feed(self):
        open4 = [EM if i in O.IDX else FR for i in range(25)]
        self.assertEqual(O.make()(View(4, open4), bytearray(64))[0], O.REST)            # e < 5: no split
        self.assertEqual(O.make(split_min=8)(View(7, open4), bytearray(64))[0], O.REST)
        c = [FR] * 25
        c[6] = EM                                           # boxed, UP's ring (6, 8, 2) has an empty square
        self.assertEqual(O.make()(View(6, c), bytearray(64))[0], O.FEED + O.UP)
        self.assertEqual(O.make(feed=0)(View(6, c), bytearray(64))[0], O.REST)


class RunTest(unittest.TestCase):
    def test_run_counts_cells_at_each_tick(self):
        for kw in (dict(dir_rule='open'), None):
            name, pops = O.run(('x', kw, O.STARTS[0]))
            self.assertEqual(name, 'x')
            self.assertEqual(len(pops), len(O.TICKS))
            self.assertEqual(pops, sorted(pops))            # alone on the board: nothing dies
            self.assertGreater(pops[-1], 10)

    def test_every_set_builds_a_policy(self):
        for name, kw in itertools.chain(O.SETS['a'], O.SETS_B):
            if kw is not None:
                self.assertTrue(callable(O.make(**kw)), name)


if __name__ == '__main__':
    unittest.main()
