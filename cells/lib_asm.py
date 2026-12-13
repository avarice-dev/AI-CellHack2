"""The cell generators' shared toolkit: the game's encodings, the view geometry, the bite and split rules every
table-driven cell uses, the common SSE constants and feed block, and the NASM table emitters.

No cell's tuning lives here: thresholds and energies belong to the cell that chose them.  The game's rules
(docs/cellhack.inc) and LATE_TICK, the one strategy value every cell shares, do.  The other lib_*
modules hold larger shared parts (lib_refill: gate 1; lib_refill_cell: the refill cells' body; lib_armed: the
armed-bite rows; lib_walker: the two-tier walker).  Generators import lib_* and their own family line, never sim/
(cells/BUCK relies on that).

Mask layout (pmovmskb of a 16-byte window starting at view index 7 = VIEW_UP):
    lane 0 = idx 7 UP, lane 4 = idx 11 LEFT, lane 5 = idx 12 self, lane 6 = idx 13 RIGHT,
    lane 10 = idx 17 DOWN.  Only lanes 0, 4, 6, 10 can ever be set (every other lane is compared
    against 0xFF, which no view cell type holds), so masks are 0..0x451 (1106 entries).

fight_table(), split_table() and bite_table() are checked against the independent reference sim/cells_ref.py by
sim/tests/test_cells_ref.py and sim/tests/test_covetous.py.
"""

# ---- game encodings (docs/cellhack.inc)
DIR_UP, DIR_RIGHT, DIR_DOWN, DIR_LEFT = 0, 1, 2, 3
DIR_NAMES = ('up', 'right', 'down', 'left')
ACT_NOP, ACT_REST, ACT_SPLIT, ACT_EAT, ACT_FEED = 0x00, 0x01, 0x20, 0x30, 0x40
GAME_TICKS = 3000       # ticks in a game (VIEW_TICK runs 0 .. GAME_TICKS - 1)
SPLIT_MIN = 5           # least energy that can split (docs/cellhack.inc SPLIT_MIN)

# ---- the shared strategy value
LATE_TICK = GAME_TICKS - 20     # 2980: from this tick on a cell splits whatever is in view (no prey hold)

# ---- view geometry: the 5x5 view, row-major, self at index 12
NEIGHBOUR_IDX = (7, 13, 17, 11)                     # view index of the neighbour UP, RIGHT, DOWN, LEFT
NEIGHBOURS = tuple(zip(range(4), NEIGHBOUR_IDX))    # ((DIR_UP, 7), ...): scan order, ties go to the first

# ---- the adjacent-square mask
LANE = {DIR_UP: 0, DIR_LEFT: 4, DIR_RIGHT: 6, DIR_DOWN: 10}   # mask bit of each direction
N_MASKS = 0x451 + 1                                           # 1106

# ---- the shared bite and split rules
FIGHT_PRIO = (DIR_DOWN, DIR_LEFT, DIR_UP, DIR_RIGHT)   # multi-enemy bite order
SPLIT_PRIO = (DIR_DOWN, DIR_RIGHT, DIR_UP, DIR_LEFT)   # split order (home corner unknown: fixed)
OPPOSITE = {DIR_UP: DIR_DOWN, DIR_DOWN: DIR_UP, DIR_LEFT: DIR_RIGHT, DIR_RIGHT: DIR_LEFT}


def mask_of(dirs):
    m = 0
    for d in dirs:
        m |= 1 << LANE[d]
    return m


def subsets():
    for bits in range(16):
        yield [d for d in range(4) if bits >> d & 1]


def fight_dir(enemies):
    """Direction to bite for a non-empty list of adjacent enemy directions."""
    if len(enemies) == 3:
        (free,) = [d for d in range(4) if d not in enemies]
        return OPPOSITE[free]
    for d in FIGHT_PRIO:
        if d in enemies:
            return d
    raise ValueError('no enemy')


def fight_table():
    """{mask: dir} for every reachable non-zero mask."""
    return {mask_of(s): fight_dir(s) for s in subsets() if s}


