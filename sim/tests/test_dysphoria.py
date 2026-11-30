"""Tests of Dysphoria's reference model (sim/cells_ref.make_dysphoria).  Unit tests: view and memory are faked.
Expected results come from plans/siectf-dethrone/build/requirements.md (REQ-002..REQ-006, EM-1..EM-7) and the
instruction-count contract in plans/siectf-dethrone/build/implementation-plan.md, not from the policy.

    cd sim && python3 -m unittest tests.test_dysphoria -v
"""

import random
import unittest

import cells_ref as K
import policies

UP, RIGHT, DOWN, LEFT = 0, 1, 2, 3
IDX = (7, 13, 17, 11)
EM, FR, EN, WA = 0, 1, 2, 3
REST, MOVE, SPLIT, EAT, FEED = 0x01, 0x10, 0x20, 0x30, 0x40
VALID = {0x00, 0x01} | {b + d for b in (MOVE, SPLIT, EAT, FEED) for d in range(4)}


class View(object):
    def __init__(self, energy, tick=500, x=30, y=31, w=64, h=64, fill=EM, rand=0):
        self.cells = [fill] * 25
        self.cells[12] = FR
        self.energies = [0] * 25
        self.energies[12] = energy
        self.energy, self.tick, self.x, self.y, self.w, self.h, self.rand = energy, tick, x, y, w, h, rand

    def put(self, idx, kind, en=0):
        self.cells[idx] = kind
        self.energies[idx] = en
        return self


def board_view(x, y, energy=10, tick=0, w=64, h=64):
    """Empty board around (x, y); squares off the board are walls."""
    v = View(energy, tick=tick, x=x, y=y, w=w, h=h)
    for i in range(25):
        xx, yy = x + i % 5 - 2, y + i // 5 - 2
        if not (0 <= xx < w and 0 <= yy < h):
            v.cells[i] = WA
    v.cells[12] = FR
    return v


def boxed_view(energy, friend_en, ring=None, tick=500):
    """Boxed: every square a friend (energy 50) except the orthogonal friends' energies friend_en[d] and the
    squares listed in ring ({view idx: EM or EN})."""
    v = View(energy, tick=tick, fill=FR)
    v.energies = [50] * 25
    v.energies[12] = energy
    for d in range(4):
        v.energies[IDX[d]] = friend_en[d]
    for sq, kind in (ring or {}).items():
        v.put(sq, kind, 0 if kind == EM else 20)
    return v


def tag(x, y):
    return ((x | y << 16) + 1).to_bytes(4, 'little')


def mem(bear=0, steps=0, flags=0, last=None):
    m = bytearray(64)
    m[0], m[1], m[2] = bear, steps, flags
    if last is not None:
        m[4:8] = tag(*last)
    return m


class DysphoriaTestCase(unittest.TestCase):
    """Fails, rather than errors, while the reference model is missing."""

    def setUp(self):
        self.assertTrue(hasattr(K, 'make_dysphoria'), 'cells_ref.make_dysphoria is not implemented')
        self.p = K.make_dysphoria()


