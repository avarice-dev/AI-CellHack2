"""Dysphoria benchmark harness (plans/siectf-dethrone/build/implementation-plan.md Tasks 2 and 5).

    python3 sim/dysphoria_bench.py growth --policies dysphoria,doctrine,famine,misfortune2 --starts 50 --corner 20
    python3 sim/dysphoria_bench.py sweep-opening --starts 50 --corner 20 --jobs 3
    python3 sim/dysphoria_bench.py selfplay --bots dysphoria,doctrine --seeds 1-8 --ticks 3000 --jobs 3 --telemetry
    python3 sim/dysphoria_bench.py sweep-combat --opening k_root=10,k_long=8,k_short=3 --seeds 101-104 --jobs 3

Growth: one colony alone (start_mode 'fixed', engine seed 0, like sim/growth.py); uniform starts from
random.Random(seed); corner/edge starts satisfy min(x, y, 63 - x, 63 - y) <= MIN_WALL.  Metrics at t60 and at the
final tick: pop, footprint area (bounding box w * h of living cells), frontier (living cells with an empty
orthogonal square).  Self-play: sim/run.py's engine defaults (random starts), every seed played in every seat
rotation (game k of a seed puts bot (s + k) mod n in slot s, exactly like `run.py --seeds s,s[,s,s]`).
Telemetry (from tick TMIN): front cell = an orthogonal neighbour of another colony; inner_e = mean energy of
non-front cells sampled every EVERY ticks; feeds split by front/non-front target; eats are classified by the
target square as it stood at tick start (grid[pos + dir]; a cell killed earlier in the same tick keeps its square
until the end-of-tick tidy): eats_friend = the square holds a cell of our colony (defensive hold, excluded from the
bite rate), eats = every other EAT (combat bites), eats_empty = the square is GRID_EMPTY (the failed armed-empty
bite), empty_eat = eats_empty / eats; dt=1 capture = deaths of another colony's cell next to
ours (contMask) whose square we filled exactly one tick later.
"""

import argparse
import collections
import multiprocessing
import os
import random
import statistics
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import engine as E  # noqa: E402
import policies  # noqa: E402
import run as R  # noqa: E402

MIN_WALL = 6
METRICS = ('t60_pop', 't100_pop', 't60_area', 't60_frontier')
TMIN, EVERY = 200, 10


def uniform_starts(n, seed, w=64, h=64):
    rng = random.Random(seed)
    return [(rng.randrange(w), rng.randrange(h)) for _ in range(n)]


def corner_starts(n, seed, w=64, h=64, min_wall=MIN_WALL):
    rng = random.Random(seed * 7919 + 1)
    out = []
    while len(out) < n:
        x, y = rng.randrange(w), rng.randrange(h)
        if min(x, y, w - 1 - x, h - 1 - y) <= min_wall:
            out.append((x, y))
    return out


