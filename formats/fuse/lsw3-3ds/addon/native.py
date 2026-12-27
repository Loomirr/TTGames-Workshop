"""Little-endian FUSE object streams. No Blender dependency."""
from dataclasses import dataclass
import math
import struct
import zlib


def key(path):
    return '%08x' % (zlib.crc32(path.lower().encode('ascii')) ^ 0xffffffff)


def model_path(name, suffix='bfnmdl'):
    return f'pspdata/models/{name}/{name}.{suffix}'.lower()


def texture_path(name):
    return '3dsdata/models/textures/' + name.lower().removesuffix('.tga') + '.btga'


def plain(name):
    """A node name without its Maya namespace, collision prefix or punctuation."""
    name = name.lower().rsplit(':', 1)[-1].removeprefix('collision_')
    return ''.join(c for c in name if c.isalnum())


def bind(tracks, nodes, stem):
    """Map track names to a model's node names, or to '' for the model as a whole.

    The game's artists merged or renamed some nodes after animating them. A track may then
    carry the model's name in front of the node's, or instead of it.
    """
    nodes = {n.lower() for n in nodes}
    found = {t.lower(): t.lower() for t in tracks if t.lower() in nodes}
    if found:
        return found
    model = plain(stem)
    core = model.removeprefix('prop').removeprefix('veh')
    for track in {t.lower() for t in tracks}:
        name = plain(track)
        same = next((i for i, (a, b) in enumerate(zip(name, model)) if a != b),
                    min(len(name), len(model)))
        ends = [n for n in nodes if len(plain(n)) > 4 and name.endswith(plain(n))]
        if same > 12 and len(ends) == 1 and len(name) > len(plain(ends[0])):
            found[track] = ends[0]
    if found:
        return found
    # Part names win; one transform per model is all that can be applied as a whole.
    whole = [t.lower() for t in tracks if len(plain(t)) > 6 and (
        plain(t) in model or t.lower().rpartition(':')[0] == stem.lower())]
    if not whole and len(set(tracks)) == 1 and len(core) > 9 and core in plain(tracks[0]):
        whole = [tracks[0].lower()]
    return {whole[0]: ''} if whole else {}


def text(data):
    return data.split(b'\0', 1)[0].decode('ascii')


def check(test, reason):
    if not test:
        raise ValueError(reason)


class Stream:
    def __init__(self, data):
        self.data = data
        self.pos = 0

    def read(self):
        p = self.pos
        count, size = struct.unpack_from('<II', self.data, p)
        p += 8
        end = p + count * 4 + size
        check(0 < count <= 65536 and end <= len(self.data), 'Invalid block bounds')
        lengths = struct.unpack_from(f'<{count}I', self.data, p)
        check(sum(lengths) == size, 'Invalid section sizes')
        p += count * 4
        self.pos = end
        result = []
        for length in lengths:
            result.append(self.data[p:p + length])
            p += length
        return result

    def single(self):
        item, = self.read()
        return item


def definition(data):
    stream = Stream(data)
    header, filename, props, *values = stream.read()
    check(len(header) == 60 and text(filename).lower().startswith('char_'),
          'Expected a character BLVL')
    def properties(records, strings):
        result = {}
        for field, kind in struct.iter_unpack('<I2xH12x', records):
            if kind == 1:
                result[field] = text(next(strings)).lower()
        return result
    result = properties(props, iter(values))
    if not result.get(0xacd1ebb8):
        extra, *values = stream.read()
        result.update(properties(extra, iter(values)))
    return result


def skeleton(data):
    stream = Stream(data)
    header, order, ancestry, records, *names = stream.read()
    check(len(header) == 16 and header[1] == len(names) and
          len(records) == 152 * len(names) and stream.pos == len(data),
          'Unsupported skeleton layout')
    bones = []
    for i, name in enumerate(names):
        parent, *values = struct.unpack_from('<4xi36f', records, i * 152)
        check(-1 <= parent < i and all(map(math.isfinite, values)), 'Invalid bone')
        bones.append((text(name), parent, values[:16], values[16:32], values[32:]))
    return bones


