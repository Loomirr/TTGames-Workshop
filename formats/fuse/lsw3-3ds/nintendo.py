"""Readers for the standard 3DS files stored beside the FIB in a readable CCI."""
from math import isclose
import struct

from addon.texture import rgba


def u32(data, pos):
    return struct.unpack_from('<I', data, pos)[0]


def check(test, reason):
    if not test:
        raise ValueError(reason)


def blz(data):
    """Expand the backwards-compressed ExeFS .code file."""
    info, extra = struct.unpack('<II', data[-8:])
    out = bytearray(data) + bytearray(extra)
    src = len(data) - (info >> 24)
    stop = len(data) - (info & 0xffffff)
    dst = len(out)
    check(0 <= stop <= src and extra < 64 << 20, 'Invalid BLZ footer')
    while src > stop:
        src -= 1
        flags = out[src]
        for bit in range(7, -1, -1):
            if src <= stop:
                break
            if flags >> bit & 1:
                src -= 2
                word = out[src] | out[src+1] << 8
                distance = (word & 0xfff) + 3
                for _ in range((word >> 12) + 3):
                    dst -= 1
                    check(dst >= 0 and dst+distance < len(out), 'Invalid BLZ match')
                    out[dst] = out[dst+distance]
            else:
                src -= 1
                dst -= 1
                out[dst] = out[src]
    return bytes(out)


def lz11(data):
    check(data[:1] == b'\x11', 'Expected LZ11 data')
    size = int.from_bytes(data[1:4], 'little')
    pos = 4
    out = bytearray()
    try:
        while len(out) < size:
            flags = data[pos]
            pos += 1
            for bit in range(7, -1, -1):
                if len(out) >= size:
                    break
                if not flags >> bit & 1:
                    out.append(data[pos])
                    pos += 1
                    continue
                kind = data[pos] >> 4
                if kind > 1:
                    length, extra = kind + 1, 0
                elif kind == 0:
                    length, extra = ((data[pos] & 15) << 4 | data[pos+1] >> 4) + 17, 1
                else:
                    length = ((data[pos] & 15) << 12 | data[pos+1] << 4 | data[pos+2] >> 4) + 273
                    extra = 2
                pos += extra
                distance = ((data[pos] & 15) << 8 | data[pos+1]) + 1
                pos += 2
                check(distance <= len(out) and len(out)+length <= size, 'Invalid LZ11 match')
                for _ in range(length):
                    out.append(out[-distance])
    except IndexError:
        raise ValueError('Truncated LZ11 data') from None
    return bytes(out)


# PICA format number -> bits per pixel. ETC1 and ETC1A4 use the shared decoder.
BITS = {0: 32, 1: 24, 2: 16, 3: 16, 4: 16, 5: 16, 7: 8, 8: 8, 9: 8, 10: 4, 11: 4, 12: 4, 13: 8}


def pixel(fmt, v):
    def wide(shift, bits):
        x = v >> shift & (1 << bits) - 1
        return x * 255 // ((1 << bits) - 1)

    if fmt == 1:
        return wide(16, 8), wide(8, 8), wide(0, 8), 255
    if fmt == 2:
        return wide(11, 5), wide(6, 5), wide(1, 5), wide(0, 1)
    if fmt == 3:
        return wide(11, 5), wide(5, 6), wide(0, 5), 255
    if fmt == 4:
        return wide(12, 4), wide(8, 4), wide(4, 4), wide(0, 4)
    if fmt == 5:
        return (wide(8, 8),)*3 + (wide(0, 8),)
    if fmt == 7:
        return (v,)*3 + (255,)
    if fmt == 9:
        return (wide(4, 4),)*3 + (wide(0, 4),)
    if fmt == 10:
        return (v*17,)*3 + (255,)
    return 255, 255, 255, v*17


