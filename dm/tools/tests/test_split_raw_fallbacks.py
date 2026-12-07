"""raw_shaders' fallback rules (dm/gfx/tools/shader_split.py), on synthetic module images and without game data: the rules that pair the control sections loose in main which its reference-based
rules leave without a code area (Tomb Raider: Definitive Edition's among them): a code area that ends right at the section, a unique adjacent code area, the source of a copied code area, a
SHAD record, Tomodachi Life's 0x28-byte record, and a section at an unaligned address. Each runs only for a profile with shader_raw_fallbacks on; with it off the split is the one before the
rules came: the same shaders and the same red lines as the former raw_shaders, kept below verbatim (cda26c55), on every image here and on random ones"""
import contextlib
import io
import random
import struct
import sys
import types
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'fuzz'))
import fuzz_shader_split as fixture

ss = fixture.ss
CTL, GFX, CS = ss.CTL_MAGIC, ss.GFX_MAGIC, ss.CS_MAGIC
VS, PS = fixture.VS, fixture.PS   # (control section, code area) of each stage: the control's +0x20 holds its own length (0x880), +0x704 the code area's (N)
N, NCTL = len(VS[1]), len(VS[0])
RED = '[RED] main control section @0x3000: no code area: no data record points at one, and the code builds the address of none right after or right before it; left out\n'   # the former split's line: kept with the switch off
RED_ON = '[RED] main control section @0x3000: no code area: no data record points at one, the code builds the address of none right after or right before it, and none of its length ends at it; left out\n'   # with the switch on

# raw_shaders as it was before the fallback rules (cda26c55), verbatim
FORMER = r'''
def raw_shaders(d, label, known=()):
    """Control sections in main that are in no GLSLC output and no BNSH file: a shader compiled offline whose control section and code area the code hands to nvnShaderData itself (Advance Wars 1+2:
    Re-Boot Camp, Unity 2020.2 with Bink 2: the movie player's 32: 2 vertex, 22 pixel and 8 compute shaders; without them its movies drew white). Most are 0x20-byte records in data {code area
    pointer, control section pointer, u32 code length, u32 control length} (two tables, main+0x49eae50 and +0x49fb5c0), found as two relocated slots, the second pointing at the control section and
    the first at a code area of the length its control +0x704 gives. The rest the code uses by address (main+0x1546b4c, +0x1547efc): adrp + add to the control section and to a code area it copies
    from, which lies right after the control section's own length (control +0x20, at 16-byte alignment) or right before it. Only a code area the code builds the address of is taken: both neighbours
    can look right, so the one whose address the code builds nearest to the control section's (within 1 KB) is taken: main+0x4a2c670 is a compute shader whose code is the 0x100 bytes before it (adds 0x20 apart,
    main+0x1548014 / +0x1548034); after it lies another vertex shader's code area, whose first 0x100 bytes pass the header and length checks, and that area is the vertex shader main+0x4a2d290 takes from
    before itself (main+0x1548358 / +0x1548374, 0x324 bytes from the first). Compute code areas have no header (SDK 10), so the stage is glslc_stage's, and a headerless one is checked by its length only, never
    across a control section. known: the control sections the other readers took from this main (Celeste's MonoGame effect in main holds some outside any GLSLC output or BNSH file), left out.
    Of 25 mains on hand only that one has such control sections, so the tables of every other game stay as they were"""
    skip = []
    for m in re.finditer(b'\x91\x68\x86\x19', d):
        size, _, first, _ = glslc_layout(d, m.start())
        if (0 if first == 0xa8 else 0x760) < size <= len(d) - m.start(): skip.append((m.start(), m.start() + size))
    for m in re.finditer(b'BNSH\0\0\0\0', d): skip.append((m.start(), m.start() + struct.unpack_from('<I', d, m.start() + 0x1c)[0]))
    ctls = [c for m in re.finditer(re.escape(CTL_MAGIC), d) if not (c := m.start()) & 3 and not any(a <= c < b for a, b in skip) and d[c:c + struct.unpack_from('<I', d, c + 0x20)[0]] not in known]
    if not ctls: return []
    rel, code_of, cset = rel_targets(d), {}, set(ctls)
    for s, c in rel.items():
        if c in cset and s - 8 in rel and c not in code_of and struct.unpack_from('<I', d, s + 8)[0] == struct.unpack_from('<I', d, c + 0x704)[0]: code_of[c] = rel[s - 8]
    built = adrp_targets(d, min(ctls) - 0x100000, max(ctls) + 0x100000) if any(c not in code_of for c in ctls) else {}
    out = []
    for c in ctls:
        nctl, n = struct.unpack_from('<I', d, c + 0x20)[0], struct.unpack_from('<I', d, c + 0x704)[0]
        ctl, why = d[c:c + nctl], 'no code area: no data record points at one, and the code builds the address of none right after or right before it'
        near = lambda k: min(abs(a - b) for a in built[k] for b in built[c])   # how close the code builds this code area's address to the control section's
        for k in ([code_of[c]] if c in code_of else sorted((k for k in ((c + nctl + 15) & ~15, c - n) if k in built and c in built and near(k) < 0x400), key=near)):
            code = d[k:k + n]; st = glslc_stage(ctl, code) if k >= 0 and CTL_MAGIC not in code else None
            if st and not check(label, st, ctl, code): out.append((f'{label}#RAW@{c:#x}', st, ctl, code)); why = None; break
        if why: print(f'[RED] {label} control section @{c:#x}: {why}; left out', flush=True)
    return out
'''