# Scale, then value of an unused group, for rotation, scale, shear and translation.
CHANNELS = ((12, 4, .02, 0),) * 3 + ((12, 4, .01, 1),) * 3 + (
    (12, 4, .01, 0),) * 3 + ((16, 5, .01, 0),) * 3


def track(data, frames):
    """Decode one bit-packed transform: 12 channels per frame, or raw matrices.

    Returns (frames of 12 floats, None) or (None, frames of 16 floats).
    """
    if data[:1] == b'\xfa':
        size = 1 + 64*frames
        check(len(data) == (size + 3) & ~3, 'Invalid matrix track')
        rows = [struct.unpack_from('<16f', data, 1 + 64*i) for i in range(frames)]
        check(all(math.isfinite(v) for row in rows for v in row), 'Nonfinite matrix track')
        return None, rows
    bits = int.from_bytes(data, 'little')
    pos = 0

    def take(n):
        nonlocal pos
        value = bits >> pos & (1 << n) - 1
        pos += n
        return value

    head = take(8)
    used = 0
    for group in range(4):
        if head >> group & 1:
            used |= take(3) << 3*group
    extra = head >> 4 & 7
    wide = 2 if head & 0x80 and extra else 0  # the game ignores it without extra bits
    result = []
    for i, (size, width, scale, rest) in enumerate(CHANNELS):
        if not used >> i & 1:
            result.append([float(rest)] * frames)
            continue
        size += extra + (wide if i > 8 else 0)
        base = take(size)
        if base >> size - 1:
            base -= 1 << size
        delta = take(width + extra)
        check(pos + delta*frames <= 8*len(data), 'Truncated animation track')
        scale /= 1 << extra
        values = [(base + take(delta)) * scale for _ in range(frames)]
        if 3 <= i <= 5:
            values = [max(v, 1e-4) for v in values]
        result.append(values)
    check(len(data) == (pos + 31) // 32 * 4, 'Animation track length does not match its header')
    return list(zip(*result)), None


@dataclass
class Animation:
    frames: int
    rate: int          # stored frames per second
    samples: int       # skeletal samples
    bones: list        # (channels, matrices), one per joint
    trajectory: tuple  # the same, in place, or None
    objects: list      # (node, channels, matrices, visibility)
    scrolls: list      # (node, material, layer, accumulates, UV offsets)
    blends: list       # (node, weights, indices)
    damaged: list      # nodes whose transform track is unreadable in the game's own file


RATES = 15, 30, 60  # the game's own table


def animation(data):
    stream = Stream(data)
    header, *parts = stream.read()
    check(len(header) == 28 and stream.pos == len(data) and not header[0], 'Expected BFNANM')
    sections = iter(parts)
    _, objects, scrolls, blends, frames, skeletal = struct.unpack_from('<4BHxxI', header)
    speed, frames = frames >> 14, frames & 0x3fff
    bones, trajectory, samples = [], None, 0
    if skeletal:
        info = next(sections)
        flags, streams = struct.unpack_from('<II', info)
        count = flags & 0x1fff
        samples = flags >> 15 & 0x1fff
        speed = flags >> 13 & 3  # the game prefers this copy
        total = count + (flags >> 28 & 1)
        # Root motion has one more sample: where the next loop starts.
        mover = total - 1 if total > count else 0
        longer = flags >> 29 & 1
        check(len(info) == 20 and count and samples and streams and
              len(next(sections)) == 4*total, 'Invalid skeletal track table')
        bones = [track(next(sections), samples + (longer and i == mover)) for i in range(total)]
        if total > count:
            trajectory = bones.pop()
    check(speed < len(RATES), 'Unknown animation frame rate')
    nodes, damaged = [], []
    if objects:
        table = next(sections)
        check(len(table) == 12*objects, 'Invalid object track table')
        for _, packed, shown in struct.iter_unpack('<III', table):
            name, values = next(sections), (None, None)
            try:
                name = text(name)
            except UnicodeDecodeError:
                # One shipped file holds stale pointers where the node names belong.
                name = name[:4].hex()
            if packed:
                try:
                    values = track(next(sections), frames)
                    # Good values stay below 300. Leftover memory can decode to huge ones.
                    check(all(abs(v) < 1e5 for rows in values for row in rows or () for v in row),
                          'Damaged object track')
                except ValueError:
                    # Some shipped files have tracks padded with leftover memory.
                    values = None, None
                    damaged.append(name)
            visible = next(sections)[:frames] if shown else None
            check(visible is None or len(visible) == frames, 'Invalid visibility track')
            nodes.append((name, *values, visible))
    moves = []
    if scrolls:
        table = next(sections)
        check(len(table) == 16*scrolls, 'Invalid UV track table')
        for i in range(scrolls):
            name, values = text(next(sections)), next(sections)
            check(len(values) == 8*frames, 'Invalid UV track')
            moves.append((name, *table[16*i+4:16*i+7],
                          list(struct.iter_unpack('<2f', values))))
    mixes = []
    if blends:
        table = next(sections)
        check(len(table) == 16*blends, 'Invalid blend track table')
        for _ in range(blends):
            name, weights, slots = text(next(sections)), next(sections), next(sections)
            check(len(weights) == 16*frames and len(slots) == 4*frames, 'Invalid blend track')
            mixes.append((name, list(struct.iter_unpack('<4f', weights)),
                          list(struct.iter_unpack('<4B', slots))))
    check(next(sections, None) is None, 'Unexpected animation data')
    return Animation(frames, RATES[speed], samples, bones, trajectory, nodes, moves, mixes, damaged)


@dataclass
class Mesh:
    name: str
    textures: list
    shader: bytes
    vertices: list
    faces: list
    skin: list
    colors: list
    joint: str
    path: tuple = ()     # node name, then its ancestors
    rest: tuple = None   # node transform already applied to the vertices


def geometry(stream, name, textures, shader, joint, read_skin):
    head, *groups = stream.read()
    check(len(head) == 72, 'Unsupported draw header')
    nv, ni, stride = struct.unpack_from('<2xHH20xH', head)
    ib, vb = stream.single(), stream.single()
    base = stride - 8 if groups else stride
    check(base in (16, 24, 40, 44, 48, 56) and len(vb) == stride * nv and nv and ni % 3 == 0
          and len(ib) == (2 * ni + 3) & ~3, f'Invalid buffers ({nv}, {ni}, {stride})')
    indices = struct.unpack_from(f'<{ni}H', ib)
    check(all(i < nv for i in indices), 'Vertex index out of range')
    fmt = {16: '<3f', 24: '<5f', 40: '<9f', 56: '<13f'}.get(base, '<11f')
    vertices = [struct.unpack_from(fmt, vb, i * stride)
                for i in range(nv)]
    colors = [tuple(vb[p-4:p]) for p in range(base, len(vb)+1, stride)] if base != 44 else []
    check(all(math.isfinite(x) for v in vertices for x in v), 'Nonfinite vertex')
    skin = []
    if groups and read_skin:
        for table in groups:
            check(len(table) % 272 == 0, 'Truncated bone palette')
            for pos in range(0, len(table), 272):
                count, start, length = struct.unpack_from('<4xIII', table, pos)
                palette = table[pos + 16:pos + 16 + count]
                check(0 < count <= 256 and start == len(skin) and start + length <= nv,
                      'Invalid bone palette range')
                for i in range(start, start + length):
                    q = i * stride + base
                    if (name in ('Right_Thruster.0', 'Left_Thruster.0') and
                            textures == ['veh_exhaust_1_a3i5.tga'] and count == 1 and
                            vb[q:q+8] == bytes.fromhex('ff000000ffffffff')):
                        # The outer exhaust ring has no palette slot. Preserve it
                        # in model space rather than inventing a joint.
                        skin.append({})
                        continue
                    weights = {}
                    for w, slot in zip(vb[q:q+4], vb[q+4:q+8]):
                        if w:
                            check(slot < count, 'Invalid palette index')
                            bone = palette[slot]
                            weights[bone] = weights.get(bone, 0) + w
                    total = sum(weights.values())
                    check(total > 0, 'Unweighted vertex')
                    skin.append({bone: w / total for bone, w in weights.items()})
        check(len(skin) == nv, 'Incomplete skin')
    return Mesh(name, textures, shader, vertices, list(zip(*[iter(indices)] * 3)), skin, colors, joint)


def model(data, skin=True):
    stream = Stream(data)
    header, nodes, *parts = stream.read()
    check(len(header) == 28, 'Expected BFNMDL')
    nn, nm = struct.unpack_from('<2xHH', header)
    check(len(nodes) == nn * 24, 'Invalid node layout')
    names = {}
    joints = {}
    order = []
    owners = {}
    transforms = {}
    sections = iter(parts)
    for i in range(nn):
        mesh_id, = struct.unpack_from('<h', nodes, 24*i + 16)
        name = text(next(sections))
        order.append(name)
        labelled = any(nodes[24*i+20:24*i+24])
        if labelled:
            joints[mesh_id] = text(next(sections))
            check(any(header[24:28]), 'Missing rigid transform')
        # The final block stores per-node model-space transforms. Entries
        # with a zero homogeneous component are unused identity placeholders.
        if any(header[24:28]):
            check(any(header[24:28]) and len(parts[-1]) == 64*nn, 'Missing rigid transform')
            matrix = struct.unpack_from('<16f', parts[-1], i*64)
            check(all(map(math.isfinite, matrix)), 'Invalid rigid transform')
            if labelled:
                check(matrix[15] == 1, 'Invalid rigid transform')
            if mesh_id >= 0 and matrix[15] == 1:
                transforms[mesh_id] = matrix
        if mesh_id >= 0:
            names[mesh_id] = name
            owners[mesh_id] = i
    parents = [struct.unpack_from('<h', nodes, 24*i + 18)[0] for i in range(nn)]

    def lineage(i):
        path = []
        while 0 <= i < nn and len(path) < nn:
            path.append(order[i])
            i = parents[i]
        return tuple(path)
    descriptors = next(sections)
    check(len(descriptors) == nm * 36, 'Invalid draw descriptors')
    if any(header[20:24]):
        # Auxiliary spatial tree; section count at +26, followed by child blocks.
        colors, count = stream.read()
        check(len(colors) == struct.unpack('<I', count)[0]*4, 'Invalid tree colors')
        branch = stream.single()
        children, = struct.unpack_from('<H', branch, 26)
        check(len(branch) == 28 + children * 4, 'Invalid tree node')
        for _ in range(children):
            stream.read()
    for j in range(nm):
        check(len(stream.single()) == 36, 'Invalid mesh bounds')
        materials = descriptors[j * 36 + 2]
        slots = []
        for _ in range(materials):
            shader = stream.single()
            check(len(shader) == 80, 'Invalid material')
            fields = stream.read()
            slots.append(([text(s).lower() for s in fields[2:]], shader))
        for i, (textures, shader) in enumerate(slots):
            mesh = geometry(stream, f'{names.get(j, j)}.{i}', textures, shader, joints.get(j), skin)
            if j in transforms and not mesh.skin:
                mesh.vertices = [rigid_vertex(v, transforms[j]) for v in mesh.vertices]
                mesh.rest = transforms[j]
            mesh.path = lineage(owners.get(j, -1))
            yield mesh
    tail = stream.read()
    rooms, = struct.unpack_from('<H', header, 6)
    check(len(tail) == 1 + rooms*2 and len(tail[0]) == rooms*12 and stream.pos == len(data),
          'Unexpected model tail')


def rigid_vertex(vertex, matrix):
    """Transform rigid node positions and directions into model space."""
    def rotate(v):
        return tuple(sum(v[i]*matrix[4*i+j] for i in range(3)) for j in range(3))
    position = tuple(a+b for a, b in zip(rotate(vertex), matrix[12:15]))
    if len(vertex) < 9:
        return position + vertex[3:]
    return position + vertex[3:-6] + rotate(vertex[-6:-3]) + rotate(vertex[-3:])