def colony_stats(eng, c=0):
    PW, xs, ys, frontier = eng.PW, [], [], 0
    for i in eng.live:
        if not eng.c_alive[i] or eng.c_col[i] != c:
            continue
        p = eng.c_pos[i]
        xs.append(p % PW - 2)
        ys.append(p // PW - 2)
        if any(eng.grid[p + d] == E.GRID_EMPTY for d in eng.dirs):
            frontier += 1
    area = (max(xs) - min(xs) + 1) * (max(ys) - min(ys) + 1) if xs else 0
    return len(xs), area, frontier


def growth_one(job):
    spec, start, ticks = job
    eng = E.Engine([policies.get(spec)], seed=0, max_ticks=ticks, start_mode='fixed', start_positions=[start])
    out = {}
    while eng.step():
        if eng.tick == 60:
            out[60] = colony_stats(eng)
    out.setdefault(60, colony_stats(eng))
    out[ticks] = colony_stats(eng)
    return spec, start, out


def _pool_map(fn, jobs, n):
    if n <= 1:
        return [fn(j) for j in jobs]
    with multiprocessing.Pool(n) as pool:
        return pool.map(fn, jobs, chunksize=1)


def growth_table(specs, uniform, corner, ticks, jobs):
    """{spec: {'uniform': {metric: median}, 'corner': {metric: median}}}."""
    sets = (('uniform', uniform), ('corner', corner))
    tags = [(s, part) for s in specs for part, sts in sets for _ in sts]
    work = [(s, st, ticks) for s in specs for _, sts in sets for st in sts]
    res = _pool_map(growth_one, work, jobs)                 # pool.map keeps the order of `work`
    out = {s: {'uniform': collections.defaultdict(list), 'corner': collections.defaultdict(list)} for s in specs}
    for (spec, part), (_, _, o) in zip(tags, res):
        d = out[spec][part]
        d['t60_pop'].append(o[60][0])
        d['t60_area'].append(o[60][1])
        d['t60_frontier'].append(o[60][2])
        d['t100_pop'].append(o[ticks][0])
    return {s: {p: {m: statistics.median(v) for m, v in d.items()} for p, d in parts.items()}
            for s, parts in out.items()}


def print_growth(table, title):
    print(title)
    print('%-44s %-8s %9s %9s %9s %9s' % ('policy', 'set', 't60 pop', 't100 pop', 't60 area', 't60 front'))
    for spec, parts in table.items():
        for part in ('uniform', 'corner'):
            m = parts.get(part)
            if m:
                print('%-44s %-8s %9.1f %9.1f %9.1f %9.1f' % (spec, part, m['t60_pop'], m['t100_pop'],
                                                               m['t60_area'], m['t60_frontier']))


class Telemetry(object):
    def __init__(self, eng, n):
        self.eng, self.n, self.ticks = eng, n, 0
        self.c = [collections.Counter() for _ in range(n)]
        eng.act_hook = self._act

    def _front(self, i):
        eng = self.eng
        p, col = eng.c_pos[i], eng.c_col[i]
        for d in eng.dirs:
            k = eng.grid[p + d]
            if k >= 0 and eng.c_alive[k] and eng.c_col[k] != col:
                return True
        return False

    def _act(self, tick, i, action, target):
        if tick < TMIN:
            return
        eng = self.eng
        cnt, kind = self.c[eng.c_col[i]], action & 0xF0
        if kind == E.ACT_FEED and target >= 0:
            cnt['feeds_front' if self._front(target) else 'feeds_inner'] += 1
        elif kind == E.ACT_EAT:
            # the engine passes target -1 for an empty square AND for an enemy killed earlier this tick, and a
            # living friend's id for a hold eat: classify by the square's tick-start occupant instead
            g = eng.grid[eng.c_pos[i] + eng.dirs[action & E.ACT_DIR_MASK]]
            if g >= 0 and eng.c_col[g] == eng.c_col[i]:
                cnt['eats_friend'] += 1
            else:
                cnt['eats'] += 1
                if g == E.GRID_EMPTY:
                    cnt['eats_empty'] += 1

    def sample(self):
        eng = self.eng
        if eng.tick <= TMIN:
            return
        for cnt in self.c:
            cnt['ticks'] += 1
        if eng.tick % EVERY:
            return
        for i in eng.live:
            if eng.c_alive[i] and not self._front(i):
                cnt = self.c[eng.c_col[i]]
                cnt['inner_sum'] += eng.c_en[i]
                cnt['inner_n'] += 1

    def summary(self):
        races = self.eng.race_rows() or []
        for col, cnt in enumerate(self.c):
            for keyname in ('ticks', 'feeds_front', 'feeds_inner', 'eats', 'eats_friend', 'eats_empty', 'inner_sum',
                            'inner_n'):
                cnt[keyname] += 0
            beside = [r for r in races if r[1] != col and (r[3] >> col) & 1]
            cnt['deaths_beside'] += len(beside)
            cnt['cap_dt1'] += sum(1 for r in beside if r[4] == col and r[5] == 1)
        return [dict(cnt) for cnt in self.c]


def game_one(job):
    names, seed, ticks, telemetry = job
    kw = R.engine_kwargs(R.build_parser().parse_args(['--size', '64', '--ticks', str(ticks)]))
    eng = E.Engine([policies.get(n) for n in names], seed=seed, record_races=telemetry, **kw)
    tel = Telemetry(eng, len(names)) if telemetry else None
    while eng.step():
        if tel:
            tel.sample()
    return names, seed, eng.ranking(), (tel.summary() if tel else None)


def run_games(base, seeds, ticks, jobs, telemetry):
    work = [(base[k:] + base[:k], s, ticks, telemetry) for s in seeds for k in range(len(base))]
    return base, _pool_map(game_one, work, jobs)


def aggregate(base, rows):
    agg = {b: {'games': 0, 'points': 0, 'wins': 0, 'place': 0, 'pop': 0, 'faults': 0, 'insn': 0, 'calls': 0,
               'insn_max': 0, 'tel': collections.Counter()} for b in base}
    for names, seed, res, tel in rows:
        for r in res:
            a = agg[names[r['colony']]]
            a['games'] += 1
            a['points'] += r['points']
            a['wins'] += r['place'] == 1
            a['place'] += r['place']
            a['pop'] += r['pop']
            a['faults'] += sum(r['faults'].values())
            a['insn'] += r['insn_total']
            a['calls'] += r['calls']
            a['insn_max'] = max(a['insn_max'], r['max_insn'])
            if tel:
                a['tel'].update(tel[r['colony']])
    return agg


def tel_rates(t):
    """Telemetry ratios of one bot's summed counters (definitions in the module docstring)."""
    ticks, feeds = max(t['ticks'], 1), t['feeds_front'] + t['feeds_inner']
    return {'inner_e': t['inner_sum'] / max(t['inner_n'], 1), 'feed_in_t': t['feeds_inner'] / ticks,
            'feed_fr_t': t['feeds_front'] / ticks, 'toward_front': t['feeds_front'] / max(feeds, 1),
            'empty_eat': t['eats_empty'] / max(t['eats'], 1), 'dt1_cap': t['cap_dt1'] / max(t['deaths_beside'], 1)}


def print_games(base, rows, agg):
    for names, seed, res, _ in rows:
        print('seed %-4d ' % seed + '  '.join('%d.%s(%d, %.1f insn)' % (r['place'], names[r['colony']], r['pop'],
                                                                         r['avg_insn']) for r in res))
    print('%-44s %5s %6s %5s %9s %8s %6s %8s %8s' % ('bot', 'games', 'points', 'wins', 'avg place', 'avg pop',
                                                    'faults', 'avg insn', 'max insn'))
    for b in sorted(base, key=lambda b: -agg[b]['points']):
        a = agg[b]
        print('%-44s %5d %6d %5d %9.2f %8.1f %6d %8.2f %8d' % (b, a['games'], a['points'], a['wins'],
              a['place'] / a['games'], a['pop'] / a['games'], a['faults'], a['insn'] / max(a['calls'], 1),
              a['insn_max']))
    if any(agg[b]['tel'] for b in base):
        print('%-44s %8s %10s %10s %12s %10s %10s' % ('telemetry', 'inner_e', 'feed_in/t', 'feed_fr/t',
                                                     'toward_front', 'empty_eat', 'dt1_cap'))
        for b in base:
            r = tel_rates(agg[b]['tel'])
            print('%-44s %8.2f %10.2f %10.2f %12.4f %10.4f %10.4f' % (
                b, r['inner_e'], r['feed_in_t'], r['feed_fr_t'], r['toward_front'], r['empty_eat'], r['dt1_cap']))


def pick_opening(table, ref='doctrine'):
    """(qualifies, score, spec) of the best opening: beats ref on every uniform METRIC and by >= 15% on corner
    t60/t100 pop; score = uniform t60 pop + corner t60 pop; stable sort keeps the earlier (default-first) spec on ties."""
    doc, ranked = table[ref], []
    for spec, r in table.items():
        if spec == ref:
            continue
        u, c = r['uniform'], r['corner']
        beats = all(u[m] > doc['uniform'][m] for m in METRICS)
        corner = (c['t60_pop'] >= 1.15 * doc['corner']['t60_pop'] and
                  c['t100_pop'] >= 1.15 * doc['corner']['t100_pop'])
        ranked.append((beats and corner, u['t60_pop'] + c['t60_pop'], spec))
    ranked.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return ranked[0]


def ac2_gates(table, me='dysphoria', rivals=('doctrine', 'famine', 'misfortune2'), ref='doctrine'):
    """AC-2 rows (name, ok, detail): uniform medians strictly above every rival on every METRIC; corner t60/t100 pop
    >= 1.15 x ref."""
    rows = []
    for r in rivals:
        for m in METRICS:
            v, w = table[me]['uniform'][m], table[r]['uniform'][m]
            rows.append(('uniform %s > %s' % (m, r), v > w, '%.1f vs %.1f' % (v, w)))
    for m in ('t60_pop', 't100_pop'):
        v, w = table[me]['corner'][m], 1.15 * table[ref]['corner'][m]
        rows.append(('corner %s >= 1.15 x %s' % (m, ref), v >= w, '%.1f vs %.1f' % (v, w)))
    return rows


def ac3_gates(agg, me='dysphoria', mix=False):
    """AC-3 rows: me beats every other bot on wins (more), avg place (lower), avg pop (higher) and, in the 1v1 run,
    points (more).  Faults: every bot 0 in the 1v1 run (mix=False), our own 0 in the 4-player mix (mix=True)."""
    a, rows = agg[me], []
    for r in sorted(b for b in agg if b != me):
        o = agg[r]
        if not mix:
            rows.append(('points > %s' % r, a['points'] > o['points'], '%d vs %d' % (a['points'], o['points'])))
        rows.append(('wins > %s' % r, a['wins'] > o['wins'], '%d vs %d' % (a['wins'], o['wins'])))
        ap, op = a['place'] / a['games'], o['place'] / o['games']
        rows.append(('avg place < %s' % r, ap < op, '%.2f vs %.2f' % (ap, op)))
        av, ov = a['pop'] / a['games'], o['pop'] / o['games']
        rows.append(('avg pop > %s' % r, av > ov, '%.1f vs %.1f' % (av, ov)))
    for b in ([me] if mix else sorted(agg)):
        rows.append(('faults %s == 0' % b, agg[b]['faults'] == 0, '%d' % agg[b]['faults']))
    return rows


def ac4_gates(agg, me='dysphoria', ref='doctrine'):
    """AC-4 rows: economy / refill telemetry against ref measured in the same games, plus the instruction budget."""
    a, m, d = agg[me], tel_rates(agg[me]['tel']), tel_rates(agg[ref]['tel'])
    insn = a['insn'] / max(a['calls'], 1)
    return [
        ('inner_e >= 45.0', m['inner_e'] >= 45.0, '%.2f' % m['inner_e']),
        ('feed_in/t <= %s / 3' % ref, m['feed_in_t'] <= d['feed_in_t'] / 3,
         '%.4f vs %.4f' % (m['feed_in_t'], d['feed_in_t'] / 3)),
        ('toward_front >= 5 x %s' % ref, m['toward_front'] >= 5 * d['toward_front'],
         '%.4f vs %.4f' % (m['toward_front'], 5 * d['toward_front'])),
        ('dt1_cap > %s' % ref, m['dt1_cap'] > d['dt1_cap'], '%.4f vs %.4f' % (m['dt1_cap'], d['dt1_cap'])),
        ('empty_eat < %s' % ref, m['empty_eat'] < d['empty_eat'], '%.4f vs %.4f' % (m['empty_eat'], d['empty_eat'])),
        ('avg insn <= 55', insn <= 55, '%.2f' % insn),
        ('max insn <= 150', a['insn_max'] <= 150, '%d' % a['insn_max']),
        ('faults 0', a['faults'] == 0, '%d' % a['faults'])]


def print_gates(title, rows):
    """One PASS/FAIL line per criterion, then the overall verdict line; returns True iff every row passed."""
    print(title)
    for name, ok, detail in rows:
        print('  %-4s %-36s %s' % ('PASS' if ok else 'FAIL', name, detail))
    bad = sum(1 for _, ok, _ in rows if not ok)
    print('%s: %s' % (title, 'PASS' if not bad else 'FAIL (%d of %d criteria failed)' % (bad, len(rows))))
    return not bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('cmd', choices=('growth', 'sweep-opening', 'selfplay', 'sweep-combat'))
    ap.add_argument('--policies', default='dysphoria,doctrine,famine,misfortune2')
    ap.add_argument('--bots', default='dysphoria,doctrine')
    ap.add_argument('--starts', type=int, default=50)
    ap.add_argument('--corner', type=int, default=20)
    ap.add_argument('--seed', type=int, default=1)
    ap.add_argument('--seeds', default='1-8')
    ap.add_argument('--ticks', type=int, default=None)
    ap.add_argument('--jobs', type=int, default=1)
    ap.add_argument('--telemetry', action='store_true')
    ap.add_argument('--opening', default='', help='k_root=..,k_long=..,k_short=.. for sweep-combat')
    ap.add_argument('--gates', default='', help='ac2 (growth); ac3,ac4 or ac3mix (selfplay)')
    a = ap.parse_args(argv)
    uniform, corner = uniform_starts(a.starts, a.seed), corner_starts(a.corner, a.seed)
    gates = set(filter(None, a.gates.split(',')))
    if a.cmd == 'growth':
        table = growth_table(policies.split_specs(a.policies), uniform, corner, a.ticks or 100, a.jobs)
        print_growth(table, 'solo growth: %d uniform + %d corner/edge starts, seed %d' % (len(uniform), len(corner),
                                                                                         a.seed))
        if 'ac2' in gates:
            print_gates('AC-2 solo growth', ac2_gates(table))
    elif a.cmd == 'sweep-opening':
        grid = [(10, 8, 3)] + [g for g in ((kr, kl, ks) for kr in (8, 10) for kl in (8, 9, 10) for ks in (3, 4))
                               if g != (10, 8, 3)]
        specs = ['dysphoria[k_root=%d,k_long=%d,k_short=%d]' % g for g in grid] + ['doctrine']
        table = growth_table(specs, uniform, corner, a.ticks or 100, a.jobs)
        print_growth(table, 'opening sweep (TS-1)')
        print('winner: qualifies=%s score=%.1f %s' % pick_opening(table))
    elif a.cmd == 'selfplay':
        base, rows = run_games(policies.split_specs(a.bots), R.parse_seeds(a.seeds), a.ticks or 3000, a.jobs,
                               a.telemetry)
        agg = aggregate(base, rows)
        print_games(base, rows, agg)
        if 'ac3' in gates:
            print_gates('AC-3 1v1 paired self-play', ac3_gates(agg))
        if 'ac3mix' in gates:
            print_gates('AC-3 4-player slot-rotated mix', ac3_gates(agg, mix=True))
        if 'ac4' in gates:
            print_gates('AC-4 economy, refill and instruction telemetry', ac4_gates(agg))
    else:
        grid = [(3, 8)] + [g for g in ((km, rm) for km in (2, 3, 4) for rm in (8, 10)) if g != (3, 8)]
        sep = ',' if a.opening else ''
        work, keys = [], []
        for km, rm in grid:
            spec = 'dysphoria[%s%sk_max=%d,refill_min=%d]' % (a.opening, sep, km, rm)
            keys.append(spec)
            base = [spec, 'doctrine']
            work += [(base[k:] + base[:k], s, a.ticks or 3000, False) for s in R.parse_seeds(a.seeds) for k in (0, 1)]
        rows = _pool_map(game_one, work, a.jobs)
        best = None
        for spec in keys:
            mine = [r for r in rows if spec in r[0]]
            agg = aggregate([spec, 'doctrine'], mine)
            print_games([spec, 'doctrine'], mine, agg)
            s = agg[spec]
            score = (s['points'], s['wins'], -s['place'], s['pop'])
            if best is None or score > best[0]:
                best = (score, spec)
        print('winner: %s %s' % (best[1], best[0]))


if __name__ == '__main__':
    main()
