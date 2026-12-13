"""The refill cells' body: bite, gate 1, the prey hold and the boxed feed, shared by Scourge, Complacency, Schism, Bane
and the cells built on them.  Each cell adds its own header (and Complacency, Schism, Bane their own edits) to
body(...), called with that cell's numbers.

  1. Bite: Covetous's F5 (5 instructions in every direction, no memory; rax = 0 at entry).
  2. Gate 1 (lib_refill), right after the F5 miss: act_tbl[mask] is the split to take, thr_tbl[mask] the energy it
     needs, and `cmp sil, [thr_tbl+rcx]` / `jae EXIT_ADDR` takes it (11 instructions).
  3. Below gate 1: split_min <= e < threat_min with an empty neighbour splits only if no enemy is anywhere in the 5x5
     or from tick late_tick on; otherwise rest.
  4. Boxed cells (no empty neighbour; act_tbl = 0) with e >= feed_d feed the poorest friend neighbour if it is
     <= e - feed_margin (capped donors e >= feed_min: if it is <= feed_tmax).
No memory use.  check_cells.py diffs each assembled cell against its sim/cells_ref policy in Unicorn.

edge_feed() is Schism's boxed rule (designs.md 11.1), used by Schism and Bane: no enemy in the 5x5, no empty
neighbour, energy >= feed_min: feed the first friend of UP, RIGHT, DOWN, LEFT that has an empty neighbour; else the
body's boxed path.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import lib_asm as A  # noqa: E402
import lib_refill as R  # noqa: E402

CODE = """\

start:
	movdqu		xmm0, [rdi + VIEW_CELLS + VIEW_UP]	; view idx 7..22
	pcmpeqb		xmm0, [kEnemy]
	pmovmskb	ecx, xmm0			; bits 0 UP, 4 LEFT, 6 RIGHT, 10 DOWN
	or		al, [abs bite_tbl + rcx]	; rax = 0 at entry: al = eat action, ZF = no enemy
	jnz		EXIT_ADDR			; bite: leave through the return address

slow:						; 5 instructions so far
	movdqu		xmm1, [rdi + VIEW_CELLS + %(win)d]	; view idx %(win)d..%(winend)d
	pcmpeqb		xmm1, [kRefill]			; empty neighbours, enemies beside/beyond them
	pmovmskb	ecx, xmm1			; mask 0..%(nmax)d
	mov		al, [abs act_tbl + rcx]		; split to take (0 = no empty neighbour)
	cmp		sil, [abs thr_tbl + rcx]	; energy it needs (%(rmin)d refill, %(tmin)d other, 255 boxed)
	jae		EXIT_ADDR			; refill / split: 11 instructions
	test		al, al
	jz		boxed
	cmp		esi, %(smin)d
	jb		rest
	movdqu		xmm1, [rdi + VIEW_CELLS]	; view idx 0..15
	movdqu		xmm2, [rdi + VIEW_CELLS + 9]	; view idx 9..24
	pcmpeqb		xmm1, [kTwoLo]			; lane 12 (self) never matches
	pcmpeqb		xmm2, [kTwoHi]			; lane 3 (self) never matches
	por		xmm1, xmm2
	pmovmskb	edx, xmm1
	test		edx, edx
	jnz		threat
	ret					; split: no enemy in the 5x5
threat:
	cmp		dword [rdi + VIEW_TICK], %(late)d
	jae		EXIT_ADDR			; late: split anyway
rest:
	mov		al, ACT_REST
	ret
boxed:
	cmp		esi, %(fd)d
	jb		rest
	lea		r9d, [rsi - %(fm)d]		; limit: poorest friend <= e - %(fm)d ...
	mov		r10d, %(tmax)d
	cmp		esi, %(fmin)d
	cmovae		r9d, r10d			; ... or <= %(tmax)d for a capped donor
	mov		r8d, 255			; poorest friend energy so far
	mov		eax, ACT_REST
%(feedblock)s
	cmp		r8d, r9d
	ja		rest				; no friend (255), or the poorest is above the limit
	ret					; al = ACT_FEED + direction

; ---- constants (legacy-SSE memory operands must be 16-byte aligned)
	align 16
kEnemy:	db %(kenemy)s	; 2 at UP/LEFT/RIGHT/DOWN lanes (window idx 7..22)
kRefill:	db %(krefill)s	; window idx %(win)d..%(winend)d: 0 at neighbours, 2 at 6/8/10/14/16/18
kTwoLo:	db %(ktwolo)s	; idx 0..15, self (lane 12) excluded
kTwoHi:	db %(ktwohi)s	; idx 9..24, self (lane 3) excluded