def former(d, label, known=()):   # raw_shaders before the fallback rules
    ns = dict(ss.__dict__); exec(FORMER, ns)
    return ns['raw_shaders'](d, label, known)


def both_former(d):   # the former split's [(where, stage)] and red lines
    out = io.StringIO()
    with contextlib.redirect_stdout(out): r = former(d, 'main')
    return [(w, s) for w, s, _, _ in r], out.getvalue()


def adrp(rd, pc, page):   # ADRP xd, <page>, at pc
    imm = ((page - (pc & ~0xfff)) >> 12) & 0x1fffff
    return struct.pack('<I', 0x90000000 | (imm & 3) << 29 | (imm >> 2) << 5 | rd)


def add(rd, rn, imm): return struct.pack('<I', 0x91000000 | imm << 10 | rn << 5 | rd)   # ADD xd, xn, #imm


def builds(m, at, rd, target):   # the code builds target's address at m.d[at] with adrp + add on one register; → the add's offset, as adrp_targets lists it
    m.put(adrp(rd, at, target & ~0xfff) + add(rd, rd, target & 0xfff), at)
    return at + 4


class Module:
    """A module image as nso_image gives one: rel_targets finds the dynamic table through +4, and its RELA entries (R_AARCH64_RELATIVE) point slots at module offsets; the shader data lies from 0x1000"""
    def __init__(self, size=0x8000):
        self.d = bytearray(size)
        struct.pack_into('<I', self.d, 4, 0x10); struct.pack_into('<i', self.d, 0x14, 0x10)   # +4: the table's place at 0x10, whose +4 is its distance: the table at 0x20

    def put(self, data, at): self.d[at:at + len(data)] = data; return at

    def rela(self, *pairs):   # (slot, target)
        for i, (slot, target) in enumerate(pairs): struct.pack_into('<QQq', self.d, 0x100 + 24 * i, slot, 0x403, target)
        for i, (tag, val) in enumerate(((7, 0x100), (8, 24 * len(pairs)), (0, 0))):   # DT_RELA, DT_RELASZ, DT_NULL
            struct.pack_into('<qQ', self.d, 0x20 + 16 * i, tag, val)

    def copy(self): m = Module(len(self.d)); m.d = bytearray(self.d); return m


def split(d, fallbacks=False, known=()):   # raw_shaders' [(where, stage)] and its red lines on this module image, with the switch as given
    out = io.StringIO()
    with contextlib.redirect_stdout(out): r = ss.raw_shaders(bytes(d), 'main', known, fallbacks)
    return [(w, s) for w, s, _, _ in r], out.getvalue()


def cs_ctl():   # a compute shader's control section: the thread group at +0x748 is filled, so a code area without a header is compute (glslc_stage)
    c = bytearray(VS[0]); struct.pack_into('<3I', c, 0x748, 64, 1, 1)
    return bytes(c)


def cs_code(exit_=True):   # headerless compute code: Maxwell scheduling words (a zero high bit) every 32 bytes, instructions between them; with or without an EXIT in an instruction slot
    c = bytearray(N)
    for at in range(16, N, 32): struct.pack_into('<Q', c, at, 1 << 32 | 3)
    if exit_: struct.pack_into('<Q', c, 8, 0xe30 << 52)
    return bytes(c)


def loose(ctl, code, before=False, c=0x3000):   # a control section at c with a code area after it (at 16-byte alignment) or ending right at it; nothing references either
    m = Module()
    m.put(ctl, c); m.put(code, c - len(code) if before else (c + len(ctl) + 15) & ~15)
    return m


