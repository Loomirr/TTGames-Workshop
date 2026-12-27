"""Asset-free regression tests for LEGO Star Wars III: The Clone Wars (Nintendo 3DS)."""
import errno
import hashlib
import io
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from unittest import mock
import wave
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from archive import Entry, index, decode, expand
import extract
from extract import run, safe, classify, classify_data, level_kind
import convert
import data as tabular
import nintendo
from addon.assets import Library, attach_rig
from addon.native import Stream, animation, bind, geometry, key, rigid_vertex, track
from addon.texture import levels, rgba


def block(*parts):
    raw = b''.join(parts)
    return struct.pack(f'<{2+len(parts)}I', len(parts), len(raw), *map(len, parts)) + raw


def fib(*entries):
    data = bytearray(20)
    rows = bytearray()
    for ident, stored, packed in entries:
        rows.extend(struct.pack('<III', ident, len(data), packed))
        data.extend(stored)
    struct.pack_into('<8sIII', data, 0, b'FUSE1.00', len(entries), 0, len(data))
    return bytes(data + rows)


def chunk(data):
    return struct.pack('<I', (1 << 30) + len(data)) + data


class Archive(unittest.TestCase):
    def test_flags_and_overlap(self):
        # Seed one byte, then three overlapping matches at distance one.
        raw = b'\x04\x00X\x80\0\0\xc2\0\0\x2b\xffend'
        self.assertEqual(expand(raw, 315), b'X'*312 + b'end')
        self.assertEqual(expand(b'\xe0abcd\x00\x03\xfc', 7), b'abcdabc')
        self.assertEqual(key('localisation/gametext_us.loc'), '459a0ab5')

    def test_expanding_stored_chunk_and_reset(self):
        encoded = (b'\xfb' + b'a'*112)*292 + b'\xe6' + b'a'*28 + b'\xfc'
        # 292*112 + 28 = 32732; add a 36-byte literal.
        encoded = encoded[:-1] + b'\xe8' + b'a'*36 + b'\xfc'
        self.assertGreater(len(encoded), 32768)
        for end, valid in [(b'\xffxyz', True), (b'\0\0\xfc', False)]:
            stream = io.BytesIO(fib((1, chunk(encoded) + chunk(end), 0x40008003)))
            row, = index(stream)
            if valid:
                self.assertEqual(decode(stream, row), b'a'*32768 + b'xyz')
            else:
                with self.assertRaisesRegex(ValueError, 'history'):
                    decode(stream, row)

    def test_record_boundary_and_index(self):
        valid = fib((0, b'abc', 5), (1, b'123', 3))
        stream = io.BytesIO(valid)
        a, b = index(stream)
        with self.assertRaises(ValueError):
            decode(stream, a)
        self.assertEqual(decode(stream, b), b'123')
        for data in (valid[:-1], valid[:18], valid + b'\0', b'FUSE2.00'+valid[8:]):
            with self.assertRaises(ValueError):
                index(io.BytesIO(data))
        for data in (b'\xfc\0', b'\xe0abc', b'\xc0\0', b'\x04\0a', b'\xffabc'):
            with self.assertRaises(ValueError):
                expand(data, 2)

    def test_collision_cancel_and_manifest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root/'input.fib'
            raw = fib((1, b'X', 1), (1, b'Y', 1), (2, b'Z', 0x80000001))
            src.write_bytes(raw)
            out = root/'out'
            self.assertEqual(run(src, out, 'extract')['unsupported'], 1)
            lib = Library(out)
            self.assertEqual([lib.read(r) for r in lib.rows['00000001']], [b'X', b'Y'])
            with self.assertRaises(FileExistsError):
                run(src, out, 'extract')
            self.assertEqual(run(src, root/'subset', 'extract', {0})['skipped'], 2)
            self.assertEqual(run(src, root/'cancel', 'verify', stop=lambda: True)['skipped'], 3)
            self.assertEqual(src.read_bytes(), raw)
            record = dict(lib.rows['00000001'][0], output='../input.fib')
            with self.assertRaises(ValueError):
                lib.read(record)
            rows = json.loads((out/'manifest.json').read_text())['entries']
            self.assertIsNone(rows[2]['output'])
        for path in ('../x', 'a/../x', '/a', r'C:\file', 'aux.txt', 'con .bin', 'x:y', 'foo//x'):
            self.assertFalse(safe(path))