def picture(w, h, fmt, data):
    """Decode one tiled level, first stored row first."""
    check(fmt in BITS and w and h and w % 8 == h % 8 == 0 and w*h <= 1 << 22,
          'Unsupported picture layout')
    size = w*h*BITS[fmt]//8
    check(len(data) >= size, 'Truncated picture')
    if fmt in (0, 8, 12, 13):
        return rgba((w, h, fmt, memoryview(data)[:size]))
    out = bytearray(w*h*4)
    step = BITS[fmt]//8
    for i in range(w*h):
        tile, z = divmod(i, 64)
        x = (z & 1) | (z >> 1 & 2) | (z >> 2 & 4)
        y = (z >> 1 & 1) | (z >> 2 & 2) | (z >> 3 & 4)
        ty, tx = divmod(tile, w//8)
        v = (int.from_bytes(data[i*step:(i+1)*step], 'little') if step
             else data[i >> 1] >> 4*(i & 1) & 15)
        at = ((ty*8+y)*w + tx*8+x)*4
        out[at:at+4] = bytes(pixel(fmt, v))
    return out


def icons(data):
    """The small and large HOME Menu icons from an SMDH."""
    check(data[:4] == b'SMDH' and len(data) == 0x36c0, 'Expected an SMDH icon')
    return [(f'{n}x{n}', n, n, picture(n, n, 3, data[pos:pos+n*n*2]))
            for n, pos in ((24, 0x2040), (48, 0x24c0))]


def logo(data):
    """CLIM pictures inside the compressed boot logo archive."""
    data = lz11(data)
    check(data[:4] == b'darc', 'Expected a darc logo')
    start = u32(data, 16)
    count = u32(data, start+8)
    check(0 < count < 4096, 'Invalid darc table')
    # CLIM numbers its formats differently from the PICA registers.
    formats = {0: 7, 1: 8, 2: 9, 3: 5, 5: 3, 6: 1, 7: 2, 8: 4, 9: 0, 10: 12, 11: 13, 12: 10,
               13: 11}
    result = []
    for i in range(count):
        name, offset, size = struct.unpack_from('<III', data, start+12*i)
        if name >> 24:
            continue
        begin = start + 12*count + (name & 0xffffff)
        end = begin
        while data[end:end+2] not in (b'\0\0', b''):
            end += 2
        name = data[begin:end].decode('utf-16le')
        if not name.endswith('.bclim'):
            continue
        item = data[offset:offset+size]
        check(item[-40:-36] == b'CLIM' and item[-20:-16] == b'imag', 'Invalid CLIM footer')
        w, h, fmt = struct.unpack_from('<HHI', item, len(item)-12)
        check(fmt in formats, 'Unknown CLIM format')
        # Storage is padded to powers of two; crop back to the drawn size.
        pw, ph = (max(8, 1 << (n-1).bit_length()) for n in (w, h))
        full = picture(pw, ph, formats[fmt], item)
        rows = [full[y*pw*4:(y*pw+w)*4] for y in range(h)]
        result.append((name[:-6], w, h, bytearray(b''.join(rows))))
    return result


def cwav(data):
    """Decode a DSP-ADPCM or PCM16 CWAV into rate, channels and interleaved PCM."""
    check(data[:4] == b'CWAV' and data[4:6] == b'\xff\xfe', 'Expected a little-endian CWAV')
    info, body = u32(data, 0x18), u32(data, 0x24)
    check(data[info:info+4] == b'INFO' and data[body:body+4] == b'DATA', 'Invalid CWAV blocks')
    codec = data[info+8]
    rate, _, frames = struct.unpack_from('<III', data, info+12)
    table = info + 28
    count = u32(data, table)
    check(codec in (1, 2) and 0 < count <= 8 and 0 < frames < 1 << 26, 'Unsupported CWAV')
    channels = []
    for i in range(count):
        ref = table + u32(data, table+8+8*i)
        pos = body + 8 + u32(data, ref+4)
        if codec == 1:
            check(pos+2*frames <= len(data), 'Truncated CWAV')
            channels.append(struct.unpack_from(f'<{frames}h', data, pos))
            continue
        adpcm = ref + u32(data, ref+12)
        coefs = struct.unpack_from('<16h', data, adpcm)
        old, older = struct.unpack_from('<2h', data, adpcm+34)
        samples = []
        while len(samples) < frames:
            head = data[pos]
            check(head >> 4 < 8, 'Invalid ADPCM predictor')
            a, b = coefs[(head >> 4)*2:(head >> 4)*2+2]
            for i2 in range(14):
                if len(samples) == frames:
                    break
                nibble = data[pos+1+i2//2] >> (0 if i2 & 1 else 4) & 15
                nibble -= 16*(nibble > 7)
                v = ((nibble << (head & 15)) * 2048 + 1024 + a*old + b*older) >> 11
                old, older = max(-32768, min(32767, v)), old
                samples.append(old)
            pos += 8
        channels.append(samples)
    pcm = struct.pack(f'<{frames*count}h', *(v for frame in zip(*channels) for v in frame))
    return rate, count, pcm


def banner(data):
    """Split a CBMD into the decompressed CGFX and the CWAV jingle."""
    check(data[:4] == b'CBMD', 'Expected a CBMD banner')
    model, sound = u32(data, 8), u32(data, 0x84)
    check(0x88 <= model < sound < len(data), 'Invalid banner offsets')
    return lz11(data[model:sound]), data[sound:]


class Graphics:
    """Textures from the banner's CGFX model."""
    def __init__(self, data):
        check(data[:4] == b'CGFX' and data[0x14:0x18] == b'DATA', 'Expected a CGFX')
        self.data = data
        self.textures = {}
        for name, p in self.names(1):
            check(data[p+4:p+8] == b'TXOB' and u32(data, p) == 0x20000011, 'Unknown texture')
            h, w = struct.unpack_from('<II', data, p+24)
            fmt = u32(data, p+52)
            pos = self.link(p+72)
            self.textures[name] = w, h, picture(w, h, fmt, data[pos:pos+u32(data, p+68)])

    def link(self, pos):
        """Offsets are relative to their own position; zero means absent."""
        value = u32(self.data, pos)
        check(value and pos+value < len(self.data), 'Invalid CGFX offset')
        return pos + value

    def name(self, pos):
        pos = self.link(pos)
        return self.data[pos:self.data.index(b'\0', pos)].decode('ascii')

    def names(self, kind):
        entry = 0x1c + 8*kind
        count = u32(self.data, entry)
        if not count:
            return
        yield from self.dictionary(self.link(entry+4), count)

    def dictionary(self, start, count):
        check(self.data[start:start+4] == b'DICT' and count < 4096, 'Invalid CGFX dictionary')
        for i in range(count):
            node = start + 0x1c + 16*i
            yield self.name(node+8), self.link(node+12)
