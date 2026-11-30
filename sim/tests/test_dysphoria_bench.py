"""Tests of sim/dysphoria_bench.py.  test_start_sets / test_growth_one... / test_selfplay... are integration smoke
tests (real engine, real cells_ref policies, tiny runs); test_telemetry_classifies_eats is a unit test on a faked
engine.

    cd sim && python3 -m unittest tests.test_dysphoria_bench -v
"""

import collections
import importlib
import unittest

import engine as E

UP, RIGHT, DOWN, LEFT = 0, 1, 2, 3


def bench(test):
    try:
        return importlib.import_module('dysphoria_bench')
    except ModuleNotFoundError as ex:
        if ex.name != 'dysphoria_bench':
            raise
        test.fail('sim/dysphoria_bench.py does not exist yet')


class _FakeEng(object):
    """3-wide padded grid, cell 0 (colony 0) at index 4: UP is a wall, RIGHT a living friend (cell 1), DOWN an enemy
    (cell 2, colony 1) killed earlier this tick (it keeps its square until the engine's end-of-tick tidy), LEFT empty."""

    def __init__(self):
        W, M = E.GRID_WALL, E.GRID_EMPTY
        self.PW, self.dirs = 3, (-3, 1, 3, -1)
        self.grid = [W, W, W, M, 0, 1, W, 2, W]
        self.c_pos, self.c_col, self.c_alive = [4, 5, 7], [0, 0, 1], [True, True, False]
        self.act_hook = None


class BenchTest(unittest.TestCase):
    def test_telemetry_classifies_eats(self):
        B = bench(self)
        eng = _FakeEng()
        tel = B.Telemetry(eng, 2)
        # targets exactly as sim/engine.py passes them: the living friend's id, else -1
        for d, target in ((UP, -1), (RIGHT, 1), (DOWN, -1), (LEFT, -1)):
            eng.act_hook(B.TMIN, 0, E.ACT_EAT | d, target)
        c = tel.c[0]
        self.assertEqual((c['eats'], c['eats_friend'], c['eats_empty']), (3, 1, 1))
        # friend (hold) eats never dilute the empty-bite rate
        rates = B.tel_rates(collections.Counter(eats=4, eats_empty=1, eats_friend=100))
        self.assertEqual(rates['empty_eat'], 0.25)

    def test_start_sets(self):
        B = bench(self)
        self.assertEqual(B.uniform_starts(5, 1), B.uniform_starts(5, 1))
        cs = B.corner_starts(20, 1)
        self.assertEqual(len(cs), 20)
        self.assertTrue(all(min(x, y, 63 - x, 63 - y) <= B.MIN_WALL for x, y in cs))

    def test_growth_one_reports_t60_and_final(self):
        B = bench(self)
        spec, start, out = B.growth_one(('dysphoria', (30, 30), 61))
        self.assertEqual(spec, 'dysphoria')
        pop, area, frontier = out[60]
        self.assertGreater(pop, 100)
        self.assertGreaterEqual(area, pop)
        self.assertGreater(frontier, 0)

    def test_selfplay_rotates_seats_and_collects_telemetry(self):
        B = bench(self)
        base, rows = B.run_games(['dysphoria', 'doctrine'], [3], ticks=40, jobs=1, telemetry=True)
        self.assertEqual([r[0] for r in rows], [['dysphoria', 'doctrine'], ['doctrine', 'dysphoria']])
        agg = B.aggregate(base, rows)
        self.assertEqual(agg['dysphoria']['games'], 2)
        for key in ('ticks', 'feeds_front', 'feeds_inner', 'eats', 'eats_friend', 'eats_empty', 'deaths_beside',
                    'cap_dt1'):
            self.assertIn(key, agg['dysphoria']['tel'])


if __name__ == '__main__':
    unittest.main()
