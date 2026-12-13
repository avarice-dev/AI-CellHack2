#!/bin/sh
# Stage 2 of the cell check: assemble every unit listed in <build dir>/manifest.txt with NASM, the only
# stage that needs it (see cells/check_cells.py).  POSIX sh, so it runs in the Alpine NASM image.
#
#     sh cells/assemble.sh cells/build
#
# For each unit U it reads U.full.asm and writes U.bin, U.lst and U.map (NASM), U.err (NASM's stderr) and
# U.status ("<exit code> <sha256 of U.full.asm>").  A unit that does not assemble is not an error here: a
# planted mutant may fail on purpose, and the check stage judges every exit code.
set -eu
cd "${1:-cells/build}"
n=0
bad=0
while IFS= read -r u; do
    [ -n "$u" ] || continue
    rm -f "$u.bin" "$u.lst" "$u.map" "$u.err" "$u.status"
    sum=$(sha256sum "$u.full.asm" | cut -d ' ' -f 1)
    if nasm -f bin -o "$u.bin" -l "$u.lst" "$u.full.asm" 2> "$u.err"; then rc=0; else rc=$?; bad=$((bad + 1)); fi
    printf '%s %s\n' "$rc" "$sum" > "$u.status"
    n=$((n + 1))
done < manifest.txt
echo "assembled $n unit(s); $bad did not assemble"
