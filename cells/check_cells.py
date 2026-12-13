"""Assemble our cells exactly like the server and check them; optionally diff Sprint against the
Python reference in Unicorn.  The check runs in three stages, and only the middle one needs NASM:

    cells/check.sh [--only NAME,...]      # all three stages, from the repo root (NASM runs in Docker)

    uv run python cells/check_cells.py emit  [--only ...]   # 1. write cells/build/<unit>.full.asm + manifest.txt
    sh cells/assemble.sh cells/build                         # 2. NASM only: .bin/.lst/.map/.err/.status per unit
    uv run python cells/check_cells.py check [--only ...]   # 3. static checks (+ Unicorn diffs) on the outputs

(Unicorn: declared in `pyproject.toml`, run via `uv run`; see README.md.)  The shelved VEX cells
(EXPECTED_FAIL: woe, conceit, endemic) are reported as expected failures; the exit code is 0 when only they fail.

A unit is one input to NASM.  For each cells/*.asm and cells/calib/*.asm the emit stage writes
    bits 64 / org 0x00100000 / default rel / <docs/cellhack.inc> / <the source> / [map symbols <unit>.map]
(the map line exists only in this copy) to cells/build/ (git-ignored).  It also writes the units the checks
build from generated variants: the VEX self-test, the Dysphoria planted mutants, and the Dogma ablation
variants and mutants.  The assemble stage runs `nasm -f bin -l` on every unit in manifest.txt and records the
exit code and the SHA-256 of the input it assembled.  The check stage rebuilds each unit's text in memory and
refuses outputs whose input differs (stale build), so the bytes it checks always belong to the current source.

Checks: source <= 64 KB, binary <= CODE_MAX; the source has no org/bits/section/%include; for sprint:
SSE constants 16-byte aligned, no 0xCC byte inside fight_tbl/split_tbl, every fight_tbl entry points at
one of slow/eat_*/stub, the table jmp is encoded FF 24 C5 disp32 (absolute, no RIP-relative), split_tbl
holds only valid actions.  With Unicorn: every calibration cell's instruction count, and Sprint vs
sim/cells_ref.sprint over all 4^4 adjacent types x energies {0,4,5,15,16,50} x enemy at distance 2
on/off x tick {0,2980}, comparing action and instruction count.  For covetous: SSE constants aligned, bite_tbl
holds only 0 or eat actions (entry 0 = 0), split_tbl only valid actions, the bite exit is `jnz rel32` to EXIT_ADDR,
and a Unicorn diff against sim/cells_ref.covetous that also varies neighbour energies.  For scourge: the same
static checks plus act_tbl (only 0 or split actions, bytes equal to lib_refill.refill_tables() with the cell's
REFILL_MIN and THREAT_MIN) and thr_tbl, the gate-1 exit is `jae rel32` to EXIT_ADDR, and a Unicorn diff against
sim/cells_ref.scourge that also places enemies on the refill window's squares and on the unread squares 2 and 22.
For contagion: Scourge's checks, its bite and gate-1 source lines verbatim (no memory access there), and a Unicorn
diff against sim/cells_ref.contagion that also varies memory state and position and compares memory after the call.
For misfortune: generated source, aligned SSE constants, table bytes, the 0x67 prefix on every esi-indexed operand
(no rsi-indexed memory operand), the build review's path table and a Unicorn diff against
sim/cells_ref.make_misfortune(cap='B', exact=1) with registers and xmm zeroed at entry (outputs in sim/out/misfortune/asm/).
VEX variants (designs.md round 5): woe (of scourge), conceit (of covetous), endemic (of contagion) get their parent's
static checks (without the 16-byte rule: they have no legacy-SSE memory operand, which is checked instead) and the
parent's Unicorn diff against sim/cells_ref.woe / conceit / endemic.  Every cell (not calib/) must use only the
instructions in ALLOWED: Unicorn runs popcnt, SSSE3, SSE4.x and BMI, but the site faults on them, so the emulator
alone would not catch them.  A calibration cell that faults in Unicorn (l_avx2: ymm) is reported, not fatal.
"""

import hashlib
import itertools
import os
import re
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
SRC = os.path.abspath(os.environ['CELLS_SRC']) if os.environ.get('CELLS_SRC') else HERE   # the .asm sources; Buck2 narrows it per target
BUILD = os.environ.get('CELLS_BUILD') or os.path.join(HERE, 'build')       # Buck2 points it at a target's units
REPORTS = os.environ.get('CELLS_REPORTS') or os.path.join(ROOT, 'sim', 'out')   # per-cell asm reports (git-ignored)
INC = os.path.join(ROOT, 'docs', 'cellhack.inc')
sys.path.insert(0, os.path.join(ROOT, 'sim'))
sys.path.insert(0, HERE)

CODE_BASE, CODE_SIZE, CODE_MAX = 0x100000, 0x10000, 0x8000
STACK_BASE, STACK_SIZE = 0x200000, 0x4000
VIEW_BASE, CELLMEM_BASE, EXIT_ADDR = 0x300000, 0x310000, 0x400000
VALID = {0x00, 0x01} | {b + d for b in (0x10, 0x20, 0x30, 0x40) for d in range(4)}

problems: list[tuple[str, str]] = []        # (cell name, message)
CURRENT = ['']       # the cell being checked, for fail()
# Shelved VEX cells: the site runs their VEX compares wrongly (calib-s), so the checker flags them on purpose.
# Their problems are reported as expected failures and do not fail the run.
EXPECTED_FAIL = {'woe', 'conceit', 'endemic'}

# Instructions a cell may use: all run on the site (docs/evidence/site-observations-2026-11-08.md, "VEX" and "calib-f").
# Not allowed there (fault): popcnt, SSSE3 (pshufb), SSE4.1 (ptest), SSE4.2 (crc32), BMI1/2, AVX2 ymm and the VEX
# forms of SSSE3/SSE4.1 ops.  Add a mnemonic here only once it is known to run on the site.
ALLOWED = {'db', 'dw', 'dd', 'dq', 'times', 'align',
           'mov', 'movzx', 'lea', 'or', 'and', 'xor', 'sub', 'add', 'inc', 'dec', 'shl', 'shr', 'cmp', 'test',
           'ja', 'jae', 'jb', 'jbe', 'je', 'jne', 'jz', 'jnz', 'jmp', 'ret', 'cmova', 'cmovae', 'rep', 'stosb',
           'movdqu', 'movdqa', 'pcmpeqb', 'pmovmskb', 'por', 'pxor', 'pand',          # SSE2
           'vpcmpeqb', 'vpmovmskb', 'vpxor'}                                       # AVX-128, site-verified
LEGACY_SSE = {'movdqa', 'pcmpeqb', 'por', 'pxor', 'pand'}   # a memory operand of these must be 16-byte aligned
VEX_OF = {'woe': 'scourge', 'conceit': 'covetous', 'endemic': 'contagion'}


def _code_lines(src):
    for line in src.splitlines():
        code = line.split(';', 1)[0].strip()
        code = re.sub(r'^[.\w]+:\s*', '', code)          # leading label
        if code:
            yield code


def mnemonics(src):
    """The set of mnemonics / directives a source uses (lower case)."""
    return {c.split()[0].lower() for c in _code_lines(src)}


def uses_ymm(src):
    return any(re.search(r'\bymm\d', c, re.I) for c in _code_lines(src))


def legacy_sse_memory(src):
    """Lines with a legacy-SSE memory operand (needs 16-byte alignment); movdqu is exempt."""
    return [c for c in _code_lines(src) if c.split()[0].lower() in LEGACY_SSE and '[' in c]


def vex_dst_not_src1(src):
    """Code lines with a VEX op (v...) whose destination differs from its first source.  On the site (calib-s,
    Sandbox 104136) such an op ignores the first source and uses the old destination, so the form is unreliable."""
    bad = []
    for c in _code_lines(src):
        m = re.match(r'(v\w+)\s+([^,]+),\s*([^,]+),', c, re.I)
        if m and m.group(2).strip().lower() != m.group(3).strip().lower():
            bad.append(c)
    return bad


def check_isa(name, src, vex):
    if vex_dst_not_src1(src):
        fail('%s has VEX ops with destination != first source (site ignores the first source, calib-s): %s'
             % (name, vex_dst_not_src1(src)[:3]))
    bad = mnemonics(src) - ALLOWED
    if bad:
        fail('%s uses instructions not on the site allow-list: %s' % (name, sorted(bad)))
    if uses_ymm(src):
        fail('%s uses ymm registers (AVX2 faults on the site)' % name)
    if vex and legacy_sse_memory(src):
        fail('%s has legacy-SSE memory operands (alignment rule): %s' % (name, legacy_sse_memory(src)[:3]))


def fail(msg):
    problems.append((CURRENT[0], msg))
    print('  FAIL', msg)


HEADER = b'bits 64\norg 0x00100000\ndefault rel\n'
MANIFEST = os.path.join(BUILD, 'manifest.txt')


class NotAssembled(Exception):
    """A unit's NASM outputs are missing or belong to another input: run the emit and assemble stages."""


def full_source(src, unit):
    """The text NASM assembles for one unit: the server's header and include, the source, a symbol map line.
    The docs print `org CODE_BASE` before the constants, but NASM rejects that order ("symbol `CODE_BASE' not
    defined before use"), so the server must use the literal; we do the same."""
    if isinstance(src, str):
        src = src.encode()
    return HEADER + open(INC, 'rb').read() + b'\n' + src + ('\n[map symbols %s.map]\n' % unit).encode()


def unit_path(unit, ext):
    return os.path.join(BUILD, unit + ext)


def load_unit(unit, full):
    """The assemble stage's result for `unit`, whose input must be `full`: (exit code, NASM stderr, blob, syms,
    listing path); blob and syms are None when NASM failed.  Raises NotAssembled on a missing or stale unit."""
    hint = 'run cells/check.sh, or check_cells.py emit + cells/assemble.sh'
    try:
        rc, sha = open(unit_path(unit, '.status')).read().split()
    except (OSError, ValueError):
        raise NotAssembled('%s: not assembled (%s)' % (unit, hint))
    if sha != hashlib.sha256(full).hexdigest():
        raise NotAssembled('%s: assembled from a different input (stale build; %s)' % (unit, hint))
    err = open(unit_path(unit, '.err')).read()
    if int(rc):
        return int(rc), err, None, None, unit_path(unit, '.lst')
    blob = open(unit_path(unit, '.bin'), 'rb').read()
    syms = {}
    for line in open(unit_path(unit, '.map')):
        m = re.match(r'^\s*([0-9A-Fa-f]+)\s+([0-9A-Fa-f]+)\s+(\S+)\s*$', line)
        if m:
            syms[m.group(3)] = int(m.group(1), 16)
    return 0, err, blob, syms, unit_path(unit, '.lst')


def load_variant(src, unit):
    """(blob, syms) of a generated variant, assembled under the name `unit`; RuntimeError(NASM stderr) when it
    does not assemble (for a planted mutant that is a catch)."""
    rc, err, blob, syms, _ = load_unit(unit, full_source(src, unit))
    if rc:
        raise RuntimeError(err)
    return blob, syms


def assemble(src_path):
    """Source checks of one cell, then its assembled outputs: (blob, syms, listing path), or None."""
    name = os.path.splitext(os.path.basename(src_path))[0]
    src = open(src_path, 'rb').read()
    print('%s: source %d bytes' % (os.path.relpath(src_path, ROOT), len(src)))
    if len(src) > 64 * 1024:
        fail('%s source over 64 KB' % name)
    for line in src.decode().splitlines():
        code = line.split(';', 1)[0].strip().lower()
        if re.match(r'^(\[?\s*)(org|bits|section|%include|segment)\b', code):
            fail('%s contains a forbidden directive: %r' % (name, line))
    try:
        rc, err, blob, syms, lst = load_unit(name, full_source(src, name))
    except NotAssembled as ex:
        fail(str(ex))
        return None
    if rc:
        fail('%s: nasm failed:\n%s' % (name, err))
        return None
    if err.strip():
        print('  nasm warnings:', err.strip())
    print('  binary %d bytes' % len(blob))
    if len(blob) > CODE_MAX:
        fail('%s binary over CODE_MAX' % name)
    return blob, syms, lst


def check_sprint(blob, syms, lst):
    off = {k: v - CODE_BASE for k, v in syms.items() if v >= CODE_BASE}
    for k in ('kEnemy', 'kEmpty', 'kTwoLo', 'kTwoHi'):
        if syms[k] % 16:
            fail('%s at 0x%x is not 16-byte aligned' % (k, syms[k]))
    ft, fe, st, se = off['fight_tbl'], off['fight_tbl_end'], off['split_tbl'], off['split_tbl_end']
    if fe - ft != 1106 * 8 or se - st != 1106:
        fail('table sizes %d / %d' % (fe - ft, se - st))
    for a, b, n in ((ft, fe, 'fight_tbl'), (st, se, 'split_tbl')):
        if 0xCC in blob[a:b]:
            fail('0xCC inside %s at +%d' % (n, blob.index(0xCC, a) - a))
    targets = {syms[k] for k in ('slow', 'eat_up', 'eat_right', 'eat_down', 'eat_left', 'stub')}
    ents = struct.unpack('<1106Q', blob[ft:fe])
    bad = [i for i, e in enumerate(ents) if e not in targets]
    if bad:
        fail('fight_tbl entries with bad targets: %s' % bad[:10])
    if ents[0] != syms['slow']:
        fail('fight_tbl[0] is not slow')
    badact = [i for i, b in enumerate(blob[st:se]) if b not in VALID]
    if badact:
        fail('split_tbl invalid actions at %s' % badact[:10])
    jline = [l for l in open(lst) if re.search(r'jmp\s+\[abs fight_tbl', l)]
    if not jline or 'FF24C5' not in jline[0].replace(' ', '').upper():
        fail('table jmp not encoded as FF 24 C5 disp32: %r' % jline)
    else:
        print('  jmp listing:', ' '.join(jline[0].split()[:3]))
    print('  constants at', ', '.join('%s=0x%x' % (k, syms[k]) for k in ('kEnemy', 'kEmpty', 'kTwoLo', 'kTwoHi')))
    print('  fight_tbl 0x%x..0x%x, split_tbl 0x%x..0x%x' % (syms['fight_tbl'], syms['fight_tbl_end'],
                                                          syms['split_tbl'], syms['split_tbl_end']))


class Runner(object):
    def __init__(self, blob):
        import unicorn as U
        import unicorn.x86_const as X
        self.U, self.X = U, X
        uc = U.Uc(U.UC_ARCH_X86, U.UC_MODE_64)
        uc.mem_map(CODE_BASE, CODE_SIZE, U.UC_PROT_READ | U.UC_PROT_EXEC)
        uc.mem_write(CODE_BASE, blob + b'\xcc' * (CODE_SIZE - len(blob)))
        uc.mem_map(STACK_BASE, STACK_SIZE, U.UC_PROT_READ | U.UC_PROT_WRITE)
        uc.mem_map(VIEW_BASE, 0x1000, U.UC_PROT_READ)
        uc.mem_map(CELLMEM_BASE, 0x1000, U.UC_PROT_READ | U.UC_PROT_WRITE)
        uc.mem_map(EXIT_ADDR, 0x1000, U.UC_PROT_READ | U.UC_PROT_EXEC)
        try:
            uc.reg_write(X.UC_X86_REG_CR4, uc.reg_read(X.UC_X86_REG_CR4) | 0x600)   # OSFXSR, OSXMMEXCPT
        except Exception:
            pass
        self.n = 0
        import vex_emu
        xmm = [getattr(X, 'UC_X86_REG_XMM%d' % i) for i in range(16)]
        gpr = {g: getattr(X, 'UC_X86_REG_' + g.upper()) for g in vex_emu.GPR}

        def hook(uc_, addr, size, ud):
            self.n += 1
            # Unicorn ignores VEX.vvvv (runs vpcmpeqb as the 2-operand legacy form): emulate VEX ops here
            ins = vex_emu.decode(bytes(uc_.mem_read(addr, 15)))
            if ins is not None:
                nxt = vex_emu.execute(
                    ins, addr, lambda n: uc_.reg_read(xmm[n]).to_bytes(16, 'little'),
                    lambda n, v: uc_.reg_write(xmm[n], int.from_bytes(v, 'little')),
                    lambda g: uc_.reg_read(gpr[g]), lambda a: bytes(uc_.mem_read(a, 16)))
                uc_.reg_write(X.UC_X86_REG_RIP, nxt)
        uc.hook_add(U.UC_HOOK_CODE, hook, begin=CODE_BASE, end=CODE_BASE + CODE_SIZE - 1)
        self.uc = uc

    def call(self, view_bytes, energy, rax=0, mem=None, reset_all=False):
        """reset_all: also zero rbp, r9..r15 and xmm0..xmm15, as the site does (calib-q / calib-r)."""
        uc, X = self.uc, self.X
        uc.mem_write(VIEW_BASE, view_bytes.ljust(0x1000, b'\0'))
        if mem is not None:
            uc.mem_write(CELLMEM_BASE, bytes(mem))
        uc.mem_write(STACK_BASE, b'\0' * STACK_SIZE)
        uc.mem_write(STACK_BASE + STACK_SIZE - 8, struct.pack('<Q', EXIT_ADDR))
        uc.mem_write(CELLMEM_BASE + 64, b'\0' * (0x1000 - 64))
        for r in (X.UC_X86_REG_RAX, X.UC_X86_REG_RBX, X.UC_X86_REG_RCX, X.UC_X86_REG_R8):
            uc.reg_write(r, 0)
        if reset_all:
            for g in ('RBP', 'R9', 'R10', 'R11', 'R12', 'R13', 'R14', 'R15'):
                uc.reg_write(getattr(X, 'UC_X86_REG_' + g), 0)
            for i in range(16):
                uc.reg_write(getattr(X, 'UC_X86_REG_XMM%d' % i), 0)
        uc.reg_write(X.UC_X86_REG_RAX, rax)
        uc.reg_write(X.UC_X86_REG_RDI, VIEW_BASE)
        uc.reg_write(X.UC_X86_REG_RSI, energy)
        uc.reg_write(X.UC_X86_REG_RDX, CELLMEM_BASE)
        uc.reg_write(X.UC_X86_REG_RSP, STACK_BASE + STACK_SIZE - 8)
        self.n = 0
        uc.emu_start(CODE_BASE, EXIT_ADDR, count=2000)
        if uc.reg_read(X.UC_X86_REG_RIP) != EXIT_ADDR:
            raise RuntimeError('did not return (rip 0x%x)' % uc.reg_read(X.UC_X86_REG_RIP))
        return uc.reg_read(X.UC_X86_REG_RAX) & 0xFF, self.n


