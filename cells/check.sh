#!/usr/bin/env bash
# Check cells in three stages (see cells/check_cells.py); arguments go to stages 1 and 3, e.g. --only dogma.
#   1. emit      uv run python cells/check_cells.py emit     write cells/build/<unit>.full.asm + manifest.txt
#   2. assemble  cells/assemble.sh in the NASM-only image    .bin/.lst/.map/.err/.status per unit
#   3. check     uv run python cells/check_cells.py check    static checks and Unicorn diffs; sets the exit code
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
IMAGE=cellhack2-nasm:3.01
cd "$ROOT"
uv run python cells/check_cells.py emit "$@"
docker image inspect "$IMAGE" >/dev/null 2>&1 ||
    docker build -q -t "$IMAGE" --label gc.managed=true - < cells/nasm.Dockerfile >/dev/null
docker run --rm --label gc.managed=true --label "gc.agent=${GC_AGENT:-unknown}" \
    -v "$ROOT/cells/assemble.sh:/assemble.sh:ro" -v "$ROOT/cells/build:/build" \
    "$IMAGE" sh /assemble.sh /build
uv run python cells/check_cells.py check "$@"
