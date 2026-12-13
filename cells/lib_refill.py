"""Gate 1, the stateless refill of freed front squares (designs.md round 4, 2.1-2.5 and 3), shared by every cell that
uses it (Scourge and its derivatives, Woe, Contagion, Dogma, Doctrine, Dysphoria, ...).

ONE unaligned 16-byte window of view idx 6..21 compared against kRefill (0 = empty at the four neighbour lanes,
2 = enemy at the six squares 6, 8, 10, 14, 16, 18) gives a mask of 10 lanes (bits 0, 1, 2, 4, 5, 7, 8, 10, 11, 12:
13 bits wide, max 7607).  act_tbl[mask] is the split to take, thr_tbl[mask] the energy it needs:
  - a refill: an empty neighbour with an enemy beside or beyond it (freed front square), first freed square in the
    split order, needs min(refill_min, threat_min);
  - any other split, first empty neighbour in the split order, needs threat_min;
  - boxed (no empty neighbour): action 0 (ACT_NOP, never returned below e 255), threshold 255.
Squares 2 and 22 (beyond UP and beyond DOWN) do not fit in the window and are not read.

refill_mask()/refill_tables() are checked against sim/cells_ref.scourge by sim/tests/test_scourge.py.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib_asm as A  # noqa: E402

WIN = 6                 # refill window: view idx 6..21
EMPTY_IDX = dict(A.NEIGHBOURS)
ENEMY_IDX = (6, 8, 10, 14, 16, 18)
FREED_BY = {A.DIR_UP: (6, 8), A.DIR_RIGHT: (8, 14, 18), A.DIR_DOWN: (16, 18), A.DIR_LEFT: (6, 10, 16)}
N_REFILL = sum(1 << (i - WIN) for i in list(EMPTY_IDX.values()) + list(ENEMY_IDX)) + 1   # 7608

_KREF = {'l%d' % (i - WIN): 0 for i in EMPTY_IDX.values()}
_KREF.update({'l%d' % (i - WIN): 2 for i in ENEMY_IDX})
K_REFILL = A.lanes16(0xFF, **_KREF)    # window idx 6..21: 0 at neighbours, 2 at 6/8/10/14/16/18


def refill_mask(cells):
    """The pmovmskb result of gate 1 for a 25-entry cell-type list."""
    m = 0
    for i in EMPTY_IDX.values():
        if cells[i] == 0:
            m |= 1 << (i - WIN)
    for i in ENEMY_IDX:
        if cells[i] == 2:
            m |= 1 << (i - WIN)
    return m


def refill_tables(refill_min, threat_min):
    """({mask: action byte}, {mask: energy needed}) for every reachable mask."""
    act, thr = {}, {}
    for bits in range(1 << 10):
        cells = [0] * 25
        cells[12] = 1
        for k, i in enumerate(EMPTY_IDX.values()):
            cells[i] = 0 if bits >> k & 1 else 1
        for k, i in enumerate(ENEMY_IDX):
            cells[i] = 2 if bits >> (4 + k) & 1 else 0
        m = refill_mask(cells)
        empty = [d for d in A.SPLIT_PRIO if cells[EMPTY_IDX[d]] == 0]
        freed = [d for d in empty if any(cells[i] == 2 for i in FREED_BY[d])]
        if freed:
            act[m], thr[m] = A.ACT_SPLIT + freed[0], min(refill_min, threat_min)
        elif empty:
            act[m], thr[m] = A.ACT_SPLIT + empty[0], threat_min
        else:
            act[m], thr[m] = A.ACT_NOP, 255
    return act, thr
