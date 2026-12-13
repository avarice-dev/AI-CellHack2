#!/bin/sh
# Buck2 test: the committed cell equals its generator's output ("edit generators, not generated assembly").
#     sync_test.sh <generated .asm> <committed .asm> <generator command>
if cmp -s "$1" "$2"; then
    echo "$2 matches its generator"
    exit 0
fi
echo "FAIL: the committed $(basename "$2") differs from its generator's output; regenerate it with: $3"
diff "$1" "$2" | head -40
exit 1
