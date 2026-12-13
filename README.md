# CellHack2

CellHack2 is an online game in which players write small x86-64 assembly programs called cells. Each cell controls one square on a 64 by 64 board, with up to four colonies per match. This repository holds one project's ladder cells, generators, checker, Python simulator, and replay tools.

**The ladder phase ended at the last site check on 2026-11-14.** Three later cells (Famine, Doctrine, Dysphoria) were built and checked locally from 2026-11-26 to 2026-11-30 and never uploaded. Claude (Anthropic's AI, via Claude Code) wrote the cells, generators, checkers, simulator, data tools, analysis, and documentation; the owner set the goals and approved every ladder change, and an external reviewer gave directions in the final days.

## Outcome

The goal was a cell that takes and holds first place on the ladder. The project did not reach it:

- **Best cell:** **Misfortune v3** (cell 353) was rated 1841 after 441 games (average place 1.17, 3rd place) at the last check on 2026-11-14 at 16:47; the leader, Siect-F, was rated 2053.
- **Earlier leaders:** Scourge, Contagion, Complacency, Schism, and Bane v2 held 1st place at earlier points.
- **Final builds:** **Depravity** (cell 363) was retired after 5 ladder games at rating 1193; **Dogma** was built and checked locally, did not beat Misfortune v3 in the simulator, and was never uploaded. Famine, Doctrine, and Dysphoria followed as local-only builds.

For the full cell lineage, instruction counts, and final ladder status, see [Cells and experiments](architecture/cells-and-experiments.md). For the final-round narrative, see [the last-round review](docs/archive/reviews/final-round-2026-11-13-14.md). For known limitations across the simulator, data, and ladder records, see [Project overview](architecture/overview.md#known-limitations).

## Documents

Start with the canonical architecture documents:

- [Project overview](architecture/overview.md): game rules summary, goal and outcome, glossary, workflow diagram, reading order, and known limitations.
- [Cells and experiments](architecture/cells-and-experiments.md): cell generators, checker, calibration probes, simulator experiments, cell lineage, and final ladder status.
- [Cell assembly](architecture/cell-assembly.md): x86-64 instructions used in the cells and why each decision is written that way.
- [Simulator](architecture/simulator.md): how the Python simulator models the rules and how far to trust it (see also [sim/README.md](sim/README.md)).
- [Data pulls and replay tools](architecture/data-pulls.md): how game data was collected and decoded, and what stays local.
- [Build and test with Buck2](architecture/build-and-test.md): the Buck2 targets, test labels, cell chain, type-check ratchet, and coverage.

Historical records and evidence:

- [Historical documentation archive](docs/archive/README.md): archived `designs.md`, dated `reviews/`, and `briefs/` (2026-11-07 to 2026-11-14), with a legacy-path mapping.
- [docs/evidence/](docs/evidence/ladder-data-2-2026-11-08.md): six study notes with measurements cited by code comments.

## Layout

| Folder | What it holds |
|---|---|
| `architecture/` | Canonical architecture documents. |
| `cells/` | Cell generators (`gen_*.py`), generated assembly (`*.asm`), the checker (`check.sh`, `check_cells.py`, `assemble.sh`, `nasm.Dockerfile`), `vex_emu.py`, and `calib/` probes. |
| `sim/` | Python simulator, batch runners, and unit tests in `sim/tests/`; output goes to `sim/out/` (git-ignored). See [sim/README.md](sim/README.md). |
| `tools/` | Replay tools (`tools/replay/`, see [data-pulls.md](architecture/data-pulls.md#tools)), opening search (`tools/search/`), and tool tests (`tools/tests/`). |
| `docs/` | Official game rules (PDF), `cellhack.inc` (interface version 4, ruleset version 9), five open bots in `docs/bots/`, `docs/cell_names.txt`, `docs/evidence/`, and `docs/archive/`. |
| `BUCK`, `*/BUCK`, `.buckconfig`, `platforms/`, `toolchains/`, `third-party/` | Buck2 build and test setup. See [build-and-test.md](architecture/build-and-test.md). |
| `data/` | **Local only, not in the repository.** See below. |

## What is local only

The `data/` directory is git-ignored and not published. It held replays, pulled match lists, mining output, validation tables, the FIT/TEST split, and the site-check log (see [data-pulls.md](architecture/data-pulls.md)).

In a clean clone, `sim/validate.py` and the FIT/TEST checks in `sim/tests/test_reference_data.py` (10 of its 11 tests), plus `sim/tests/test_batch_data.py` (`test_validate_set_on_two_matches`), fail because they read `data/`. Everything else below runs from a clean clone. Copies of the six study notes cited by code comments live in `docs/evidence/`.

## Quick start

Run these commands from the repository root. `uv run` provides Python 3.12.16, pinned in `.python-version` (and `requires-python` in `pyproject.toml`); the simulator uses only the standard library.

1. **Unit tests:**
   ```bash
   (cd sim && uv run python -m unittest)
   uv run python -m unittest discover -s tools/tests
   ```
   *(In a clean clone, 10 of 11 tests in `sim/tests/test_reference_data.py` and `test_batch_data.py`'s `test_validate_set_on_two_matches` fail without `data/`; all other simulator and tool tests pass.)*

2. **Simulator batch:**
   ```bash
   cd sim && uv run python batch.py --set rivals
   ```
   Plays 24 games (~12–15 minutes; add `--seeds 1` for ~1 minute) and writes results to `sim/out/`.

3. **Build and check a cell** (Linux or WSL with Docker; NASM 3.01 runs in a small Alpine image that `cells/check.sh` builds on first use, and Unicorn 2.1.4 runs on the host via `uv run`):
   ```bash
   uv run python cells/gen_misfortune2.py      # writes cells/misfortune2.asm (Misfortune v3)
   cells/check.sh --only misfortune2           # emit, assemble (NASM in Docker), check
   ```
   Omit `--only` to check all cells when `docs/cellhack.inc` or `check_cells.py` changes. The newest cells have their own tests, which read the NASM outputs in `cells/build/`, so run `cells/check.sh --only dogma,dysphoria` first: `uv run python cells/test_dogma.py`, `uv run python cells/test_gen_dysphoria.py -v`, and `uv run python cells/test_check_dysphoria.py -v`. The shelved VEX cells (`woe`, `conceit`, `endemic`) always fail as expected (`ALL OTHER CHECKS PASSED`, exit code 0); any other failure exits with code 1.

4. **Buck2** (optional; runs each test file as its own cached target, plus the cell chain and the type check):
   ```bash
   buck2 test //tools/... //third-party/... //sim/... --exclude needs-data
   ```
   Labels, the cell chain and coverage are in [build-and-test.md](architecture/build-and-test.md).

5. **Replay tools:** Replays are not in the repository. See "Doing your own pull" in [data-pulls.md](architecture/data-pulls.md). Each tool in `tools/replay/` requires `--pull <pull>`.