class Models(unittest.TestCase):
    def test_shared_head_has_no_default_face(self):
        def character(face):
            fields = b''.join(struct.pack('<I2xH12x', field, 1)
                              for field in (0xacd1ebb8, 0x36aa1614, 0x0f2c436b))
            return block(bytes(60), b'char_sample.lvl\0', fields, b'body\0',
                         b'char_head_shared\0', face)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            head = key('models/char_head_shared/char_head_shared.bfnmdl')
            rows = [dict(key=head, name=None, output='part.bfnmdl', type='bfnmdl',
                         status='decoded')]
            for i, face in enumerate((b'first.tga', b'first.tga', b'second.tga')):
                filename = f'char_{i}.blvl'
                data = character(face)
                (root/filename).write_bytes(data)
                rows.append(dict(key=key(filename), name=filename, output=filename,
                                 type='blvl', status='decoded', decoded=len(data),
                                 sha256=hashlib.sha256(data).hexdigest()))
                (root/'manifest.json').write_text(json.dumps({'entries': rows}))
                self.assertEqual(Library(root).standalone_face(head),
                                 'first.tga' if i < 2 else None)

    def test_texture_lookup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = root/'manifest.json'
            row = dict(key=key('models/textures/paint.btga'), name=None, status='decoded',
                       output='a.btga', decoded=1, sha256=hashlib.sha256(b'A').hexdigest())
            manifest.write_text(json.dumps({'entries': [row]}))
            image = root/row['output']
            image.write_bytes(b'A')
            lib = Library(root)
            self.assertEqual(lib.texture('Paint.tga'), (row['key'], b'A'))
            with self.assertRaisesRegex(ValueError, 'Missing resource'):
                lib.texture('paint_alt.tga')
            image.write_bytes(b'B')
            with self.assertRaisesRegex(ValueError, 'Changed file'):
                lib.texture('paint.tga')
            other = dict(row, key=key('3dsdata/models/textures/paint.btga'), output='b.btga')
            manifest.write_text(json.dumps({'entries': [row, other]}))
            with self.assertRaisesRegex(ValueError, 'Ambiguous resource'):
                Library(root).texture('paint.tga')

    def test_palette_and_triangles(self):
        h = bytearray(72)
        struct.pack_into('<2xHH20xH', h, 0, 3, 3, 32)
        table = struct.pack('<4xIII2B254x', 2, 0, 3, 7, 2)
        vb = b''.join(struct.pack('<5f4B4B4B', x, y, 0, x, y, 255, 255, 255, 255,
                                  127, 128, 0, 0, 1, 0, 0, 0)
                      for x, y in [(0, 0), (1, 0), (0, 1)])

        def draw(last=2, skin=table, vertices=vb):
            data = block(h, skin) + block(struct.pack('<3H2x', 0, 1, last)) + block(vertices)
            return geometry(Stream(data), 'triangle', [], b'', None, True)

        mesh = draw()
        self.assertEqual(mesh.faces, [(0, 1, 2)])
        self.assertEqual(mesh.skin[0], {2: 127/255, 7: 128/255})
        for kwargs in (dict(last=3), dict(skin=table[:-1]), dict(vertices=vb[:-1]),
                       dict(vertices=vb[:28] + b'\x02' + vb[29:])):
            with self.assertRaises(ValueError):
                draw(**kwargs)

    def test_accessory_local_space(self):
        identity = [float(i % 5 == 0) for i in range(16)]
        bones = [('body', -1, identity, identity), ('joint', 0, identity, identity)]
        self.assertEqual(attach_rig(bones, bones[:], 'joint'), 0)
        child = [('wing', -1, identity, identity), ('tip', 0, identity, identity)]
        self.assertEqual(attach_rig(bones, child, 'joint'), 2)
        self.assertEqual([x[1] for x in bones], [-1, 0, 1, 2])
        matrix = identity[:]
        matrix[12:15] = [1, 2, 3]
        v = (0, 0, 0, .25, .75, 0, 1, 0, 1, 0, 0)
        self.assertEqual(rigid_vertex(v, matrix), (1, 2, 3) + v[3:])

    def test_texture_mips_and_channels(self):
        header = bytearray(56)
        struct.pack_into('<IIIHH4xII20xII', header, 0, 1, 32, 32, 8, 8, 0, 1, 256, 256)
        image = header + bytes((4, 3, 2, 1))*64
        self.assertEqual(classify(image), 'btga')
        self.assertEqual(rgba(levels(image)[0]), bytes((1, 2, 3, 4))*64)
        self.assertEqual(rgba((8, 8, 13, bytes(64))), bytes((2, 2, 2, 0))*64)
        with self.assertRaises(ValueError):
            levels(image[:-1])
        image[24] = 2
        with self.assertRaises(ValueError):
            levels(image)