def bite_table():
    """{mask: eat action byte} for every reachable non-zero mask; every other byte of the table is 0."""
    return {m: ACT_EAT + d for m, d in fight_table().items()}


def split_table():
    """{mask: action byte} for every reachable mask (bits = empty adjacent squares)."""
    t = {}
    for s in subsets():
        act = ACT_REST
        for d in SPLIT_PRIO:
            if d in s:
                act = ACT_SPLIT + d
                break
        t[mask_of(s)] = act
    return t


# ---- NASM emitters
def lanes16(default, **lanes):
    """A 16-byte constant: every lane `default`, lane n set by l<n>=value."""
    b = [default] * 16
    for k, v in lanes.items():
        b[int(k[1:])] = v
    return ', '.join('0x%02x' % x for x in b)


def emit_runs(entries, filler, directive, n=N_MASKS):
    """Lines for a table of n entries: explicit entries, gaps as `times n <directive> filler`."""
    out, pos = [], 0
    for m in sorted(entries):
        if m > pos:
            out.append('\ttimes %d %s %s' % (m - pos, directive, filler))
        out.append('\t%s %s\t\t; mask 0x%03x' % (directive, entries[m], m))
        pos = m + 1
    if pos < n:
        out.append('\ttimes %d %s %s' % (n - pos, directive, filler))
    return out


def emit_table(entries, n, filler):
    """db lines for an n-entry table: runs of explicit entries on one line, gaps as `times`."""
    out, pos, run = [], 0, []
    for m in sorted(entries):
        if m > pos:
            if run:
                out.append('\tdb ' + ','.join(run))
                run = []
            out.append('\ttimes %d db %d' % (m - pos, filler))
        run.append('%d' % entries[m])
        if len(run) == 32:
            out.append('\tdb ' + ','.join(run))
            run = []
        pos = m + 1
    if run:
        out.append('\tdb ' + ','.join(run))
    if pos < n:
        out.append('\ttimes %d db %d' % (n - pos, filler))
    return out


def db_block(label, vals, comment, per=16):
    """A labelled db table, `per` values a line."""
    out = ['%s:\t\t\t; %s' % (label, comment)]
    for i in range(0, len(vals), per):
        out.append('\tdb ' + ', '.join('%d' % v for v in vals[i:i + per]))
    return '\n'.join(out) + '\n'


# ---- common SSE constants (cell type 2 = enemy, 0 = empty; 0xFF matches no cell type)
K_ENEMY = lanes16(0xFF, l0=2, l4=2, l6=2, l10=2)    # window idx 7..22: 2 at UP/LEFT/RIGHT/DOWN lanes
K_EMPTY = lanes16(0xFF, l0=0, l4=0, l6=0, l10=0)    # window idx 7..22: 0 at UP/LEFT/RIGHT/DOWN lanes
K_TWO_LO = lanes16(2, l12=0xFF)                     # window idx 0..15: an enemy anywhere, self (lane 12) excluded
K_TWO_HI = lanes16(2, l3=0xFF)                      # window idx 9..24: an enemy anywhere, self (lane 3) excluded

# ---- the feed scan: poorest friend neighbour into r8d / al, ties to the first of UP, RIGHT, DOWN, LEFT
FEED_DIR = """\
	cmp		byte [rdi + VIEW_CELLS + %(idx)d], CELL_FRIEND	; %(name)s
	jne		.n_%(name)s
	movzx		ecx, byte [rdi + VIEW_ENERGIES + %(idx)d]
	cmp		ecx, r8d
	jae		.n_%(name)s
	mov		r8d, ecx
	mov		al, ACT_FEED + DIR_%(uname)s
.n_%(name)s:"""


def feed_block():
    return '\n'.join(FEED_DIR % {'idx': i, 'name': DIR_NAMES[d], 'uname': DIR_NAMES[d].upper()}
                     for d, i in NEIGHBOURS)
