"""The two-tier walker's lookup tables (Dogma's first 8/2 walker and +2-lane rotate pick), shared by Dogma and
Dysphoria.  test_dogma.py and check_cells.py compare the assembled tables with them.
"""


def open_lo(m):
    """Window idx 2..17 byte lanes 0..7 (idx 2..9): UP (idx 7, lane 5) -> bit 0, UP2 (idx 2, lane 0) -> bit 4."""
    return (((m >> 5) & 1) << 0) | (((m >> 0) & 1) << 4)


def open_hi(m):
    """Lanes 8..15 (idx 10..17): R (13, lane 11) -> 1, D (17, lane 15) -> 2, L (11, lane 9) -> 3, R2 (14, lane 12) -> 5, L2 (10, lane 8) -> 7."""
    return ((((m >> 3) & 1) << 1) | (((m >> 7) & 1) << 2) | (((m >> 1) & 1) << 3) | (((m >> 4) & 1) << 5)
            | (((m >> 0) & 1) << 7))


D2_TBL = (1 << 6, 0, 0, 0)          # cell idx 22 (DOWN2): empty (0) -> bit 4 + 2


def dir_pick(idx):
    """Direction 0..3 for idx = start << 8 | plus2 << 4 | ortho: first d from start with ortho and +2 open, else first ortho open, else start."""
    start, ortho, plus2 = (idx >> 8) & 3, idx & 15, (idx >> 4) & 15
    for k in range(4):
        d = (start + k) & 3
        if ortho >> d & 1 and plus2 >> d & 1:
            return d
    for k in range(4):
        d = (start + k) & 3
        if ortho >> d & 1:
            return d
    return start
