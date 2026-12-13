#!/bin/sh
# Stage 2 of the cell check: run cells/assemble.sh on a folder of NASM inputs inside the NASM-only image
# (cells/nasm.Dockerfile, built as cellhack2-nasm:3.01 on first use; bump the tag when the Dockerfile changes).
#     nasm.sh <nasm.Dockerfile> <assemble.sh> <build dir>
set -eu
image=cellhack2-nasm:3.01
docker image inspect "$image" >/dev/null 2>&1 ||
    docker build -q -t "$image" --label gc.managed=true - < "$1" >/dev/null
script=$(cd "$(dirname "$2")" && pwd)/$(basename "$2")
build=$(cd "$3" && pwd)
docker run --rm --label gc.managed=true --label "gc.agent=${GC_AGENT:-unknown}" \
    -v "$script:/assemble.sh:ro" -v "$build:/build" "$image" sh /assemble.sh /build