class FallbackRules(unittest.TestCase):
    def test_the_switch_is_the_profile_row_and_on_by_default(self):
        for rows, want in (({}, True), ({'shader_raw_fallbacks': 'off'}, False), ({'shader_raw_fallbacks': 'on'}, True)):
            game = types.SimpleNamespace(get=lambda key, default=None, rows=rows: rows.get(key, default))
            self.assertEqual(ss.raw_fallbacks(game), want, rows)
        self.assertEqual(ss.RAW_FALLBACKS, True)   # the profile the tests load at import has no row: the default, on

    def test_reference_rules_give_the_same_shaders_with_the_switch_on(self):
        # Advance Wars' record {code pointer, control pointer, u32 code length, u32 control length}: two relocated slots and the lengths in the data
        m = Module(); c, k, s = 0x3000, 0x2900, 0x4000
        m.put(VS[0], c); m.put(VS[1], k); m.rela((s - 8, k), (s, c)); m.put(struct.pack('<2I', N, NCTL), s + 8)
        self.assertEqual(split(m.d), ([('main#RAW@0x3000', 'vs')], ''))
        self.assertEqual(split(m.d, True), split(m.d))
        # the code builds both addresses, the code area's right after the control section
        m = loose(VS[0], VS[1]); builds(m, 0x2a00, 5, 0x3000); builds(m, 0x2a10, 6, 0x3880)
        self.assertEqual(split(m.d), ([('main#RAW@0x3000', 'vs')], ''))
        self.assertEqual(split(m.d, True), split(m.d))
        self.assertEqual(split(m.d, True, {VS[0][:NCTL]}), ([], ''))   # a control section another reader took is left out, switch or not

    def test_code_area_ending_at_an_unaligned_control_section(self):
        m = Module(); c = 0x3001; m.put(VS[0], c); k = m.put(VS[1], c - N)   # Phyre's form: the headed code area ends right at a control section off the 4-byte grid
        self.assertEqual(split(m.d), ([], ''))   # before: left out without a word
        found = ss.raw_shaders(bytes(m.d), 'main', (), True)
        self.assertEqual(([(w, s) for w, s, _, _ in found], found[0][2:]), ([(f'main#PHYRE@{k:#x}', 'vs')], (VS[0], VS[1])))
        m.d[k:k + 4] = bytes(4)   # no header where the code area should start: none ends at it
        self.assertEqual(split(m.d, True), ([], ''))

    def test_adjacent_shader_takes_the_unique_neighbour(self):
        m = loose(VS[0], VS[1])   # TT Games / The Ezio Collection: nothing points at the control section or at the code area after it
        self.assertEqual(split(m.d), ([], RED))
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3000', 'vs')], ''))
        m.put(PS[1], 0x2800)   # a headed code area elsewhere, ending short of the control section: not a neighbour
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3000', 'vs')], ''))
        ctl = bytearray(VS[0][:0x878]); struct.pack_into('<I', ctl, 0x20, 0x878)   # the section does not end at 16-byte alignment: the code area starts at the next one
        m = loose(bytes(ctl), VS[1]); self.assertEqual((m.d[0x3878:0x3880], bytes(m.d[0x3880:0x3884])), (bytes(8), GFX))
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3000', 'vs')], ''))
        m.put(CS, 0x387c)   # padding that is not empty: the 16-byte boundary counts when a code area's header starts there
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3000', 'vs')], ''))

    def test_adjacent_shader_tells_headerless_compute_by_an_exit(self):
        # both neighbours are headerless compute code: only an EXIT in an instruction slot tells the shader from bytes that pass the length checks
        m = loose(cs_ctl(), cs_code(True)); m.put(cs_code(False), 0x3000 - N)
        self.assertEqual(split(m.d), ([], RED))
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3000', 'cs')], ''))
        m.put(cs_code(True), 0x3000 - N)   # both: ambiguous, left out
        self.assertEqual(split(m.d, True), ([], RED_ON))
        m = Module(); c = 0x3001; m.put(cs_ctl(), c); m.put(cs_code(False), c + NCTL)   # off the grid: a headerless compute neighbour needs the EXIT
        self.assertEqual(split(m.d, True), ([], ''))
        m.put(cs_code(True), c + NCTL)
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3001', 'cs')], ''))

    def test_referenced_shader_copy(self):
        # a control section with source, and the code copies a headed shader of its stage from elsewhere: x1 = the source, w2 = its length, then a BL in the same straight-line sequence
        ctl = bytearray(VS[0]); ctl[0x40:0x49] = b'!!NVvp5.0'; struct.pack_into('<I', ctl, 0x14, 0x40); ctl = bytes(ctl)
        m = Module(); m.put(ctl, 0x3000); m.put(VS[1], 0x2900)
        builds(m, 0x2a00, 5, 0x3000)   # the code builds the control section's address, and no code area's
        m.put(adrp(1, 0x2a10, 0x2000) + add(1, 1, 0x900) + struct.pack('<2I', 0x52800002 | N << 5, 0x94000000), 0x2a10)   # ADRP x1 / ADD x1 / MOV w2, #N / BL
        self.assertEqual(split(m.d), ([], RED))
        found = ss.raw_shaders(bytes(m.d), 'main', (), True)
        self.assertEqual(([(w, s) for w, s, _, _ in found], found[0][2:]), ([('main#RAW@0x3000', 'vs')], (ctl, VS[1])))
        for at, word in ((0x2a18, 0x52800002 | N - 8 << 5), (0x2a1c, 0xd65f03c0), (0x2a14, 0x91000021 | 0x880 << 10)):   # another length / a RET, no BL / the source is not a headed code area (ADD x1, x1, #0x880)
            n = m.copy(); n.put(struct.pack('<I', word), at)
            self.assertEqual(split(n.d, True), ([], RED_ON), (hex(at), hex(word)))
        n = m.copy(); n.put(PS[1], 0x2900)   # the other stage than the control's source names
        self.assertEqual(split(n.d, True), ([], RED_ON))

    def test_shad_record(self):
        # Diablo II: Resurrected's record {u32 5, control length, code length + 0xc, code length, u32 4}, the code area, the control section; the code builds the record's start
        record = struct.pack('<5I', 5, NCTL, N + 0xc, N, 4) + VS[1] + VS[0]
        m = Module(); m.put(record, 0x5000); c = 0x5000 + 0x14 + N
        self.assertEqual(c & 3, 0)
        self.assertEqual(split(m.d), ([], RED.replace('@0x3000', f'@{c:#x}')))
        self.assertEqual(split(m.d, True), ([('main#PHYRE@0x5014', 'vs')], ''))   # nothing points at the record: only the neighbour rule pairs the two, as Phyre's form
        builds(m, 0x2a00, 5, 0x5000)
        found = ss.raw_shaders(bytes(m.d), 'main', (), True)
        self.assertEqual(([(w, s) for w, s, _, _ in found], found[0][2:]), ([(f'main#RAW@{c:#x}', 'vs')], (VS[0], VS[1])))   # the record names its code area itself
        m.put(struct.pack('<I', 6), 0x5000)   # not that record: its first word
        self.assertEqual(split(m.d, True), ([('main#PHYRE@0x5014', 'vs')], ''))
        m = Module(); m.put(record, 0x5000); m.rela((0x6000, 0x5000))   # ...or a relocated slot at the record's start
        self.assertEqual(split(m.d, True), ([(f'main#RAW@{c:#x}', 'vs')], ''))

    def test_tomodachi_life_records(self):
        # {control pointer, headed code pointer, u64 0, u64 control length, u64 code length}: the code area is not next to the control section
        m = Module(); c, k, s = 0x3000, 0x2900, 0x4000
        m.put(VS[0], c); m.put(VS[1], k); m.rela((s, c), (s + 8, k)); m.put(struct.pack('<3Q', 0, NCTL, N), s + 0x10)
        self.assertEqual(split(m.d), ([], RED))
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3000', 'vs')], ''))
        n = m.copy(); n.put(struct.pack('<Q', N + 8), s + 0x18)   # a length that is not the control's
        self.assertEqual(split(n.d, True), ([], RED_ON))
        n = m.copy(); n.put(bytes(4), k)   # or a code pointer that does not lead to a header
        self.assertEqual(split(n.d, True), ([], RED_ON))

    def test_a_stray_magic_near_the_end_of_the_module_stops_nothing(self):
        # upstream's guard: a control section needs its +0x704 code length and the 4 bytes after it inside the module; the former split stopped on such a magic with struct.error
        m = loose(VS[0], VS[1]); m.put(CTL, len(m.d) - 0x700)   # +0x704 would lie outside
        with self.assertRaises(struct.error): former(bytes(m.d), 'main')
        self.assertEqual(split(m.d), ([], RED))
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3000', 'vs')], ''))
        m.put(CTL, len(m.d) - 4)   # its +0x20 length as well
        with self.assertRaises(struct.error): former(bytes(m.d), 'main')
        self.assertEqual(split(m.d, True), ([('main#RAW@0x3000', 'vs')], ''))
        m.d[len(m.d) - 0x700:len(m.d) - 0x700 + 4] = bytes(4); m.d[len(m.d) - 4:] = bytes(4)   # without the stray magics the former split runs: the same answer as the new one
        self.assertEqual(both_former(bytes(m.d)), split(m.d))


