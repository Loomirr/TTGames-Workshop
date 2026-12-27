"""LEGO Star Wars III: The Clone Wars BTGA -> bottom-up RGBA8 for Blender."""
import struct


def levels(data):
    if data[:12] != struct.pack('<III', 1, 32, 32):
        raise ValueError('Not a LEGO Star Wars III: The Clone Wars BTGA')
    w, h, fmt, count, size, duplicate = struct.unpack_from('<HH4xII20xII', data, 12)
    bits = {0: 32, 8: 8, 12: 4, 13: 8}.get(fmt)
    if (not bits or not 1 <= count <= 12 or size != duplicate or len(data) != 56 + size
            or max(w, h) > 4096 or w & (w-1) or h & (h-1)):
        raise ValueError('Invalid BTGA header')
    result = []
    offset = 56
    for _ in range(count):
        if min(w, h) < 8:
            raise ValueError('Invalid tiled mip dimensions')
        end = offset + w*h*bits//8
        result.append((w, h, fmt, memoryview(data)[offset:end]))
        w, h, offset = w//2, h//2, end
    if offset != len(data):
        raise ValueError('BTGA mip length mismatch')
    return result


def etc(src, target, start, pitch):
    # Khronos ETC1: the two bit planes are column-major inside a block.
    color = int.from_bytes(src[-8:], 'little')
    alpha = int.from_bytes(src[:8], 'little') if len(src) == 16 else -1
    base = [[], []]
    for shift in (56, 48, 40):
        channel = color >> shift & 255
        if color & (1 << 33):
            a = channel >> 3
            b = a + ((channel + 4) % 8 - 4)
            if not 0 <= b <= 31:
                raise ValueError('Invalid ETC1 differential')
            for dest, v in zip(base, (a, b)):
                dest.append(v * 8 + (v >> 2))
        else:
            base[0].append((channel >> 4) * 17)
            base[1].append((channel & 15) * 17)
    modifiers = [(2, 8), (5, 17), (9, 29), (13, 42),
                 (18, 60), (24, 80), (33, 106), (47, 183)]
    for i in range(16):
        x, y = divmod(i, 4)
        side = (y if color >> 32 & 1 else x) // 2
        table = color >> (37 - 3*side) & 7
        delta = modifiers[table][color >> i & 1]
        if color >> (16+i) & 1:
            delta = -delta
        at = start + y*pitch + 4*x
        for j, v in enumerate(base[side]):
            target[at+j] = max(0, min(255, v + delta))
        target[at+3] = (alpha >> (4*i) & 15) * 17


def rgba(level):
    w, h, fmt, src = level
    out = bytearray(w*h*4)
    p = 0
    for y in range(0, h, 8):
        for x in range(0, w, 8):
            if fmt >= 12:
                n = 8 if fmt == 12 else 16
                for dy in (0, 4):
                    for dx in (0, 4):
                        etc(src[p:p+n], out, ((y+dy)*w + x+dx)*4, w*4)
                        p += n
            else:
                for i in range(64):
                    dx, dy = (sum(((i >> (2*j+k)) & 1) << j for j in range(3))
                              for k in (0, 1))
                    at = ((y+dy)*w + x+dx)*4
                    if fmt == 0:
                        out[at:at+4] = bytes(src[p:p+4])[::-1]
                        p += 4
                    else:
                        out[at:at+4] = bytes((255, 255, 255, src[p]))
                        p += 1
    return out