def view_bytes(tick, energy, cells, energies=None, xywh=None, rand=0):
    b = bytearray(128)
    struct.pack_into('<I', b, 0, tick)
    b[4] = energy
    b[6] = rand & 0xFF
    if xywh is not None:
        struct.pack_into('<4H', b, 8, *xywh)
    b[32:57] = bytes(cells)
    if energies is not None:
        b[64:89] = bytes(energies)
    return bytes(b)


class V(object):
    pass


def diff_sprint(blob):
    import cells_ref
    r = Runner(blob)
    adj = (7, 13, 17, 11)               # UP RIGHT DOWN LEFT
    n = mism = 0
    for types in itertools.product(range(4), repeat=4):
        for energy in (0, 4, 5, 15, 16, 50):
            for far in (None, 0, 2, 14, 24):  # far enemy on/off (several distance-2 squares)
                for tick in (0, 2980):
                    cells = [0] * 25
                    cells[12] = 1
                    for i, t in zip(adj, types):
                        cells[i] = t
                    if far is not None:
                        cells[far] = 2
                    v = V()
                    v.cells, v.energy, v.tick = cells, energy, tick
                    want = cells_ref.sprint(v, bytearray(64))[:2]
                    got = r.call(view_bytes(tick, energy, cells), energy)
                    n += 1
                    if got != want:
                        mism += 1
                        if mism <= 10:
                            fail('sprint diff types=%s e=%d far=%s tick=%d: asm %s ref %s'
                                 % (types, energy, far, tick, got, want))
    print('  unicorn diff: %d cases, %d mismatches' % (n, mism))


def check_covetous(blob, syms, lst, vex=False):
    off = {k: v - CODE_BASE for k, v in syms.items() if v >= CODE_BASE}
    for k in ('kEnemy', 'kEmpty', 'kTwoLo', 'kTwoHi'):
        if syms[k] % 16 and not vex:
            fail('covetous %s at 0x%x is not 16-byte aligned' % (k, syms[k]))
    bt, be, st, se = off['bite_tbl'], off['bite_tbl_end'], off['split_tbl'], off['split_tbl_end']
    if be - bt != 1106 or se - st != 1106:
        fail('covetous table sizes %d / %d' % (be - bt, se - st))
    if blob[bt] != 0:
        fail('covetous bite_tbl[0] is not 0')
    bad = [i for i, b in enumerate(blob[bt:be]) if b != 0 and not 0x30 <= b <= 0x33]
    if bad:
        fail('covetous bite_tbl entries neither 0 nor an eat: %s' % bad[:10])
    badact = [i for i, b in enumerate(blob[st:se]) if b not in VALID]
    if badact:
        fail('covetous split_tbl invalid actions at %s' % badact[:10])
    # bite exit: the 6 bytes before `slow` must be jnz rel32 (0F 85) whose target is EXIT_ADDR
    j = off['slow'] - 6
    code = blob[j:j + 6]
    ok = code[:2] == b'\x0f\x85' and CODE_BASE + j + 6 + struct.unpack('<i', code[2:6])[0] == EXIT_ADDR
    if not ok:
        fail('covetous: bite exit is not `jnz rel32` to EXIT_ADDR: %s' % code.hex())
    else:
        print('  bite exit: %s at 0x%x -> 0x%x' % (code.hex(' '), CODE_BASE + j, EXIT_ADDR))
    print('  constants at', ', '.join('%s=0x%x' % (k, syms[k]) for k in ('kEnemy', 'kEmpty', 'kTwoLo', 'kTwoHi')))


def diff_covetous(blob, ref='covetous'):
    """Covetous (or Conceit) vs sim/cells_ref.<ref>: all 4^4 adjacent types x energies x far enemy x tick x
    friend-energy patterns (equal, one poorer, ties, rich)."""
    import cells_ref
    r = Runner(blob)
    adj = (7, 13, 17, 11)               # UP RIGHT DOWN LEFT
    pats = ((20, 20, 20, 20), (20, 5, 9, 5), (50, 40, 1, 0), (47, 46, 48, 50), (47, 47, 47, 47), (46, 50, 46, 9))
    n = mism = 0
    for types in itertools.product(range(4), repeat=4):
        for energy in (0, 4, 5, 15, 16, 46, 47, 50):
            for far in (None, 0, 14, 24):
                for tick in (0, 2980):
                    for pat in pats:
                        cells = [0] * 25
                        cells[12] = 1
                        ens = [0] * 25
                        ens[12] = energy
                        for i, t, pe in zip(adj, types, pat):
                            cells[i] = t
                            if t in (1, 2):
                                ens[i] = pe
                        if far is not None:
                            cells[far] = 2
                            ens[far] = 9
                        v = V()
                        v.cells, v.energy, v.tick, v.energies = cells, energy, tick, ens
                        want = getattr(cells_ref, ref)(v, bytearray(64))[:2]
                        got = r.call(view_bytes(tick, energy, cells, ens), energy)
                        n += 1
                        if got != want:
                            mism += 1
                            if mism <= 10:
                                fail(ref + ' diff types=%s e=%d far=%s tick=%d pat=%s: asm %s ref %s'
                                     % (types, energy, far, tick, pat, got, want))
    print('  unicorn diff: %d cases, %d mismatches' % (n, mism))


def check_scourge(blob, syms, lst, gen, vex=False):
    """Static checks of a refill cell; gen is the generator module holding its REFILL_MIN and THREAT_MIN."""
    import lib_refill
    off = {k: v - CODE_BASE for k, v in syms.items() if v >= CODE_BASE}
    consts = [k for k in ('kEnemy', 'kRefill', 'kTwoLo', 'kTwoHi') if k in syms]   # Complacency (never hold): no kTwo*
    if 'kEnemy' not in syms or 'kRefill' not in syms:
        fail('scourge-type cell lacks kEnemy / kRefill')
    for k in consts:
        if syms[k] % 16 and not vex:
            fail('scourge %s at 0x%x is not 16-byte aligned' % (k, syms[k]))
    n = lib_refill.N_REFILL
    bt, be = off['bite_tbl'], off['bite_tbl_end']
    at, ae, tt, te = off['act_tbl'], off['act_tbl_end'], off['thr_tbl'], off['thr_tbl_end']
    nbite = 1106
    if vex:                             # Woe / Endemic: bite mask of window 6, Covetous's table shifted one lane
        import gen_woe
        nbite = gen_woe.N_BITE
        want = gen_woe.bite_table()
        if any(blob[bt + m] != want.get(m, 0) for m in range(nbite)):
            fail('vex bite_tbl bytes differ from gen_woe.bite_table()')
    if be - bt != nbite or ae - at != n or te - tt != n:
        fail('scourge table sizes %d / %d / %d' % (be - bt, ae - at, te - tt))
    if blob[bt] != 0:
        fail('scourge bite_tbl[0] is not 0')
    bad = [i for i, b in enumerate(blob[bt:be]) if b != 0 and not 0x30 <= b <= 0x33]
    if bad:
        fail('scourge bite_tbl entries neither 0 nor an eat: %s' % bad[:10])
    bad = [i for i, b in enumerate(blob[at:ae]) if b != 0 and not 0x20 <= b <= 0x23]
    if bad:
        fail('scourge act_tbl entries neither 0 nor a split: %s' % bad[:10])
    act, thr = lib_refill.refill_tables(gen.REFILL_MIN, gen.THREAT_MIN)
    if any(blob[at + m] != a for m, a in act.items()) or any(blob[tt + m] != t for m, t in thr.items()):
        fail('scourge act_tbl/thr_tbl bytes differ from lib_refill.refill_tables(%d, %d)'
             % (gen.REFILL_MIN, gen.THREAT_MIN))
    j = off['slow'] - 6
    code = blob[j:j + 6]
    store = 'setlock' if 'setlock' in syms else 'setq' if 'setq' in syms else None
    if store:                           # Bane v2.1 / Conviction: the bite leaves through a block that stores it
        if not (code[:2] == b'\x0f\x85' and CODE_BASE + j + 6 + struct.unpack('<i', code[2:6])[0] == syms[store]):
            fail('bite exit is not `jnz rel32` to %s: %s' % (store, code.hex()))
    elif not (code[:2] == b'\x0f\x85' and CODE_BASE + j + 6 + struct.unpack('<i', code[2:6])[0] == EXIT_ADDR):
        fail('scourge: bite exit is not `jnz rel32` to EXIT_ADDR: %s' % code.hex())
    jl = [l for l in open(lst) if re.search(r'\bjae\s+EXIT_ADDR\s+;\s*refill', l)]
    if not jl or not jl[0].split()[2].upper().startswith('0F83'):
        fail('scourge: gate-1 exit not `jae rel32`: %r' % jl)
    print('  bite exit: %s; constants at %s' % (code.hex(' '), ', '.join(
        '%s=0x%x' % (k, syms[k]) for k in consts)))


def diff_scourge(blob, ref='scourge', ticks=(0, 2980), policy=None, bet_until=None):
    """Scourge (or Woe, Complacency) vs sim/cells_ref.<ref> (or `policy`): all 4^4 adjacent types x energies x
    enemy placements (refill window squares, unread squares 2/22, corners, pairs) x tick x friend-energy patterns.
    bet_until (Complacency): also compare the asm's ACTION with cells_ref.scourge's on every case: equal, except
    where Scourge holds (rest on its 27-instruction prey-hold path) and tick < bet_until, where the asm must split
    into the first freed, else first empty, neighbour of DOWN, RIGHT, UP, LEFT."""
    import cells_ref
    policy = policy or getattr(cells_ref, ref)
    r = Runner(blob)
    nbet = bmism = 0
    adj = (7, 13, 17, 11)               # UP RIGHT DOWN LEFT
    pats = ((20, 20, 20, 20), (12, 30, 13, 9), (50, 40, 1, 0), (47, 46, 48, 50), (42, 46, 43, 46))
    fars = ((), (0,), (24,), (2,), (22,), (6,), (8,), (10,), (14,), (16,), (18,), (6, 18), (2, 22, 9))
    n = mism = 0
    for types in itertools.product(range(4), repeat=4):
        for energy in (0, 4, 5, 11, 12, 15, 16, 46, 47, 50):
            for far in fars:
                for tick in ticks:
                    for pat in (pats if energy >= 16 and 0 not in types else pats[:1]):
                        cells = [0] * 25
                        cells[12] = 1
                        ens = [0] * 25
                        ens[12] = energy
                        for i, t, pe in zip(adj, types, pat):
                            cells[i] = t
                            if t in (1, 2):
                                ens[i] = pe
                        for i in far:
                            cells[i] = 2
                            ens[i] = 9
                        v = V()
                        v.cells, v.energy, v.tick, v.energies = cells, energy, tick, ens
                        want = policy(v, bytearray(64))[:2]
                        got = r.call(view_bytes(tick, energy, cells, ens), energy)
                        n += 1
                        if got != want:
                            mism += 1
                            if mism <= 10:
                                fail(ref + ' diff types=%s e=%d far=%s tick=%d pat=%s: asm %s ref %s'
                                     % (types, energy, far, tick, pat, got, want))
                        if bet_until is not None:
                            s_act, s_n = cells_ref.scourge(v, bytearray(64))[:2]
                            exp = s_act
                            if s_act == 0x01 and s_n == 27 and tick < bet_until:
                                nbet += 1
                                order = (17, 13, 7, 11)       # DOWN RIGHT UP LEFT
                                dirs = {17: 2, 13: 1, 7: 0, 11: 3}
                                empty = [i for i in order if cells[i] == 0]
                                freed = [i for i in empty if any(cells[k] == 2 for k in
                                                                 {7: (6, 8), 13: (8, 14, 18), 17: (16, 18),
                                                                  11: (6, 10, 16)}[i])]
                                exp = 0x20 + dirs[(freed or empty)[0]]
                            if got[0] != exp:
                                bmism += 1
                                if bmism <= 10:
                                    fail(ref + ' vs scourge types=%s e=%d far=%s tick=%d: asm 0x%02x want 0x%02x'
                                         % (types, energy, far, tick, got[0], exp))
    print('  unicorn diff: %d cases, %d mismatches' % (n, mism))
    if bet_until is not None:
        print('  action vs scourge: %d cases, %d where the bet applies (expected split), %d mismatches'
              % (n, nbet, bmism))


def check_contagion(blob, syms, lst, vex=False):
    """Scourge's static checks, plus: the bite and gate-1 source lines are Scourge's verbatim (Endemic: Woe's)."""
    me, base = ('endemic', 'woe') if vex else ('contagion', 'scourge')
    import gen_contagion
    check_scourge(blob, syms, lst, gen_contagion, vex)      # Endemic's numbers are Contagion's
    def fast(path):
        txt = open(path).read()
        return txt[txt.index('start:'):txt.index('	test		al, al')]
    if fast(os.path.join(SRC, me + '.asm')) != fast(os.path.join(SRC, base + '.asm')):
        fail('%s: bite / gate-1 source differs from %s.asm' % (me, base))
    gate = fast(os.path.join(SRC, me + '.asm'))
    if 'rdx' in gate:
        fail('contagion: bite / gate-1 path touches the cell memory')
    print('  bite + gate-1 source identical to %s.asm (%d instructions)'
          % (base, sum(1 for l in gate.splitlines() if l.startswith('	') and l.strip())))


def diff_contagion(blob, ref='contagion'):
    """Contagion vs sim/cells_ref.contagion: Scourge's grid of adjacent types x energies x enemy placements x
    tick x friend-energy patterns, under several memory states (plain, start cell, scout at / off origin, out of
    steps) and positions (centre, near each edge), comparing action, instruction count and memory after."""
    import cells_ref
    r = Runner(blob)
    adj = (7, 13, 17, 11)               # UP RIGHT DOWN LEFT
    pats = ((20, 20, 20, 20), (12, 30, 13, 9), (50, 40, 1, 0), (47, 46, 48, 50), (4, 4, 3, 2), (8, 2, 30, 4))
    fars = ((), (0,), (24,), (2,), (22,), (6,), (8,), (10,), (14,), (16,), (18,), (6, 18), (2, 22, 9))
    rings = ((), (1, 2, 3, 4, 5, 6, 8, 9, 10, 14, 15, 16, 18, 19, 20, 21, 22, 23, 24))   # ring squares friend
    mems = (bytes([0, 1]), bytes([0, 0]), bytes([0, 3, 30, 31, 1, 4]), bytes([0, 3, 30, 30, 2, 7]),
            bytes([0, 3, 9, 31, 3, 0]))
    poss = ((30, 31), (3, 31), (60, 31), (30, 2), (30, 61), (11, 11))
    n = mism = 0
    for types in itertools.product(range(4), repeat=4):
        for energy in (0, 4, 5, 7, 8, 11, 12, 15, 16, 46, 47, 50):
            for far in fars:
                for tick in (0, 2980):
                    for ring in (rings if 0 not in types else rings[:1]):
                        for pat in (pats if energy >= 8 and 0 not in types else pats[:1]):
                            for mi, m0 in enumerate(mems if len(far) <= 1 and far in ((), (0,), (8,)) else mems[:1]):
                                for pos in (poss if mi and 0 in types and not far else poss[:1]):
                                    cells = [0] * 25
                                    cells[12] = 1
                                    for i in ring:
                                        cells[i] = 1
                                    ens = [0] * 25
                                    ens[12] = energy
                                    for i, t, pe in zip(adj, types, pat):
                                        cells[i] = t
                                        if t in (1, 2):
                                            ens[i] = pe
                                    for i in far:
                                        cells[i] = 2
                                        ens[i] = 9
                                    v = V()
                                    v.cells, v.energy, v.tick, v.energies = cells, energy, tick, ens
                                    v.x, v.y, v.w, v.h = pos[0], pos[1], 64, 64
                                    mref = bytearray(64)
                                    mref[:len(m0)] = m0
                                    masm = bytes(mref)
                                    want = getattr(cells_ref, ref)(v, mref)[:2]
                                    got = r.call(view_bytes(tick, energy, cells, ens, (pos[0], pos[1], 64, 64)),
                                                 energy, mem=masm)
                                    gmem = bytes(r.uc.mem_read(CELLMEM_BASE, 64))
                                    n += 1
                                    if got != want or gmem != bytes(mref):
                                        mism += 1
                                        if mism <= 10:
                                            fail(ref + ' diff types=%s e=%d far=%s tick=%d ring=%d pat=%s mem=%s '
                                                 'pos=%s: asm %s %s ref %s %s'
                                                 % (types, energy, far, tick, len(ring), pat, m0.hex(), pos, got,
                                                    gmem[:6].hex(), want, bytes(mref[:6]).hex()))
    print('  unicorn diff: %d cases, %d mismatches' % (n, mism))


