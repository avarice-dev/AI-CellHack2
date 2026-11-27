"""Generate cells/doctrine.asm ("Doctrine": Misfortune's armed bite + arm_tbl, a global zero-feed tick gate,
and a cheap boxed-interior fast path in place of Cap B's padded pull).  Tables are never written by hand.

    python cells/gen_doctrine.py         # writes cells/doctrine.asm next to this file

Spec: plans/doctrine-cell/benchmark-report.md section 5 (Stage 1 architecture; replay dissection, OQ-1..OQ-3).
Reference policy: sim/cells_ref.make_doctrine().

Written fresh (own HEADER/CODE blocks, matching cells/gen_dogma.py's structure) rather than by splicing
gen_misfortune2.generate(): splicing would drag in Cap B's full hold/lift table set (kRingE1/E2/Z1/Z2,
ring_e, ring_z, en_up/right/down/left, cap_tbl, c2e_tbl, c2z_tbl -- ~2.5 KB) as dead weight, since Doctrine
replaces the Cap B pull with a different, cheaper boxed rule.  The parts the spec asks to reuse verbatim
(the 2-instruction armed bite, the 17-instruction arm_tbl variant, the standard 64-byte memory map, the
two-tier walker) are reused by importing the *table-generating functions* of the modules that already
built and checker-verified them (gen_misfortune's k_of/pattern_row, gen_covetous's bite_table,
gen_scourge's refill_tables, gen_bane2's DIR_IDX) -- not by copying their generated .asm text.

Memory (identical to Bane v2 / Misfortune / Dogma): [0] bearing, [1] steps left, [4..7] (x | y << 16) of the
square this cell last split from; [8] e0, the energy at the last arming; [13 + e] slot(e) for e = 0..50
(byte 63 = slot 50, always 0, cap B's reach-to-50 trick is not used here).

Behaviour
  0. Armed bite: slot(my energy) is non-zero: play it without reading the view (2 instructions).
  1. Every other path first zeroes the 16 bytes 9 + e0 .. 24 + e0 (the last armed window).
  2. An enemy next to me: bite it (Sprint/Covetous's choice) and arm via the arm_tbl 4-stub dispatch:
     [8] = e0, slots e0 - 4 .. e0 + 2k of e0's parity hold the same bite, k = min(5, (te + 1) // 2 - 1)
     (0 = none); slot 50 cleared: first bite 17 instructions.
  3. Gate 1 (refill / split, Scourge's thresholds): an empty neighbour and enough energy splits at once: 15.
  4. An enemy on a diagonal square: the v2.2 prey hold, split at once from energy >= HOLD_MIN (10), else rest.
  5. Two-tier walker (OQ-1): a newborn's first child from a square walks K_LONG (8) squares forward (its own
     bearing); later children walk K_SHORT (2) to the next empty square clockwise.  A walker with steps left
     just moves along its stored bearing and decrements; no bearing recomputation (0 measured turns, section 2).
  6. No empty neighbour (boxed, OQ-3): before tick T_NOFEED (100, OQ-2's global gate -- section 3's measured
     first-feed clustering at 120-135 is consistent with the gate opening here and feeding lagging slightly),
     just rest: 2 extra instructions.  From T_NOFEED on, one SSE window + table lookup decides whether any
     orthogonal neighbour is even a friend; no friend at all (the common late-game case, section 4) exits in
     a further 5 instructions (9 total from the `boxed` label) instead of Cap B's unconditional 56/80.
  7. Enemy-gated defensive hold (REQ-001, Doctrine v1 -> v1.1): once an orthogonal friend is confirmed, a
     second compact SSE pair (idx 0..15 / 9..24 windows, reusing the same two loads the diagonal-threat check
     uses further up) tests the 8 distinct outer-ring squares (2, 6, 8, 10, 14, 16, 18, 22) against kEnemy;
     no enemy on any ring square at all is the common case and falls straight through to feed (10
     instructions, no table beyond the two 16-byte masks -- not Cap B's lift/ring/cap_tbl machinery, OQ-3).
     Otherwise, four unrolled per-direction checks (friend bit from the window already computed, ring bit(s)
     for that direction, that friend's own energy) emit the hold (`ACT_EAT + d`, a plain un-armed bite,
     Cap B's variant) the first direction it is >= HOLD_FLOOR (48); UP/RIGHT/DOWN/LEFT priority order, no
     "poorest" search (this is a sacrifice to deny the enemy a kill, not a scheduling choice). Only if no
     direction holds does the cheap path fall into the unrolled poorest-friend search (Covetous's "2 not a
     friend / 5 friend not poorer / 7 new poorest" per direction) and FEED it, if its energy is below
     FEED_CEIL (48); otherwise rest.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import gen_sprint as G  # noqa: E402
import gen_bane2 as B2  # noqa: E402
import gen_scourge as S  # noqa: E402
import gen_covetous as C  # noqa: E402
import gen_misfortune as M  # noqa: E402

MEM_E0, SLOT0 = 8, 13
K_LONG, K_SHORT = 8, 2            # two-tier walker (OQ-1)
HOLD_MIN = 10                     # prey hold: split at once from this energy (Misfortune v2's hotfix)
T_NOFEED = 100                     # global zero-feed tick gate (OQ-2)
FEED_MIN = 6                       # my own energy to attempt a boxed feed
FEED_CEIL = 48                     # feed a friend only if its energy is below this (not already near the cap)
HOLD_FLOOR = 48                    # boxed defensive hold: eat an orthogonal friend only at/above this energy (OQ-2)
IDX = B2.DIR_IDX                   # (7, 13, 17, 11): view index of the neighbour UP, RIGHT, DOWN, LEFT
ENERGY_OFF = tuple(64 + i for i in IDX)   # VIEW_ENERGIES = 64
DIRN = ('up', 'right', 'down', 'left')
ARM_STUBS = ('UP', 'RIGHT', 'DOWN', 'LEFT')
# Outer-ring squares (view idx 0..24) adjacent to each orthogonal neighbour, one step further out than the
# neighbour itself -- the squares an enemy must be on to threaten that friend (REQ-001).  idx 6/8/16/18 are
# each shared by two directions (the window's near-diagonals); idx 2/10/14/22 are each this direction's own.
HOLD_RING = {'up': (2, 6, 8), 'right': (8, 14, 18), 'down': (16, 18, 22), 'left': (6, 10, 16)}
FRIEND_BIT = {'up': 0x001, 'right': 0x040, 'down': 0x400, 'left': 0x010}   # kFriendOrtho pmovmskb lane bits


def _ring_masks(name):
    """(lo, hi) immediate bitmasks of name's HOLD_RING squares within the idx 0..15 / 9..24 windows (0 if none
    of that direction's ring squares fall in that window)."""
    lo = sum(1 << sq for sq in HOLD_RING[name] if sq <= 15)
    hi = sum(1 << (sq - 9) for sq in HOLD_RING[name] if sq >= 9)
    return lo, hi