def bits(*fields):
    """Pack (value, width) pairs, lowest bit first, padded to four bytes."""
    value = pos = 0
    for number, width in fields:
        value |= (number & (1 << width) - 1) << pos
        pos += width
    return value.to_bytes((pos + 31) // 32 * 4, 'little')


# X translation only: flag byte, channels in use, base, delta width, one delta per frame.
SLIDE = bits((8, 8), (1, 3), (100, 16), (3, 5), (0, 3), (5, 3))
TURN = bits((1, 8), (1, 3), (-50, 12), (0, 4))


def bfnanm(*sections, objects=0, scrolls=0, blends=0, frames=2, skeletal=0):
    return block(struct.pack('<4BHxxI16x', 0, objects, scrolls, blends, frames, skeletal), *sections)


class Animations(unittest.TestCase):
    def test_track(self):
        (first, last), stored = track(SLIDE, 2)
        self.assertIsNone(stored)
        self.assertEqual(first, (0, 0, 0, 1, 1, 1, 0, 0, 0, 1, 0, 0))
        self.assertAlmostEqual(last[9], 1.05)
        self.assertAlmostEqual(track(TURN, 1)[0][0][0], -1)
        # One extra bit widens every field and halves the step.
        fine = bits((0x18, 8), (1, 3), (100, 17), (0, 6))
        self.assertAlmostEqual(track(fine, 1)[0][0][9], .5)
        # Bit 7 adds two bits to translation, but only together with extra bits.
        wide = bits((0x98, 8), (1, 3), (100000, 19), (0, 6))
        self.assertAlmostEqual(track(wide, 1)[0][0][9], 500)
        matrix = struct.pack('<16f', *range(16))
        self.assertEqual(track(b'\xfa' + matrix + bytes(3), 1), (None, [tuple(range(16))]))
        for bad in (SLIDE[:-4], SLIDE + bytes(4), b'\xfa' + matrix):
            with self.assertRaises(ValueError):
                track(bad, 2)

    def test_part_names(self):
        self.assertEqual(bind(['Door', 'gone'], ['door', 'frame'], 'prop_x'), {'door': 'door'})
        # The model's name in front of its node's, or instead of it.
        self.assertEqual(bind(['Prop_S1_Radar_Broken_Piece2'], ['piece1', 'piece2'],
                              'prop_s1_radar_broken_anim'),
                         {'prop_s1_radar_broken_piece2': 'piece2'})
        self.assertEqual(bind(['Prop_S1_boulder'], ['polysurface4'], 'prop_s1_boulder'),
                         {'prop_s1_boulder': ''})
        self.assertEqual(bind(['Wall7', 'Wall8'], ['wall1', 'wall2'], 'prop_s1_wall'), {})

    def test_file(self):
        # Two joints, root motion with a spare loop sample, object and UV tracks.
        flags = 2 | 1 << 15 | 1 << 28 | 1 << 29
        table = struct.pack('<III', 0, 1, 1)
        scroll = struct.pack('<4B12x', 0, 0, 0, 0)
        uv = struct.pack('<4f', 0, 0, .5, .25)
        parts = [struct.pack('<II12x', flags, 1), bytes(12), TURN, TURN, SLIDE,
                 table, b'door\0', SLIDE, b'\1\0', scroll, b'belt\0', uv]
        clip = animation(bfnanm(*parts, objects=1, scrolls=1, skeletal=1))
        self.assertEqual((clip.frames, clip.samples, len(clip.bones)), (2, 1, 2))
        self.assertEqual(len(clip.trajectory[0]), 2)
        self.assertEqual(clip.rate, 15)
        # The joints' own rate wins over the header's.
        faster = [struct.pack('<II12x', flags | 1 << 13, 1), *parts[1:]]
        self.assertEqual(animation(bfnanm(*faster, objects=1, scrolls=1, skeletal=1)).rate, 30)
        for speed, rate in enumerate((15, 30, 60)):
            data = bytearray(bfnanm(table, b'door\0', SLIDE, b'\1\0', objects=1))
            at = data.index(struct.pack('<4BH', 0, 1, 0, 0, 2)) + 5
            data[at] |= speed << 6
            self.assertEqual((animation(data).rate, animation(data).frames), (rate, 2))
        data[at] |= 3 << 6
        with self.assertRaises(ValueError):
            animation(data)
        self.assertEqual((clip.objects[0][0], clip.objects[0][3]), ('door', b'\1\0'))
        self.assertEqual(clip.scrolls[0][4], [(0, 0), (.5, .25)])
        self.assertEqual(classify(bfnanm(*parts, objects=1, scrolls=1, skeletal=1)), 'bfnanm')
        for bad in (parts[:-1] + [uv[:-4]], parts + [b'more'], [parts[0], bytes(8), *parts[2:]]):
            with self.assertRaises(ValueError):
                animation(bfnanm(*bad, objects=1, scrolls=1, skeletal=1))
        # An unreadable object track is reported without losing the others.
        table *= 2
        clip = animation(bfnanm(table, b'char\0', SLIDE + bytes(4), b'\1\1',
                                b'door\0', SLIDE, b'\1\1', objects=2))
        self.assertEqual((clip.damaged, [o[0] for o in clip.objects]), (['char'], ['char', 'door']))
        # So is one that decodes, but to leftover memory.
        for value, expected in ((300, []), (1e19, ['door'])):
            stored = b'\xfa' + struct.pack('<16f', *[1]*12, value, 0, 0, 1) + bytes(3)
            clip = animation(bfnanm(struct.pack('<III', 0, 1, 0), b'door\0', stored,
                                    objects=1, frames=1))
            self.assertEqual(clip.damaged, expected)
            self.assertEqual(any(clip.objects[0][1:3]), not expected)


class Tables(unittest.TestCase):
    def test_spreadsheet(self):
        def book(offset=1, rows=1):
            sheets = struct.pack('<HHI20x', 5, rows, 12)
            row = struct.pack('<IB3xI', offset, 200, 2)
            return block(struct.pack('<II', 1, 0), sheets) + block(
                bytes((0, 6, 3, 10, 10, 0, 0, 0)), row, b'\0caf\xe9\0')

        self.assertEqual(classify_data(book()), 'bxls')
        self.assertEqual(tabular.tables('bxls', book()), [[[0, 'café', 200, 0, 1]]])
        self.assertTrue(tabular.sheet([['é', 1]]).startswith(b'\xef\xbb\xbf'))
        for bad in (book(offset=99), book(rows=2), book() + bytes(4)):
            with self.assertRaises((ValueError, struct.error)):
                tabular.tables('bxls', bad)

    def test_font_and_text(self):
        font = struct.pack('<HBB', 34, 32, 13) + struct.pack('<8H', 3, 13, 0, 0, 4, 13, 3, 0)
        self.assertEqual(classify_data(font), 'tnf')
        self.assertEqual(tabular.tables('tnf', font)[0][2], [33, '!', 4, 13, 3, 0, 13])
        with self.assertRaises(ValueError):
            tabular.font(font[:-1])
        text = struct.pack('<4I', 16, 18, 18, 18) + b'A\0B\0'
        self.assertEqual(tabular.tables('loc', text)[0][1:3], [[0, 'A'], [1, 'B']])
        self.assertEqual(classify_data(b'NCSC\xff\xfe' + bytes(30)), 'nsc')
        self.assertEqual(classify_data(b'Open(door)\r\n'), 'txt')
        self.assertEqual(classify_data(b'\x84\xa2\xc5\x93\xe2'), 'bin')


def btga(pixels=bytes((4, 3, 2, 1))*64):
    header = bytearray(56)
    struct.pack_into('<IIIHH4xII20xII', header, 0, 1, 32, 32, 8, 8, 0, 1, 256, 256)
    return bytes(header) + pixels


def bwav(pcm, rate=8000):
    n = len(pcm)
    return struct.pack('<16I', 1, 40, 40, 1, 1, rate, 0, 16, 0, 0, 0, n, 0, 1, n, n) + pcm


class QuickDecode(unittest.TestCase):
    def test_level_kinds(self):
        for name, kind in (('char_a.lvl', 'character'), ('LVL_a.lvl', 'level'),
                           ('prop_a.lvl', 'object'), ('charbits.lvl', 'object')):
            self.assertEqual(level_kind(block(bytes(60), name.encode() + b'\0')), kind)

    def test_only_the_middle_is_skipped(self):
        data = b'A'*32768 + b'B'*32768 + b'C'*100
        packed = b''.join(struct.pack('<I', len(x)) + x for x in (
            data[:32768], data[32768:65536], data[65536:]))
        row = Entry(0, 0, 0, 1 << 30 | len(data), len(packed))
        self.assertEqual(decode(io.BytesIO(packed), row), data)
        quick = decode(io.BytesIO(packed), row, middle=False)
        self.assertEqual(quick, data[:32768] + bytes(32768) + data[65536:])
        short = Entry(0, 0, 0, row.packed, 40000)
        with self.assertRaises(ValueError):
            decode(io.BytesIO(packed), short, middle=False)


class Regions(unittest.TestCase):
    def cci(self, code):
        name = 'legostarwarsclonewars3ds.fib'.encode('utf-16le')
        fib = b'FUSE1.00' + bytes(12)
        table = struct.pack('<8xQQ4xI', 0, len(fib), len(name)) + name
        data = bytearray(0x3000)
        data[0x100:0x104] = b'NCSD'
        struct.pack_into('<I', data, 0x120, 1)
        data[0x350:0x35a] = code
        struct.pack_into('<I', data, 0x3a0, 1)
        struct.pack_into('<I', data, 0x3b0, 3)
        data[0x800:0x804] = b'IVFC'
        struct.pack_into('<III', data, 0x1800 + 28, 40, len(table), 40 + len(table))
        data[0x1828:0x1828 + len(table) + len(fib)] = table + fib
        return io.BytesIO(data)

    def test_region_letter(self):
        for code in (b'CTR-P-ALGE', b'CTR-P-ALGP'):
            source = extract.Source(self.cci(code))
            source.seek(0)
            self.assertEqual((source.size, source.read(8)), (20, b'FUSE1.00'))
        with self.assertRaisesRegex(ValueError, 'different game'):
            extract.Source(self.cci(b'CTR-P-AAAE'))


class Conversion(unittest.TestCase):
    def test_pictures(self):
        pixels = bytes(range(32))
        self.assertEqual(convert.flip(2, 4, pixels)[:8], pixels[24:])
        b = convert.png(2, 4, pixels)
        size = struct.unpack('>I', b[33:37])[0]
        self.assertEqual(b[16:26], struct.pack('>IIBB', 2, 4, 8, 6))
        self.assertEqual(zlib.decompress(b[41:41+size])[1:9], pixels[:8])
        b = convert.tga(2, 4, pixels)
        self.assertEqual((b[2], b[16], b[17], b[18:22]), (2, 32, 0x28, bytes((2, 1, 0, 3))))
        solid = bytes((9, 8, 7, 255))*8
        self.assertEqual((convert.png(2, 4, solid)[25], convert.tga(2, 4, solid)[16]), (2, 24))
        # Without transparency: colors stay, but a shape stored only in alpha stays visible.
        self.assertEqual(convert.flatten(pixels)[:6], bytes((0, 1, 2, 4, 5, 6)))
        self.assertEqual(convert.flatten(bytes((255, 255, 255, 0, 255, 255, 255, 255))),
                         bytes(3) + b'\xff'*3)
        self.assertEqual(convert.flatten(bytes((0, 0, 0, 0, 0, 0, 0, 255))), b'\xff'*3 + bytes(3))
        b = convert.dds([(2, 4, pixels), (1, 2, bytes(8))])
        self.assertEqual((len(b), b[128:132]), (128+32+8, bytes((2, 1, 0, 3))))
        self.assertEqual(struct.unpack_from('<I', b, 28), (2,))

    def test_sound_and_video_headers(self):
        with wave.open(io.BytesIO(convert.sound(bwav(b'\x01\x02'*5)))) as f:
            self.assertEqual((f.getparams()[:4], f.readframes(9)), ((1, 2, 8000, 5), b'\x01\x02'*5))
        for bad in (bwav(b'ab')[:-1], bwav(b'abc'), bwav(b'ab', 0), b'x'*64):
            with self.assertRaises(ValueError):
                convert.sound(bad)
        head = bytearray(struct.pack('>2s12sBBBBHHHHBBB11x', b'L2', b'', 3, 13, 0, 0, 60000, 1001,
                                     400, 240, 1, 1, 0))
        self.assertEqual(convert.moflex_rate(head), '60000/2002')
        head[28] = 6
        with self.assertRaisesRegex(ValueError, 'stereo'):
            convert.moflex_rate(head)

    def test_compression(self):
        # Literal A, then an overlapping seven-byte match at distance one.
        self.assertEqual(nintendo.lz11(b'\x11\x08\0\0\x40A\x60\0'), b'A'*8)
        for bad in (b'\x10', b'\x11\x08\0\0\x40A', b'\x11\x08\0\0\x80\x60\0'):
            with self.assertRaises(ValueError):
                nintendo.lz11(bad)
        # Read backwards: three literals, then eighteen bytes at distance three.
        data = b'xyz' + b'\x00\xf0' + b'BCD' + b'\x10' + struct.pack('<II', 8 << 24 | 14, 7)
        self.assertEqual(nintendo.blz(data), b'xyz' + b'BCD'*7)
        with self.assertRaises(ValueError):
            nintendo.blz(data[:-8] + struct.pack('<II', 8 << 24 | 99, 7))

    def test_formats_and_jingle(self):
        self.assertEqual(bytes(nintendo.picture(8, 8, 3, struct.pack('<H', 0xf800)*64)),
                         bytes((255, 0, 0, 255))*64)
        two = bytearray(128)
        two[2:4] = b'\xff\xff'
        self.assertEqual(nintendo.picture(8, 8, 3, two)[4:8], b'\xff'*4)
        for args in ((8, 8, 6, bytes(999)), (9, 8, 3, bytes(999)), (8, 8, 3, bytes(9))):
            with self.assertRaises(ValueError):
                nintendo.picture(*args)
        # One DSP-ADPCM frame: scale 1, no prediction, nibbles 1 and -1.
        info = struct.pack('<4sIBBHIII', b'INFO', 0, 2, 0, 0, 22050, 0, 2) + bytes(4)
        info += struct.pack('<III', 1, 0x7100, 12)
        info += struct.pack('<IIII', 0x1f00, 0, 0x300, 20) + bytes(4 + 46)
        data = struct.pack('<4sHHIII', b'CWAV', 0xfeff, 64, 0, 0, 2)
        data += struct.pack('<6I', 0x7000, 64, 0, 0x7001, 64+len(info), 0)
        data = data.ljust(64, b'\0') + info + b'DATA' + bytes(4) + b'\0\x1f' + bytes(6)
        self.assertEqual(nintendo.cwav(data), (22050, 1, struct.pack('<2h', 1, -1)))

    def test_toggles_keep_native_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            bank = b'lego_sfx/pop\0'
            layout = block(struct.pack('<I', 1), bytes(64), b'LayoutRoot\0', b'images\\Dot.png\0')
            files = {'sounds/lego_sfx/pop.bwav': bwav(b'\1\0'*4), 'bank': bank, 'layout': layout,
                     '3dsdata/sprites/blend/frontend/images/dot.bpng': btga(),
                     'broken': bwav(b'\1\0'*4, 0)}
            src = root/'input.fib'
            src.write_bytes(fib(*((int(key(n), 16), b, len(b)) for n, b in files.items())))
            result = run(src, root/'out', 'extract', textures='png', sounds='wav')
            self.assertEqual((result['decoded'], result['converted'],
                              result['conversion_failed']), (5, 2, 1))
            for name, copy in (('sounds/lego_sfx/pop.bwav', 'sounds/lego_sfx/pop.wav'),
                               ('3dsdata/sprites/blend/frontend/images/dot.bpng',
                                '3dsdata/sprites/blend/frontend/images/dot.png')):
                self.assertEqual((root/'out'/name).read_bytes(), files[name])
                self.assertTrue((root/'out/Converted'/copy).is_file())
            # Pictures only; sounds have their own toggle.
            run(src, root/'pictures', 'extract', textures='png')
            self.assertEqual({p.suffix for p in (root/'pictures/Converted').rglob('*.*')}, {'.png'})
            self.assertNotIn('converted', run(src, root/'plain', 'extract'))
            self.assertFalse((root/'plain/Converted').exists())
            for options in (dict(textures='bmp'), dict(video='3d'), dict(music='wav'), dict(video='mp4', ffmpeg=root/'missing.exe')):
                with self.assertRaises(ValueError):
                    run(src, root/'never', 'extract', **options)
            self.assertFalse((root/'never').exists())

    def test_shine_is_not_transparency(self):
        for name, expected in (('a/Upper_Hondo.btga', True), ('head_x_hologram.btga', False),
                               ('window.btga', False)):
            self.assertEqual(convert.shiny(name), expected)
        solid, shine = convert.split(bytes((1, 2, 3, 0, 4, 5, 6, 221)))
        self.assertEqual(solid, bytes((1, 2, 3, 255, 4, 5, 6, 255)))
        self.assertEqual(shine, bytes((0, 0, 0, 255, 221, 221, 221, 255)))

    def test_lists(self):
        names = extract.listed()
        self.assertTrue(all(safe(name) and key(name) == k for k, name in names.items()))
        name = '3dsdata/models/textures/upper_hondo_ohnaka.btga'
        self.assertEqual(extract.listed_name(key(name), 'btga'), name)
        self.assertIsNone(extract.listed_name(key(name), 'bwav'))
        rows = [dict(index=0, key='0'*8, status='decoded', output='a.bfnanm'),
                dict(index=1, key='0'*8, status='skipped', output=None),
                dict(index=2, key='0'*8, status='decoded', output='b.bfnskl')]
        extract.apply_matches({0: ['1'], 1: ['1']}, rows)
        self.assertEqual(rows[0]['models'], ['00001_00000000.bfnmdl'])
        self.assertNotIn('models', rows[1])
        extract.apply_matches({0: ['s2']}, rows)
        self.assertEqual(rows[0]['skeleton'], 'b.bfnskl')

    def test_selection_keeps_names_and_shine(self):
        name = '3dsdata/models/textures/upper_hondo_ohnaka.btga'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'a.fib').write_bytes(fib((int(key(name), 16), btga(), len(btga())), (1, b'X', 1)))
            run(root/'a.fib', root/'out', 'extract', {0}, textures='png')
            row = json.loads((root/'out/manifest.json').read_text())['entries'][0]
            self.assertEqual(row['output'], name)
            self.assertTrue((root/'out'/row['converted'][0]).is_file())

    def test_exact_destination(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src, out = root/'a.fib', root/extract.FOLDER
            src.write_bytes(fib((1, b'X', 1), (2, b'Y', 1)))
            extract.extract_to(src, out, 'extract', None, stop=lambda: False)
            report = out/'manifest.json'
            target = out/json.loads(report.read_text())['entries'][0]['output']
            target.write_bytes(b'edited')
            (out/'keep').write_bytes(b'keep')
            previous = extract.destination(out)
            extract.extract_to(src, out, 'extract', {0}, existing=previous, stop=lambda: False)
            self.assertEqual(target.read_bytes(), b'X')
            self.assertEqual(json.loads(report.read_text())['summary']['decoded'], 2)
            self.assertEqual((out/'keep').read_bytes(), b'keep')
            self.assertFalse((out/extract.FOLDER).exists())
            self.assertFalse((out/extract.WORK).exists())
            with self.assertRaises(convert.CannotContinue):
                extract.extract_to(src, out, 'extract', None, existing=previous, stop=lambda: False)

    def test_destination_conflicts(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()/extract.FOLDER
            root.mkdir()
            src = root.parent/'a.fib'
            src.write_bytes(fib((1, b'X', 1)))
            def save():
                extract.extract_to(src, root, 'extract', None,
                                   existing=extract.destination(root), stop=lambda: False)
            save()
            report = root/'manifest.json'
            target = root/json.loads(report.read_text())['entries'][0]['output']
            report.unlink()
            target.write_bytes(b'keep')
            with self.assertRaisesRegex(ValueError, 'other files'):
                save()
            self.assertEqual(target.read_bytes(), b'keep')
            report.write_text('{}')
            with self.assertRaisesRegex(ValueError, 'another manifest'):
                save()
            (root/extract.WORK).mkdir()
            with self.assertRaisesRegex(ValueError, 'interrupted'):
                save()

    def test_cancel_during_replacement(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            src, out = root/'a.fib', root/'out'
            src.write_bytes(fib((1, b'X', 1), (2, b'Y', 1)))
            run(src, out, 'extract')
            for p in out.iterdir():
                if p.name != 'manifest.json':
                    p.write_bytes(b'edited')
            before = {p.name: p.read_bytes() for p in out.iterdir()}
            with self.assertRaisesRegex(convert.CannotContinue, 'Canceled'):
                extract.extract_to(src, out, 'extract', None, existing=extract.destination(out),
                                   stop=lambda: (out/extract.WORK/'previous').exists())
            self.assertEqual(before, {p.name: p.read_bytes() for p in out.iterdir()})

    def test_long_folder(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp)/'a.fib').write_bytes(fib((1, b'X', 1)))
            deep = Path(tmp)/('d'*120)/('e'*120)/'out'
            self.assertEqual(run(Path(tmp)/'a.fib', deep, 'extract')['decoded'], 1)
            shutil.rmtree(convert.extended(Path(tmp)/('d'*120)))

    def test_problems(self):
        root = convert.extended('.')
        for exc in (FileNotFoundError(2, 'Missing', str(root/'a')),
                    ValueError(f'Converter: {root/"a"}: bad')):
            self.assertNotIn(str(Path.cwd()), convert.problem(exc, root))
        full = OSError(errno.ENOSPC, 'No space', 'x')
        with self.assertRaises(convert.CannotContinue):
            convert.problem(full, root)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'a.fib').write_bytes(fib((1, b'X', 1)))
            free = shutil.disk_usage(tmp)._replace(free=10)
            with mock.patch('shutil.disk_usage', return_value=free):
                with self.assertRaisesRegex(ValueError, 'free space'):
                    run(root/'a.fib', root/'out', 'extract')
            self.assertFalse((root/'out').exists())
            (root/'file').write_text('')
            with self.assertRaisesRegex(ValueError, 'could not be created'):
                run(root/'a.fib', root/'file'/'out', 'extract')
            with self.assertRaisesRegex(FileNotFoundError, 'game file'):
                run(root/'missing.fib', root/'out', 'extract')
            with self.assertRaisesRegex(convert.CannotContinue, 'gone'):
                convert.problem(OSError(errno.ENOENT, 'Missing', 'x'), root/'gone')
        self.assertIn('unexpectedly', str(convert.ffmpeg_error(b'')))

    def test_music_is_separate(self):
        tone = convert.wav(8000, 1, bytes(400))
        with tempfile.TemporaryDirectory() as tmp:
            c = convert.Converter(tmp, sounds='wav')
            self.assertEqual(c.convert('wav', 'music/a.wav', tone), [])
            self.assertEqual(c.convert('bwav', 'b.bwav', bwav(bytes(400))), ['Converted/b.wav'])
            c.music, c.sounds = 'mp3', None
            c.sound = lambda output, data, fmt: (output, fmt)
            self.assertEqual(c.convert('wav', 'music/a.wav', tone), [('music/a.wav', 'mp3')])
            self.assertEqual(c.convert('bwav', 'b.bwav', bwav(bytes(400))), [])


if __name__ == '__main__':
    unittest.main()