def diff_bane2(blob, ref='bane2'):
    """Bane v2 vs sim/cells_ref.bane2: all 4^4 adjacent types x energies x enemy placements x tick, and on the middle
    path (an empty neighbour, no adjacent enemy) x memory states (plain, walkers on every bearing, a bearing byte out
    of range, cells on the square they last split from, settled cells) x positions.  Compares action, instruction
    count and the memory after the call."""
    import cells_ref
    policy = getattr(cells_ref, ref)
    queue = ref in ('conviction', 'penalty')   # memory [8..15] is a queue; enemy energies vary (queue contents)
    QS = (0, 0x3000, 0x313100, 0x32323232323200, 0x3333333333333300, 0x30, 0x3100000000000000, 0x2100, 0x223200)
    TES = (1, 2, 3, 4, 5, 6, 7, 9, 16, 17, 18, 50, 70)
    r = Runner(blob)
    adj = (7, 13, 17, 11)               # UP RIGHT DOWN LEFT
    pats = ((20, 20, 20, 20), (12, 30, 13, 9), (50, 40, 1, 0), (47, 46, 48, 50), (4, 4, 3, 2), (8, 2, 30, 4))
    fars = ((), (0,), (24,), (2,), (22,), (6,), (8,), (10,), (14,), (16,), (18,), (6, 18), (2, 22, 9))
    # (bearing, steps, on the square it last split from); the first entry is all-zero memory
    mems = (None, (0, 0, True), (0, 5, False), (1, 5, False), (2, 5, False), (3, 5, False), (2, 1, False),
            (7, 3, False), (0, 8, True), (1, 8, True), (2, 2, True), (3, 2, True), (1, 0, False), (2, 0, False),
            (3, 0, False))
    poss = ((30, 31), (0, 0), (63, 5))
    LOCKS = ((0, 0), (15, 0x30), (21, 0x31), (25, 0x32), (19, 0x33), (0, 0x31), (21, 0x33))   # stored bites
    n = mism = nmove = nsplit = 0
    for types in itertools.product(range(4), repeat=4):
        middle = 0 in types and 2 not in types
        for energy in (0, 2, 4, 5, 7, 11, 12, 15, 16, 46, 50):
            for far in fars:
                wide = middle and far in ((), (0,), (8,))
                for tick in (0, 5, 2980):
                    for pat in (pats if energy >= 6 and 0 not in types else pats[:1]):
                        for mspec in (mems if wide else mems[:3]):
                            for pos in (poss if wide else poss[:1]):
                                cells = [0] * 25
                                cells[12] = 1
                                ens = [0] * 25
                                ens[12] = energy
                                for i, t, pe in zip(adj, types, pat):
                                    cells[i] = t
                                    if t in (1, 2):
                                        ens[i] = TES[(n + i) % len(TES)] if queue and t == 2 else pe
                                for i in far:
                                    cells[i] = 2
                                    ens[i] = 9
                                v = V()
                                v.cells, v.energy, v.tick, v.energies = cells, energy, tick, ens
                                v.x, v.y, v.w, v.h = pos[0], pos[1], 64, 64
                                mref = bytearray(64)
                                if mspec is not None:
                                    mref[0], mref[1] = mspec[0], mspec[1]
                                    if queue:
                                        mref[8:16] = struct.pack('<Q', QS[n % len(QS)])
                                    elif ref == 'bane3':                # v2.3a: [2] action, [3] square
                                        mref[3], mref[2] = LOCKS[n % len(LOCKS)]
                                    else:
                                        mref[2], mref[3] = LOCKS[n % len(LOCKS)]
                                    px = pos[0] if mspec[2] else pos[0] + 5
                                    mref[4:8] = struct.pack('<HH', px, pos[1])
                                masm = bytes(mref)
                                want = policy(v, mref)[:2]
                                got = r.call(view_bytes(tick, energy, cells, ens, (pos[0], pos[1], 64, 64)),
                                             energy, mem=masm)
                                gmem = bytes(r.uc.mem_read(CELLMEM_BASE, 64))
                                n += 1
                                nmove += 0x10 <= got[0] <= 0x13
                                nsplit += 0x20 <= got[0] <= 0x23
                                if got != want or gmem != bytes(mref):
                                    mism += 1
                                    if mism <= 10:
                                        fail('%s diff types=%s e=%d far=%s tick=%d pat=%s mem=%s pos=%s: asm %s %s '
                                             'ref %s %s' % (ref, types, energy, far, tick, pat, masm[:16].hex(), pos,
                                                            got, gmem[:16].hex(), want, bytes(mref[:16]).hex()))
    print('  unicorn diff: %d cases (%d moves, %d splits), %d mismatches' % (n, nmove, nsplit, mism))


VEX_SELFTEST = '''	movdqu		xmm3, [rdi + 64]		; src1: view energies 0..15
	movdqu		xmm0, [rdi + 96]		; old dst: garbage Unicorn would compare
	vpcmpeqb	xmm0, xmm3, [rdi + 33]		; unaligned memory operand
	pmovmskb	eax, xmm0
	ret
'''


def vex_selftest():
    """Run a 5-instruction VEX program through Runner: the site's semantics (calib-s: first source ignored, old
    destination compared), unaligned operand, count."""
    blob = load_variant(VEX_SELFTEST, 'vex_selftest')[0]
    view = bytearray(128)
    view[64:80] = bytes([2, 0, 2, 0, 1, 1, 2, 2] + [0] * 8)
    view[96:112] = bytes([2, 9] * 8)
    view[33:49] = bytes([2, 2, 2, 2, 1, 0, 2, 0] + [7] * 8)
    act, n = Runner(blob).call(bytes(view), 0)
    # the site (calib-s) compares the OLD xmm0 with the memory operand: lanes 0, 2, 6 -> 0x45 (the documented
    # three-operand form, xmm3 vs memory, would give 0x55)
    if (act, n) != (0b01000101, 5):
        fail('VEX self-test: asm (0x%02x, %d), want (0x45, 5): vpcmpeqb not emulated like the site' % (act, n))
    else:
        print('  VEX self-test: vpcmpeqb xmm0, xmm3, [unaligned] -> mask 0x%02x (site: old xmm0 compared), '
              '%d instructions: ok' % (act, n))


def diff_schism(blob, policy=None):
    """Schism vs sim/cells_ref.schism on boxed views (friend / wall neighbours): every empty / friend pattern of the
    8 squares around the neighbours x enemy placement x energies x friend energies.  diff_scourge covers the rest."""
    import cells_ref
    r = Runner(blob)
    ring = (2, 6, 8, 10, 14, 16, 18, 22)
    adj = (7, 13, 17, 11)
    pats = ((20, 20, 20, 20), (12, 30, 13, 9), (50, 40, 1, 0))
    enemies = ((), (0,), (24,), (9,), (2,), (22,), (6,), (18,))
    n = mism = nfeed = 0
    for types in itertools.product((1, 3), repeat=4):
        for bits in range(256):
            for en in enemies:
                for energy in (0, 5, 6, 15, 16, 46, 47, 50):
                    for pat in (pats if energy >= 16 else pats[:1]):
                        cells, ens = [1] * 25, [9] * 25
                        ens[12] = energy
                        for k, i in enumerate(ring):
                            cells[i] = 0 if bits >> k & 1 else 1
                        for i, t, pe in zip(adj, types, pat):
                            cells[i], ens[i] = t, (pe if t == 1 else 0)
                        for i in en:
                            cells[i] = 2
                        v = V()
                        v.cells, v.energy, v.tick, v.energies = cells, energy, 500, ens
                        want = (policy or cells_ref.schism)(v, bytearray(64))[:2]
                        got = r.call(view_bytes(500, energy, cells, ens), energy)
                        n += 1
                        nfeed += want[0] != cells_ref.complacency(v, bytearray(64))[0]
                        if got != want:
                            mism += 1
                            if mism <= 10:
                                fail('schism diff types=%s ring=%02x en=%s e=%d pat=%s: asm %s ref %s'
                                     % (types, bits, en, energy, pat, got, want))
    print('  schism boxed diff: %d cases, %d differ from Complacency, %d mismatches' % (n, nfeed, mism))


MISFORTUNE_K = ('kEnemy', 'kRefill', 'kZero', 'kTwoLo', 'kTwoHi', 'kNearLo', 'kNearHi',
                 'kRingE1', 'kRingE2', 'kRingZ1', 'kRingZ2')


def check_misfortune(path, blob, syms, lst, name='misfortune'):
    """Misfortune (cap B, exact 1): generated source, aligned SSE constants, table bytes equal to gen_misfortune,
    and every memory operand indexed by esi encoded with the 0x67 address-size prefix (no rsi-indexed load/store)."""
    import gen_misfortune as M
    import lib_armed
    G2 = None
    armtbl = name == 'misfortune2_armtbl'          # variant, not shipped: arm via jmp [arm_tbl + rax*8] to 4 stubs
    if name in ('misfortune2', 'misfortune2_armtbl'):
        import gen_misfortune2 as G2
    if open(path).read() != (G2.generate(armtbl=True) if armtbl else (G2 or M).generate()):
        fail('%s.asm differs from gen_%s.generate()' % (name, name))
    for k in MISFORTUNE_K:
        if syms[k] % 16:
            fail('misfortune %s at 0x%x is not 16-byte aligned' % (k, syms[k]))

    def tb(name, n):
        o = syms[name] - CODE_BASE
        return blob[o:o + n]
    want = {'dir_tbl': bytes(M.ENERGY_OFF),
            'pat1_tbl': b''.join(lib_armed.pattern_row(d, k) for d in range(4) for k in range(M.K_MAX + 1)),
            'c2e_tbl': b''.join(struct.pack('<H', 0x8000 if c == 2 else 0) for c in range(256)),
            'c2z_tbl': b''.join(struct.pack('<H', 0x8000 if c == 0 else 0) for c in range(256)),
            'ring_e': bytes(M.ring_e(m) for m in range(1024)), 'ring_z': bytes(M.ring_z(m) for m in range(1024)),
            'e6_tbl': bytes(M.e6_value(e) for e in range(256)), 'cap_tbl': bytes(M.cap_action(i) for i in range(256))}
    for d, n in enumerate(('en_up', 'en_right', 'en_down', 'en_left')):
        want[n] = bytes(M.en_value(d, e) for e in range(256))
    if G2 and hasattr(G2, 'row4_value'):
        want['cbase_tbl'] = bytes(G2.VIEW_CELLS + i - 5 for i in G2.B2.DIR_IDX)
        want['cpat_tbl'] = b''.join(lib_armed.pattern_row(d, M.K_MAX) for d in range(4))
        want['row4_tbl'] = b''.join(struct.pack('<I', G2.row4_value(i)) for i in range(1024))
    elif armtbl:
        want['k16_tbl'] = bytes(M.k_of(te) * 16 for te in range(256))
        want['arm_tbl'] = b''.join(struct.pack('<Q', syms['arm_' + n.lower()]) for n in G2.ARM_STUBS)
    else:
        want['row_tbl'] = bytes(M.row_index(i >> 2, i & 3) for i in range(1024))
    for tname, w in want.items():
        if tb(tname, len(w)) != w:
            fail('%s %s bytes differ from the generator' % (name, tname))
    if armtbl:
        check_arm_tbl(blob, syms, lst, G2, M)
    esi_lines = rsi_mem = 0
    for line in open(lst):
        parts = line.rstrip('\n').split(None, 3)
        if len(parts) < 4:
            continue
        src = parts[3].split(';', 1)[0]
        m = re.search(r'\[([^\]]*)\]', src)
        if not m:
            continue
        ops = m.group(1).lower()
        if re.search(r'\besi\b', ops):
            esi_lines += 1
            if not parts[2].upper().startswith('67'):
                fail('%s: esi-indexed operand without the 0x67 prefix: %r' % (name, line.strip()))
        if re.search(r'\brsi\b', ops) and not src.strip().lower().startswith('lea'):
            rsi_mem += 1
            fail('%s: rsi-indexed memory operand: %r' % (name, line.strip()))
    print('  esi-indexed memory operands: %d, all with the 0x67 prefix; rsi-indexed memory operands: %d'
          % (esi_lines, rsi_mem))
    print('  slot 0 = CELLMEM_BASE + %d; pat1_tbl 0x%x (%d rows), row(4)_tbl 0x%x, cap_tbl 0x%x'
          % (M.SLOT0, syms['pat1_tbl'], 4 * (M.K_MAX + 1),
             syms['row4_tbl' if (G2 and hasattr(G2, 'row4_value')) else 'k16_tbl' if armtbl else 'row_tbl'], syms['cap_tbl']))


def check_arm_tbl(blob, syms, lst, G2, M):
    """arm_tbl variant: the arm jump is `jmp [arm_tbl + rax*8]` = FF 24 C5 (exactly one), every table entry is the
    address of a distinct stub label between arm: and cap_hit:, and every bite_tbl action is 0 or ACT_EAT + 0..3
    (so rax*8 never leaves the 4-entry table)."""
    ents = struct.unpack('<4Q', blob[syms['arm_tbl'] - CODE_BASE:syms['arm_tbl'] - CODE_BASE + 32])
    stubs = [syms['arm_' + n.lower()] for n in G2.ARM_STUBS]
    if list(ents) != stubs or len(set(stubs)) != 4:
        fail('arm_tbl entries %s are not the 4 distinct stub labels %s' % ([hex(e) for e in ents], [hex(x) for x in stubs]))
    for e in ents:
        if not syms['arm'] < e < syms['cap_hit']:
            fail('arm_tbl entry 0x%x is outside the arm: .. cap_hit: stubs' % e)
    jm = []
    for line in open(lst):
        parts = line.rstrip('\n').split(None, 3)
        if len(parts) == 4 and parts[3].split(';', 1)[0].split()[:1] == ['jmp'] and 'arm_tbl' in parts[3]:
            jm.append(parts)
    if len(jm) != 1 or 'FF24C5' not in jm[0][2].upper():
        fail('arm: indirect jump is not exactly one FF 24 C5 (jmp [arm_tbl + rax*8]): %r' % jm)
    bt = blob[syms['bite_tbl'] - CODE_BASE:syms['bite_tbl_end'] - CODE_BASE]
    bad = sorted({b for b in bt if b != 0 and not 0x30 <= b <= 0x33})
    if bad:
        fail('bite_tbl has actions outside 0 / ACT_EAT..+3: %s' % bad[:10])
    print('  arm_tbl: 4 entries -> stubs %s; one FF 24 C5 jump; bite_tbl %d entries all 0 or 0x30..0x33; k16_tbl 256 entries'
          % (', '.join(hex(x) for x in stubs), len(bt)))


def _mis_view(rng, kind, energy):
    """(cells, energies, tick, (x, y)) of a random view of one kind: bite (an enemy beside me), boxed (no empty and
    no enemy beside me), open (an empty neighbour, no enemy beside me) or any.  Empty and wall squares have energy 0
    (docs/cellhack.inc); friend / enemy energies lean to the cap."""
    adj = (7, 13, 17, 11)
    while True:
        cells = [rng.choice((0, 0, 1, 1, 2, 3)) for _ in range(25)]
        cells[12] = 1
        if kind == 'boxed':
            for i in adj:
                cells[i] = rng.choice((1, 1, 1, 3))
        a = [cells[i] for i in adj]
        if kind == 'bite' and 2 not in a or kind == 'open' and (2 in a or 0 not in a):
            continue
        break
    ens = [0] * 25
    for i, c in enumerate(cells):
        if c in (1, 2):
            ens[i] = rng.choice((rng.randint(1, 50), rng.randint(44, 50), rng.randint(1, 12), rng.randint(51, 255)))   # 51..255: out-of-bounds energies
    ens[12] = energy
    tick = rng.choice((0, 1, 5, 500, 2979, 2980, 2999))
    return cells, ens, tick, (rng.randint(0, 63), rng.randint(0, 63))


def G2_STATE(d):
    import gen_misfortune2 as G2
    w = G2.state_word(d)
    return w & 255, w >> 8


def _mis2_state(rng, mem):
    """Memory bytes 2, 3 as the cell writes them: 0, 0 or SPLIT + d with the view offset of that square."""
    mem[2], mem[3] = (0, rng.getrandbits(8)) if rng.random() < 0.4 else G2_STATE(rng.randint(0, 3))


def _mis_mem(rng, energy, pos):
    m = bytearray(rng.getrandbits(8) for _ in range(64))
    if rng.random() < 0.75:
        m[13 + energy] = 0                       # a slow path (else the armed bite plays the random byte)
    m[8] = rng.randint(0, 50) if rng.random() < 0.9 else rng.randint(0, 255)
    m[1] = rng.choice((0, 0, rng.randint(0, 10), m[1]))
    if rng.random() < 0.4:
        m[4:8] = struct.pack('<HH', pos[0], pos[1])
    return m