class OpeningTest(DysphoriaTestCase):
    def test_em1_corner_start_orients_to_farthest_wall_clockwise(self):
        m = mem()
        a, n, t = self.p(board_view(2, 3), m)            # dU 3, dR 61, dD 60, dL 2
        self.assertEqual(a, SPLIT + RIGHT)
        self.assertEqual(m[0], RIGHT)
        self.assertEqual(m[1], K.DYSPHORIA_K_ROOT)
        self.assertEqual(m[2], 0b0011)                    # init + CW (rot 1 << 1); root-spoke bit 3 already cleared
        self.assertEqual(bytes(m[4:8]), tag(2, 3))
        self.assertLess(n, 150)

    def test_em2_origin_corner_never_aliases_and_never_splits_into_a_wall(self):
        v, m = board_view(0, 0), mem()
        a, _, _ = self.p(v, m)
        self.assertEqual(a, SPLIT + RIGHT)                 # dR 63 beats dU 0; dD 63 ties dR and loses (U, R, D, L)
        self.assertEqual(v.cells[IDX[a & 3]], EM)
        self.assertEqual(bytes(m[4:8]), (1).to_bytes(4, 'little'))

    def test_counter_clockwise_rotation_when_ccw_axis_is_roomier(self):
        m = mem()
        a, _, _ = self.p(board_view(2, 60), m)           # dU 60, dR 61, dD 3, dL 2: bear RIGHT, CW (D 3) < CCW (U 60)
        self.assertEqual(a, SPLIT + RIGHT)
        self.assertEqual(m[2], 0b0111)                    # init + rot 3 << 1

    def test_orientation_tie_prefers_up_then_rotation_ccw(self):
        m = mem()
        a, _, _ = self.p(board_view(32, 32), m)          # dU 32, dR 31, dD 31, dL 32: UP (ties with L, U first)
        self.assertEqual(a, SPLIT + UP)
        self.assertEqual(m[2], 0b0111)                    # CW (R 31) < CCW (L 32)

    def test_orientation_runs_once_then_later_children_rotate_short(self):
        v, m = board_view(2, 3), mem()
        self.p(v, m)
        a, _, _ = self.p(v, m)                            # same square again: a later child
        self.assertEqual(a, SPLIT + DOWN)                 # (RIGHT + CW) & 3
        self.assertEqual(m[1], K.DYSPHORIA_K_SHORT)
        self.assertEqual(m[2], 0b0011)

    def test_later_child_rotates_counter_clockwise(self):
        m = mem(bear=RIGHT, flags=0b0111, last=(30, 31))
        a, _, _ = self.p(View(10), m)
        self.assertEqual(a, SPLIT + UP)                   # (RIGHT + 3) & 3
        self.assertEqual(m[1], K.DYSPHORIA_K_SHORT)

    def test_first_child_of_a_settled_cell_walks_long_on_its_bearing(self):
        m = mem(bear=LEFT, flags=0b0011, last=(5, 5))
        a, _, _ = self.p(View(10), m)
        self.assertEqual(a, SPLIT + LEFT)
        self.assertEqual(m[1], K.DYSPHORIA_K_LONG)
        self.assertEqual(bytes(m[4:8]), tag(30, 31))

    def test_plus2_lane_preferred_over_a_blocked_forward_lane(self):
        m = mem(bear=UP, flags=0b0011, last=(5, 5))
        a, _, _ = self.p(View(10).put(2, FR, 9), m)       # UP open, UP2 friend; RIGHT and RIGHT2 open
        self.assertEqual(a, SPLIT + RIGHT)

    def test_walker_moves_straight_in_39(self):
        m = mem(bear=DOWN, steps=4, flags=0b0011, last=(5, 5))
        self.assertEqual(self.p(View(10), m), (MOVE + DOWN, 39, 39))
        self.assertEqual(m[1], 3)

    def test_blocked_walker_stops_and_settles(self):
        m = mem(bear=DOWN, steps=4, flags=0b0011, last=(5, 5))
        a, _, _ = self.p(View(10).put(IDX[DOWN], FR, 9), m)
        self.assertEqual(a, SPLIT + LEFT)                 # first open +2 lane clockwise from DOWN
        self.assertEqual(m[1], K.DYSPHORIA_K_LONG)

    def test_low_energy_settled_cell_rests(self):
        self.assertEqual(self.p(View(4), mem(flags=0b0011, last=(5, 5)))[0], REST)

    def test_no_random_scout_rule(self):
        a = self.p(View(10, rand=0), mem(bear=RIGHT, flags=0b0011, last=(30, 31)))
        b = self.p(View(10, rand=255), mem(bear=RIGHT, flags=0b0011, last=(30, 31)))
        self.assertEqual(a, b)


class CombatTest(DysphoriaTestCase):
    def test_armed_bite_is_two_instructions(self):
        m = mem()
        m[13 + 48] = EAT + UP
        self.assertEqual(self.p(View(48), m), (EAT + UP, 2, 1))

    def test_first_bite_arms_tight_k_window_in_17(self):
        m = mem()
        v = View(30).put(IDX[UP], EN, 20)                 # te 20: k = min(K_MAX, 9)
        self.assertEqual(self.p(v, m), (EAT + UP, 17, 15))
        k = K.DYSPHORIA_K_MAX
        armed = {e for e in range(51) if m[13 + e]}
        self.assertEqual(armed, set(range(26, 30 + 2 * k + 1, 2)))
        self.assertEqual(m[8], 30)
        self.assertEqual(m[63], 0)

    def test_k_max_parameter_caps_the_window(self):
        m = mem()
        K.make_dysphoria(k_max=2)(View(30).put(IDX[UP], EN, 40), m)
        self.assertEqual({e for e in range(51) if m[13 + e]}, {26, 28, 30, 32, 34})

    def test_slot_50_is_never_armed(self):
        m = mem()
        self.p(View(46).put(IDX[UP], EN, 40), m)          # pattern reaches e0 + 6 = 52
        self.assertEqual(m[63], 0)
        self.assertNotEqual(self.p(View(50), m)[1], 2)

    def test_gate1_refill_fires_at_refill_min_in_15(self):
        v = View(K.DYSPHORIA_REFILL_MIN).put(14, EN, 20)  # RIGHT is empty and was freed (enemy at 14)
        self.assertEqual(self.p(v, mem())[:2], (SPLIT + RIGHT, 15))
        v = View(K.DYSPHORIA_REFILL_MIN - 1).put(14, EN, 20)
        self.assertNotEqual(self.p(v, mem(flags=0b0011, last=(5, 5)))[1], 15)

    def test_diagonal_prey_hold(self):
        def v(e):                                         # UP / LEFT (the squares 6 would free) taken: no refill
            return View(e).put(6, EN, 20).put(IDX[UP], FR, 30).put(IDX[LEFT], FR, 30)
        self.assertEqual(self.p(v(9), mem())[0], REST)
        self.assertEqual(self.p(v(10), mem())[0], SPLIT + DOWN)   # gate 1's (unfreed) action, from HOLD_MIN