def _db(label, vals, comment, per=16):
    out = ['%s:\t\t\t; %s' % (label, comment)]
    for i in range(0, len(vals), per):
        out.append('\tdb ' + ', '.join('%d' % v for v in vals[i:i + per]))
    return '\n'.join(out) + '\n'


HEADER = """\
; Doctrine: Misfortune's armed bite + arm_tbl, a global zero-feed tick gate, a two-tier walker and a cheap
; boxed-interior fast path (no Cap B padding), for CellHack2.
; GENERATED by cells/gen_doctrine.py -- do not edit by hand.  Written with AI help.
; Spec: plans/doctrine-cell/benchmark-report.md section 5 (replay dissection, OQ-1..OQ-3).
;
; Paste this whole file into the site.  It has no org/bits/section/%%include on purpose: the server
; prepends `bits 64 / org CODE_BASE / default rel / <cellhack.inc>` and runs `nasm -f bin`.
; CPU target: plain qemu64 (SSE2 only; no VEX).  No loops, no stack use.
; Relies on: rax = 0 and xmm0 = 0 at entry (registers are reset before every call), esi = own energy.
; Every access indexed by my energy uses esi (0x67 address-size prefix), not rsi.
;
; Memory: [0] bearing, [1] steps left, [4..7] x | y << 16 of the square this cell last split from;
; [%(e0)d] e0, the energy at the last arming; [%(s0)d + e] slot(e) for e = 0..50 (byte 63 = slot 50, always 0).
; Parameters: K_LONG %(klong)d, K_SHORT %(kshort)d, HOLD_MIN %(hmin)d, T_NOFEED %(tfeed)d, FEED_MIN %(fmin)d,
; FEED_CEIL %(fceil)d, HOLD_FLOOR %(hfloor)d.
;
; Paths (every executed instruction, including taken jumps and ret; arm/refill/walker/feed counts below were
; Unicorn-verified byte-exact against sim/cells_ref.make_doctrine() over 26,000+ cases in Doctrine v1
; (sim/out/doctrine/asm/unicorn-diff.txt) and are unchanged by this revision; the new ring-hold branch (marked
; *) was measured the same way -- direct Unicorn execution of this file's own assembled binary over hand-picked
; boxed views -- since sim/cells_ref.py / cells/check_cells.py's diff_doctrine sweep is updated to match in the
; next work item; see the implementation summary's Remaining Risks):
;   armed bite 2 (unchanged); first bite (arm, arm_tbl) 17 (unchanged); gate 1 refill/split 15 (unchanged);
;   walker move 38; boxed, tick < %(tfeed)d (the common early-game no-op): 21; boxed, tick >= %(tfeed)d and no
;   orthogonal friend (the common late-game no-op, section 4): 26 -- both unchanged, well under Cap B's
;   unconditional 56/80.  * Friend adjacent, ring-enemy gate checked but empty on every ring square (falls
;   through to feed): 34 (+4 more to the `rest` exit if also too weak to feed, i.e. 38).  * Enemy on a
;   friend's ring and that friend's energy >= HOLD_FLOOR: hold emitted (`ACT_EAT + d`) at 43 (UP, the
;   earliest-checked direction, nearest ring square) up to 57 (confirmed with all four directions friended
;   and the match on LEFT, the last-checked); no lift/ring/cap_tbl machinery (OQ-3).  Ring enemy present but
;   below HOLD_FLOOR on every matching friend (rare): up to 66 before falling to feed/rest.  The unrolled
;   poorest-friend search (paid only when no hold fired, a friend is adjacent and my own energy is at least
;   %(fmin)d) and the walker/settled/rotate paths run longer, bounded well under INSN_BUDGET.
"""