def diff_misfortune(blob, n_per=400, seed=20261113, out=None, name='misfortune'):
    """Misfortune vs sim/cells_ref.make_misfortune(cap='B', exact=1): energies 0..50 x random 64-byte memory x
    view kinds (bite, boxed, open, any), then a chain call after every arming at e0 - 4 .. e0 + 11 on the
    memory the arming left.  Compares action, instruction count and memory bytes 0..63 after the call; registers and
    xmm0..15 are zero at entry, as on the site."""
    import random
    import collections
    import cells_ref
    pol = (cells_ref.make_misfortune2_split10() if name in ('misfortune2', 'misfortune2_armtbl')
           else cells_ref.make_misfortune(cap='B', exact=1))
    arm_count = 17 if name == 'misfortune2_armtbl' else 19      # first-bite (arm) path: 19 instructions, 17 in the arm_tbl variant
    v2 = bool(getattr(pol, 'refill', None))                 # checked-refill variant only (not shipped); split10 and v1: False
    r = Runner(blob)
    rng = random.Random(seed)
    n = mism = 0
    paths = collections.Counter()
    maxn = collections.Counter()
    chain = []                                              # (memory after an armed-child split, parent energy before it)

    def one(cells, ens, tick, pos, energy, mem, label):
        nonlocal n, mism
        v = V()
        v.cells, v.energy, v.tick, v.energies = cells, energy, tick, ens
        v.x, v.y, v.w, v.h = pos[0], pos[1], 64, 64
        mref = bytearray(mem)
        want = pol(v, mref)[:2]
        arms = bool(v2 and mref[2] and not mem[13 + energy] and any(cells[i] == 2 for i in (7, 13, 17, 11)))
        got = r.call(view_bytes(tick, energy, cells, ens, (pos[0], pos[1], 64, 64)), energy, mem=bytes(mem),
                     reset_all=True)
        gmem = bytes(r.uc.mem_read(CELLMEM_BASE, 64))
        n += 1
        exp = (want[0], arm_count) if want[1] == 19 and want[0] >> 4 == 3 else want    # the arm path (an eat is armed or 2)
        if got != exp or gmem != bytes(mref):
            mism += 1
            if mism <= 10:
                fail(name + ' diff %s e=%d cells=%s ens=%s tick=%d mem=%s: asm %s %s ref %s %s'
                     % (label, energy, cells, ens, tick, bytes(mem).hex(), got, gmem.hex(), exp, bytes(mref).hex()))
        if v2:
            kind = ('armed' if want[1] == 2 else 'fire' if want[1] == 13 and mem[2] else 'arm' if arms else
                    'cap rule' if want[1] >= 80 and want[0] >= 0x30 else label)
        else:
          kind = ('armed' if want[1] == 2 else 'arm' if want[1] == 19 and want[0] >> 4 == 3 and mem[13 + energy] == 0
                and any(cells[i] == 2 for i in (7, 13, 17, 11)) else
                'cap rule' if want[1] == 80 else label)
        if v2 and want[0] & 0xF0 == 0x20 and not mem[13 + energy] and got == want:
            last = getattr(pol, 'last', None)           # (enemy beside the child, armed) of this split call
            if last is not None:
                kind = 'split+child arm' if last[1] else 'split, e&3 != 1' if energy & 3 != 1 else 'split, child unarmed'
                if last[1]:
                    chain.append((bytes(gmem), energy))
        paths[(kind, want[1])] += 1
        maxn[kind] = max(maxn[kind], want[1])
        return gmem, want

    for energy in range(51):
        for j in range(n_per):
            kind = ('bite', 'boxed', 'open', 'any')[j % 4]
            cells, ens, tick, pos = _mis_view(rng, kind, energy)
            mem = _mis_mem(rng, energy, pos)
            if v2:
                _mis2_state(rng, mem)
            gmem, want = one(cells, ens, tick, pos, energy, mem, kind)
            if (want[1] >= 19 and gmem[2] and mem[13 + energy] == 0 and gmem[8] == energy) if v2 else (
                    want[1] == 19 and mem[13 + energy] == 0):            # armed: play the next tick on its memory
                e1 = max(0, min(50, energy + rng.randint(-4, 11)))
                c2, en2, t2, p2 = _mis_view(rng, rng.choice(('bite', 'boxed', 'open', 'any')), e1)
                one(c2, en2, t2, p2, e1, bytearray(gmem), 'chain')
            while chain:                                    # armed-child follow-ups: the child (c - 4 .. c + 11) and the parent (c + 1)
                cm, pe = chain.pop()
                c = pe // 2
                for e1 in {max(0, min(50, c + rng.randint(-4, 11))), c - 4 if c > 4 else 0, c, c + 2, c + 10, c + 1, pe - c, max(0, c - 1)}:
                    c2, en2, t2, p2 = _mis_view(rng, rng.choice(('bite', 'boxed', 'open', 'any')), e1)
                    one(c2, en2, t2, p2, e1, bytearray(cm), 'child chain')
    if v2:                                                  # refill sweep: stored dir x square occupant x energy x enemy
        for d in range(4):
            for occ in (0, 1, 2, 3):
                for energy in range(0, 51):
                    for extra in (None, 6, 8, 16, 18, 22, 2):
                        cells, ens = [0] * 25, [0] * 25
                        cells[12] = 1
                        cells[(7, 13, 17, 11)[d]] = occ
                        if extra is not None:
                            cells[extra] = 2
                        for i in range(25):
                            if cells[i] in (1, 2):
                                ens[i] = 20
                        ens[12] = energy
                        mem = bytearray(rng.getrandbits(8) for _ in range(64))
                        mem[13 + energy] = 0
                        mem[8] = rng.randint(0, 50)
                        mem[2], mem[3] = G2_STATE(d)
                        one(cells, ens, rng.choice((0, 500, 2980)), (30, 31), energy, mem, 'refill')
    if v2:                                                  # armed-child sweep: split direction x energy x enemies beside the child
        child_sq = {0: (2, 8, 6), 1: (8, 14, 18), 2: (18, 22, 16), 3: (6, 10, 16)}      # the child's 3 outer neighbours (UP, RIGHT, DOWN, LEFT of s)
        for d in range(4):
            for energy in range(5, 51):
                for sub in range(8):
                    for variant in range(3):
                        cells, ens = [0] * 25, [0] * 25
                        cells[12] = 1
                        for i in (7, 13, 17, 11):
                            if i != (7, 13, 17, 11)[d] and variant == 1:
                                cells[i] = rng.choice((0, 1, 3))
                        for j, sq in enumerate(child_sq[d]):
                            if sub >> j & 1:
                                cells[sq] = 2
                            elif variant == 2:
                                cells[sq] = rng.choice((0, 1, 3))
                        if variant == 2:
                            for sq in rng.sample(range(25), 3):
                                if sq != 12 and sq != (7, 13, 17, 11)[d] and sq not in child_sq[d]:
                                    cells[sq] = rng.choice((0, 1, 2, 3))
                        # the split must be into direction d: make the other neighbours non-empty unless variant 0
                        if variant != 0:
                            for dd, i in enumerate((7, 13, 17, 11)):
                                if dd != d and cells[i] == 0 and rng.random() < 0.7:
                                    cells[i] = 1
                        cells[(7, 13, 17, 11)[d]] = 0
                        for i in range(25):
                            if cells[i] in (1, 2):
                                ens[i] = rng.randint(1, 50)
                        ens[12] = energy
                        mem = _mis_mem(rng, energy, (30, 31))
                        _mis2_state(rng, mem)
                        if rng.random() < 0.7:
                            mem[2] = 0
                        gmem, want = one(cells, ens, rng.choice((0, 5, 500, 2980)), (30, 31), energy, mem, 'child sweep')
                while chain:
                    cm, pe = chain.pop()
                    c = pe // 2
                    for e1 in (c - 4 if c > 4 else 0, c - 2 if c > 2 else 0, c, c + 2, c + 10, c + 1, pe - c, c + 3):
                        c2, en2, t2, p2 = _mis_view(rng, rng.choice(('bite', 'boxed', 'open', 'any')), min(e1, 50))
                        one(c2, en2, t2, p2, min(e1, 50), bytearray(cm), 'child chain')
    if name == 'misfortune2_armtbl':                        # arm sweep: every direction x te 0..255 x e0 (the stubs' only inputs)
        for d in range(4):
            for te in range(256):
                for energy in (0, 7, 25, 50):
                    cells, ens = [0] * 25, [0] * 25
                    cells[12] = 1
                    cells[(7, 13, 17, 11)[d]] = 2
                    ens[(7, 13, 17, 11)[d]] = te
                    ens[12] = energy
                    mem = bytearray(rng.getrandbits(8) for _ in range(64))
                    mem[13 + energy] = 0
                    one(cells, ens, 500, (30, 31), energy, mem, 'arm sweep')
    # boxed sweep: every empty / friend / enemy pattern of the 8 edge squares x edge energies (walls: energy 0)
    ring = (2, 6, 8, 10, 14, 16, 18, 22)
    edge_pats = (((1, 48), (1, 47), (1, 46), (1, 50)), ((1, 47), (1, 47), (1, 47), (1, 47)),
                 ((1, 50), (1, 48), (1, 20), (1, 49)), ((3, 0), (1, 46), (3, 0), (1, 48)),
                 ((1, 46), (1, 46), (1, 30), (1, 46)))
    for code in itertools.product((0, 1, 2), repeat=8):
        for k, pat in enumerate(edge_pats):
            energy = (5, 6, 30, 47, 50)[(sum(code) + k) % 5]
            cells, ens = [1] * 25, [0] * 25
            for i, c in zip(ring, code):
                cells[i] = c
            for i in range(25):
                ens[i] = 25 if cells[i] in (1, 2) else 0
            for i, (t, e) in zip((7, 13, 17, 11), pat):
                cells[i], ens[i] = t, e
            ens[12] = energy
            mem = bytearray(64)
            mem[8] = (sum(code) * 7 + k) % 51
            one(cells, ens, 500, (30, 31), energy, mem, 'sweep')
    print('  misfortune unicorn diff: %d cases, %d mismatches (action, count, memory 0..63)' % (n, mism))
    lines = ['  path (by the reference) / instruction count: cases']
    for (k, c), m in sorted(paths.items()):
        lines.append('    %-6s %3d: %d' % (k, c, m))
    lines.append('  longest count per path: ' + ', '.join('%s %d' % kv for kv in sorted(maxn.items())))
    print('\n'.join(lines))
    if out:
        with open(out, 'w', newline='\n') as f:
            f.write('cases %d mismatches %d\n%s\n' % (n, mism, '\n'.join(lines)))
    return n, mism


def misfortune_path_table(blob):
    """Section b of the build review, B1 column, run in Unicorn next to the reference."""
    import cells_ref
    import misfortune_dump as D
    pol = cells_ref.make_misfortune(cap='B', exact=1)
    r = Runner(blob)
    rows, bad = [], 0
    for name, v, mk in D.cases():
        m = mk()
        want = pol(v, bytearray(m))[:2]
        got = r.call(view_bytes(v.tick, v.energy, v.cells, v.energies, (v.x, v.y, v.w, v.h)), v.energy,
                     mem=bytes(m), reset_all=True)
        bad += got != want
        rows.append('| %s | %s %d | %s %d | %s |' % (name, D.act_name(got[0]), got[1], D.act_name(want[0]), want[1],
                                                   'ok' if got == want else 'DIFF'))
    if bad:
        fail('misfortune path table: %d rows differ' % bad)
    return '\n'.join(['| path | asm | reference B1 | |', '|---|---|---|---|'] + rows)


DEPRAVITY_K = MISFORTUNE_K + ('kOne',)


def check_depravity(path, blob, syms, lst):
    """Depravity (spec reviews/final-round-2026-11-13-14.md section 4): generated source, aligned SSE constants, table bytes (pat1_tbl with the
    k = 0 stun-save row, k16_tbl te 0..255, pop8_tbl, arm_tbl), one FF 24 C5 jump, bite_tbl actions, constants
    (HOLD_MIN 8), Misfortune v2's cap B (cap_hit padding, kRing* / cap_tbl / c2e / c2z / ring / e6 / en_* bytes), 0x67 on every esi-indexed operand and no rsi-indexed memory operand."""
    import gen_depravity as D
    import gen_misfortune as M
    import gen_misfortune2 as G2
    if open(path).read() != D.generate():
        fail('depravity.asm differs from gen_depravity.generate()')
    for k in DEPRAVITY_K:
        if syms[k] % 16:
            fail('depravity %s at 0x%x is not 16-byte aligned' % (k, syms[k]))
    src = open(path).read()
    need = 'cmp\t\tesi, %d\n\tjae\t\thold_split' % D.HOLD_MIN
    if need not in src:
        fail('depravity: missing %r (HOLD_MIN)' % need)
    for bad in ('boxed_std', 'VIEW_TICK], 200', 'from T_FEED'):
        if bad in src:
            fail('depravity: %r present (no T_FEED gate allowed: standard boxed block from tick 0)' % bad)
    if src.count('times 31 xor\t\tr11d, r11d') != 1 or syms['cap_hit'] > syms['boxed']:
        fail('depravity: cap B cap_hit padding (80-instruction pull) missing or misplaced')
    if 'cap B rule (branch-free)' not in src.split('\nboxed:\n', 1)[1][:200]:
        fail('depravity: boxed: does not start with the cap B test')

    def tb(name, n):
        o = syms[name] - CODE_BASE
        return blob[o:o + n]
    want = {'dir_tbl': bytes(M.ENERGY_OFF),
            'pat1_tbl': b''.join(D.pattern_row(d, k) for d in range(4) for k in range(M.K_MAX + 1)),
            'k16_tbl': bytes(M.k_of(te) * 16 for te in range(256)),
            'pop8_tbl': bytes(bin(i).count('1') for i in range(256)),
            'arm_tbl': b''.join(struct.pack('<Q', syms['arm_' + n.lower()]) for n in G2.ARM_STUBS),
            'c2e_tbl': b''.join(struct.pack('<H', 0x8000 if c == 2 else 0) for c in range(256)),
            'c2z_tbl': b''.join(struct.pack('<H', 0x8000 if c == 0 else 0) for c in range(256)),
            'ring_e': bytes(M.ring_e(m) for m in range(1024)), 'ring_z': bytes(M.ring_z(m) for m in range(1024)),
            'e6_tbl': bytes(M.e6_value(e) for e in range(256)), 'cap_tbl': bytes(M.cap_action(i) for i in range(256))}
    for d, n in enumerate(('en_up', 'en_right', 'en_down', 'en_left')):
        want[n] = bytes(M.en_value(d, e) for e in range(256))
    for tname, w in want.items():
        if tb(tname, len(w)) != w:
            fail('depravity %s bytes differ from the generator' % tname)
    for d in range(4):                                      # k = 0: slots e0 - 4, e0 - 2, e0 only (bytes 0, 2, 4)
        row = tb('pat1_tbl', 96 * 4)[d * 96:d * 96 + 16]
        if row != bytes([0x30 + d, 0, 0x30 + d, 0, 0x30 + d] + [0] * 11):
            fail('depravity k = 0 row of direction %d is not bytes 0, 2, 4 only: %s' % (d, row.hex()))
    ents = struct.unpack('<4Q', tb('arm_tbl', 32))
    stubs = [syms['arm_' + n.lower()] for n in G2.ARM_STUBS]
    if list(ents) != stubs or len(set(stubs)) != 4 or not all(syms['arm'] < e < syms['cap_hit'] for e in ents):
        fail('depravity arm_tbl entries are not the 4 distinct stubs between arm: and cap_hit:')
    jm = []
    for line in open(lst):
        parts = line.rstrip('\n').split(None, 3)
        if len(parts) == 4 and parts[3].split(';', 1)[0].split()[:1] == ['jmp'] and 'arm_tbl' in parts[3]:
            jm.append(parts)
    if len(jm) != 1 or 'FF24C5' not in jm[0][2].upper():
        fail('depravity arm: indirect jump is not exactly one FF 24 C5: %r' % jm)
    bt = blob[syms['bite_tbl'] - CODE_BASE:syms['bite_tbl_end'] - CODE_BASE]
    bad = sorted({b for b in bt if b != 0 and not 0x30 <= b <= 0x33})
    if bad:
        fail('depravity bite_tbl has actions outside 0 / ACT_EAT..+3: %s' % bad[:10])
    esi_lines = rsi_mem = 0
    for line in open(lst):
        parts = line.rstrip('\n').split(None, 3)
        if len(parts) < 4:
            continue
        code = parts[3].split(';', 1)[0]
        m = re.search(r'\[([^\]]*)\]', code)
        if not m:
            continue
        ops = m.group(1).lower()
        if re.search(r'\besi\b', ops):
            esi_lines += 1
            if not parts[2].upper().startswith('67'):
                fail('depravity: esi-indexed operand without the 0x67 prefix: %r' % line.strip())
        if re.search(r'\brsi\b', ops) and not code.strip().lower().startswith('lea'):
            rsi_mem += 1
            fail('depravity: rsi-indexed memory operand: %r' % line.strip())
    print('  esi-indexed memory operands: %d, all with 0x67; rsi-indexed: %d; one FF 24 C5 jump; k16_tbl te 0..255; '
          'k = 0 rows = bytes 0, 2, 4; HOLD_MIN %d; cap B tables + cap_hit padding present, no T_FEED; aligned SSE constants: %s'
          % (esi_lines, rsi_mem, D.HOLD_MIN, ', '.join(DEPRAVITY_K)))


