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


def _agg(points, wins, place, pop, games=16, faults=0, insn=50 * 1000, calls=1000, insn_max=140, **tel):
    return {'games': games, 'points': points, 'wins': wins, 'place': place, 'pop': pop, 'faults': faults,
            'insn': insn, 'calls': calls, 'insn_max': insn_max, 'tel': collections.Counter(tel)}


class GateTest(unittest.TestCase):
    """Unit tests of the AC-2..AC-4 gate evaluators (plans/siectf-dethrone/build/implementation-plan.md Task 5) on
    synthetic aggregates; thresholds come from the plan's acceptance criteria, not from the code."""

    def gate(self, name):
        fn = getattr(bench(self), name, None)
        if fn is None:
            self.fail('dysphoria_bench.%s does not exist yet' % name)
        return fn

    def test_ac2_strict_uniform_and_corner_margin(self):
        ac2 = self.gate('ac2_gates')
        base = {'t60_pop': 1000, 't100_pop': 3000, 't60_area': 2000, 't60_frontier': 300}

        def row(k):
            return {'uniform': {m: v * k for m, v in base.items()}, 'corner': {m: v * k for m, v in base.items()}}

        table = {'dysphoria': row(1.2), 'doctrine': row(1.0), 'famine': row(1.0), 'misfortune2': row(0.9)}
        rows = ac2(table)
        self.assertEqual(len(rows), 3 * 4 + 2)
        self.assertEqual([n for n, ok, _ in rows if not ok], [])
        table['dysphoria']['uniform']['t60_area'] = 2000          # a tie is not "strictly greater"
        table['dysphoria']['corner']['t100_pop'] = 3400           # below 1.15 x 3000
        self.assertEqual(sorted(n for n, ok, _ in ac2(table) if not ok),
                         ['corner t100_pop >= 1.15 x doctrine', 'uniform t60_area > doctrine',
                          'uniform t60_area > famine'])

    def test_ac3_1v1_and_mix(self):
        ac3 = self.gate('ac3_gates')
        agg = {'dysphoria': _agg(30, 12, 20, 2500), 'doctrine': _agg(18, 4, 28, 1500)}
        rows = ac3(agg)
        self.assertEqual(len(rows), 4 + 2)                         # points/wins/place/pop + both bots' faults
        self.assertEqual([n for n, ok, _ in rows if not ok], [])
        agg['doctrine']['faults'] = 1
        self.assertEqual([n for n, ok, _ in ac3(agg) if not ok], ['faults doctrine == 0'])
        mix = {'dysphoria': _agg(0, 8, 28, 2000), 'doctrine': _agg(0, 4, 40, 1500, faults=2),
               'famine': _agg(0, 2, 44, 1200), 'misfortune2': _agg(0, 2, 48, 1000)}
        rows = ac3(mix, mix=True)
        self.assertEqual(len(rows), 3 * 3 + 1)                     # no points rows; only our own faults
        self.assertEqual([n for n, ok, _ in rows if not ok], [])

    def test_ac4_economy_and_budget(self):
        ac4 = self.gate('ac4_gates')
        mine = dict(ticks=1000, inner_sum=4600, inner_n=100, feeds_inner=100, feeds_front=400, eats=100,
                    eats_empty=5, eats_friend=10, deaths_beside=50, cap_dt1=20)
        ref = dict(ticks=1000, inner_sum=3300, inner_n=100, feeds_inner=1200, feeds_front=20, eats=40,
                   eats_empty=8, eats_friend=500, deaths_beside=50, cap_dt1=5)
        agg = {'dysphoria': _agg(0, 0, 1, 1, **mine), 'doctrine': _agg(0, 0, 1, 1, **ref)}
        rows = ac4(agg)
        self.assertEqual(len(rows), 8)
        self.assertEqual([n for n, ok, _ in rows if not ok], [])
        agg['dysphoria']['insn'] = 56 * 1000                       # avg insn 56 > 55
        agg['dysphoria']['tel']['eats_empty'] = 20                 # 0.20 is not below doctrine's 0.20
        self.assertEqual(sorted(n for n, ok, _ in ac4(agg) if not ok), ['avg insn <= 55', 'empty_eat < doctrine'])


if __name__ == '__main__':
    unittest.main()