CODE = """\
start:
	or		al, [esi + CELLMEM_BASE + %(s0)d]	; rax = 0 at entry: al = slot(my energy)
	jnz		EXIT_ADDR			; armed bite: 2 instructions
	movzx		ecx, byte [abs CELLMEM_BASE + %(e0)d]	; e0 of the last arming
	movdqu		[rcx + CELLMEM_BASE + 9], xmm0	; zero slots e0 - 4 .. e0 + 11 (xmm0 = 0 at entry)
	movdqu		xmm0, [rdi + VIEW_CELLS + VIEW_UP]	; view idx 7..22
	pcmpeqb		xmm0, [kEnemy]
	pmovmskb	ecx, xmm0			; bits 0 UP, 4 LEFT, 6 RIGHT, 10 DOWN
	or		al, [abs bite_tbl + rcx]	; al = eat action, ZF = no enemy
	jnz		arm				; bite, and arm the slots for the next ticks

slow:						; 9 instructions so far
	movdqu		xmm1, [rdi + VIEW_CELLS + 6]	; view idx 6..21
	pcmpeqb		xmm1, [kRefill]			; empty neighbours, enemies beside/beyond them
	pmovmskb	ecx, xmm1			; mask 0..%(nrefill)d
	mov		al, [abs act_tbl + rcx]		; split to take (0 = no empty neighbour)
	cmp		sil, [abs thr_tbl + rcx]	; energy it needs (12 refill, 16 other, 255 boxed)
	jae		EXIT_ADDR			; refill / split: 15 instructions
	test		al, al
	jz		boxed				; 17 instructions so far
	movdqu		xmm1, [rdi + VIEW_CELLS]	; diagonal enemy stop (view idx 6, 8, 16, 18)
	movdqu		xmm2, [rdi + VIEW_CELLS + 9]
	pcmpeqb		xmm1, [kNearLo]
	pcmpeqb		xmm2, [kNearHi]
	por		xmm1, xmm2
	pmovmskb	r8d, xmm1
	test		r8d, r8d
	jnz		threat				; 26 instructions so far
	mov		ecx, [rdi + VIEW_X]		; x | y << 16
	cmp		byte [abs CELLMEM_BASE + 1], 0
	je		settled				; entry at 29
	cmp		ecx, [abs CELLMEM_BASE + 4]
	je		settled				; entry at 31: on the square I split from, not a walker
	movzx		r9d, byte [abs CELLMEM_BASE + 0]
	and		r9d, 3
	movzx		r10d, byte [abs dir_idx + r9]
	cmp		byte [rdi + VIEW_CELLS + r10], CELL_EMPTY
	jne		walk_end			; 36
	dec		byte [abs CELLMEM_BASE + 1]
	lea		eax, [r9 + ACT_MOVE]
	ret					; walker move: 39
walk_end:
	mov		byte [abs CELLMEM_BASE + 1], 0	; entry at 37
settled:
	cmp		esi, 5
	jb		rest
	movzx		r9d, byte [abs CELLMEM_BASE + 0]
	and		r9d, 3
	cmp		ecx, [abs CELLMEM_BASE + 4]
	je		rotate
	movzx		r10d, byte [abs dir_idx + r9]
	cmp		byte [rdi + VIEW_CELLS + r10], CELL_EMPTY
	je		emit_long			; first child, forward
rotate:
	inc		r9d				; next square clockwise
	and		r9d, 3
	movzx		r10d, byte [abs dir_idx + r9]
	cmp		byte [rdi + VIEW_CELLS + r10], CELL_EMPTY
	je		emit
	inc		r9d
	and		r9d, 3
	movzx		r10d, byte [abs dir_idx + r9]
	cmp		byte [rdi + VIEW_CELLS + r10], CELL_EMPTY
	je		emit
	inc		r9d
	and		r9d, 3
	movzx		r10d, byte [abs dir_idx + r9]
	cmp		byte [rdi + VIEW_CELLS + r10], CELL_EMPTY
	je		emit
	inc		r9d				; the fourth square is the empty one
	and		r9d, 3
emit:
	movzx		r11d, byte [rdi + VIEW_RAND]	; a minority (1/4) of later children also scout long (OQ-1)
	and		r11d, 3
	jnz		emit_short
	jmp		emit_long
emit_short:
	mov		byte [abs CELLMEM_BASE + 1], %(kshort)d
	jmp		emit_store
emit_long:
	mov		byte [abs CELLMEM_BASE + 1], %(klong)d
emit_store:
	mov		[abs CELLMEM_BASE + 0], r9b
	mov		[abs CELLMEM_BASE + 4], ecx
	lea		eax, [r9 + ACT_SPLIT]
	ret
threat:
	mov		byte [abs CELLMEM_BASE + 1], 0	; a walker stops here
	cmp		esi, %(hmin)d
	jae		EXIT_ADDR			; hold = split: gate 1's action, e >= %(hmin)d splits at once: 23
rest:
	mov		al, ACT_REST
	ret					; 25 from threat
arm:
	mov		[abs CELLMEM_BASE + %(e0)d], sil	; e0
	jmp		[abs arm_tbl - ACT_EAT * 8 + rax * 8]	; rax = ACT_EAT + d: one stub per direction (FF 24 C5)
"""