def check_famine(path, blob, syms, lst):
    """Famine (plans/famine-cell/requirements.md, Rank 1 boxed-interior economy bundle): generated source;
    Misfortune v2's arm_tbl variant (Rank 1a: 17-insn first bite, check_arm_tbl) with Rank 1b (the Cap B
    miss-path dummy padding `times 25 xor r11d, r11d` spliced out; `cap_hit:`'s 80-instruction pull/lift
    padding `times 31 xor r11d, r11d` untouched) and Rank 1c (`fallback:` donor floor `cmp esi, 47`, not
    Scourge's/Misfortune v2's default 16); aligned SSE constants, table bytes, slot-50 never armed, 0x67 on
    every esi-indexed operand, no rsi-indexed memory operand."""
    import gen_famine as F
    import gen_misfortune as M
    import gen_misfortune2 as G2
    src = open(path).read()
    if src != F.generate():
        fail('famine.asm differs from gen_famine.generate()')
    for k in MISFORTUNE_K:
        if syms[k] % 16:
            fail('famine %s at 0x%x is not 16-byte aligned' % (k, syms[k]))
    if src.count('times 25 xor\t\tr11d, r11d') != 0:
        fail('famine: Cap B miss-path dummy padding is still present (`times 25 xor r11d, r11d`)')
    if src.count('times 31 xor\t\tr11d, r11d') != 1:
        fail('famine: cap_hit 80-instruction pull/lift padding is missing or duplicated')
    if src.count('fallback:\n\tcmp\t\tesi, 47\n') != 1:
        fail('famine: fallback: donor floor is not exactly one `cmp esi, 47`')
    if 'cmp\t\tesi, 16\n' in src:
        fail('famine: the Scourge / Misfortune v2 donor floor `cmp esi, 16` is still present')
    if '\ndir_tbl:\tdb' in src:
        fail('famine: dead dir_tbl: table leftover present (US-1 forbids dead row_tbl/dir_tbl tables)')

    def tb(name, n):
        o = syms[name] - CODE_BASE
        return blob[o:o + n]
    want = {'k16_tbl': bytes(M.k_of(te) * 16 for te in range(256)),
            'arm_tbl': b''.join(struct.pack('<Q', syms['arm_' + n.lower()]) for n in G2.ARM_STUBS),
            'c2e_tbl': b''.join(struct.pack('<H', 0x8000 if c == 2 else 0) for c in range(256)),
            'c2z_tbl': b''.join(struct.pack('<H', 0x8000 if c == 0 else 0) for c in range(256)),
            'ring_e': bytes(M.ring_e(m) for m in range(1024)), 'ring_z': bytes(M.ring_z(m) for m in range(1024)),
            'e6_tbl': bytes(M.e6_value(e) for e in range(256)), 'cap_tbl': bytes(M.cap_action(i) for i in range(256))}
    for d, n in enumerate(('en_up', 'en_right', 'en_down', 'en_left')):
        want[n] = bytes(M.en_value(d, e) for e in range(256))
    for tname, w in want.items():
        if tb(tname, len(w)) != w:
            fail('famine %s bytes differ from the generator' % tname)
    check_arm_tbl(blob, syms, lst, G2, M)
    esi_lines = rsi_mem = 0
    for line in open(lst):
        parts = line.rstrip('\n').split(None, 3)
        if len(parts) < 4:
            continue
        code = parts[3].split(';', 1)[0]
        m = re.search(r'\[([^\]]*)\]', code)
        if not m:
            continue
        ops = m.group(1).lower()
        if re.search(r'\besi\b', ops):
            esi_lines += 1
            if not parts[2].upper().startswith('67'):
                fail('famine: esi-indexed operand without the 0x67 prefix: %r' % line.strip())
        if re.search(r'\brsi\b', ops) and not code.strip().lower().startswith('lea'):
            rsi_mem += 1
            fail('famine: rsi-indexed memory operand: %r' % line.strip())
    print('  esi-indexed memory operands: %d, all with 0x67; rsi-indexed: %d; arm_tbl 17-insn first bite; '
          'Cap B miss 48 (no padding); cap_hit pull/lift 80; fallback: cmp esi, 47'
          % (esi_lines, rsi_mem))


def _dep_open_view(rng):
    """No enemy anywhere in the 5x5, at least one empty neighbour, friends around: the settled dir-open path."""
    while True:
        cells = [rng.choice((0, 0, 1, 1, 1, 3)) for _ in range(25)]
        cells[12] = 1
        if any(cells[i] == 0 for i in (7, 13, 17, 11)):
            break
    ens = [rng.randint(1, 50) if c in (1, 2) else 0 for c in cells]
    return cells, ens, rng.choice((0, 5, 500, 2979, 2980)), (rng.randint(0, 63), rng.randint(0, 63))


def diff_depravity(blob, n_per=400, seed=20261114, out=None):
    """Depravity vs sim/cells_ref.make_depravity(): energies 0..50 x random 64-byte memory x view kinds (bite, boxed,
    open, any, dir-open), chains on the memory an arming left, an arm sweep (4 directions x te 0..255 x energies) with
    the k = 0 stun-save chain, a hold sweep (enemy on a diagonal, e 4..16, ticks around 2980), a boxed sweep (ticks
    ticks 0..2980 x e 0..50, cap B) and a dir-open sweep.  Compares action, instruction count and memory bytes 0..63
    (slot 50 == 0 after every arm); registers and xmm zero at entry."""
    import random
    import collections
    import cells_ref
    pol = cells_ref.make_depravity()
    r = Runner(blob)
    rng = random.Random(seed)
    n = mism = 0
    paths = collections.Counter()
    maxn = collections.Counter()
    minn = {}

    def one(cells, ens, tick, pos, energy, mem, label):
        nonlocal n, mism
        v = V()
        v.cells, v.energy, v.tick, v.energies = cells, energy, tick, ens
        v.x, v.y, v.w, v.h = pos[0], pos[1], 64, 64
        mref = bytearray(mem)
        want = pol(v, mref)[:2]
        got = r.call(view_bytes(tick, energy, cells, ens, (pos[0], pos[1], 64, 64)), energy, mem=bytes(mem),
                     reset_all=True)
        gmem = bytes(r.uc.mem_read(CELLMEM_BASE, 64))
        n += 1
        if got != want or gmem != bytes(mref) or (want[1] == 17 and gmem[63] != 0):
            mism += 1
            if mism <= 10:
                fail('depravity diff %s e=%d cells=%s ens=%s tick=%d mem=%s: asm %s %s ref %s %s'
                     % (label, energy, cells, ens, tick, bytes(mem).hex(), got, gmem.hex(), want, bytes(mref).hex()))
        adj = any(cells[i] == 2 for i in (7, 13, 17, 11))
        empty = any(cells[i] == 0 for i in (7, 13, 17, 11))
        kind = ('armed' if want[1] == 2 else 'arm' if want[1] == 17 and want[0] >> 4 == 3 and adj else
                'boxed' if not empty and not adj else 'gate1' if want[1] == 15 else
                'dir-open' if want[0] >> 4 == 2 and want[1] > 29 else 'other')
        paths[(kind, want[1])] += 1
        maxn[kind] = max(maxn[kind], want[1])
        minn[kind] = min(minn.get(kind, 9999), want[1])
        return gmem, want

    for energy in range(51):
        for j in range(n_per):
            kind = ('bite', 'boxed', 'open', 'any', 'dir-open')[j % 5]
            if kind == 'dir-open':
                cells, ens, tick, pos = _dep_open_view(rng)
                ens[12] = energy
            else:
                cells, ens, tick, pos = _mis_view(rng, kind, energy)
            mem = _mis_mem(rng, energy, pos)
            mem[63] = rng.choice((0, 0, 0x31))
            if kind == 'dir-open':
                mem[0] = rng.getrandbits(8)
            gmem, want = one(cells, ens, tick, pos, energy, mem, kind)
            if want[1] == 17 and want[0] >> 4 == 3 and mem[13 + energy] == 0:
                e1 = max(0, min(50, energy + rng.randint(-4, 11)))
                c2, en2, t2, p2 = _mis_view(rng, rng.choice(('bite', 'boxed', 'open', 'any')), e1)
                one(c2, en2, t2, p2, e1, bytearray(gmem), 'chain')
    for d in range(4):                                      # arm sweep (every stub input), then the k = 0 chain
        for te in range(256):
            for energy in (0, 5, 7, 25, 46, 50):
                cells, ens = [0] * 25, [0] * 25
                cells[12] = 1
                cells[(7, 13, 17, 11)[d]] = 2
                ens[(7, 13, 17, 11)[d]] = te
                ens[12] = energy
                mem = bytearray(rng.getrandbits(8) for _ in range(64))
                mem[13 + energy] = 0
                gmem, want = one(cells, ens, 500, (30, 31), energy, mem, 'arm sweep')
                if te & 63 <= 2 and want[1] == 17:          # k = 0: e0 - 4, e0 - 2, e0 armed; e0 + 2 .. e0 + 10 not
                    for off in (-4, -2, 0, 2, 4, 10):
                        e1 = energy + off
                        if 0 <= e1 <= 50:
                            armed = off <= 0 and gmem[13 + e1] != 0
                            if armed != (off <= 0 and e1 >= 0 and off % 2 == 0) and (13 + e1) < 63:
                                fail('depravity k = 0 slot off %d te %d e0 %d armed=%s' % (off, te, energy, armed))
                            c2, en2, t2, p2 = _mis_view(rng, 'open', e1)
                            one(c2, en2, t2, p2, e1, bytearray(gmem), 'k0 chain')
    for energy in range(4, 17):                             # hold sweep: enemy on a diagonal, no enemy beside me
        for tick in (0, 100, 2979, 2980, 2999):
            for sq in (6, 8, 16, 18):
                cells, ens = [0] * 25, [0] * 25
                cells[12] = 1
                cells[sq] = 2
                ens[sq], ens[12] = 20, energy
                for steps in (0, 3):
                    mem = bytearray(64)
                    mem[1] = steps
                    one(cells, ens, tick, (30, 31), energy, mem, 'hold sweep')
    for energy in range(0, 51):                             # boxed sweep (cap B, every tick the same)
        for tick in (0, 5, 199, 200, 201, 2980):
            for _ in range(6):
                cells, ens, _t, pos = _mis_view(rng, 'boxed', energy)
                ens[12] = energy
                for i in (7, 13, 17, 11):
                    if cells[i] == 1:
                        ens[i] = rng.choice((0, 5, 20, 40, 46, 47, 50))
                mem = _mis_mem(rng, energy, pos)
                one(cells, ens, tick, pos, energy, mem, 'boxed sweep')
    for _ in range(4000):                                   # dir-open sweep: position equals / differs from [4..7], steps, bearing
        energy = rng.randint(4, 16)
        cells, ens, tick, pos = _dep_open_view(rng)
        ens[12] = energy
        mem = bytearray(rng.getrandbits(8) for _ in range(64))
        mem[13 + energy] = 0
        mem[0] = rng.getrandbits(8)
        mem[1] = rng.choice((0, 0, 1, 3, 8))
        if rng.random() < 0.5:
            mem[4:8] = struct.pack('<HH', pos[0], pos[1])
        one(cells, ens, tick, pos, energy, mem, 'dir-open sweep')
    print('  depravity unicorn diff: %d cases, %d mismatches (action, count, memory 0..63, slot 50 == 0)' % (n, mism))
    lines = ['  path (by the reference) / instruction count: cases']
    for (k, c), m in sorted(paths.items()):
        lines.append('    %-9s %3d: %d' % (k, c, m))
    lines.append('  min count per path: ' + ', '.join('%s %d' % kv for kv in sorted(minn.items())))
    lines.append('  max count per path: ' + ', '.join('%s %d' % kv for kv in sorted(maxn.items())))
    print('\n'.join(lines[-2:]))
    if out:
        with open(out, 'w', newline='\n') as f:
            f.write('cases %d mismatches %d\n%s\n' % (n, mism, '\n'.join(lines)))
    return n, mism


def diff_famine(blob, n_per=400, seed=20261126, out=None):
    """Famine vs sim/cells_ref.make_famine(): energies 0..50 x random 64-byte memory x view kinds (bite, boxed,
    open, any), chains on the memory an arming left, an exhaustive arm_tbl sweep (every direction x te 0..255 x
    4 representative energies, reusing the misfortune2_armtbl sweep shape) and a deep-interior fallback sweep
    (every boxed ring/edge pattern x energy, crossing the 6 <= e < 47 / e >= 47 donor floor and the cap B hold /
    lift floors).  Compares action, instruction count and memory bytes 0..63 after the call; registers and
    xmm0..15 are zero at entry, as on the site."""
    import random
    import collections
    import cells_ref
    pol = cells_ref.make_famine()
    r = Runner(blob)
    rng = random.Random(seed)
    n = mism = 0
    paths = collections.Counter()
    maxn = collections.Counter()

    def one(cells, ens, tick, pos, energy, mem, label):
        nonlocal n, mism
        v = V()
        v.cells, v.energy, v.tick, v.energies = cells, energy, tick, ens
        v.x, v.y, v.w, v.h = pos[0], pos[1], 64, 64
        mref = bytearray(mem)
        want = pol(v, mref)[:2]
        got = r.call(view_bytes(tick, energy, cells, ens, (pos[0], pos[1], 64, 64)), energy, mem=bytes(mem),
                     reset_all=True)
        gmem = bytes(r.uc.mem_read(CELLMEM_BASE, 64))
        n += 1
        if got != want or gmem != bytes(mref):
            mism += 1
            if mism <= 10:
                fail('famine diff %s e=%d cells=%s ens=%s tick=%d mem=%s: asm %s %s ref %s %s'
                     % (label, energy, cells, ens, tick, bytes(mem).hex(), got, gmem.hex(), want, bytes(mref).hex()))
        kind = ('armed' if want[1] == 2 else 'arm' if want[1] == 17 and want[0] >> 4 == 3 else
                'cap rule' if want[1] == 80 else label)
        paths[(kind, want[1])] += 1
        maxn[kind] = max(maxn[kind], want[1])
        return gmem, want

    for energy in range(51):
        for j in range(n_per):
            kind = ('bite', 'boxed', 'open', 'any')[j % 4]
            cells, ens, tick, pos = _mis_view(rng, kind, energy)
            mem = _mis_mem(rng, energy, pos)
            gmem, want = one(cells, ens, tick, pos, energy, mem, kind)
            if want[1] == 17 and mem[13 + energy] == 0:            # armed: play the next tick on its memory
                e1 = max(0, min(50, energy + rng.randint(-4, 11)))
                c2, en2, t2, p2 = _mis_view(rng, rng.choice(('bite', 'boxed', 'open', 'any')), e1)
                one(c2, en2, t2, p2, e1, bytearray(gmem), 'chain')
    for d in range(4):                                      # arm sweep: every direction x te 0..255 x 4 energies
        for te in range(256):
            for energy in (0, 7, 25, 50):
                cells, ens = [0] * 25, [0] * 25
                cells[12] = 1
                cells[(7, 13, 17, 11)[d]] = 2
                ens[(7, 13, 17, 11)[d]] = te
                ens[12] = energy
                mem = bytearray(rng.getrandbits(8) for _ in range(64))
                mem[13 + energy] = 0
                one(cells, ens, 500, (30, 31), energy, mem, 'arm sweep')
    # deep-interior fallback sweep: every boxed ring/edge pattern x energy, crossing the e < 47 / e >= 47 floor
    ring = (2, 6, 8, 10, 14, 16, 18, 22)
    edge_pats = (((1, 48), (1, 47), (1, 46), (1, 50)), ((1, 47), (1, 47), (1, 47), (1, 47)),
                 ((1, 50), (1, 48), (1, 20), (1, 49)), ((3, 0), (1, 46), (3, 0), (1, 48)),
                 ((1, 46), (1, 46), (1, 30), (1, 46)))
    for code in itertools.product((0, 1, 2), repeat=8):
        for k, pat in enumerate(edge_pats):
            energy = (5, 6, 30, 46, 47, 48, 50)[(sum(code) + k) % 7]
            cells, ens = [1] * 25, [0] * 25
            for i, c in zip(ring, code):
                cells[i] = c
            for i in range(25):
                ens[i] = 25 if cells[i] in (1, 2) else 0
            for i, (t, e) in zip((7, 13, 17, 11), pat):
                cells[i], ens[i] = t, e
            ens[12] = energy
            mem = bytearray(64)
            mem[8] = (sum(code) * 7 + k) % 51
            one(cells, ens, 500, (30, 31), energy, mem, 'sweep')
    print('  famine unicorn diff: %d cases, %d mismatches (action, count, memory 0..63)' % (n, mism))
    lines = ['  path (by the reference) / instruction count: cases']
    for (k, c), m in sorted(paths.items()):
        lines.append('    %-6s %3d: %d' % (k, c, m))
    lines.append('  longest count per path: ' + ', '.join('%s %d' % kv for kv in sorted(maxn.items())))
    print('\n'.join(lines))
    if out:
        with open(out, 'w', newline='\n') as f:
            f.write('cases %d mismatches %d\n%s\n' % (n, mism, '\n'.join(lines)))
    return n, mism