class SwitchOffIsTheFormerSplit(unittest.TestCase):
    """With the switch off raw_shaders is the former one: the same shaders and red lines on the images of the tests above and on random ones (addresses the code builds, relocated
    records, loose magics)"""
    def images(self):   # fresh modules: the fallback rules' images, and the records the reference rules read
        m = Module(); m.put(VS[0], 0x3000); m.put(VS[1], 0x2900); m.rela((0x3ff8, 0x2900), (0x4000, 0x3000)); m.put(struct.pack('<2I', N, NCTL), 0x4008)
        record = m   # Advance Wars' record
        m = Module(); m.put(VS[0], 0x3000); m.put(VS[1], 0x2900); m.rela((0x4000, 0x3000), (0x4008, 0x2900)); m.put(struct.pack('<3Q', 0, NCTL, N), 0x4010)
        m = Module(); m.put(struct.pack('<5I', 5, NCTL, N + 0xc, N, 4) + VS[1] + VS[0], 0x5000); m.rela((0x6000, 0x5000))
        m = Module(); ctl = bytearray(VS[0]); ctl[0x40:0x49] = b'!!NVvp5.0'; struct.pack_into('<I', ctl, 0x14, 0x40); m.put(bytes(ctl), 0x3000); m.put(VS[1], 0x2900)
        builds(m, 0x2a00, 5, 0x3000); m.put(adrp(1, 0x2a10, 0x2000) + add(1, 1, 0x900) + struct.pack('<2I', 0x52800002 | N << 5, 0x94000000), 0x2a10)
        return [loose(VS[0], VS[1]), loose(VS[0], VS[1], True), loose(PS[0], PS[1]), loose(cs_ctl(), cs_code(True)), loose(cs_ctl(), cs_code(False), True),
                loose(VS[0], VS[1], c=0x3001), loose(VS[0], VS[1], True, c=0x3001), loose(VS[0], VS[1], c=0x5002), record, m]

    def both(self, d):   # the former split's and the new one's (switch off): (shaders, red lines)
        def run(fn):
            out = io.StringIO()
            with contextlib.redirect_stdout(out): r = fn(bytes(d), 'main')
            return [(w, s, bytes(c), bytes(k)) for w, s, c, k in r], out.getvalue()
        return run(former), run(lambda d, label: ss.raw_shaders(d, label, (), False))

    def test_the_images_of_the_fallback_rules(self):
        for m in self.images(): self.assertEqual(*self.both(m.d))

    def test_random_images(self):
        rng = random.Random(1); seen = set(); images = self.images()
        for _ in range(400):
            m = images[rng.randrange(len(images))].copy()
            for _ in range(rng.randrange(5)):   # words between the control section and where the tests build addresses: addresses and other instructions
                at = 0x2a00 + 8 * rng.randrange(0xc0)
                if rng.random() < 0.6: builds(m, at, rng.randrange(8), 0x1000 * rng.randrange(1, 8) + rng.randrange(0x1000))
                else: m.put(struct.pack('<II', rng.randrange(1 << 32), rng.randrange(1 << 32)), at)
            if rng.random() < 0.6:   # relocated records: slots that point at the sections and code areas, with lengths and pointers as data beside them
                s = 0x5000 + 0x20 * rng.randrange(8)
                m.rela(*[(s + 8 * rng.randrange(4), rng.choice((0, 0x2900, 0x3000 - N, 0x3000, 0x3001, 0x3880, 0x5014, N, NCTL))) for _ in range(rng.randrange(1, 6))])
                m.put(struct.pack('<8I', *(rng.choice((0, N, NCTL, N + 0xc, 0x2900, 0x3000)) for _ in range(8))), s)
            for _ in range(rng.randrange(3)): m.put(CTL, rng.choice((0x2800, 0x3002, 0x4000, 0x6000, 0x6800)))   # loose magics
            a, b = self.both(m.d)
            self.assertEqual(a, b, f'{len(m.d):#x} {bytes(m.d[0x100:0x400]).hex()}')
            seen.add((len(a[0]), bool(a[1])))
        self.assertEqual(sorted(seen), [(0, False), (0, True), (1, False), (1, True)])   # the random images reach a shader found with and without a red line, and none with and without


if __name__ == '__main__':
    unittest.main()