STUB = """\
arm_%(name)s:
	movzx		edx, byte [rdi + %(off)d]		; te: the target's energy
	movzx		edx, byte [abs k16_tbl + rdx]	; k * 16 (te 0..255)
	movdqu		xmm1, [abs pat1_tbl + %(row)d + rdx]	; row (d, k)
	movdqu		[esi + CELLMEM_BASE + 9], xmm1	; slots e0 - 4 .. e0 + 11 (bytes past 63: scratch)
	mov		byte [abs CELLMEM_BASE + 63], 0	; slot 50 never armed
	ret					; first bite: 17
"""

BOXED = """\
boxed:
	cmp		dword [rdi + VIEW_TICK], %(tfeed)d
	jb		rest				; before the gate: no feed logic reached at all: 21
	movdqu		xmm1, [rdi + VIEW_CELLS + VIEW_UP]	; view idx 7..22: any orthogonal friend at all?
	pcmpeqb		xmm1, [kFriendOrtho]
	pmovmskb	edx, xmm1
	test		edx, edx
	jz		rest				; no friend adjacent: cheap exit: 26
	movdqu		xmm2, [rdi + VIEW_CELLS]		; idx 0..15: outer-ring squares (REQ-001 defensive hold)
	movdqu		xmm3, [rdi + VIEW_CELLS + 9]		; idx 9..24
	pcmpeqb		xmm2, [kHoldRingLo]
	pcmpeqb		xmm3, [kHoldRingHi]
	pmovmskb	ecx, xmm2
	pmovmskb	r9d, xmm3
	mov		r10d, ecx
	or		r10d, r9d
	test		r10d, r10d
	jz		feed				; no enemy on any orthogonal friend's ring: 34, straight to feed
%(holdblock)s
feed:
	cmp		esi, %(fmin)d
	jb		rest				; friend(s), no hold fired, but I am too weak to feed
	mov		r8d, 255			; poorest friend energy so far
	mov		eax, ACT_REST
%(feedblock)s
	cmp		r8d, %(fceil)d
	ja		rest				; no friend below the ceiling (255, or too full)
	ret					; al = ACT_FEED + direction
"""