; ---- bite_tbl: %(nb)d bytes, index = adjacent-enemy mask; 0 = no enemy (falls to slow)
bite_tbl:
"""


def body(split_min, threat_min, late_tick, refill_min, feed_d, feed_margin, feed_min, feed_tmax):
    """The code and tables from `start:` on (starts with a newline), for these numbers."""
    p = {'smin': split_min, 'tmin': threat_min, 'late': late_tick, 'nb': A.N_MASKS,
         'rmin': refill_min, 'fd': feed_d, 'fm': feed_margin, 'fmin': feed_min, 'tmax': feed_tmax,
         'feedblock': A.feed_block(), 'win': R.WIN, 'winend': R.WIN + 15, 'nmax': R.N_REFILL - 1,
         'kenemy': A.K_ENEMY, 'krefill': R.K_REFILL, 'ktwolo': A.K_TWO_LO, 'ktwohi': A.K_TWO_HI}
    act, thr = R.refill_tables(refill_min, threat_min)
    lines = [CODE % p]
    lines += A.emit_runs({m: '0x%02x' % a for m, a in A.bite_table().items()}, '0x00', 'db')
    lines.append('bite_tbl_end:')
    lines.append('')
    lines.append('; ---- act_tbl: %d bytes, index = gate-1 mask; split action, 0 = boxed (unreachable entries 0)'
                 % R.N_REFILL)
    lines.append('act_tbl:')
    lines += A.emit_table(act, R.N_REFILL, A.ACT_NOP)
    lines.append('act_tbl_end:')
    lines.append('')
    lines.append('; ---- thr_tbl: %d bytes, index = gate-1 mask; energy needed (unreachable entries 255)' % R.N_REFILL)
    lines.append('thr_tbl:')
    lines += A.emit_table(thr, R.N_REFILL, 255)
    lines.append('thr_tbl_end:')
    return '\n'.join(lines) + '\n'


# ---- the edge feed (Schism's boxed rule)
# bit (view index - 6) of the empty mask of view 6..21; 2 and 22 are outside that load and are read on their own
RING = (('up', 7, 'UP', 0x0005, 2), ('right', 13, 'RIGHT', 0x1104, None),
        ('down', 17, 'DOWN', 0x1400, 22), ('left', 11, 'LEFT', 0x0411, None))
CONST_MARK = '\n; ---- constants'


def boxed_from(feed_d):
    """The body's boxed-path entry, which edge_feed() replaces."""
    return 'boxed:\n\tcmp\t\tesi, %d\n\tjb\t\trest\n' % feed_d


def boxed_code(feed_min, feed_d):
    s = ['boxed:', '\tcmp\t\tesi, %d' % feed_min, '\tjb\t\trest',
         '\tmovdqu\t\txmm1, [rdi + VIEW_CELLS]\t; view idx 0..15',
         '\tmovdqu\t\txmm2, [rdi + VIEW_CELLS + 9]\t; view idx 9..24',
         '\tpcmpeqb\t\txmm1, [kTwoLo]', '\tpcmpeqb\t\txmm2, [kTwoHi]', '\tpor\t\txmm1, xmm2',
         '\tpmovmskb\tedx, xmm1', '\ttest\t\tedx, edx', '\tjnz\t\tfallback\t\t\t; enemy in the 5x5',
         '\tmovdqu\t\txmm1, [rdi + VIEW_CELLS + 6]\t; view idx 6..21',
         '\tpcmpeqb\t\txmm1, [kZero]', '\tpmovmskb\tedx, xmm1\t\t\t; bit (idx - 6): empty']
    for name, i, _, mask, far in RING:
        s += ['\tcmp\t\tbyte [rdi + VIEW_CELLS + %d], CELL_FRIEND' % i, '\tjne\t\t.s_%s' % name,
              '\ttest\t\tedx, 0x%04x' % mask, '\tjnz\t\tfeed_%s' % name]
        if far is not None:
            s += ['\tcmp\t\tbyte [rdi + VIEW_CELLS + %d], CELL_EMPTY' % far, '\tje\t\tfeed_%s' % name]
        s += ['.s_%s:' % name]
    s += ['fallback:', '\tcmp\t\tesi, %d' % feed_d, '\tjb\t\trest', '']
    return '\n'.join(s)


def feed_code():
    s = ['']
    for name, _, d, _, _ in RING:
        s += ['feed_%s:' % name, '\tmov\t\tal, ACT_FEED + DIR_%s' % d, '\tret']
    return '\n'.join(s) + '\n'


def edge_feed(code, feed_min, feed_d, two_lines=''):
    """code (a body, possibly edited) with the edge feed on its boxed path and the kZero constant; two_lines puts
    kTwoLo/kTwoHi back for a body that dropped them (Complacency's never-hold form)."""
    frm = boxed_from(feed_d)
    assert code.count(frm) == 1 and code.count(CONST_MARK) == 1
    code = code.replace(frm, boxed_code(feed_min, feed_d))
    code = code.replace(CONST_MARK, feed_code() + CONST_MARK)
    k = code.index('kRefill:')
    k = code.index('\n', k) + 1
    return code[:k] + two_lines + 'kZero:\ttimes 16 db 0\n' + code[k:]
