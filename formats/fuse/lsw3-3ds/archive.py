"""Read the FUSE1.00 layout in LEGO Star Wars III: The Clone Wars (Nintendo 3DS)."""
from dataclasses import dataclass
import struct


@dataclass(frozen=True)
class Entry:
    index: int
    key: int
    offset: int
    packed: int
    end: int

    @property
    def size(self):
        return self.packed & 0x3fffffff


def index(stream):
    stream.seek(0, 2)
    length = stream.tell()
    stream.seek(0)
    header = stream.read(20)
    if len(header) != 20 or header[:8] != b'FUSE1.00':
        raise ValueError('Expected a standalone FUSE1.00 archive')
    count, reserved, table = struct.unpack_from('<III', header, 8)
    if reserved or not 0 < count <= 250000 or table < 20 or table + count * 12 != length:
        raise ValueError('Invalid or unsupported FUSE index')
    stream.seek(table)
    rows = list(struct.iter_unpack('<III', stream.read(count * 12)))
    offsets = sorted({row[1] for row in rows})
    if len(rows) != count or offsets[0] < 20 or offsets[-1] > table:
        raise ValueError('Invalid payload bounds')
    ends = dict(zip(offsets, offsets[1:] + [table]))
    return [Entry(i, k, p, n, ends[p]) for i, (k, p, n) in enumerate(rows)]


def expand(data, limit):
    out = bytearray()
    pos = 0
    while pos < len(data):
        cmd = data[pos]
        pos += 1
        match = 0
        if cmd < 0xe0:
            width = 1 + (cmd >= 128) + (cmd >= 192)
            if pos + width > len(data):
                raise ValueError('Short match command')
            a = data[pos]
            if width == 1:
                literal = cmd >> 2 & 3
                match = (cmd >> 4) + 3
                distance = ((cmd & 3) << 8 | a) + 1
            elif width == 2:
                literal = a >> 6
                match = (cmd & 63) + 4
                distance = ((a & 63) << 8 | data[pos + 1]) + 1
            else:
                literal = cmd >> 3 & 3
                match = ((cmd & 6) << 7) + data[pos + 2] + 5
                distance = ((cmd & 1) << 16 | a << 8 | data[pos + 1]) + 1
            pos += width
        else:
            literal = (cmd & 3) if cmd >= 252 else (cmd - 223) * 4
        if pos + literal > len(data) or len(out) + literal + match > limit:
            raise ValueError('Short literals or output overflow')
        out.extend(data[pos:pos + literal])
        pos += literal
        if match:
            start = len(out) - distance
            if start < 0:
                raise ValueError('Invalid history distance')
            pattern = out[start:start + min(distance, match)]
            out.extend((pattern * ((match + distance - 1) // distance))[:match])
        if cmd >= 252:
            if pos != len(data):
                raise ValueError('Extra bytes after terminator')
            return out
    raise ValueError('Missing chunk terminator')


def decode(stream, row, middle=True):
    """Unpack a record; without `middle`, only its first and last chunks, zeros between."""
    stream.seek(row.offset)

    def take(n):
        if stream.tell() + n > row.end:
            raise ValueError('Read crosses record boundary')
        data = stream.read(n)
        if len(data) != n:
            raise ValueError('Truncated payload')
        return data

    if row.size > 128 << 20 or row.packed >> 30 > 1:
        raise NotImplementedError('Unsupported size or flags')
    if row.packed >> 30 == 0:
        return take(row.size)
    result = bytearray()
    while len(result) < row.size:
        word, = struct.unpack('<I', take(4))
        n = word & 0x3fffffff
        if not 0 < n <= 65536 or word >> 30 > 1:
            raise ValueError(f'Invalid chunk header {word:08x}')
        expected = min(32768, row.size - len(result))
        if not middle and result and len(result) + expected < row.size:
            if stream.tell() + n > row.end:
                raise ValueError('Read crosses record boundary')
            stream.seek(stream.tell() + n)
            result.extend(bytes(expected))
            continue
        chunk = take(n)
        block = expand(chunk, expected) if word >> 30 else chunk
        if len(block) != expected:
            raise ValueError(f'Expected {expected} bytes, got {len(block)}')
        result.extend(block)
    return bytes(result)