HOLD_DIR_BOTH = """\
	test		edx, 0x%(fbit)03x				; %(uname)s friend?
	jz		.n_h%(name)s
	test		ecx, 0x%(lo)03x				; enemy on %(uname)s's ring (low window)
	jnz		.h_%(name)s
	test		r9d, 0x%(hi)03x				; enemy on %(uname)s's ring (high window)
	jz		.n_h%(name)s
.h_%(name)s:
	movzx		r11d, byte [rdi + %(eidx)d]		; that friend's energy
	cmp		r11d, %(hfloor)d
	jb		.n_h%(name)s
	mov		al, ACT_EAT + DIR_%(uname)s
	ret					; enemy-gated hold
.n_h%(name)s:"""

HOLD_DIR_ONE = """\
	test		edx, 0x%(fbit)03x				; %(uname)s friend?
	jz		.n_h%(name)s
	test		%(reg)s, 0x%(mask)03x				; enemy on %(uname)s's ring
	jz		.n_h%(name)s
	movzx		r11d, byte [rdi + %(eidx)d]		; that friend's energy
	cmp		r11d, %(hfloor)d
	jb		.n_h%(name)s
	mov		al, ACT_EAT + DIR_%(uname)s
	ret					; enemy-gated hold
.n_h%(name)s:"""

FEED_DIR = """\
	cmp		byte [rdi + VIEW_CELLS + %(idx)d], CELL_FRIEND	; %(uname)s
	jne		.n_%(name)s
	movzx		ecx, byte [rdi + %(eidx)d]
	cmp		ecx, r8d
	jae		.n_%(name)s
	mov		r8d, ecx
	mov		al, ACT_FEED + DIR_%(uname)s
.n_%(name)s:"""