class BoxedTest(DysphoriaTestCase):
    def test_zero_feed_before_tick_120_in_21(self):
        self.assertEqual(self.p(boxed_view(50, (10, 10, 10, 10), tick=119), mem())[:2], (REST, 21))

    def test_no_orthogonal_friend_exits_in_26(self):
        self.assertEqual(self.p(View(50, fill=WA), mem())[:2], (REST, 26))

    def test_em3_deep_interior_rests_in_55(self):
        self.assertEqual(self.p(boxed_view(50, (49, 50, 49, 50)), mem())[:2], (REST, 55))

    def test_em4_downhill_feed_to_injured_front(self):
        v = boxed_view(48, (30, 48, 49, 49), ring={14: EN})
        self.assertEqual(self.p(v, mem())[0], FEED + UP)

    def test_gradient_margin_boundary(self):
        m = K.DYSPHORIA_FEED_MARGIN
        self.assertEqual(self.p(boxed_view(30 + m, (30, 50, 50, 50)), mem())[0], FEED + UP)
        self.assertEqual(self.p(boxed_view(30 + m - 1, (30, 50, 50, 50)), mem())[0], REST)

    def test_feed_ceiling_47(self):
        self.assertEqual(self.p(boxed_view(50, (47, 50, 50, 50)), mem())[0], FEED + UP)
        self.assertEqual(self.p(boxed_view(50, (48, 50, 50, 50)), mem())[0], REST)

    def test_weak_donor_never_feeds(self):
        self.assertEqual(self.p(boxed_view(K.DYSPHORIA_FEED_MIN - 1, (2, 50, 50, 50)), mem())[0], REST)

    def test_em5_empty_ring_lift(self):
        v = boxed_view(48, (48, 47, 48, 49), ring={2: EM})
        self.assertEqual(self.p(v, mem())[0], FEED + UP)

    def test_lift_only_for_46_to_49(self):
        self.assertEqual(self.p(boxed_view(47, (45, 47, 48, 49), ring={2: EM}), mem())[0], REST)
        self.assertEqual(self.p(boxed_view(48, (50, 50, 50, 50), ring={2: EM}), mem())[0], REST)

    def test_em6_empty_gated_hold(self):
        v = boxed_view(48, (48, 50, 49, 50), ring={2: EN})
        self.assertEqual(self.p(v, mem())[0], EAT + UP)

    def test_hold_blocked_when_the_friends_ring_has_an_empty_square(self):
        v = boxed_view(48, (50, 50, 50, 50), ring={2: EN, 6: EM})
        self.assertEqual(self.p(v, mem())[0], REST)

    def test_lift_has_priority_over_hold(self):
        v = boxed_view(48, (50, 48, 50, 50), ring={2: EN, 14: EM})
        self.assertEqual(self.p(v, mem())[0], FEED + RIGHT)

    def test_weak_donor_skips_lift_but_may_hold(self):
        v = boxed_view(5, (48, 50, 50, 50), ring={2: EM, 22: EN})
        self.assertEqual(self.p(v, mem())[0], EAT + DOWN)


class BudgetAndRegistryTest(DysphoriaTestCase):
    def test_every_path_under_150_and_valid(self):
        p, rng = K.make_dysphoria(), random.Random(20261130)
        for _ in range(20000):
            e = rng.randint(0, 50)
            v = View(e, tick=rng.choice((0, 50, 119, 120, 500, 2980)), x=rng.randrange(64), y=rng.randrange(64))
            v.cells = [rng.choice((EM, FR, FR, EN, WA)) for _ in range(25)]
            v.cells[12] = FR
            v.energies = [rng.randint(1, 50) if c in (FR, EN) else 0 for c in v.cells]
            v.energies[12] = e
            m = bytearray(rng.getrandbits(8) for _ in range(64))
            m[13 + e] = 0                                 # else the armed bite replays the random byte
            a, n, t = p(v, m)
            self.assertIn(a, VALID)
            self.assertLess(n, 150)
            self.assertLessEqual(t, n)

    def test_registered_as_dysphoria(self):
        self.assertIs(policies.get('dysphoria'), K.dysphoria)
        self.assertTrue(callable(policies.get('dysphoria[k_max=2,refill_min=10]')))


if __name__ == '__main__':
    unittest.main()
