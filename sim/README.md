# CellHack2 simulator (rules engine, Python references)

The simulator is pure Python 3.12 and uses only the standard library. A cell program is a Python function.
It also reports how many instructions its assembly version would run. The engine uses that count for the
turn order, as the real game does. The simulator never runs real assembly. `../cells/check_cells.py` checks
the assembly separately, against the Python references in `cells_ref.py`.

**Status (2026-12-05).** The rules engine was complete on 2026-11-11 and matches real replays (`replay_check.py`). The rival models are weak and did not predict ladder results for the last cells. Runners were added for the last ladder-phase cells, and `dysphoria_bench.py` for the post-ladder Dysphoria build. Trust figures and `data/` validation details are in [../architecture/simulator.md](../architecture/simulator.md#how-far-to-trust-it).

**Local data.** `validate.py`, `treadmill.py`, `replay_check.py`, and the FIT/TEST checks in `tests/test_reference_data.py` read `../data/` (git-ignored and absent from a fresh clone); `tests/test_batch.py`'s `test_validate_set_on_two_matches` reads it too, via `batch.py --set validate`. All other tests use synthetic data. To rebuild `data/`, see [../architecture/data-pulls.md](../architecture/data-pulls.md#doing-your-own-pull).

Spec: `../docs/Rules _ CellHack2.pdf` (ruleset v9), `../docs/Reference _ CellHack2.pdf`,
`../docs/cellhack.inc` (interface version 4) and `../docs/bots/*.asm`.

## Files

| File | What |
|---|---|
| `engine.py` | the rules engine (`Engine`, `View`, constants from cellhack.inc) |
| `bots.py` | the five open bots, ported line by line from `docs/bots/*.asm`, with exact per-path instruction counts |
| `cells_ref.py` | Python references of every project cell (`sprint`, `covetous` … `dogma`, `famine`, `doctrine`, `dysphoria`; see `FACTORIES`), with exact path counts |
| `run.py` | CLI: one match or a seed series, summary tables, optional CSV and ASCII snapshots |
| `rivals.py` | rival policies modelled on ladder replays (see below) |
| `policies.py` | registry: policy spec string -> function |
| `experiments.py` | parallel runner for policy mixes over many seeds, replay-style statistics |
| `batch.py` | one command: a named experiment set, unattended, summary .md + full .json in `out/` |
| `validate.py` | re-plays the validation matches of every data pull (real starts) and compares with the replay stats |
| `baseline.py` | rating and win-share baselines for the winner check |
| `ceiling.py` | best possible winner score from extra seeds on TEST (needs a stored seed-0 run) |
| `growth.py` | solo-colony study of split-direction rules ([designs.md](../docs/archive/designs.md) 11.1) |
| `replay_check.py` | drives the engine with recorded replay actions and compares every square; `--pull <pull> [ids]` |
| `misfortune_runner.py`, `misfortune_dump.py`, `armed_children_runner.py`, `hold_off_runner.py` | staged gates, paired gates and trace dumps for the Misfortune cells and their variants (2026-11-13/14) |
| `dogma_runner.py` | the Dogma gauntlet: solo matrix, 16x16, 64x64 four-player, duels, ablations |
| `dysphoria_bench.py` | Dysphoria benchmark: solo growth, slot-rotated self-play, telemetry, opening and combat sweeps, `--gates`. E.g. `python3 sim/dysphoria_bench.py selfplay --bots dysphoria,doctrine --seeds 1-8 --ticks 3000 --jobs 3 --telemetry` |
| `tests/` | unittest suite (`python -m unittest` from this folder) |

## Running

```bash
cd sim
python -m unittest                                   # all tests
python run.py                                        # hunter,medic,random,walker; seed 1; 64x64; 3000 ticks
python run.py --bots hunter,idle,medic,walker --seeds 1-20      # series; slots rotate per game
python run.py --bots hunter,walker --size 32 --ticks 500 --csv m.csv --snap m.txt --snap-every 100
python run.py --bots mymodule:mypolicy,hunter        # your own policy (module importable from sim/)
python run.py --bots sprint,rbrawler,ratompush,walker --start corner   # old corner model (default: random)
python run.py --bots rpump,ratompush --stun-memory drop --min-dist 20 --metric chebyshev
python run.py --help                                 # all options (starts, inset, split rounding, ...)
```
The CSV has one row per tick (`tick,pop0..pop3,energy0..energy3`, row N = state after N ticks).
Snapshots show colony letters A-D (upper case at energy >= 25, lower case below), `.` for empty.

## Writing a policy

```python
from engine import ACT_REST, ACT_EAT, ACT_SPLIT, CELL_ENEMY, CELL_EMPTY, VIEW_DIR

def my_cell(view, mem):
    c = view.cells
    for d in range(4):                      # DIR_UP, DIR_RIGHT, DIR_DOWN, DIR_LEFT
        if c[VIEW_DIR[d]] == CELL_ENEMY:
            return ACT_EAT + d, 5 + 2 * d   # (action byte, estimated asm instruction count)
    if view.energy >= 6 and c[VIEW_DIR[0]] == CELL_EMPTY:
        return ACT_SPLIT + 0, 14
    return ACT_REST, 15
```
- Signature: `policy(view, mem) -> (action_byte, insn_count)`.
- `view` fields (names follow cellhack.inc): `tick` (0-based), `energy`, `rand` (fresh byte from the
  match RNG), `age` (ticks since birth, saturates at 255), `x`, `y`, `w`, `h`, `pop_self`,
  `pop_enemy` (living cells of all other colonies), `colony` (slot 0-3), `cells` (25 types:
  EMPTY 0, FRIEND 1, ENEMY 2, WALL 3; row-major, self at 12; `VIEW_UP 7, VIEW_RIGHT 13, VIEW_DOWN 17,
  VIEW_LEFT 11`; index of offset (dx, dy) = (dy+2)*5 + (dx+2)), `energies` (25 values, 0 for
  empty/wall). Everything is the start-of-tick snapshot. `view.to_bytes()` gives the 128-byte struct.
- `mem` is the cell's 64-byte `bytearray`; change it in place. It persists between calls and a split
  copies it to the child.
- Keep no other state (no globals, closures or attributes). The assembly cell has only `mem`.
- Actions: `0x00` NOP, `0x01` REST, `0x10+d` MOVE, `0x20+d` SPLIT, `0x30+d` EAT, `0x40+d` FEED,
  d = UP 0 (y-1), RIGHT 1 (x+1), DOWN 2 (y+1), LEFT 3 (x-1). Only the low byte is read.
- `insn_count` is your estimate of the asm path length, counting every executed instruction including
  taken jumps and `ret` (the convention used for the bots). Fewest acts first; ties are a seeded coin
  flip. Over 1000 is a budget fault.
- Optional third value: `(action, insn, insn_no_taken_jumps)`, the same path with taken jumps not
  counted. Ignored by default; `Engine(order_by_alt=True)` / `run.py --order-no-taken-jumps` orders
  turns by it instead (totals, averages and the 1000 budget still use `insn`). A policy that returns
  only two values is ordered by `insn` either way. (Excluding `ret` needs no switch: every path has
  exactly one, so it shifts all counts equally and changes no order.)
- Faults (cell does nothing that tick, counted per colony): exception, `None` or malformed return
  (`crash`), unknown action byte (`bad_action`), `insn_count > 1000` (`budget`).

Engine API for experiments: `Engine(policies, width, height, seed, max_ticks, start_inset,
split_child_rounding, cap_mid_tick, self_type, place_start, order_by_alt, start_mode, start_min_dist,
start_metric, start_positions, start_sampler, stun_keeps_memory, record_events, feed_bonus,
idle_gain_prob, record_deltas, record_races)`,
`add_cell(x, y, colony, energy, mem, age)`, `step()`, `run()`, `ranking()`, `cells()`, `cell_at(x, y)`.
Per-colony counters of successful actions are always kept: `births` (splits), `deaths`, `stuns`, `moves`,
`feeds`, `eats_enemy`, `eats_friend` (also in `ranking()`). `record_events=True` adds `bite_first[a][b]`:
same-tick pairs of successful eats where colony a's eat came before colony b's in turn order (the
statistic taken from replays). `record_races=True` enables `Engine.race_rows()` with one row per death
(`tDeath, deadCol, killerCol, contMask, fillCol, dt, fillKind, fillE`; `Engine.races` holds refilled squares only): who refilled the square (used by `treadmill.py`).

## Policy registry and rivals
`policies.get(spec)` resolves `name`, `name[k=v,...]` (factory parameters) or `module:function`; run.py
and experiments.py use it, and specs are strings so they reach worker processes. A new family plugs in
by giving its module a `FACTORIES` (name -> factory) and/or `POLICIES` dict and adding the module to
`policies.POLICY_MODULES`.

`rivals.py` (path counts in each docstring; asm sketched in comments):

| Name | Front | Body |
|---|---|---|
| `rbrawler` | static U,L,R,D: 4/6/8/10 (measured, Brawler) | split at 5, poorest-friend feeding (e >= 6, margin 2, target <= 48) |
| `rpump` | as rbrawler | pump: interior (e >= pump_min 16) feeds its richest friend <= 48; cells seeing an enemy hold |
| `ratompush` | static R,L,U,D (measured, AtomPush) | split at 5, feed-assist (e >= 10 -> poor friend with an empty neighbour), capped donors (>= 48). AtomPush / AtomCrasher in `validate.py` MODELS set assist 6 / 8 and `feed_margin=4` |
| `rblind3` | hypothetical: bites at 3 in every direction, no memory | as rbrawler |
| `rlock5`, `rfatgrab` | hypothetical: checked lock 5 + pre-arm, F6 10 | as rbrawler / ratompush |
| `rblindlock3` | hypothetical (the earlier rblind3): blind lock, first bite 9 then 3, never exits | as rbrawler, no pre-arm |
| `rsiectf` | flat 3 in every direction (Siect-F); last round, uncalibrated | as rbrawler, no feeding (`feed_min=99`) |
| `rvarsi` | `front=costs`, U/D 4, L/R 9 (VarSi); last round, uncalibrated | pump from e >= 46 (`pump_min=46`), interior idles at the cap |
| `rcolossus` | `front=costs`, 5 in every direction (Colossus); last round, uncalibrated | as rbrawler, heavy poorest-friend feeding (`feed_min=3`, margin 1) |

The last-round rivals are described in [simulator.md](../architecture/simulator.md#use-in-the-last-round).

No rival measured in the 2026-11-08 field uses a lock. Every one checks the directions in a fixed order (4 / 6 / >= 8). The lock and
flat-3 variants `rlock5`, `rfatgrab`, `rblind3` and `rblindlock3` are hypotheticals, for comparison only. Siect-F (`rsiectf`) was measured later and has a flat front of 3 or less.
Options: `order=ULRD`, `front=static|flat3|lock|costs` (`costs` takes `bite_costs=U4D4L9R9`-style specs: each direction once, then its cost), thresholds (see the factories), e.g. `rpump[pump_min=12]`.
Speed options (added 2026-11-08). They are off unless a model spec sets them. The `validate.py` MODELS set them ("pad3" mode): Aegis `pad=12`, Noob++ `pad=66` (both `pad_bites_from=1`), rooby `pad=56,pad_bites_from=2`, and Noob+ `pad=4,pad_bites_from=1`.
- `pad=N` adds N instructions to every non-bite path. With `pad_bites_from=k` it also adds them to bites in check positions >= k. This models slow cells: the match-page average instruction count of rooby, Noob++ and Aegis is 33 to 90, while the models ran about 20.
- `split_after=k` (ratompush and rpump, static front) does the split check after the first k direction checks. A hole is then refilled in 2k + 13 instructions.

## Experiments
**CPU limit.** `experiments.py`, `batch.py`, `validate.py` and `treadmill.py` use at most 4 worker processes. The default is 4 (2 for `treadmill.py`). The last-round runners `misfortune_runner.py` and `dogma_runner.py` default to and cap at 6; `hold_off_runner.py` defaults to 4. `--workers 1` runs in-process (except in `dogma_runner.py` and `hold_off_runner.py`). The first four put themselves and their workers at below-normal priority (Windows only; it does nothing elsewhere). `misfortune_runner.py` does so only with `--low-priority`; `dogma_runner.py` and `hold_off_runner.py` run at normal priority.
The limit was 2 until 2026-11-08. The run times below were measured with 2 workers.

An unattended run is one command. The console prints only the summary path at the end. Output goes to
`sim/out/` (local only, git-ignored): `<set>-<time>.md` (under 60 lines) and `<set>-<time>.json` (every match).
```bash
cd sim                                # from the repo root
python batch.py --set rivals          # 3 mixes x 8 seeds = 24 full games, about 12-15 min
python batch.py --set hypothetical    # 2 mixes x 8 seeds = 16 games, about 8-10 min
python batch.py --set validate        # every validation match re-played (see the time estimate below)
python batch.py --set rivals --seeds 1-16 --stun-memory drop --feed-bonus 1   # any engine option
```
Run time, smoke run (2026-11-07, 2 workers): 2 full 64x64, 3000-tick games took 59 s, about 30 s per game. `batch.SETS` defines the sets.

Replaying real matches (`validate.py`, `batch.py --set validate`, `treadmill.py`) takes 19 to 141 s of CPU per match and simulator seed:
- A single match with 1 worker took 19 s (2026-11-08).
- The 135-match pool with 3 workers took a mean of 84 to 93 s per game and 141 s at most (2026-11-08).
- So allow up to N x S x 141 s / workers for N matches and S seeds.
- Count the matches with `--set fit`, `--set test` or `--pull` before a long run.

Interactive runs:
```bash
python experiments.py --mix sprint,rbrawler,ratompush,walker --seeds 1-8                # 4 workers
python experiments.py --mix a,b,c,d --mix a,b,c,e --seeds 1-16 --json out.json
python experiments.py --mix sprint,rbrawler,ratompush,walker --seeds 1-8 --detail        # replay stats
python validate.py --matches 98844,99388                                                 # a few matches
python validate.py --pull <pull> --set test                                              # one pull's TEST set
python validate.py --models '{"<cell>": "<sim spec>"}'                                   # a model for a cell
python treadmill.py --set fit --workers 2                       # late-game metrics + validate checks
python treadmill.py --set fit --models '{"rooby": "ratompush[...,pad=56]"}'   # try other cell models (JSON or a file)
```
For each mix and policy, the output gives points per game (3/2/1/0), win %, average place and final population. `--detail`
adds these values per match and as means:
- splits, moves, eats, feeds, feeds per bite (feeds divided by eats of enemies, pooled) and deaths;
- mean energy at t200, t500 and t1000;
- energy and count of front and interior cells at t200, t500 and t1000 (front = an enemy in a 4-neighbour);
- population ("land") at t50, t100, t200, t300, t500, t1000, t2000, t3000 and the end;
- the freeze tick (see the glossary in `../architecture/overview.md`);
- the bite-first pair counts.

The engine options are the same as in `run.py`.

## Validation against the ladder (validate.py)
`validate.py` reads `../data/<pull>/validation-table.md` and `../data/<pull>/starts.json` for every folder under `../data/` (or `--pull <pull>`), which are local-only (set `CH_DATA` to override; see [../architecture/data-pulls.md](../architecture/data-pulls.md#doing-your-own-pull) to rebuild). Each real cell is mapped to a sim model (`validate.MODELS`): `exact` (Avarice, open bots), `model` (`rivals.py` on the measured profile), or `rough` (hunter or walker; also the fallback for unmapped cells, with a warning unless `--models` is given).
The rule statistics and fingerprints printed as "real" are pull 2 measurements, whichever pulls are re-played. The report gives: freeze ticks, matches frozen by t500, same winner,
Avarice wins, per-cell medians (pop t50..end, energy t200/t1000, feeds per bite) real vs sim, and the
two replay effects (no-event +1, fed +3). Both are ordinary rest gains that replays do not log: +1 is a rest, and fed +3 is the feed (2) plus the target's own rest (1) (Rules, pages 1 and 2; docs re-review 2026-11-08). The model is not tuned to fit.

Smoke result (2 matches, 98844 and 99388; not a sample): Avarice's growth matches closely (t50 242/243,
t100 850/849, t200 1884/1874 real/sim). Fed-once receivers end +3 in 83% of sim cases (real: 73% of
the +3/+2/+0 cases) with no feed bonus, because a fed cell that rests also gains its own +1. The sim's
no-event +1 share is 26% vs 8% real (the sim counts REST as no event; whether replays log a rest event
is unknown).

**Validation pool** (final; set 2026-11-08, pull 5): 135 matches (FIT 90 / TEST 45) in `data/splits/split.json` (`validate.split_sets`). Pulls 2-4 keep their sets (63: FIT 42 / TEST 21, stratified over their own ids); pull 5 (72: FIT 48 / TEST 24) was split by the same rule (`SPLIT_SEED = 20261108`). Results: [../architecture/simulator.md](../architecture/simulator.md#how-far-to-trust-it). New matches: `python validate.py --extend-split` (old entries never change), or pass `--split <file>` on every run.

<details>
<summary>Hold-out split (history; fixed 2026-11-07, before any tuning; <code>validate.split_sets</code>)</summary>

The 36 match ids sorted,
every third one (positions 2, 5, 8, ...) is TEST (12: 98797, 98854, 98911, 98989, 99074, 99109, 99134,
99208, 99239, 99304, 99371, 99420), the other 24 are FIT. Tuning looks at FIT runs only
(`python validate.py --set fit --workers 3`); TEST is run only to judge. Caveat: the rival fingerprints of
ladder data s4 are pooled over all replays, TEST ones included. The report ends with the acceptance
checks (`validate.thresholds`) per set and a fingerprint table (front / interior energy t500/t1000 and
split mode, real s4 vs sim). "E200 / E1000" in the checks is the colony mean energy of the table.

</details>

### Treadmill metrics (treadmill.py)
Late-game targets from pull 3 ([`docs/evidence/scourge-losses-2026-11-08.md`](../docs/evidence/scourge-losses-2026-11-08.md)), computed the same way for the real replays
(`data/<pull>/mining/races/*.csv.gz` of every data pull; populations from summaries pop10 or mining pop) and the
sim (`Engine(record_races=True)`, one row per death as in `tools/replay/mine.py`): per cell, the share of its refilled death squares it refilled itself, its
deaths per tick in t < 500 / 500-1000 / >= 1000, the median pop change t500 -> end, the first tick at pop 128
/ 512, and contested races per opponent (deaths of either with both adjacent, won by whom). It also prints
validate.py's report and checks and the sim's average insns per call (compare with the match pages).
`tools/replay/actions.py` gives per-cell action shares at the front from a real replay (eat direction, bitten
first, split, none) for comparing with the sim.

## Assumptions (docs silent or unverified)

These are the rules the Rules text does not state, or states only in part. The simulator makes a choice for each. A parameter (param) lets you change the choice.

Status after the docs re-review of 2026-11-08:

- The Rules support the defaults of items 4 (cap at Tidy, stated), 5 and 6 (implied by Decide before Act), and 7 (newborns act from the next tick).
- Item 6b has no basis in the docs (no feed bonus, no passive gain). It is off by default.
- Items 1 (starts), 2 (rounding) and 3 (self type) are not in the docs.

1. **Start squares** (param `start_mode`). Verified 2026-11-08 from replays: ladder starts are random
   squares (e.g. 98753: (10,61) (23,30) (45,21) (13,41); more in `../docs/evidence/ladder-data-2026-11-08.md` s5).
   `random` (default in run.py and experiments.py) draws each start uniformly over the board, conditioned
   on a minimum pairwise distance (`start_min_dist` 8, `start_metric` manhattan: the smallest closest
   pair in the 36 pull-2 replays is Manhattan 8). Real starts sit near an edge slightly less often than
   uniform ones (19% vs 29% within 4 squares); not modelled. The true distribution is unknown:
   change it via `start_sampler` (name in `engine.START_SAMPLERS` or a callable `(rng, w, h, n)`), or
   use `fixed` with `start_positions`. `corner` (Engine default, kept for the old tests): one cell per
   corner, inset `start_inset`; slot 0 top-left, 1 top-right, 2 bottom-left, 3 bottom-right.
2. **Split rounding** (param `split_child_rounding`, default `floor`): child gets floor(e/2), parent
   keeps the rest (7 -> parent 4, child 3; 5 -> parent 3, child 2).
3. **Self at view index 12** (param `self_type`, default CELL_FRIEND); `energies[12]` = own energy.
4. **Mid-tick cap** (param `cap_mid_tick`, default False): energy may exceed 50 between gains and Tidy
   and can be spent (e.g. a capped cell fed to 52 splits 26/26), as the rules text puts the cap in Tidy.
5. **Newborn memory** is copied at the moment of the split, so it includes the parent's writes from the
   splitting call.
6. **Memory writes persist when the cell is stunned** (param `stun_keeps_memory`, default True; run.py
   `--stun-memory keep|drop`): the call already ran. With False, a cell bitten before its turn gets its
   pre-call memory back (as if its code never ran). Writes also persist when the call faults.
   - **6b. Unexplained replay effects, off by default** (params `feed_bonus`, `idle_gain_prob`; run.py
     `--feed-bonus N`, `--idle-gain P`): a fed cell gains 2 + `feed_bonus`; a cell with no event and no
     REST gains +1 with probability `idle_gain_prob` (own RNG, so the match RNG stream is unchanged).
     `record_deltas=True` keeps the energy-change histograms used to compare with the replays.
7. **Newborns are on the board at once**: they block moves/splits and can be eaten or fed in their birth
   tick; they take no turn until the next tick (age 0 then).
8. **VIEW_RAND order**: one byte per living cell per tick, drawn in cell birth order, including cells that
   then fault. The real engine's draw order and tie-shuffle algorithm are unknown, so seeds do not
   reproduce real matches.
9. **Tie shuffle**: the act list is shuffled with the match RNG, then stably sorted by insn_count.
10. **Instruction totals with faults**: a budget fault adds 1001 to the colony's total/max; a bad_action
    adds the reported count; a crash adds nothing and is not counted as a call.
11. **NOP** cells are left out of the turn order (no observable difference: NOP does nothing and a stun
    takes nothing from it).
12. **insn_count must be a non-negative int**; anything else is a `crash` fault (simulator-only check).
13. **Colony death tick** = the tick during which its last cell died (a colony with no cells at the start
    counts as dead at tick 0); "how long they lasted" compares these.
14. **"One colony left"** ends a match only if it started with more than one colony.
15. **Points** with fewer than 4 colonies: 3, 2, 1 top-down.
16. **Ranking energy** = total energy after the final Tidy (capped).
17. **Memory size** is forced back to 64 bytes if a policy resizes the bytearray.

## Bots
Ported from `docs/bots/*.asm` (real thresholds: Hunter/Medic/Walker/Random split or act at e >= 6, Medic
feeds up at e >= 15). Instruction counts per path (every executed instruction incl. taken jumps and
`ret`): Hunter eat 7/10/13/16 (UP/RIGHT/DOWN/LEFT), rest 17, split 20; Medic rest 6, split 9 (e < 15) or
13 (e >= 15, no friend above), feed 9; Random rest 4, else 14; Walker split 7, rest 7, move 9; Idle 2.
Hunter, Medic and Walker split in a random direction without checking the square, so a split at an
occupied square wastes the tick.

Without taken jumps (third value): Hunter eat 6/9/12/15, rest 16, split 20; Medic rest 4, split 8 or 12,
feed 9; Random rest 3, else 14; Walker split 7, rest 5, move 8; Idle 2.

Note: Hunter's split path is 20 by this convention while the Rules say "the bots use fewer than 20".
That path has no taken jumps, so only not counting `ret` would make it 19; or the sentence is loose.
Settled 2026-11-08: the sentence is loose. The Reference says "The engine counts every instruction"
(p.3), and the site's match pages show Hunter at 19 (20).

Slot effects are large. Hunter's eat paths cost UP 7 < RIGHT 10 < DOWN 13 < LEFT 16. So in a match of four Hunters, the bottom-left colony (fronts up and right) won all of seeds 1 to 8, and the top-right one (fronts down and left) always died first. Always rotate slots when you compare policies.

## Calibration log
This is a dated log of calibration steps. Each entry gives the change, then the FIT results (and TEST when run). Short forms: sw = same winner (no rough / all), fz = freeze tick, median sim vs real, f500 = frozen by t500, Sp = Avarice wins, f/eat = feeds per eat. Terms are in `../architecture/overview.md`. The log is history. The final results are in `../architecture/simulator.md`.

<details>
<summary>Calibration log entries (history, 2026-11-07 to 2026-11-08; final results in <a href="../architecture/simulator.md#how-far-to-trust-it">simulator.md</a>)</summary>

- 2026-11-07 baseline (sim 909c432 models): FIT sw 4/7, 17/24; fz 2632 vs 2106; f500 0 vs 0; Sp 9/12 vs 12/12;
  31/63 checks pass. Pump colonies E200 28-32 vs 10-13 real; AtomCrasher f/eat 27 vs 7; fed +3 85% vs 73%.
- it1, pumps (Brawler, Brawler v2, Bouncer, Aegis, Noob+, Noob++): `hold=none,target=poorest,pump_min=10,
  pump_target_max=50` (sweep on 6 FIT matches to t1000: richest-target pumps kept interior 18-21; poorest 7/10/13
  gave interior 11/14/17). Fingerprints now fit (interior t500 13-15 vs 9-19 real, front 16-30). FIT sw 3/7, 16/24;
  fz 2426 vs 2106; Sp 8/12; 37/63 checks. TEST sw 1/5, 7/12; fz 2684 vs 1810; Sp 2/5 vs 3/5; 46/62. Winners worse
  than baseline: thin pumps still hold land (Brawler t1000 1733 vs 16 real) and both Atoms collapse late
  (AtomPush end 1 vs 1370), so Avarice's late growth is short (t1000 1840 vs 2426).
- it2, AtomPush and AtomCrasher `split_after=2` (refill a hole in 17 < Avarice's 19-23; mining: Atoms take 99% of
  contested holes from Avarice). FIT sw 3/7, 16/24; fz 2807 vs 2106; Sp 7/12; 42/63 checks (it1 37). AtomPush front
  t500 23.5 vs 22 real (it1 29); AtomCrasher now holds too much (end 2752 vs 1664). Avarice late growth still short.
- it3, pumps `target=richest,pump_min=8` (uphill to the front instead of poorest). FIT sw 4/7, 17/24; fz 2276 vs
  2106 (pass); Sp 8/12; 44/63 checks. Interior 18 vs 9-13 real (pump colony E200 17-18 vs 10, just outside +-6),
  pump f/eat 14-27 vs 18-59; Avarice t500 1699 vs 2504.
- it4, pumps `pump_min=5` (feed whenever boxed in). FIT sw 3/7, 16/24; fz 2212 vs 2106; Sp 7/12; 49/63 checks.
  Interior t500 15-17 vs 9-19. Still: pumps hold land after t500 (Noob+ t1000 1606 vs 2, Brawler 915 vs 11).
- it5 (reverted), Atoms `donor_min=50` (+ AtomCrasher `assist_min=20`): f/eat 32/23 vs 17/7, fed +3 share fell
  to 10% (receivers busy), 47/63 checks. No improvement.
- it6 (reverted), pumps `pump_target_max=30` (front t500 too fat for Aegis/Noob+): interior filled to 49, f/eat 2-6,
  29/63 checks. Same winners as it4 (16/24, Sp 7/12): winners barely react to the pump economy.
- Final (it4 models), full 36 (`out/final-it4.txt`, not committed): all sw 26/36, no-rough 6/12; fz 2272 vs 2061;
  f500 1 vs 2; Sp 10/17 vs 15/17 (baseline 26/36, 6/12, 2617, 13/17). TEST 47/62 checks: pass winner(all) 10/12,
  Avarice wins 3/5, Avarice pops, fed +3 77%; fail winner(no rough) 3/5, freeze 2302 vs 1810, f/eat of Aegis,
  AtomCrasher, Bouncer, Brawler, Brawler v2, Noob++, some t200 pops. FIT 49/63; fails Avarice wins 7/12 and
  Avarice t500/t1000 pops. Stopped (it5, it6 no gain). Blocker: thin pump colonies keep their land after t500
  (sim Brawler/Noob+ t1000 900-1600 vs 2-16 real) whatever their economy, so the fight/refill model, not the
  feeding, is what is off; do not trust the sim for Avarice-vs-pump outcomes or late-game land. (Later: `replay_check.py` found no engine rule error, so this gap is in the rival models; see architecture/simulator.md.)
- 2026-11-08 treadmill pass (`treadmill.py`, outputs `out/treadmill-{fit,test}-*.txt`, not committed). Measured first: the
  engine matches the rules (no cell acts after being bitten in 562k real turns of 98964; refills only next tick), so
  the gap is in the rival models. Evidence: (a) match-page avg insns: Noob++ 73-90, rooby 58-79, Aegis 32-35 vs the
  models' ~20-24 (Avarice 19 (21/23), Hunter, Medic, Walker match exactly, so the column is reliable); (b) contested
  refills (FIT, real / sim): Avarice vs Noob++ 77 / 50%, Aegis vs rooby 81-97 / 38-46%; (c) real birth order
  (`tools/replay/birth_order.py`, t >= 300): Brawler, Brawler v2, Bouncer and the Atoms split before Avarice in 100% of
  shared ticks, Noob+ / Aegis / rooby / Noob++ after it in 94-100%.
  pad1 (non-bite pad: Noob++ 66, rooby 56, Aegis 12): FIT 49/63. pad3 (also slow-direction bites:
  `pad_bites_from` 1 / 2 / 1): FIT 46/63, TEST 49/62 (base TEST 47/62); land t500->end now right for Noob++,
  Aegis, rooby (-1.00 like real), contested shares vs Avarice match (Noob++ 74-79 vs 77-78%). pad2 / pad4 (pad3 +
  pump `split_after` 2 / 3 from (c)): FIT 48 / 47; overshoot (Avarice vs Brawler contested 31-35% vs real 43-57%).
  Not adopted then (FIT does not improve; defaults unchanged). Later adopted on the 63-match FIT set (ee6f4ab). Still off: Noob+ and Brawler v2 keep land (t500->end
  +0.06 / +0.85 vs -1.00 / -0.49 FIT), front deaths per tick of thin pumps about half of real early (Brawler 3.5 vs
  6.7, Noob+ 0.8 vs 3.7), Atom f/eat 2-6x. Candidate (pad3, `--models`): Noob++ = Noob+ spec + `pad=66,pad_bites_from=1`; rooby = its spec +
  `pad=56,pad_bites_from=2`; Aegis = its spec + `pad=12,pad_bites_from=1`.

</details>