def generate():
    p = {'e0': MEM_E0, 's0': SLOT0, 'klong': K_LONG, 'kshort': K_SHORT, 'hmin': HOLD_MIN, 'tfeed': T_NOFEED,
         'fmin': FEED_MIN, 'fceil': FEED_CEIL, 'hfloor': HOLD_FLOOR, 'nrefill': S.N_REFILL - 1}
    fb = '\n'.join(FEED_DIR % {'idx': IDX[d], 'eidx': ENERGY_OFF[d], 'name': DIRN[d], 'uname': DIRN[d].upper()}
                   for d in range(4))
    p['feedblock'] = fb
    hb_lines = []
    for d in range(4):
        name = DIRN[d]
        lo, hi = _ring_masks(name)
        hp = {'name': name, 'uname': name.upper(), 'fbit': FRIEND_BIT[name], 'eidx': ENERGY_OFF[d],
              'hfloor': HOLD_FLOOR}
        if lo and hi:
            hb_lines.append(HOLD_DIR_BOTH % dict(hp, lo=lo, hi=hi))
        elif lo:
            hb_lines.append(HOLD_DIR_ONE % dict(hp, reg='ecx', mask=lo))
        else:
            hb_lines.append(HOLD_DIR_ONE % dict(hp, reg='r9d', mask=hi))
    p['holdblock'] = '\n'.join(hb_lines)
    out = [HEADER % p, CODE % p]
    for n in DIRN:
        d = DIRN.index(n)
        out.append(STUB % {'name': n, 'off': ENERGY_OFF[d], 'row': d * (M.K_MAX + 1) * 16})
    out.append(BOXED % p)
    out.append('\n; ---- constants (legacy-SSE memory operands must be 16-byte aligned)\n\talign 16')
    out.append('kEnemy:\tdb %s\t; 2 at UP / LEFT / RIGHT / DOWN lanes (window idx 7..22)'
               % G.lanes16(0xFF, l0=2, l4=2, l6=2, l10=2))
    kref = {'l%d' % (i - S.WIN): 0 for i in S.EMPTY_IDX.values()}
    kref.update({'l%d' % (i - S.WIN): 2 for i in S.ENEMY_IDX})
    out.append('kRefill:\tdb %s\t; window idx 6..21: 0 at neighbours, 2 at 6/8/10/14/16/18' % G.lanes16(0xFF, **kref))
    out.append('kNearLo:\tdb %s\t; idx 0..15: 2 at 6 and 8' % G.lanes16(0xFF, l6=2, l8=2))
    out.append('kNearHi:\tdb %s\t; idx 9..24: 2 at 16 and 18' % G.lanes16(0xFF, l7=2, l9=2))
    out.append('kFriendOrtho:\tdb %s\t; window idx 7..22: 1 (CELL_FRIEND) at UP / LEFT / RIGHT / DOWN lanes'
               % G.lanes16(0xFF, l0=1, l4=1, l6=1, l10=1))
    ring_lo = {sq for d in DIRN for sq in HOLD_RING[d] if sq <= 15}
    ring_hi = {sq for d in DIRN for sq in HOLD_RING[d] if sq >= 9}
    out.append('kHoldRingLo:\tdb %s\t; idx 0..15: 2 at %s (REQ-001 ring-enemy gate)'
               % (G.lanes16(0xFF, **{'l%d' % sq: 2 for sq in ring_lo}), ', '.join('%d' % sq for sq in sorted(ring_lo))))
    out.append('kHoldRingHi:\tdb %s\t; idx 9..24: 2 at %s'
               % (G.lanes16(0xFF, **{'l%d' % (sq - 9): 2 for sq in ring_hi}), ', '.join('%d' % sq for sq in sorted(ring_hi))))
    out.append('dir_idx:\tdb %s\t; view index of the neighbour UP, RIGHT, DOWN, LEFT' % ', '.join('%d' % i for i in IDX))
    out.append('arm_tbl:\t\t\t; jump target per direction (rax = ACT_EAT + d)')
    out.append('\tdq arm_up, arm_right, arm_down, arm_left')
    out.append('')
    out.append('k16_tbl:\t\t\t; pattern row offset k * 16 by te (te 0..255)')
    for _ in range(4):
        out.append('\tdb ' + ','.join('%d' % (M.k_of(te) * 16) for te in range(256)))
    out.append('pat1_tbl:\t\t\t; 16-byte rows (d, k): slots e0 - 4 .. e0 + 11')
    for d in range(4):
        for k in range(M.K_MAX + 1):
            out.append('\tdb %s\t; d %d, k %d' % (', '.join('0x%02x' % x for x in M.pattern_row(d, k)), d, k))
    out.append('')
    out.append('; ---- bite_tbl: %d bytes, index = adjacent-enemy mask; 0 = no enemy' % G.N_MASKS)
    out.append('bite_tbl:')
    out += G.emit_runs({m: '0x%02x' % a for m, a in C.bite_table().items()}, '0x00', 'db')
    out.append('bite_tbl_end:')
    out.append('')
    act, thr = S.refill_tables()
    out.append('; ---- act_tbl: %d bytes, index = gate-1 mask; split action, 0 = boxed' % S.N_REFILL)
    out.append('act_tbl:')
    out += S.emit_table(act, S.N_REFILL, 0)
    out.append('act_tbl_end:')
    out.append('')
    out.append('; ---- thr_tbl: %d bytes, index = gate-1 mask; energy needed (255 = boxed)' % S.N_REFILL)
    out.append('thr_tbl:')
    out += S.emit_table(thr, S.N_REFILL, 255)
    out.append('thr_tbl_end:')
    return '\n'.join(out) + '\n'


if __name__ == '__main__':
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'doctrine.asm')
    src = generate()
    with open(out, 'w', newline='\n') as f:
        f.write(src)
    print('wrote %s (%d bytes source)' % (out, len(src.encode())))