DOCTRINE_K = ('kEnemy', 'kRefill', 'kNearLo', 'kNearHi', 'kFriendOrtho', 'kHoldRingLo', 'kHoldRingHi')
DOCTRINE_DEAD = ('kRingE1', 'kRingE2', 'kRingZ1', 'kRingZ2', 'ring_e', 'ring_z', 'cap_tbl', 'c2e_tbl', 'c2z_tbl',
                  'en_up', 'en_right', 'en_down', 'en_left', 'e6_tbl', 'dir_tbl', 'row_tbl')


def check_doctrine(path, blob, syms, lst):
    """Doctrine (plans/doctrine-cell/benchmark-report.md section 5): generated source, written fresh rather than
    spliced from gen_misfortune2 (US-1: no dead Cap B tables -- none of DOCTRINE_DEAD may be defined), aligned
    SSE constants, table bytes (k16_tbl / pat1_tbl / arm_tbl reused unchanged from the arm_tbl variant; bite_tbl
    from lib_asm; act_tbl / thr_tbl from lib_refill), one FF 24 C5 arm jump, a global T_NOFEED tick gate
    ahead of any FEED, no Cap B padding (`times 25/31 xor`), 0x67 on every esi-indexed operand, no rsi-indexed
    memory operand."""
    import gen_doctrine as D
    src = open(path).read()
    if src != D.generate():
        fail('doctrine.asm differs from gen_doctrine.generate()')
    for k in DOCTRINE_K:
        if syms[k] % 16:
            fail('doctrine %s at 0x%x is not 16-byte aligned' % (k, syms[k]))
    for name in DOCTRINE_DEAD:
        if ('\n%s:' % name) in src:
            fail('doctrine: dead Cap B / sequential-arm table leftover present: %r (US-1)' % name)
    if src.count('times 25 xor\t\tr11d, r11d') or src.count('times 31 xor\t\tr11d, r11d'):
        fail('doctrine: Cap B pull/miss padding present; Doctrine must not use the padded cap rule')
    need = 'cmp\t\tdword [rdi + VIEW_TICK], %d\n\tjb\t\trest' % D.T_NOFEED
    if need not in src:
        fail('doctrine: missing the global zero-feed tick gate %r' % need)
    if src.index(need) < src.index('\nboxed:\n'):
        fail('doctrine: the T_NOFEED gate must be inside boxed: (REQ-002: split/refill/walker are not feed-gated)')

    def tb(name, n):
        o = syms[name] - CODE_BASE
        return blob[o:o + n]
    import lib_armed
    import lib_asm
    import lib_refill
    act, thr = lib_refill.refill_tables(D.REFILL_MIN, D.THREAT_MIN)
    want = {'k16_tbl': bytes(lib_armed.k_of(te, D.K_MAX) * 16 for te in range(256)),
            'pat1_tbl': b''.join(lib_armed.pattern_row(d, k) for d in range(4) for k in range(D.K_MAX + 1)),
            'arm_tbl': b''.join(struct.pack('<Q', syms['arm_' + n.lower()]) for n in D.ARM_STUBS),
            'dir_idx': bytes(D.IDX), 'act_tbl_end': b'', 'thr_tbl_end': b''}
    del want['act_tbl_end'], want['thr_tbl_end']
    for tname, w in want.items():
        if tb(tname, len(w)) != w:
            fail('doctrine %s bytes differ from the generator' % tname)
    bt = blob[syms['bite_tbl'] - CODE_BASE:syms['bite_tbl_end'] - CODE_BASE]
    want_bt = bytearray(len(bt))
    for m, a in lib_asm.bite_table().items():
        want_bt[m] = a
    if bytes(bt) != bytes(want_bt):
        fail('doctrine bite_tbl bytes differ from lib_asm.bite_table()')
    at = blob[syms['act_tbl'] - CODE_BASE:syms['act_tbl_end'] - CODE_BASE]
    tt = blob[syms['thr_tbl'] - CODE_BASE:syms['thr_tbl_end'] - CODE_BASE]
    want_at, want_tt = bytearray(len(at)), bytearray([255] * len(tt))
    for m, a in act.items():
        want_at[m] = a
    for m, v in thr.items():
        want_tt[m] = v
    if bytes(at) != bytes(want_at) or bytes(tt) != bytes(want_tt):
        fail('doctrine act_tbl / thr_tbl bytes differ from lib_refill.refill_tables(REFILL_MIN, THREAT_MIN)')
    ents = struct.unpack('<4Q', tb('arm_tbl', 32))
    stubs = [syms['arm_' + nm.lower()] for nm in D.ARM_STUBS]
    if list(ents) != stubs or len(set(stubs)) != 4 or not all(syms['arm'] < e < syms['boxed'] for e in ents):
        fail('doctrine arm_tbl entries %s are not the 4 distinct stub labels %s between arm: and boxed:'
             % ([hex(x) for x in ents], [hex(x) for x in stubs]))
    jm = []
    for line in open(lst):
        parts = line.rstrip('\n').split(None, 3)
        if len(parts) == 4 and parts[3].split(';', 1)[0].split()[:1] == ['jmp'] and 'arm_tbl' in parts[3]:
            jm.append(parts)
    if len(jm) != 1 or 'FF24C5' not in jm[0][2].upper():
        fail('doctrine arm: indirect jump is not exactly one FF 24 C5 (jmp [arm_tbl + rax*8]): %r' % jm)
    bad = sorted({b for b in bt if b != 0 and not 0x30 <= b <= 0x33})
    if bad:
        fail('doctrine bite_tbl has actions outside 0 / ACT_EAT..+3: %s' % bad[:10])
    esi_lines = rsi_mem = 0
    for line in open(lst):
        parts = line.rstrip('\n').split(None, 3)
        if len(parts) < 4:
            continue
        code = parts[3].split(';', 1)[0]
        m = re.search(r'\[([^\]]*)\]', code)
        if not m:
            continue
        ops = m.group(1).lower()
        if re.search(r'\besi\b', ops):
            esi_lines += 1
            if not parts[2].upper().startswith('67'):
                fail('doctrine: esi-indexed operand without the 0x67 prefix: %r' % line.strip())
        if re.search(r'\brsi\b', ops) and not code.strip().lower().startswith('lea'):
            rsi_mem += 1
            fail('doctrine: rsi-indexed memory operand: %r' % line.strip())
    print('  esi-indexed memory operands: %d, all with 0x67; rsi-indexed: %d; arm_tbl 17-insn first bite; '
          'T_NOFEED %d gate inside boxed:; no Cap B tables/padding; K_LONG %d, K_SHORT %d, HOLD_MIN %d, FEED_MIN %d, FEED_CEIL %d'
          % (esi_lines, rsi_mem, D.T_NOFEED, D.K_LONG, D.K_SHORT, D.HOLD_MIN, D.FEED_MIN, D.FEED_CEIL))


def _doctrine_boxed_view(rng, friends, energies=None, pos=None, ring_enemies=()):
    """A boxed view (every orthogonal neighbour friend or wall, no adjacent enemy): `friends` is the set of
    directions (0 up, 1 right, 2 down, 3 left) that are CELL_FRIEND; the rest of the ring is a mix of friend
    and wall so gate 1 still reads it as boxed (no empty neighbour) and no diagonal/adjacent square holds an
    enemy (a boxed cell's enemies, if any, are two squares away and irrelevant to this path). `ring_enemies` is
    a set of outer-ring squares (2, 6, 8, 10, 14, 16, 18, 22) to force to CELL_ENEMY for the REQ-001 ring-enemy
    gate / HOLD_FLOOR branch; any ring square not listed stays friend/wall as before (never enemy or empty)."""
    idx = (7, 13, 17, 11)
    cells = [0] * 25
    cells[12] = 1
    ens = [0] * 25
    for d in range(4):
        cells[idx[d]] = 1 if d in friends else rng.choice((1, 3))
        if cells[idx[d]] == 1:
            ens[idx[d]] = energies[d] if energies else rng.randint(0, 50)
    for sq in (2, 6, 8, 10, 14, 16, 18, 22):           # keep the rest of the ring free of enemies and empties
        if sq in ring_enemies:
            cells[sq] = 2
        else:
            cells[sq] = rng.choice((1, 1, 3))
            if cells[sq] == 1:
                ens[sq] = rng.randint(0, 50)
    ens[12] = 0
    return cells, ens, pos or (rng.randint(0, 63), rng.randint(0, 63))


def diff_doctrine(blob, n_per=300, seed=20261127, out=None):
    """Doctrine vs sim/cells_ref.make_doctrine(): energies 0..50 x random 64-byte memory x view kinds (bite,
    boxed, open, any) via _mis_view/_mis_mem (shared with Misfortune/Famine: same memory layout), an exhaustive
    arm_tbl sweep (every direction x te 0..255 x 4 energies), a diagonal-threat / hold_split sweep, a walker /
    settled / rotate sweep over mem[0] bearing x mem[1] steps x mem[4:8] position (matching / not matching the
    view's own position), and an exhaustive boxed sweep: every subset of {up, right, down, left} as friends vs
    wall, ticks straddling T_NOFEED, energies straddling FEED_MIN, and friend energies straddling FEED_CEIL.
    Plus two REQ-001 ring-enemy gate / HOLD_FLOOR sweeps: every one of the 8 outer-ring squares (each shared by
    one or two directions) forced to CELL_ENEMY, crossed with owners-only vs. all-four friends, friend energies
    straddling HOLD_FLOOR, ticks around T_NOFEED and own energies around FEED_MIN; and a priority-order sweep
    (every nonempty subset of directions friended, each with an enemy on its own exclusive ring square at
    HOLD_FLOOR) confirming UP/RIGHT/DOWN/LEFT precedence when more than one direction qualifies.
    Compares action, instruction count and memory bytes 0..63; registers and xmm0..15 are zero at entry."""
    import random
    import itertools
    import collections
    import cells_ref
    import gen_doctrine as D
    pol = cells_ref.make_doctrine()
    r = Runner(blob)
    rng = random.Random(seed)
    n = mism = 0
    paths = collections.Counter()
    maxn = collections.Counter()

    def one(cells, ens, tick, pos, energy, mem, label, rand=None):
        nonlocal n, mism
        if rand is None:
            rand = rng.getrandbits(8)
        v = V()
        v.cells, v.energy, v.tick, v.energies, v.rand = cells, energy, tick, ens, rand
        v.x, v.y, v.w, v.h = pos[0], pos[1], 64, 64
        mref = bytearray(mem)
        want = pol(v, mref)[:2]
        got = r.call(view_bytes(tick, energy, cells, ens, (pos[0], pos[1], 64, 64), rand=rand), energy,
                     mem=bytes(mem), reset_all=True)
        gmem = bytes(r.uc.mem_read(CELLMEM_BASE, 64))
        n += 1
        if got != want or gmem != bytes(mref):
            mism += 1
            if mism <= 10:
                fail('doctrine diff %s e=%d cells=%s ens=%s tick=%d rand=%d mem=%s: asm %s %s ref %s %s'
                     % (label, energy, cells, ens, tick, rand, bytes(mem).hex(), got, gmem.hex(), want, bytes(mref).hex()))
        kind = ('armed' if want[1] == 2 else 'arm' if want[1] == 17 and want[0] >> 4 == 3 else
                'walk' if want[1] == 38 else label)
        paths[(kind, want[1])] += 1
        maxn[kind] = max(maxn[kind], want[1])
        return gmem, want

    for energy in range(51):
        for j in range(n_per):
            kind = ('bite', 'boxed', 'open', 'any')[j % 4]
            cells, ens, tick, pos = _mis_view(rng, kind, energy)
            mem = _mis_mem(rng, energy, pos)
            one(cells, ens, tick, pos, energy, mem, kind)
    for d in range(4):                                      # arm sweep: every direction x te 0..255 x 4 energies
        for te in range(256):
            for energy in (0, 7, 25, 50):
                cells, ens = [0] * 25, [0] * 25
                cells[12] = 1
                cells[(7, 13, 17, 11)[d]] = 2
                ens[(7, 13, 17, 11)[d]] = te
                ens[12] = energy
                mem = bytearray(rng.getrandbits(8) for _ in range(64))
                mem[13 + energy] = 0
                one(cells, ens, 500, (30, 31), energy, mem, 'arm sweep')
    for energy in range(4, 17):                              # diagonal-threat / hold_split sweep
        for tick in (0, 50, 100, 2980):
            for sq in (6, 8, 16, 18):
                cells, ens = [0] * 25, [0] * 25
                cells[12] = 1
                cells[sq] = 2
                ens[sq], ens[12] = 20, energy
                for steps in (0, 3):
                    mem = bytearray(64)
                    mem[1] = steps
                    one(cells, ens, tick, (30, 31), energy, mem, 'threat sweep')
    for _ in range(4000):                                    # walker / settled / rotate sweep
        energy = rng.randint(4, 16)
        while True:
            cells = [rng.choice((0, 0, 1, 1, 1, 3)) for _ in range(25)]
            cells[12] = 1
            if any(cells[i] == 0 for i in (7, 13, 17, 11)) and not any(cells[i] == 2 for i in range(25)):
                break
        ens = [rng.randint(1, 50) if cc == 1 else 0 for cc in cells]
        ens[12] = energy
        pos = (rng.randint(0, 63), rng.randint(0, 63))
        mem = bytearray(rng.getrandbits(8) for _ in range(64))
        mem[13 + energy] = 0
        mem[0] = rng.getrandbits(8)
        mem[1] = rng.choice((0, 0, 1, 3, 8))
        if rng.random() < 0.5:
            mem[4:8] = struct.pack('<HH', pos[0], pos[1])
        one(cells, ens, rng.choice((0, 50, 500, 2980)), pos, energy, mem, 'walker sweep')
    for nf in range(5):                                      # exhaustive boxed sweep: every friend subset
        for friends in itertools.combinations(range(4), nf):
            for tick in (0, 99, 100, 101, 2980):
                for energy in (0, 5, 6, 7, 50):
                    for fe in (0, 40, 47, 48, 49, 50):
                        mem = bytearray(64)
                        mem[13 + energy] = 0
                        cells, ens, pos = _doctrine_boxed_view(rng, friends, energies=[fe] * 4)
                        one(cells, ens, tick, pos, energy, mem, 'boxed sweep')
    for sq in sorted({s for sqs in D.HOLD_RING.values() for s in sqs}):          # REQ-001 ring-enemy gate / HOLD_FLOOR
        owners = [d for d in range(4) if sq in D.HOLD_RING[D.DIRN[d]]]           # 1 or 2 owning directions
        for friends in (tuple(owners), (0, 1, 2, 3)):
            for fe in (0, 40, 47, 48, 49, 50):
                for tick in (99, 100, 2980):
                    for energy in (0, 5, 6, 7, 50):
                        mem = bytearray(64)
                        mem[13 + energy] = 0
                        cells, ens, pos = _doctrine_boxed_view(rng, friends, energies=[fe] * 4, ring_enemies={sq})
                        one(cells, ens, tick, pos, energy, mem, 'ring sweep')
    own_sq = {0: 2, 1: 14, 2: 22, 3: 10}                  # each direction's own exclusive (non-shared) square
    for nf in range(1, 5):                                # priority order: which friended direction's ring wins
        for dirs in itertools.combinations(range(4), nf):
            cells, ens, pos = _doctrine_boxed_view(rng, dirs, energies=[49] * 4,
                                                     ring_enemies={own_sq[d] for d in dirs})
            one(cells, ens, 2980, pos, 50, bytearray(64), 'ring priority sweep')
    print('  doctrine unicorn diff: %d cases, %d mismatches (action, count, memory 0..63)' % (n, mism))
    lines = ['  path (by the reference) / instruction count: cases']
    for (k, c), m in sorted(paths.items()):
        lines.append('    %-9s %3d: %d' % (k, c, m))
    lines.append('  max count per path: ' + ', '.join('%s %d' % kv for kv in sorted(maxn.items())))
    print('\n'.join(lines[-2:]))
    if out:
        with open(out, 'w', newline='\n') as f:
            f.write('cases %d mismatches %d\n%s\n' % (n, mism, '\n'.join(lines)))
    return n, mism


DYSPHORIA_K = ('kEnemy', 'kRefill', 'kNearLo', 'kNearHi', 'kOpen7', 'kFriendOrtho', 'kE48', 'kE49', 'kE50',
               'kHoldRingLo', 'kHoldRingHi', 'kEmptyRingLo', 'kEmptyRingHi')
DYSPHORIA_SYNC = ('K_ROOT', 'K_LONG', 'K_SHORT', 'K_MAX', 'REFILL_MIN', 'THREAT_MIN', 'HOLD_MIN', 'T_NOFEED',
                  'FEED_MIN', 'FEED_CEIL', 'FEED_MARGIN', 'LIFT_DONOR_MIN', 'LIFT_LO', 'LIFT_HI', 'HOLD_FLOOR')


