#!/bin/sh
# Buck2 test: stage 3 of the cell check (check_cells.py check) for one cell, on the NASM outputs in
# $CELLS_BUILD (cells/BUCK points it at the cell's asm_<cell> target).  Reports go to a temporary folder.
#     check_cell.sh <check_cells binary> <cell>
set -eu
CELLS_REPORTS=$(mktemp -d)
export CELLS_REPORTS
trap 'rm -rf "$CELLS_REPORTS"' EXIT
"$1" check --only "$2"
