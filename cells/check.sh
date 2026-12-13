#!/usr/bin/env bash
# Check cells in three stages (see cells/check_cells.py); arguments go to stages 1 and 3, e.g. --only dogma.
#   1. emit      uv run python cells/check_cells.py emit     write cells/build/<unit>.full.asm + manifest.txt
#   2. assemble  cells/nasm.sh: assemble.sh in the NASM image  .bin/.lst/.map/.err/.status per unit
#   3. check     uv run python cells/check_cells.py check    static checks and Unicorn diffs; sets the exit code
# Buck2 runs the same stages per cell: buck2 test //cells/... (cells/BUCK).
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
uv run python cells/check_cells.py emit "$@"
cells/nasm.sh cells/nasm.Dockerfile cells/assemble.sh cells/build
uv run python cells/check_cells.py check "$@"
