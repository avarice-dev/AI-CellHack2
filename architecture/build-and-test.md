# Build and test with Buck2

Buck2 runs every test in this repository as its own target, so an edit reruns only the tests that can see it, and a shared cache skips results it has already computed. Editing `sim/baseline.py`, for example, reaches one test (the type check) instead of all of them. The `uv run python -m unittest` commands in the [README](../README.md#quick-start) still work; Buck2 is the faster way to run the same tests, plus the cell chain and the type check.

## Quick reference

```bash
buck2 test //tools/... //third-party/...           # tool tests, type check, wheel smoke test
buck2 test //sim/... --exclude needs-data           # simulator tests that run from a clean clone
buck2 test //cells/... --exclude needs-docker       # cells: generator sync tests only (no Docker)
buck2 test //cells/... --exclude shelved            # cells: the full chain (Docker; Unicorn checks)
buck2 test //tools/typecheck:typecheck              # the mypy ratchet alone

# which tests an edit reaches
buck2 cquery "kind('_test', rdeps(//..., owner(sim/engine.py)))"

# coverage: run the tests with it, then combine every target's data into one report
buck2 test //tools/... -- --test-arg=--collect-coverage
uv run python tools/coverage/report.py               # per-package table; HTML in buck-out/coverage/combined/html
```

The full cell chain is slow: each `check_<cell>` runs Unicorn sweeps that take minutes (Schism's about 1.5 minutes on one core). Run a single cell's chain with `buck2 test //cells:check_<cell>`.

## Labels

Three labels leave out tests that need something a machine may not have.

| Label | On | Needs | Leave out with |
|---|---|---|---|
| `needs-data` | `//sim/tests:test_reference_data`, `//sim/tests:test_batch_data` | the local `data/` pulls (see [data-pulls.md](data-pulls.md)) | `--exclude needs-data` |
| `needs-docker` | every `check_<cell>`, `test_dogma`, `test_gen_dysphoria`, `test_check_dysphoria` (46 targets) | Docker, to assemble the cell with NASM | `--exclude needs-docker` |
| `shelved` | `check_woe`, `check_conceit`, `check_endemic` | nothing; they pass with `EXPECTED FAILURE` in their output | `--exclude shelved` |

## Layout

| Path | What it holds |
|---|---|
| `.buckconfig` | Cells, platforms, the paths Buck2 ignores (`data`, `sim/out`, `cells/build`, ...), cache settings. |
| `.buckconfig.local` | This machine's NativeLink cache addresses (git-ignored; template in `.buckconfig`). Without it Buck2 builds without the cache and gives no warning. The cache stores results only; nothing runs remotely. |
| `toolchains/` | The Python toolchain: `python.sh` runs uv's interpreter at the version `.python-version` pins, never the project `.venv`, so a target sees only the packages it declares. Only `.python-version` is the toolchain's input, so editing `pyproject.toml` reruns no test but `test_python_pin`. |
| `platforms/` | The execution platform: actions run locally and read and write the cache. |
| `third-party/python/` | One `prebuilt_python_library` per package in `uv.lock` (Unicorn, coverage, mypy and mypy's dependencies), with `uv.lock`'s wheel URL and sha256. **When `uv.lock` changes, update this file by hand:** `test_lock.py` fails until every package `uv run` installs has a target with `uv.lock`'s wheel URL, sha256 and dependencies, and no other wheel is listed. `test_wheels.py` checks the interpreter and Unicorn; `test_python_pin.py` checks that `.python-version` and `pyproject.toml`'s `requires-python` name the same version. |
| `BUCK` (root), `docs/BUCK` | `.python-version` (the Python pin), `pyproject.toml` and `uv.lock` (for the `third-party/` tests), and `docs/cellhack.inc` as build inputs. |
| `sim/BUCK`, `sim/tests/BUCK` | The simulator targets and one `python_test` per test file (below). |
| `cells/BUCK` | The cell chain (below) and the three cell test scripts. |
| `tools/*/BUCK` | The replay tools, the opening search, their tests and the type check. `tools/coverage/` holds the `python_test` macro every Python test uses and the coverage report step (below). |

## Simulator targets

`sim/BUCK` splits the simulator by who imports each module, so an edit reaches only the tests that can load it. Every module sits at the top level (`base_module = ""`), as it does when you run from `sim/`.

| Target | Modules | Used by |
|---|---|---|
| `//sim:engine` | `engine.py` | everything below |
| `//sim:cells_ref` | `cells_ref.py` | `cells/*.py` (with `misfortune_dump`), the opening search |
| `//sim:bots` | `bots.py` | with `engine` and `cells_ref`, the 13 tests in `NARROW` (`sim/tests/BUCK`), which load nothing else |
| `//sim:sim` | `experiments`, `policies`, `rivals`, `run`, `treadmill`, `validate` | every other simulator test |
| `//sim:batch`, `:dysphoria_bench`, `:growth`, `:misfortune_dump`, `:misfortune_runner` | one module each | the tests that import it (`SIM_EXTRA` in `sim/tests/BUCK`), `cells/check_cells.py` |
| `//sim:scripts` | the runner and research scripts nothing imports | the type check only |

A new `sim/*.py` must go into one of the lists in `sim/BUCK`: loading the file fails until it does. A new test file in `sim/tests/` needs an entry in that file's `TESTS` table, with the cells whose `.asm` it opens, so that editing one cell reaches only its readers. Add it to `NARROW` too if it imports only `engine`, `cells_ref` and `bots` (and test modules that do the same); a `NARROW` test that starts importing more must leave the list, or it fails to import under Buck2.

## The cell chain

Each generated cell gets the same targets as `cells/check.sh`'s three stages, one cell at a time; each node below is a `<stage>_<cell>` target.

```mermaid
flowchart LR
    G["gen<br/>generator output"] --> S["sync<br/>test: equals committed .asm"]
    A["src<br/>committed .asm"] --> S
    A --> E["emit<br/>NASM inputs"]
    E --> N["asm<br/>NASM in Docker"]
    N --> C["check<br/>test: check_cells.py check"]
```

| Target | Kind | What it does |
|---|---|---|
| `gen_<cell>` | genrule | Runs `gen_<cell>.py` into a fresh `.asm`. |
| `sync_<cell>` | test | Fails if the committed `cells/<cell>.asm` differs from the generator's output, and prints the command that regenerates it. |
| `emit_<cell>` | genrule | `check_cells.py emit` for that cell only. |
| `asm_<cell>` | genrule | `cells/assemble.sh` in the `cellhack2-nasm:3.01` image (`nasm.sh` builds it on first use). |
| `check_<cell>` | test | `check_cells.py check` on that cell's NASM outputs: the rules and, for cells with a Python reference, the Unicorn diff against it. |

Calibration probes (`cells/calib/*.asm`) are hand-written: they get emit, asm and check, not gen or sync.

The Python is one library per module (`//cells:py_<module>`), each depending on the modules it imports, so an edit reaches only the chains that load it: editing `gen_famine.py` reaches Famine's sync and check (and the type check), and `docs/cellhack.inc` or `sim/cells_ref.py` reach no sync test. Code that several cells use lives in shared modules, not in another cell's generator: `lib_asm.py` (the toolkit: game encodings, view geometry, the shared bite and split tables, the NASM emitters), `lib_refill.py` (gate 1), `lib_refill_cell.py` (the refill cells' body), `lib_armed.py` (the armed-bite rows) and `lib_walker.py` (the two-tier walker). A generator imports another generator only along a family line, where a cell is its parent plus a change (Schism is Complacency plus the edge feed; Woe makes exactly Scourge's decisions in VEX form), and each cell's tuning numbers are its own; the game's rules and the one shared strategy value, `LATE_TICK`, live in `lib_asm.py`. `gen_<cell>` runs `gen_asm_<generator>` (`gen_asm.py` plus that generator's imports), and `emit_<cell>` and `check_<cell>` run `check_cells_<cell>` (the checker core plus what that cell's check imports). Three tables in `cells/BUCK` hold the imports: `GEN_DEPS` (generator -> the modules it imports), `LIB_DEPS` (shared module -> the shared modules it imports) and `CHECK_DEPS` (cell -> the modules its check imports, which `check_cells.py` loads inside each cell's branch). When a generator, a shared module or a check starts importing another module, add it there; until then that cell's `sync_` or `check_` test fails with `ModuleNotFoundError`. A new `cells/*.py` goes into `GEN_DEPS`, `LIB_DEPS` or `OTHER_PY`: loading `cells/BUCK` fails until it does. A simulator test that loads `cells/*.py` lists the modules in `CELLS_PY` in `sim/tests/BUCK`.

## Type-check ratchet

`//tools/typecheck:typecheck` runs mypy over every Python library target (`sim`, `cells`, `tools/replay`, `tools/search`, one group at a time) and fails if the error count rises above `tools/typecheck/baseline.txt`. The baseline is 0, so any mypy error fails the test; fix it, with a real annotation or a code change rather than a blanket `# type: ignore`.

## Coverage

`-- --test-arg=--collect-coverage` makes the test runner measure the code its test process runs. Every `python_test` comes from `tools/coverage/defs.bzl`, which adds the coverage package and points `COVERAGE_FILE` at the target's own folder, `buck-out/coverage/data/<package>/<target>/`: the runner erases every data file in its folder when it starts, so tests sharing one folder would delete each other's data. A new `BUCK` file with Python tests loads `python_test` from there.

```bash
rm -rf buck-out/coverage                        # optional: start from no data
buck2 test //tools/... //sim/... --exclude needs-data -- --test-arg=--collect-coverage
uv run python tools/coverage/report.py
```

`tools/coverage/report.py` combines every target's data (it keeps the originals) and prints one table for this repository's code: per package (`sim/`, `cells/`, `tools/replay/`, `tools/search/`, top-level modules only, so not the tests), the modules, how many any test ran, statements, missed and percent covered; a module no test ran counts as 0%. The stdlib, the wheels and Buck2's own files are left out. The HTML report is in `buck-out/coverage/combined/html`. A target's next coverage run replaces its own data and leaves the rest, so delete `buck-out/coverage` first when the report should cover one run only. (The runner still writes a one-process report to `buck-out/coverage/html` after each test, per `pyproject.toml`.)

Code a test runs in a subprocess is not measured; the tools tests run the replay scripts in their own process for that reason (`run_script` in `tools/tests/test_replay_tools.py`). The `check_<cell>` and `sync_<cell>` chains are shell tests and collect no coverage.
