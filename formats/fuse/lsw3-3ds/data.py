"""Readers for the game's fonts, text, spreadsheets and character parts."""
import csv
import io
import struct

from addon.native import Stream, check


def spreadsheets(data):
    """BXLS: the developers' Excel sheets as typed columns. Yields one list of rows per sheet."""
    stream = Stream(data)
    book, sheets = stream.read()
    count, = struct.unpack_from('<I', book)
    check(len(book) == 8 and len(sheets) == 28*count, 'Invalid sheet list')
    for columns, rows, stride, notes in struct.iter_unpack('<HHI16xI', sheets):
        if not columns or rows == 0xffff:
            check(stream.read() == [b'', b''], 'Expected an empty sheet')
            continue
        kinds, records, *strings = stream.read()
        if notes:
            # One sheet has a four-byte entry of unknown meaning here.
            check(strings and len(strings.pop(0)) == 4*notes, 'Invalid sheet notes')
        check(len(kinds) == (columns + 3) & ~3 and len(records) == rows*stride and
              len(strings) == any(k == 6 for k in kinds[:columns]), 'Invalid sheet layout')
        yield [record(kinds[:columns], records[i*stride:(i+1)*stride],
                      strings[0] if strings else b'', i) for i in range(rows)]
    check(stream.pos == len(data), 'Unexpected data after the sheets')


def record(kinds, data, strings, number):
    """Kinds: 0 row number, 1 integer, 2 short, 3 byte, 6 text, 10 yes/no bit."""
    result = []
    pos = bit = 0
    for kind in kinds:
        if kind == 0:
            result.append(number)
            continue
        size = {1: 4, 2: 2, 3: 1, 6: 4, 10: 4}.get(kind)
        check(size, 'Unknown column type')
        if kind != 10 or not bit:
            pos = (pos + size - 1) & -size
        value = int.from_bytes(data[pos:pos+size], 'little', signed=kind in (1, 2))
        check(pos + size <= len(data), 'Column exceeds its row')
        if kind == 10:
            result.append(value >> bit & 1)
            bit += 1
            if bit < 32:
                continue
        elif kind == 6:
            check(0 <= value < len(strings), 'Invalid text offset')
            result.append(strings[value:].split(b'\0', 1)[0].decode('cp1252'))
        else:
            result.append(value)
        bit = 0
        pos += size
    return result


def font(data):
    """TNF: where each character sits in the font picture of the same name."""
    last, first, height = struct.unpack_from('<HBB', data)
    check(first < last and len(data) == 4 + 8*(last-first), 'Invalid font')
    rows = [['code', 'character', 'width', 'height', 'x', 'y', 'line height']]
    for code, glyph in enumerate(struct.iter_unpack('<4H', data[4:]), first):
        char = bytes((code,)).decode('cp1252', 'replace') if code < 256 else ''
        rows.append([code, char if char.isprintable() else '', *glyph, height])
    return rows


def messages(data):
    """LOC: numbered Windows-1252 strings."""
    size, = struct.unpack_from('<I', data)
    offsets = struct.unpack_from(f'<{size//4}I', data)
    return [['number', 'text']] + [
        [i, data[o:].split(b'\0', 1)[0].decode('cp1252', 'replace')] for i, o in enumerate(offsets)]


def parts(data):
    """customchar.bin: which characters use each part offered by the character customizer."""
    check(len(data) == 600*180, 'Invalid character part list')
    rows = [['list', 'slot', 'model', 'listed for', 'character numbers']]
    for i in range(600):
        item = data[i*180:(i+1)*180]
        name = item[116:].split(b'\0', 1)[0].decode('ascii')
        if name:
            rows.append([i//200 + 1, i % 200, name, item[0], ' '.join(map(str, item[2:2+item[1]]))])
    return rows


def tables(kind, data):
    """Sheets of rows for one file, ready to be written as CSV."""
    if kind == 'bxls':
        return list(spreadsheets(data))
    return [{'tnf': font, 'loc': messages, 'customchar': parts}[kind](data)]


def sheet(rows):
    out = io.StringIO()
    csv.writer(out, lineterminator='\r\n').writerows(rows)
    # The marker makes Excel read accented letters correctly.
    return b'\xef\xbb\xbf' + out.getvalue().encode('utf8')