def check_dysphoria(path, blob, syms, lst):
    """Dysphoria (plans/siectf-dethrone/build/requirements.md REQ-001/REQ-002): generated source, generator
    constants equal sim/cells_ref DYSPHORIA_*, aligned SSE constants, every table's bytes equal its builder's,
    one FF 24 C5 arm jump with 4 stubs between arm: and orient:, the T_NOFEED gate inside boxed:, no VIEW_RAND
    read, byte 3 never written, 0x67 on every esi-indexed operand and no rsi-indexed memory operand."""
    import gen_dysphoria as D
    import lib_armed
    import lib_asm
    import lib_refill
    import lib_walker as WK
    import cells_ref
    src = open(path).read()
    if src != D.generate():
        fail('dysphoria.asm differs from gen_dysphoria.generate()')
    for k in DYSPHORIA_SYNC:
        if getattr(D, k) != getattr(cells_ref, 'DYSPHORIA_' + k):
            fail('dysphoria: gen_dysphoria.%s = %r but cells_ref.DYSPHORIA_%s = %r'
                 % (k, getattr(D, k), k, getattr(cells_ref, 'DYSPHORIA_' + k)))
    for k in DYSPHORIA_K:
        if syms[k] % 16:
            fail('dysphoria %s at 0x%x is not 16-byte aligned' % (k, syms[k]))
    need = 'cmp\t\tdword [rdi + VIEW_TICK], %d\n\tjb\t\trest' % D.T_NOFEED
    if need not in src or src.index(need) < src.index('\nboxed:\n'):
        fail('dysphoria: the T_NOFEED %d gate must exist and sit inside boxed:' % D.T_NOFEED)
    if 'VIEW_RAND' in src.split('; ---- constants')[0].split('\nstart:\n', 1)[1]:
        fail('dysphoria: reads VIEW_RAND (the random 8-step scout rule is removed, REQ-003)')
    if 'CELLMEM_BASE + 3]' in src:
        fail('dysphoria: byte 3 (MEM_SPARE) must stay reserved')

    def tb(name, n):
        o = syms[name] - CODE_BASE
        return blob[o:o + n]
    want = {'k16_tbl': bytes(D.k_of(te) * 16 for te in range(256)),
            'pat1_tbl': b''.join(lib_armed.pattern_row(d, k) for d in range(4) for k in range(D.K_MAX + 1)),
            'arm_tbl': b''.join(struct.pack('<Q', syms['arm_' + n.lower()]) for n in D.ARM_STUBS),
            'dir_idx': bytes(D.IDX), 'd2_tbl': bytes(WK.D2_TBL),
            'open_lo': bytes(WK.open_lo(m) for m in range(256)), 'open_hi': bytes(WK.open_hi(m) for m in range(256)),
            'dir_pick_tbl': bytes(WK.dir_pick(i) for i in range(1024))}
    for tname, w in want.items():
        if tb(tname, len(w)) != w:
            fail('dysphoria %s bytes differ from the generator' % tname)
    bt = blob[syms['bite_tbl'] - CODE_BASE:syms['bite_tbl_end'] - CODE_BASE]
    want_bt = bytearray(len(bt))
    for m, a in lib_asm.bite_table().items():
        want_bt[m] = a
    if bytes(bt) != bytes(want_bt):
        fail('dysphoria bite_tbl bytes differ from lib_asm.bite_table()')
    act, thr = lib_refill.refill_tables(D.REFILL_MIN, D.THREAT_MIN)
    at = blob[syms['act_tbl'] - CODE_BASE:syms['act_tbl_end'] - CODE_BASE]
    tt = blob[syms['thr_tbl'] - CODE_BASE:syms['thr_tbl_end'] - CODE_BASE]
    want_at, want_tt = bytearray(len(at)), bytearray([255] * len(tt))
    for m, a in act.items():
        want_at[m] = a
    for m, v in thr.items():
        want_tt[m] = v
    if bytes(at) != bytes(want_at) or bytes(tt) != bytes(want_tt):
        fail('dysphoria act_tbl / thr_tbl bytes differ from lib_refill.refill_tables(REFILL_MIN %d)' % D.REFILL_MIN)
    ents = struct.unpack('<4Q', tb('arm_tbl', 32))
    if len(set(ents)) != 4 or not all(syms['arm'] < e < syms['orient'] for e in ents):
        fail('dysphoria arm_tbl entries are not 4 distinct stubs between arm: and orient:')
    jm, esi_lines = [], 0
    for line in open(lst):
        parts = line.rstrip('\n').split(None, 3)
        if len(parts) < 4:
            continue
        code = parts[3].split(';', 1)[0]
        if code.split()[:1] == ['jmp'] and 'arm_tbl' in code:
            jm.append(parts)
        m = re.search(r'\[([^\]]*)\]', code)
        if not m:
            continue
        ops = m.group(1).lower()
        if re.search(r'\besi\b', ops):
            esi_lines += 1
            if not parts[2].upper().startswith('67'):
                fail('dysphoria: esi-indexed operand without the 0x67 prefix: %r' % line.strip())
        if re.search(r'\brsi\b', ops) and not code.strip().lower().startswith('lea'):
            fail('dysphoria: rsi-indexed memory operand: %r' % line.strip())
    if len(jm) != 1 or 'FF24C5' not in jm[0][2].upper():
        fail('dysphoria arm: indirect jump is not exactly one FF 24 C5: %r' % jm)
    print('  esi-indexed operands: %d, all 0x67; K_ROOT %d K_LONG %d K_SHORT %d K_MAX %d REFILL_MIN %d T_NOFEED %d'
          % (esi_lines, D.K_ROOT, D.K_LONG, D.K_SHORT, D.K_MAX, D.REFILL_MIN, D.T_NOFEED))


def _dys_board_view(x, y, w, h, energy=10):
    """Empty board around (x, y): off-board squares are CELL_WALL (the tick-0 orientation view)."""
    cells = [3 if not (0 <= x + i % 5 - 2 < w and 0 <= y + i // 5 - 2 < h) else 0 for i in range(25)]
    cells[12] = 1
    ens = [0] * 25
    ens[12] = energy
    return cells, ens


def _dys_boxed_view(rng, friends, energies, ring_enemies=(), ring_empties=()):
    """Boxed: orthogonal squares friend (energies[d]) or wall, never empty/enemy; ring squares forced enemy/empty
    as listed, else friend/wall; the 12 squares the boxed path never reads are random."""
    idx = (7, 13, 17, 11)
    cells = [rng.choice((0, 1, 2, 3)) for _ in range(25)]
    ens = [rng.randint(1, 50) if c in (1, 2) else 0 for c in cells]
    cells[12], ens[12] = 1, 0
    for d in range(4):
        cells[idx[d]] = 1 if d in friends else 3
        ens[idx[d]] = energies[d] if d in friends else 0
    for sq in (2, 6, 8, 10, 14, 16, 18, 22):
        if sq in ring_enemies:
            cells[sq], ens[sq] = 2, 20
        elif sq in ring_empties:
            cells[sq], ens[sq] = 0, 0
        else:
            cells[sq] = rng.choice((1, 1, 3))
            ens[sq] = rng.randint(1, 50) if cells[sq] == 1 else 0
    return cells, ens


def diff_dysphoria(blob, n_per=400, seed=20261130, out=None, quiet=False):
    """Dysphoria vs sim/cells_ref.make_dysphoria() on action, instruction count and memory bytes 0..63:
    random views x random memory for e 0..50; an exhaustive arm sweep (4 directions x te 0..255 x 4 energies);
    a diagonal-threat sweep; every tick-0 orientation on 64x64 and 32x48 boards; a walker/settled/later-child
    sweep (bearing x steps x flags x position matching (x | y << 16) + 1 or not); and boxed sweeps (friend subsets
    x ticks around T_NOFEED x donor/friend energies; gradient margin donor - target in {2, 3, 4} and FEED_CEIL;
    every ring square empty / enemy / both x friend energies 45..50 x donors around LIFT_DONOR_MIN; Lift vs Hold
    priority).  Returns (cases, mismatches); quiet=True never calls fail() (planted-mutant runs)."""
    import random
    import itertools
    import collections
    import cells_ref
    pol = cells_ref.make_dysphoria()
    r = Runner(blob)
    rng = random.Random(seed)
    n = mism = 0
    maxn = collections.Counter()
    report = (lambda m: None) if quiet else fail

    def one(cells, ens, tick, pos, energy, mem, label, wh=(64, 64)):
        nonlocal n, mism
        rand = rng.getrandbits(8)
        v = V()
        v.cells, v.energy, v.tick, v.energies, v.rand = cells, energy, tick, ens, rand
        v.x, v.y, v.w, v.h = pos[0], pos[1], wh[0], wh[1]
        mref = bytearray(mem)
        want = pol(v, mref)[:2]
        got = r.call(view_bytes(tick, energy, cells, ens, (pos[0], pos[1], wh[0], wh[1]), rand=rand), energy,
                     mem=bytes(mem), reset_all=True)
        gmem = bytes(r.uc.mem_read(CELLMEM_BASE, 64))
        n += 1
        maxn[label] = max(maxn[label], want[1])
        if got != want or gmem != bytes(mref):
            mism += 1
            if mism <= 10:
                report('dysphoria diff %s e=%d cells=%s ens=%s tick=%d pos=%s wh=%s mem=%s: asm %s %s ref %s %s'
                       % (label, energy, cells, ens, tick, pos, wh, bytes(mem).hex(), got, gmem.hex(), want,
                          bytes(mref).hex()))

    for energy in range(51):                                     # random views x random memory
        for jj in range(n_per):
            kind = ('bite', 'boxed', 'open', 'any')[jj % 4]
            cells, ens, tick, pos = _mis_view(rng, kind, energy)
            one(cells, ens, rng.choice((tick, 0, 119, 120)), pos, energy, _mis_mem(rng, energy, pos), kind)
    for d in range(4):                                           # arm sweep
        for te in range(256):
            for energy in (0, 7, 25, 50):
                cells, ens = [0] * 25, [0] * 25
                cells[12], cells[(7, 13, 17, 11)[d]] = 1, 2
                ens[(7, 13, 17, 11)[d]], ens[12] = te, energy
                mem = bytearray(rng.getrandbits(8) for _ in range(64))
                mem[13 + energy] = 0
                one(cells, ens, 500, (30, 31), energy, mem, 'arm sweep')
    for energy in range(4, 17):                                  # diagonal-threat sweep
        for tick in (0, 50, 120, 2980):
            for sq in (6, 8, 16, 18):
                for steps in (0, 3):
                    cells, ens = [0] * 25, [0] * 25
                    cells[12], cells[sq], ens[sq], ens[12] = 1, 2, 20, energy
                    mem = bytearray(64)
                    mem[1] = steps
                    one(cells, ens, tick, (30, 31), energy, mem, 'threat sweep')
    for w, h in ((64, 64), (32, 48)):                            # every tick-0 orientation
        for y in range(h):
            for x in range(w):
                cells, ens = _dys_board_view(x, y, w, h)
                one(cells, ens, 0, (x, y), 10, bytearray(64), 'orient sweep', wh=(w, h))
    for _ in range(8000):                                        # walker / settled / later-child sweep
        energy = rng.randint(4, 16)
        while True:
            cells = [rng.choice((0, 0, 1, 1, 1, 3)) for _ in range(25)]
            cells[12] = 1
            if any(cells[i] == 0 for i in (7, 13, 17, 11)):
                break
        ens = [rng.randint(1, 50) if c == 1 else 0 for c in cells]
        ens[12] = energy
        pos = (rng.randint(0, 63), rng.randint(0, 63))
        mem = bytearray(rng.getrandbits(8) for _ in range(64))
        mem[13 + energy] = 0
        mem[1] = rng.choice((0, 0, 1, 3, 8, 10))
        mem[2] = rng.choice((0, 1, 3, 7, 11, 15, rng.getrandbits(8)))
        if rng.random() < 0.5:
            mem[4:8] = struct.pack('<I', (pos[0] | pos[1] << 16) + 1)
        one(cells, ens, rng.choice((0, 50, 500, 2980)), pos, energy, mem, 'walker sweep')
    for nf in range(5):                                          # boxed: friend subsets x ticks x energies
        for friends in itertools.combinations(range(4), nf):
            for tick in (0, 119, 120, 121, 2980):
                for energy in (0, 5, 6, 7, 8, 9, 48, 50):
                    for fe in (0, 30, 44, 45, 46, 47, 48, 49, 50):
                        cells, ens = _dys_boxed_view(rng, friends, [fe] * 4)
                        mem = bytearray(64)
                        one(cells, ens, tick, (rng.randint(0, 63), rng.randint(0, 63)), energy, mem, 'boxed sweep')
    for d in range(4):                                           # gradient margin + FEED_CEIL
        for target in range(0, 50):
            for delta in (2, 3, 4):
                energy = target + delta
                if energy > 50:
                    continue
                fe = [50] * 4
                fe[d] = target
                cells, ens = _dys_boxed_view(rng, (0, 1, 2, 3), fe)
                one(cells, ens, 2980, (30, 31), energy, bytearray(64), 'margin sweep')
    for sq in (2, 6, 8, 10, 14, 16, 18, 22):                     # Lift / Hold over every ring square
        partner = {2: 6, 6: 8, 8: 2, 10: 6, 14: 8, 16: 18, 18: 22, 22: 16}[sq]   # another square of a shared ring
        for kind in ('empty', 'enemy', 'both'):
            enem = {sq} if kind in ('enemy', 'both') else set()
            empt = {sq} if kind == 'empty' else ({partner} if kind == 'both' else set())
            for fe in (45, 46, 47, 48, 49, 50):
                for energy in (5, 6, 7, 48, 50):
                    cells, ens = _dys_boxed_view(rng, (0, 1, 2, 3), [fe] * 4, enem, empt)
                    one(cells, ens, 2980, (30, 31), energy, bytearray(64), 'ring sweep')
    own = {0: 2, 1: 14, 2: 22, 3: 10}                            # each direction's exclusive ring square
    for nf in range(1, 5):                                       # Lift vs Hold priority
        for dirs in itertools.combinations(range(4), nf):
            for lift_dir in (None,) + dirs:
                enem = {own[d] for d in dirs if d != lift_dir}
                empt = {own[lift_dir]} if lift_dir is not None else set()
                fe = [48 if d != lift_dir else 47 for d in range(4)]
                cells, ens = _dys_boxed_view(rng, (0, 1, 2, 3), fe, enem, empt)
                one(cells, ens, 2980, (30, 31), 48, bytearray(64), 'priority sweep')
    line = '  dysphoria unicorn diff: %d cases, %d mismatches (action, count, memory 0..63)' % (n, mism)
    mx = '  max count per sweep: ' + ', '.join('%s %d' % kv for kv in sorted(maxn.items()))
    if not quiet:
        print(line)
        print(mx)
        if n < 40000:
            fail('dysphoria: only %d Unicorn cases (REQ-007 needs >= 40,000)' % n)
        if max(maxn.values()) >= 150:
            fail('dysphoria: a path reaches %d instructions (REQ-001 needs < 150)' % max(maxn.values()))
        if out:
            with open(out, 'w', newline='\n') as f:
                f.write(line + '\n' + mx + '\n')
    return n, mism


DYSPHORIA_MUTANTS = (                       # (name, source transform); every one must be caught
    ('orient: rotation always CW', lambda D, s: s.replace('\tmov\t\tedx, 3\n', '\tmov\t\tedx, 1\n', 1)),
    ('orient: dR wins ties with dU', lambda D, s: s.replace('\tjbe\t\t.o_d', '\tjb\t\t.o_d', 1)),
    ('position tag not +1', lambda D, s: s.replace('\tinc\t\tecx', '\ttest\t\tecx, ecx', 1)),
    ('gradient margin 3 -> 2', lambda D, s: s.replace('lea\t\tr9d, [r8 + 3]', 'lea\t\tr9d, [r8 + 2]', 1)),
    ('T_NOFEED 120 -> 100', lambda D, s: s.replace('dword [rdi + VIEW_TICK], 120', 'dword [rdi + VIEW_TICK], 100', 1)),
    ('empty-ring lift disabled', lambda D, s: s.replace('test\t\tr11d, r11d\n\tjz\t\thold',
                                                        'test\t\tr11d, r11d\n\tjmp\t\thold', 1)),
    ('hold ignores the empty-ring gate', lambda D, s: s.replace('\tjnz\t\t.n_hup\n', '', 1)),
    ('slot 50 not cleared (UP stub)', lambda D, s: s.replace('\tmov\t\tbyte [abs CELLMEM_BASE + 63], 0',
                                                             '\tcmp\t\tbyte [abs CELLMEM_BASE + 63], 0', 1)),
    ('K_MAX + 1', lambda D, s: D.generate(k_max=D.K_MAX + 1)),
    ('REFILL_MIN + 2', lambda D, s: D.generate(refill_min=D.REFILL_MIN + 2)),
)


def dysphoria_mutant_units():
    """[(unit, source)] of the planted mutants that change the generated source (see mutants_dysphoria)."""
    import gen_dysphoria as D
    base = D.generate()
    return [('dysphoria_mut%02d' % i, src) for i, src in enumerate(mut(D, base) for _, mut in DYSPHORIA_MUTANTS)
            if src != base]


def mutants_dysphoria():
    """REQ-007: each planted mutant must assemble-fail, fault, or produce >= 1 Unicorn mismatch."""
    import gen_dysphoria as D
    base = D.generate()
    for i, (name, mut) in enumerate(DYSPHORIA_MUTANTS):
        src = mut(D, base)
        if src == base:
            fail('dysphoria mutant %r: pattern not found (generator changed?)' % name)
            continue
        try:
            _, mism = diff_dysphoria(load_variant(src, 'dysphoria_mut%02d' % i)[0], n_per=20, quiet=True)
            caught, detail = mism > 0, '%d mismatches' % mism
        except NotAssembled:
            raise
        except Exception as ex:                       # assemble failure or Unicorn fault: also a catch
            caught, detail = True, 'raised %s' % type(ex).__name__
        print('  mutant %-34s: %s (%s)' % (name, 'CAUGHT' if caught else 'NOT CAUGHT', detail))
        if not caught:
            fail('dysphoria planted mutant %r was not caught' % name)


def select_files(only):
    """The cell sources to check: every cells/*.asm and cells/calib/*.asm, or the basenames in `only`."""
    files = sorted(os.path.join(SRC, f) for f in os.listdir(SRC) if f.endswith('.asm'))
    calib = os.path.join(SRC, 'calib')
    if os.path.isdir(calib):                    # a narrowed CELLS_SRC may hold only generated cells
        files += sorted(os.path.join(calib, f) for f in os.listdir(calib) if f.endswith('.asm'))
    if only:
        avail = {os.path.splitext(os.path.basename(p))[0] for p in files}
        bad_names = [n for n in only if n not in avail]
        if bad_names:
            print('unknown cell(s): %s\navailable: %s' % (', '.join(bad_names), ', '.join(sorted(avail))))
            sys.exit(2)
        files = [p for p in files if os.path.splitext(os.path.basename(p))[0] in only]
    return files


def units(files):
    """[(unit, full NASM input)] for these cells plus the generated variants their checks load."""
    out = []
    for p in files:
        name = os.path.splitext(os.path.basename(p))[0]
        out.append((name, full_source(open(p, 'rb').read(), name)))
    names = {os.path.splitext(os.path.basename(p))[0] for p in files}
    extra = []
    if names & set(VEX_OF):
        extra.append(('vex_selftest', VEX_SELFTEST))
    if 'dysphoria' in names:
        extra += dysphoria_mutant_units()
    if 'dogma' in names:
        import test_dogma
        extra += test_dogma.variant_units()
    return out + [(u, full_source(src, u)) for u, src in extra]


def emit(files):
    """Stage 1: write each unit's NASM input to cells/build/ and list the units in manifest.txt."""
    os.makedirs(BUILD, exist_ok=True)
    todo = units(files)
    for unit, full in todo:
        path = unit_path(unit, '.full.asm')
        if not os.path.exists(path) or open(path, 'rb').read() != full:
            with open(path, 'wb') as f:
                f.write(full)
    with open(MANIFEST, 'w', newline='\n') as f:
        f.write(''.join(u + '\n' for u, _ in todo))
    print('emitted %d unit(s) to %s' % (len(todo), os.path.relpath(MANIFEST, ROOT)))
    return 0


def main():
    import argparse
    ap = argparse.ArgumentParser(description='Check cells (default: all).  Stages: emit, then cells/assemble.sh '
                                             '(NASM), then check; cells/check.sh runs all three.')
    ap.add_argument('stage', nargs='?', choices=('emit', 'check'), default='check',
                    help='emit: write the NASM inputs; check: check the assembled outputs (default)')
    ap.add_argument('--only', action='append', default=[], metavar='NAME',
                    help='check only these cells (comma-separated or repeated; basename without .asm)')
    ap.add_argument('--all', action='store_true', help='check every cell (the default)')
    opts = ap.parse_args()
    only = [n.strip() for a in opts.only for n in a.split(',') if n.strip()]
    files = select_files([] if opts.all else only)
    if opts.stage == 'emit':
        return emit(files)
    try:
        import unicorn  # noqa: F401
        have_uc = True
    except ImportError:
        have_uc = False
        print('unicorn not importable: emulator checks skipped')
    if have_uc and any(os.path.splitext(os.path.basename(p))[0] in VEX_OF for p in files):
        vex_selftest()
    for p in files:
        CURRENT[0] = os.path.splitext(os.path.basename(p))[0]
        res = assemble(p)
        if not res:
            continue
        blob, syms, lst = res
        name = os.path.splitext(os.path.basename(p))[0]
        if os.path.dirname(p) == SRC:
            check_isa(name, open(p).read(), name in VEX_OF)
        kind, vex = VEX_OF.get(name, name), name in VEX_OF
        if name == 'sprint':
            check_sprint(blob, syms, lst)
            if have_uc:
                diff_sprint(blob)
        elif kind == 'covetous':
            check_covetous(blob, syms, lst, vex)
            if have_uc:
                diff_covetous(blob, name)
        elif kind == 'scourge':
            import gen_scourge
            check_scourge(blob, syms, lst, gen_scourge, vex)        # Woe's numbers are Scourge's
            if have_uc:
                diff_scourge(blob, name)
        elif name == 'complacency':
            import gen_complacency
            import cells_ref
            T = gen_complacency.FREE_UNTIL
            check_scourge(blob, syms, lst, gen_complacency)
            if open(p).read() != gen_complacency.generate():
                fail('complacency.asm differs from gen_complacency.generate()')
            if have_uc:
                ticks = sorted({0, 1, T - 1, T, 2979, 2980} - {-1} if T < 2980 else {0, 1, 2979, 2980})
                diff_scourge(blob, name, ticks, cells_ref.make_complacency(free_until=T), bet_until=T)
        elif name == 'schism':
            import gen_schism
            import cells_ref
            check_scourge(blob, syms, lst, gen_schism)
            if syms['kZero'] % 16:
                fail('schism kZero is not 16-byte aligned')
            if open(p).read() != gen_schism.generate():
                fail('schism.asm differs from gen_schism.generate()')
            if have_uc:
                diff_scourge(blob, name, (0, 2980), cells_ref.schism)
                diff_schism(blob)
        elif name == 'bane':
            import gen_bane
            import cells_ref
            check_scourge(blob, syms, lst, gen_bane)
            if syms['kZero'] % 16:
                fail('bane kZero is not 16-byte aligned')
            if open(p).read() != gen_bane.generate():
                fail('bane.asm differs from gen_bane.generate()')
            if have_uc:
                diff_scourge(blob, name, (0, 2980), cells_ref.bane)   # Scourge's hold on the middle path
                diff_schism(blob, cells_ref.bane)                     # Schism's boxed paths
        elif name == 'bane2':
            import gen_bane2
            import cells_ref
            import gen_bane
            check_scourge(blob, syms, lst, gen_bane)   # the Bane line's numbers are Bane's
            if syms['kZero'] % 16:
                fail('bane2 kZero is not 16-byte aligned')
            if open(p).read() != gen_bane2.generate():
                fail('bane2.asm differs from gen_bane2.generate()')

            def fast(path):
                txt = open(path).read()
                a = txt.index('slow:')
                return txt[txt.index('\n', a):txt.index('\tjz\t\tboxed')]
            if fast(p) != fast(os.path.join(SRC, 'bane.asm')):
                fail('bane2: gate-1 source differs from bane.asm')
            if syms['kNearLo'] % 16 or syms['kNearHi'] % 16:
                fail('bane2 kNearLo / kNearHi are not 16-byte aligned')
            if blob[syms['lock_off'] - CODE_BASE:syms['lock_off'] - CODE_BASE + 4] != bytes(gen_bane2.LOCK_OFF):
                fail('bane2 lock_off bytes differ from gen_bane2.LOCK_OFF')
            if blob[syms['dir_idx'] - CODE_BASE:syms['dir_idx'] - CODE_BASE + 4] != bytes(gen_bane2.DIR_IDX):
                fail('bane2 dir_idx bytes differ from gen_bane2.DIR_IDX')
            if have_uc:
                diff_bane2(blob)
                diff_schism(blob, cells_ref.bane2)                    # Schism's boxed paths (Bane's)
        elif name == 'bane3':
            import gen_bane3
            import lib_asm
            import cells_ref
            import gen_bane
            check_scourge(blob, syms, lst, gen_bane)   # the Bane line's numbers are Bane's
            if any(syms[k] % 16 for k in ('kZero', 'kNearLo', 'kNearHi')):
                fail('bane3 kZero / kNearLo / kNearHi are not 16-byte aligned')
            if open(p).read() != gen_bane3.generate():
                fail('bane3.asm differs from gen_bane3.generate()')

            def gate1(path):
                txt = open(path).read()
                a = txt.index('slow:')
                return txt[txt.index('\n', a):txt.index('\tjz\t\tboxed')]
            if gate1(p) != gate1(os.path.join(SRC, 'bane.asm')):
                fail('bane3: gate-1 source differs from bane.asm')
            nw = lib_asm.N_MASKS
            o = syms['lock2_tbl'] - CODE_BASE
            if syms['lock2_tbl_end'] - syms['lock2_tbl'] != 2 * nw:
                fail('bane3 lock2_tbl is not %d words' % nw)
            want = gen_bane3.lock2_table()
            if list(struct.unpack('<%dH' % nw, blob[o:o + 2 * nw])) != [want.get(m, 0) for m in range(nw)]:
                fail('bane3 lock2_tbl words differ from gen_bane3.lock2_table()')
            if blob[syms['dir_idx'] - CODE_BASE:syms['dir_idx'] - CODE_BASE + 4] != bytes(gen_bane3.B2.DIR_IDX):
                fail('bane3 dir_idx bytes differ from gen_bane2.DIR_IDX')
            if have_uc:
                diff_bane2(blob, 'bane3')
                diff_schism(blob, cells_ref.bane3)                    # Schism's boxed paths (Bane's)
        elif name == 'conviction':
            import gen_conviction
            import cells_ref
            import gen_bane
            check_scourge(blob, syms, lst, gen_bane)   # the Bane line's numbers are Bane's
            if any(syms[k] % 16 for k in ('kZero', 'kNearLo', 'kNearHi')):
                fail('conviction kZero / kNearLo / kNearHi are not 16-byte aligned')
            if open(p).read() != gen_conviction.generate():
                fail('conviction.asm differs from gen_conviction.generate()')
            o = syms['n_tbl'] - CODE_BASE
            if list(blob[o:o + 64]) != [gen_conviction.queue_len(e) for e in range(64)]:
                fail('conviction n_tbl bytes differ from gen_conviction.queue_len()')
            o = syms['q_tbl'] - CODE_BASE
            want = b''.join(struct.pack('<Q', gen_conviction.queue_value(d, k)) for d in range(4) for k in range(8))
            if blob[o:o + 256] != want:
                fail('conviction q_tbl bytes differ from gen_conviction.queue_value()')
            if blob[syms['en_off'] - CODE_BASE:syms['en_off'] - CODE_BASE + 4] != bytes(gen_conviction.ENERGY_OFF):
                fail('conviction en_off bytes differ from gen_conviction.ENERGY_OFF')
            if have_uc:
                diff_bane2(blob, 'conviction')

                def boxed(v, m):                                      # Schism's boxed paths, 3 later, queue empty
                    return cells_ref.conviction(v, m)
                diff_schism(blob, boxed)
        elif name == 'penalty':
            import gen_penalty
            import cells_ref
            import gen_bane
            check_scourge(blob, syms, lst, gen_bane)   # the Bane line's numbers are Bane's
            if any(syms[k] % 16 for k in ('kZero', 'kNearLo', 'kNearHi')):
                fail('penalty kZero / kNearLo / kNearHi are not 16-byte aligned')
            if open(p).read() != gen_penalty.generate():
                fail('penalty.asm differs from gen_penalty.generate()')
            o = syms['q_tbl'] - CODE_BASE
            want = b''.join(struct.pack('<Q', gen_penalty.queue_value(d, e)) for d in range(4) for e in range(64))
            if blob[o:o + 2048] != want:
                fail('penalty q_tbl bytes differ from gen_penalty.queue_value()')
            if blob[syms['en_off'] - CODE_BASE:syms['en_off'] - CODE_BASE + 4] != bytes(gen_penalty.C.ENERGY_OFF):
                fail('penalty en_off bytes differ from gen_conviction.ENERGY_OFF')
            if have_uc:
                diff_bane2(blob, 'penalty')
                diff_schism(blob, cells_ref.penalty)
        elif name == 'pestilence':
            import gen_pestilence
            import lib_refill
            import cells_ref
            import gen_schism
            check_scourge(blob, syms, lst, gen_schism)   # Schism's numbers
            if open(p).read() != gen_pestilence.generate():
                fail('pestilence.asm differs from gen_pestilence.generate()')
            mt = blob[syms['mv_tbl'] - CODE_BASE:syms['mv_tbl_end'] - CODE_BASE]
            want = gen_pestilence.move_table()
            if len(mt) != lib_refill.N_REFILL or any(mt[m] != want.get(m, 255) for m in range(len(mt))):
                fail('pestilence mv_tbl differs from gen_pestilence.move_table()')
            if have_uc:
                diff_scourge(blob, name, (0, 2980), cells_ref.pestilence)
                diff_schism(blob, cells_ref.pestilence)   # boxed paths: Schism's + 2
        elif kind == 'contagion':
            check_contagion(blob, syms, lst, vex)
            if have_uc:
                diff_contagion(blob, name)
        elif name in ('misfortune2', 'misfortune2_armtbl'):
            check_misfortune(p, blob, syms, lst, name)
            if have_uc:
                odir = os.path.join(REPORTS, name, 'asm')    # git-ignored
                os.makedirs(odir, exist_ok=True)
                diff_misfortune(blob, out=os.path.join(odir, 'unicorn-diff.txt'), name=name)
        elif name == 'depravity':
            check_depravity(p, blob, syms, lst)
            if have_uc:
                odir = os.path.join(REPORTS, 'depravity', 'asm')     # git-ignored
                os.makedirs(odir, exist_ok=True)
                diff_depravity(blob, out=os.path.join(odir, 'unicorn-diff.txt'))
        elif name == 'famine':
            check_famine(p, blob, syms, lst)
            if have_uc:
                odir = os.path.join(REPORTS, 'famine', 'asm')     # git-ignored
                os.makedirs(odir, exist_ok=True)
                diff_famine(blob, out=os.path.join(odir, 'unicorn-diff.txt'))
        elif name == 'doctrine':
            check_doctrine(p, blob, syms, lst)
            if have_uc:
                odir = os.path.join(REPORTS, 'doctrine', 'asm')     # git-ignored
                os.makedirs(odir, exist_ok=True)
                diff_doctrine(blob, out=os.path.join(odir, 'unicorn-diff.txt'))
        elif name == 'dysphoria':
            check_dysphoria(p, blob, syms, lst)
            if have_uc:
                odir = os.path.join(REPORTS, 'dysphoria', 'asm')     # git-ignored
                os.makedirs(odir, exist_ok=True)
                diff_dysphoria(blob, out=os.path.join(odir, 'unicorn-diff.txt'))
                mutants_dysphoria()
        elif name == 'dogma':
            import test_dogma
            test_dogma.check_dogma(p, blob, syms, lst)
            if have_uc:
                test_dogma.diff_dogma(blob, syms)      # spec counts, MEM invariants, sweeps, ablation variants (see test_dogma.py)
        elif name == 'misfortune':
            check_misfortune(p, blob, syms, lst)
            if have_uc:
                odir = os.path.join(REPORTS, 'misfortune', 'asm')     # git-ignored
                os.makedirs(odir, exist_ok=True)
                table = misfortune_path_table(blob)
                print(table)
                with open(os.path.join(odir, 'path-table.md'), 'w', newline='\n') as f:
                    f.write(table + '\n')
                diff_misfortune(blob, out=os.path.join(odir, 'unicorn-diff.txt'))
        elif have_uc:
            base = view_bytes(5, 10, [0] * 12 + [1] + [0] * 12)
            import unicorn
            import vex_emu
            for rax in ((0, 0x1234) if name.startswith('c_') else (0,)):
                try:
                    act, n = Runner(blob).call(base, 10, rax=rax)
                except (unicorn.UcError, vex_emu.UnsupportedVex) as e:   # l_avx2 (ymm), VEX ops not emulated
                    print('  unicorn: faults (%s); calibration cell, not a cell problem' % e)
                    continue
                print('  unicorn: rax=0x%x -> action 0x%02x, %d instructions (Unicorn hook count)' % (rax, act, n))
    text, code = verdict(problems)
    print('\n' + text)
    return code


def verdict(probs):
    '''(summary text, exit code) for a list of (cell, message).  Problems of EXPECTED_FAIL cells only: exit 0.'''
    exp = [p for p in probs if p[0] in EXPECTED_FAIL]
    real = [p for p in probs if p[0] not in EXPECTED_FAIL]
    lines = []
    if exp:
        lines.append('%d EXPECTED FAILURE(S) in the shelved VEX cells (%s; broken on the site, not submitted)'
                     % (len(exp), ', '.join(sorted({c for c, _ in exp}))))
    if real:
        lines.append('%d PROBLEM(S) in: %s' % (len(real), ', '.join(sorted({c for c, _ in real}))))
    else:
        lines.append('ALL OTHER CHECKS PASSED' if exp else 'ALL CHECKS PASSED')
    return '\n'.join(lines), 1 if real else 0


if __name__ == '__main__':
    try:
        sys.exit(main())
    except NotAssembled as ex:          # a variant a check needs (VEX self-test, mutants, ablations) is missing
        print('\nFAIL %s\n1 PROBLEM(S): the check stage needs the emit and assemble stages first' % ex)
        sys.exit(1)
