"""Standalone FIB explorer, extractor and optional media converter."""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import BrokenExecutor, Future, wait
import ctypes
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import struct
import sys
import time

from archive import index, decode
from addon.native import animation, key, model_path, skeleton, texture_path, Stream, bind, text
import convert
from convert import CannotContinue, extended, problem
import nintendo

VERSION = '0.4.22'


@dataclass(frozen=True)
class Extra:
    """A cutscene or HOME Menu file stored beside the FIB in a CCI."""
    index: int
    name: str
    kind: str
    offset: int
    size: int


class Source:
    """Bounded view of a loose FIB or the one in the root of a readable CCI.

    `files` lists the other CCI contents; `words` holds names from its program.
    """
    def __init__(self, f):
        self.f = f
        self.base = 0
        self.files = []
        self.words = b''
        self.size = f.seek(0, 2)
        f.seek(0)
        if f.read(8) != b'FUSE1.00':
            f.seek(0x100)
            if f.read(4) != b'NCSD':
                raise ValueError('Choose the .fib or a decrypted .cci of '
                                 'LEGO Star Wars III: The Clone Wars')
            f.seek(0x120)
            partition = struct.unpack('<I', f.read(4))[0] * 512
            f.seek(partition + 0x150)
            # The last letter is the region. Only E (USA) has been tested.
            if f.read(10)[:9] != b'CTR-P-ALG':
                raise ValueError('This .cci is a different game')
            f.seek(partition + 0x1b0)
            rom = partition + struct.unpack('<I', f.read(4))[0] * 512
            f.seek(rom)
            if f.read(4) != b'IVFC':
                raise ValueError('Readable RomFS required; choose a loose FIB instead')
            level = rom + 4096
            f.seek(level)
            table, listing, data = struct.unpack('<28xIII', f.read(40))
            f.seek(level + table)
            offset, size, length = struct.unpack('<8xQQ4xI', f.read(32))
            if length != 56 or f.read(length) != 'legostarwarsclonewars3ds.fib'.encode('utf-16le'):
                raise ValueError('Unexpected RomFS layout; choose a loose FIB instead')
            self.base = level + data + offset
            if self.base + size > self.size:
                raise ValueError('Truncated CCI')
            f.seek(level + table)
            self.romfs(f.read(min(listing, 1 << 20)), level + data)
            f.seek(partition + 0x1a0)
            self.exefs(partition + struct.unpack('<I', f.read(4))[0] * 512)
            self.size = size

    def add(self, name, kind, offset, size):
        if not safe(name) or offset + size > self.size or size > 128 << 20:
            raise ValueError('Invalid CCI file: ' + name)
        self.files.append((name, kind, offset, size))

    def romfs(self, table, data):
        pos = 0
        while pos < len(table):
            offset, size, length = struct.unpack_from('<8xQQ4xI', table, pos)
            name = table[pos+32:pos+32+length].decode('utf-16le').lower()
            if pos:
                kind = name.rsplit('.', 1)[-1]
                self.add('cutscenes/' + name if kind == 'moflex' else 'romfs/' + name,
                         kind, data + offset, size)
            pos += 32 + (length + 3 & ~3)

    def exefs(self, start):
        self.f.seek(start)
        table = self.f.read(160)
        for pos in range(0, 160, 16):
            label, offset, size = struct.unpack_from('<8sII', table, pos)
            label = label.rstrip(b'\0').decode('ascii')
            if label == '.code' and size < 16 << 20:
                # Only its path strings are used, to name records in the FIB.
                self.f.seek(start + 512 + offset)
                self.words = nintendo.blz(self.f.read(size))
            elif label in ('icon', 'banner', 'logo'):
                self.add(f'home menu/{label}.bin', label, start + 512 + offset, size)

    def extras(self, first):
        return [Extra(first+i, *row) for i, row in enumerate(self.files)]

    def payload(self, extra):
        self.f.seek(extra.offset)
        data = self.f.read(extra.size)
        if len(data) != extra.size:
            raise ValueError('Truncated CCI file')
        return data

    def seek(self, pos, whence=0):
        pos += self.size if whence == 2 else 0
        if not 0 <= pos <= self.size:
            raise ValueError('Invalid archive seek')
        return self.f.seek(self.base + pos) - self.base

    def tell(self):
        return self.f.tell() - self.base

    def read(self, n):
        return self.f.read(min(n, self.size - self.tell()))


# Everything that is neither a picture, sound, model nor level.
DATA = {'bin', 'bprt', 'bxls', 'customchar', 'nsc', 'tnf', 'txt'}


def classify_data(b):
    if b.startswith(b'NCSC\xff\xfe'):
        return 'nsc'
    if len(b) >= 4:
        last, first = struct.unpack_from('<HB', b)
        if first == 32 < last < 1024 and len(b) == 4 + 8*(last-first):
            return 'tnf'
    if len(b) >= 16:
        count, _, first, second = struct.unpack_from('<4I', b)
        if (count, first) == (2, 8) and second % 28 == 0:
            return 'bxls'
        if (count, first, second) == (7, 4, 4):
            return 'bprt'
    if len(b) == 600*180 and b[116:126] == b'char_head_':
        return 'customchar'
    for encoding in ('utf-16', 'utf-8') if b.startswith(b'\xff\xfe') else ('utf-8',):
        try:
            if all(c.isprintable() or c in '\r\n\t' for c in b.decode(encoding)):
                return 'txt'
        except UnicodeError:
            pass
    return 'bin'


def classify(b):
    if b.startswith(b'RIFF') and b[8:12] == b'WAVE':
        return 'wav'
    if b[:12] == struct.pack('<III', 1, 32, 32):
        return 'btga'
    if b.startswith(b'CameraFollow'):
        return 'cam'
    if len(b) >= 16:
        count, size, first = struct.unpack_from('<III', b)
        stop = 8 + 4*count + size
        if 0 < count <= 65536 and stop <= len(b):
            if first == 60:
                return 'blvl'
            if first == 16 and stop == len(b) and count >= 5 and struct.unpack_from(
                    '<I', b, 20)[0] == (count-4)*152:
                return 'bfnskl'
            if first == 28 and b[-12:] == struct.pack('<III', 1, 0, 0):
                return 'bfnmdl'
            if first == 28 and stop == len(b) and count >= 4 and (
                    struct.unpack_from('<I', b, 12)[0] == 20 and stop >= 12+4*count and
                    b[8+4*count] == 0 and b[10+4*count:12+4*count] == bytes(2)):
                return 'bfnanm'
            if first == 40 and count == 1 and len(b) >= 64 and (
                    struct.unpack_from('<II', b, 12) == (1, 1) and
                    struct.unpack_from('<I', b, 28)[0] == 16 and
                    struct.unpack_from('<I', b, 44)[0] == len(b)-64):
                return 'bwav'
            if stop == len(b) and struct.unpack_from('<II', b, 8) == (4, 64):
                return 'bxaml'
            # Short object animations: one block, no model names.
            if first == 28 and stop == len(b) and b'.fnmdl' not in b.lower():
                return 'bfnanm'
    return 'bin'


def safe(name):
    return (len(name) <= 220 and all(
        re.fullmatch(r'[a-z0-9_][a-z0-9_. &+-]*', part) and not part.endswith((' ', '.'))
        and not re.fullmatch(r'con|prn|aux|nul|com\d|lpt\d', part.split('.')[0].rstrip())
        for part in name.split('/')))


LAYOUTS = tuple(f'sprites/blend/{x}/' for x in ('frontend', 'hud_trial', 'missionselect'))
SPRITES = ('sprites/', 'sprites/portraits/', 'sprites/portraits/48portraits/48_',
           'sprites/portraits/64portraits/64_', 'sprites/portraits/flight/',
           'sprites/flightlevels/', 'sprites/blend/planets/', 'sprites/touchicons/',
           'particles/', 'fonts/')
EXTENSIONS = {'room-list': ('.bfnmdl',), 'btga': ('.btga', '.bpng'), 'customchar': ('.bin',)}


def words(b):
    """Whole file-stem strings, without a folder or source extension."""
    for match in re.finditer(rb'(?i)(?<![a-z0-9_])([a-z0-9][a-z0-9_]{2,63})(?:\.b?(?:tga|wav))?\x00', b):
        yield match[1].decode('ascii').lower()


def program_names(b):
    """Asset paths written directly in the program, plus its bare name strings."""
    for match in re.finditer(rb'(?i)([a-z0-9_][a-z0-9_ ./\\-]{2,100})\.b?tga\x00', b):
        yield match[1].decode('ascii').lower().replace('\\', '/').strip('/') + '.btga'


def references(b, kind):
    if kind == 'blvl':
        name = text(Stream(b).read()[1]).lower()
        if name.endswith('.lvl'):
            yield 'levels/' + name[:-4] + '.blvl'
            yield 'levels/' + name[:-4] + '.cam'
    if kind in DATA | {'blvl', 'cam'}:
        for match in re.finditer(rb'(?i)(?<![a-z0-9_])[a-z][a-z0-9_]{3,40}', b):
            yield 'music/' + match[0].decode('ascii').lower() + '.wav'
    if kind in DATA and b'lego_sfx/' in b:
        for match in re.finditer(rb'(?i)([a-z0-9_][a-z0-9_ ./-]{2,110})\x00', b):
            yield 'sounds/' + match[1].decode('ascii').lower() + '.bwav'
    if kind == 'bxaml':
        for match in re.finditer(rb'(?i)images\\([a-z0-9_ .-]{2,60})\.png\x00', b):
            for folder in LAYOUTS:
                yield f'{folder}images/{match[1].decode("ascii").lower()}.bpng'
        for word in words(b):
            for folder in LAYOUTS:
                yield f'{folder}{word}.bxaml'
    if kind not in DATA | {'blvl', 'bfnmdl', 'room-list'}:
        return
    for match in re.finditer(rb'(?i)([a-z0-9_][a-z0-9_ .-]{1,110})\x00', b):
        token = match[1].decode('ascii').lower()
        if kind not in DATA:
            token = token[-match.start() % 4:]
        if token.endswith('.tga'):
            yield texture_path(token).split('/', 1)[1]
        elif kind == 'blvl' and len(token) > 3 and '.' not in token:
            for ext in ('bfnmdl', 'bfnskl'):
                yield model_path(token, ext).split('/', 1)[1]


def catalog(data):
    stream = Stream(data)
    header = stream.read()[0]
    if len(header) != 28 or not any(header[6:8]):
        return []
    count, = struct.unpack_from('<H', header, 6)
    fields = stream.read()
    while stream.pos < len(data):
        fields = stream.read()
    if len(fields) != 1 + 2*count:
        return []
    return [text(name).lower().removesuffix('.fnmdl') + '.bfnmdl' for name in fields[2::2]]


def sprite_names(candidates, keys, stems, program):
    """Try confirmed sprite folders; a CRC match alone is weak, so the type must agree too."""
    paths = set(program_names(program))
    stems |= {x.rsplit('/', 1)[-1].removesuffix('.btga') for x in paths} | set(words(program))
    stems |= {x.removeprefix('char_') for x in stems}
    paths.update(f'{folder}{stem}.btga' for folder in SPRITES for stem in stems)
    paths.update(f'sprites/blend/planets/{stem}256.btga' for stem in stems)
    paths.update(f'{folder}{stem}.bxaml' for folder in LAYOUTS for stem in words(program))
    paths.update(f'music/{stem}.wav' for stem in words(program))
    for path in paths:
        for prefix in ('', 'pspdata/', '3dsdata/'):
            if key(prefix+path) in keys and safe(prefix+path):
                candidates[key(prefix+path)].add(prefix+path)


def extra_names(candidates, keys, catalogs, clips):
    stems = {Path(name).stem for paths in candidates.values() for name in paths
             if name.endswith('.bfnmdl')}
    for stem in stems:
        for level in (1, 2, 3):
            for ext in ('bfnmdl', 'bfnskl'):
                for prefix in ('', 'pspdata/', '3dsdata/'):
                    path = prefix + model_path(f'{stem}_lod{level}', ext).split('/', 1)[1]
                    if key(path) in keys and safe(path):
                        candidates[key(path)].add(path)
    for k, rooms in catalogs.items():
        for name in list(candidates[k]):
            for room in rooms:
                path = name.rsplit('/', 1)[0] + '/' + room
                if safe(path) and key(path) in keys:
                    candidates[key(path)].add(path)
    for stem in stems:
        if not stem.startswith('char_'):
            continue
        for clip in clips:
            path = f'models/{stem}/{stem}{clip}.bfnanm'
            if key(path) in keys and safe(path):
                candidates[key(path)].add(path)
    for group in ('gametext', 'hinttext', 'crawltext'):
        for lang in ('da', 'de', 'es', 'fr', 'it', 'uk', 'us'):
            path = f'3dsdata/localisation/{group}_{lang}.loc'
            if key(path) in keys:
                candidates[key(path)].add(path)


@lru_cache(None)
def listed():
    """The known file names by key. Each still has to match the type of its record."""
    names = (Path(__file__).parent/'names.txt').read_text(encoding='ascii').splitlines()
    return {key(name): name for name in names}


def listed_name(ident, kind):
    name = listed().get(ident, '')
    return name if name.endswith(suffixes(kind)) else None


def fingerprint(entries):
    return hashlib.sha256(b''.join(
        struct.pack('<III', e.key, e.offset, e.packed) for e in entries)).hexdigest()


def listed_matches(entries):
    """Which models each animation fits, worked out earlier for one exact archive.

    Returns None for any other archive. Values are record indices; `s` marks a skeleton.
    """
    first, *lines = (Path(__file__).parent/'matches.txt').read_text(encoding='ascii').splitlines()
    if first != fingerprint(entries):
        return None
    return {int(clip): fits for clip, *fits in map(str.split, lines)}


def apply_matches(matches, rows):
    def path(index, kind):
        row = rows[index]
        return (row['output'] or listed_name(row['key'], kind) or
                f'{index:05d}_{row["key"]}.{kind}')

    for index, fits in matches.items():
        row = rows[index]
        if row['status'] != 'decoded' or not row['output']:
            continue
        if fits[0].startswith('s'):
            row['skeleton'] = path(int(fits[0][1:]), 'bfnskl')
        else:
            row['models'] = [path(int(x), 'bfnmdl') for x in fits]


def suffixes(kind):
    return EXTENSIONS.get(kind, (f'.{kind}',))


def joints_key(bones):
    return tuple(b[0].lower().rsplit(':', 1)[-1] for b in bones)


def animation_models(root, rows, step=lambda: None, stop=lambda: False):
    """Note which models an animation fits when its own folder has none.

    Judged by limb lengths, the names of moving parts, or tracks named after a model. When the
    game has the right skeleton but no model for it, that skeleton is noted instead.
    Returns whether it was stopped early.
    """
    rows = [row for row in rows if row['output'] and row['status'] == 'decoded']
    owners, nodes, stems, by_key = defaultdict(set), defaultdict(set), defaultdict(list), {}
    skeletons = {}
    for row in rows:
        if stop():
            return True
        path = row['output']
        try:
            if row['type'] == 'bfnskl':
                skeletons[path] = skeleton((root/path).read_bytes()), row['key']
            elif row['type'] == 'bfnmdl':
                by_key[int(row['key'], 16)] = path
                if row['name']:
                    stems[Path(path).stem].append(path)
                header, table, *parts = Stream((root/path).read_bytes()).read()
                names = iter(parts)
                for i in range(struct.unpack_from('<H', header, 2)[0]):
                    name = text(next(names)).lower()
                    owners[name].add(path)
                    nodes[path].add(name)
                    if any(table[24*i+20:24*i+24]):
                        next(names)
        except (ValueError, struct.error, StopIteration):
            continue
    # Models that share a skeleton: the one with the most named animations comes first.
    used = Counter(Path(row['name']).parent.name for row in rows
                   if row['type'] == 'bfnanm' and row['name'])
    sibling = int(key('mdl'), 16) ^ int(key('skl'), 16)
    direct = {path: stems.get(Path(path).stem) or [
        by_key[x] for x in [int(k, 16) ^ sibling] if x in by_key]
        for path, (_, k) in skeletons.items()}
    twins = defaultdict(list)
    for path, (bones, _) in skeletons.items():
        twins[joints_key(bones)] += direct[path]
    joints = defaultdict(set)
    for path, (bones, _) in skeletons.items():
        joints[Path(path).stem].add(len(bones))
    rigs = defaultdict(list)
    for path, (bones, _) in skeletons.items():
        rigs[len(bones)].append((path, bones, direct[path] or twins[joints_key(bones)]))
    lost, family = [], {}
    for row in rows:
        if row['type'] != 'bfnanm':
            continue
        if stop():
            return True
        step()
        folder = Path(row['name']).parent.name if row['name'] else None
        try:
            clip = animation((root/row['output']).read_bytes())
        except (ValueError, struct.error, StopIteration):
            continue
        tracks = [item[0] for item in clip.objects + clip.scrolls]
        # An animation is sometimes filed under a model that lost or never had its parts.
        if folder in stems and (
                len(clip.bones) in joints.get(folder, {len(clip.bones)}) if clip.bones else
                not tracks or any(bind(tracks, nodes[path], folder) for path in stems[folder])):
            continue
        own = [r for r in rigs[len(clip.bones)] if folder and Path(r[0]).stem == folder]
        rig, fits = matching_models(clip, own or rigs[len(clip.bones)], owners, nodes, bool(own))
        if fits:
            row['models'] = sorted(fits, key=lambda path: -used[Path(path).stem])[:8]
            family.setdefault((folder, len(clip.bones)), row['models'])
        elif clip.bones:
            lost.append((row, (folder, len(clip.bones)), rig))
    # Clips that start fully collapsed fit nothing by themselves, but share a folder.
    for row, group, rig in lost:
        if group[0] and group in family:
            row['models'] = family[group]
        elif rig:
            row['skeleton'] = rig
    return False


def matching_models(clip, rigs, owners, nodes, certain=False):
    """Return the best skeleton file, if any, and the models that fit equally well."""
    tracks = {item[0].lower() for item in clip.objects + clip.scrolls + clip.blends}
    shared = Counter()
    for name in tracks:
        for path in owners.get(name, ()):
            shared[path] += 1/len(owners[name])  # rare part names say more
    if not clip.bones:
        exact = set.intersection(*(owners.get(x, set()) for x in tracks)) if tracks else set()
        if exact:
            return None, sorted(exact)
        best = max(shared.values(), default=0)
        fits = [p for p in shared if shared[p] > .9*best and
                2*sum(p in owners.get(x, ()) for x in tracks) >= len(tracks)]
        if best >= .25 and fits:
            return None, sorted(fits)
        # Then models whose names or part names were only partly kept.
        names = [item[0] for item in clip.objects]
        bound = {p: sum(a != b for a, b in bind(names, nodes[p], Path(p).stem).items())
                 for p in nodes} if names else {}
        most = max(bound.values(), default=0)
        fits = [p for p in bound if most and bound[p] == most]
        return None, sorted(fits, key=lambda p: len(Path(p).stem))
    start = [pose[9:12] if len(pose) == 12 else pose[12:15]
             for pose in ((channels or matrices)[0] for channels, matrices in clip.bones)]
    close, partial = [], []
    for path, bones, models in rigs:
        size = max(math.hypot(*b[2][12:15]) for b in bones) or 1
        gaps = [math.dist(p, b[3][12:15]) for p, b in zip(start, bones)]
        limbs = [gap for gap, b in zip(gaps, bones) if b[1] >= 0]
        score = sum(min(gap/size, .2) for gap in limbs)/len(limbs) if limbs else 1
        if certain or score < .1 or not limbs and gaps[0] < .1 and max(map(abs, start[0])) > .05:
            close.append((score if limbs else gaps[0], path, models))
        # Engine flares and pads stretch at once, so compare each joint with its own length too.
        ratio = sum(gap/max(math.hypot(*p), math.hypot(*b[3][12:15]), .1)
                    for gap, p, b in zip(gaps, start, bones))/len(gaps)
        partial.append((-max((shared[m] for m in models), default=0), ratio, path, models))
    if close:
        close.sort(key=lambda x: x[0])
        best = close[0]
        fits = {m for score, _, models in close if score <= 1.1*best[0] + .01 for m in models}
        if shared:
            top = max((shared[m] for m in fits), default=0)
            fits = {m for m in fits if shared[m] >= .9*top}
        return best[1], sorted(fits)
    partial.sort(key=lambda x: x[:2])
    if partial and (partial[0][0] <= -.05 or partial[0][1] < .4):
        overlap, ratio, path, _ = partial[0]
        return path, sorted({m for o, r, _, models in partial for m in models
                             if o <= .9*overlap and r <= 1.1*ratio + .01})
    return None, []


def identify(b):
    """The type of a decoded record, and the models it lists if it is a room catalog."""
    kind, rooms = classify(b), None
    if kind == 'bin' and b'.fnmdl' in b.lower() and b[8:12] == struct.pack('<I', 28):
        rooms = catalog(b)
        if rooms:
            kind = 'bfnmdl' if any(Stream(b).read()[0][4:6]) else 'room-list'
    if kind == 'bin' and len(b) >= 8 and b.endswith(b'\0'):
        start, = struct.unpack_from('<I', b)
        if 16 <= start < min(len(b), 1 << 20) and start % 4 == 0:
            offsets = [n for n, in struct.iter_unpack('<I', b[:start])]
            if offsets == sorted(offsets) and offsets[-1] < len(b):
                kind = 'loc'
    return (classify_data(b) if kind == 'bin' else kind), rooms


def level_kind(b):
    """BLVL also holds characters and single objects; the name stored inside tells which."""
    name = text(Stream(b).read()[1]).lower()
    return {'char': 'character', 'lvl': 'level'}.get(name.split('_')[0], 'object')


def kinds(source):
    """Yield (index, type) for every record, unpacking no more than needed.

    BLVL records are reported as character, level or object.
    """
    with open(source, 'rb') as f:
        stream = Source(f)
        entries = index(stream)
        for e in entries:
            try:
                b = decode(stream, e, middle=False)
                kind = classify(b)
                if kind == 'bin':
                    kind, _ = identify(decode(stream, e))
                elif kind == 'blvl':
                    kind = level_kind(b)
                yield e.index, kind
            except (ValueError, OSError, NotImplementedError, struct.error, IndexError):
                yield e.index, None
        for e in stream.extras(len(entries)):
            yield e.index, e.kind


class Meter:
    """One progress value from 0 to 1 for the whole job, weighted by estimated time."""
    def __init__(self, report, total):
        self.report, self.value = report, 0
        self.plan(total)

    def plan(self, remaining):
        """Spread what is left of the bar over the work now known to remain."""
        self.start, self.done, self.total = self.value, 0, remaining or 1

    def add(self, cost, note, running=0):
        self.done += cost
        share = min((self.done + running)/self.total, 1)
        self.value = max(self.value, self.start + (1-self.start)*share)
        self.report(self.value, note)


# Estimated seconds; only the proportions matter.
MATCHING = .045


def unpacking(entry):
    if isinstance(entry, Extra) or entry.packed >> 30 == 0:
        return .002 + entry.size*1e-8
    return .002 + entry.size*3e-7


def estimate(converter, entry, kind):
    """Expected conversion time; without a known type, use the average mix of the game."""
    if isinstance(entry, Extra):
        kind = entry.kind
    elif not kind and entry.packed >> 30 == 0 and entry.size > 1 << 20:
        kind = 'wav'
    if kind:
        return converter.cost(kind, entry.size)
    return .33*converter.cost('btga', entry.size) + .09*converter.cost('bwav', entry.size)


FOLDER = 'Clone Wars extract'


WORK = '.clone-wars-work'


def destination(path, *, reserved=False):
    """Snapshot the exact folder and previous report before asking for confirmation."""
    root = extended(path)
    if root.is_symlink() or getattr(root, 'is_junction', lambda: False)():
        raise ValueError('The extraction folder is a link. Move it aside before extracting.')
    if not root.exists():
        return None
    if not root.is_dir():
        raise ValueError(f'A file named "{FOLDER}" is in the way. Rename it first.')
    if not reserved and (root/WORK).exists():
        raise ValueError(f'An export is running or was interrupted. If it stopped, rename '
                         f'"{FOLDER}" beside the program before trying again.')
    report = root/'manifest.json'
    stamp = None
    if report.is_symlink() or (not report.exists() and any(
            p.name != WORK for p in root.iterdir())):
        raise ValueError(f'This folder contains other files. Rename "{FOLDER}" beside the '
                         'program before extracting.')
    if report.exists():
        stat = report.stat()
        if not report.is_file() or stat.st_size > 128 << 20:
            raise ValueError(f'This folder has another manifest. Rename "{FOLDER}" first.')
        with report.open('rb') as f:
            header = f.read(1024)
        if not all(field in header for field in (b'"summary"', b'"decoded"', b'"skipped"')):
            raise ValueError(f'This folder has another manifest. Rename "{FOLDER}" first.')
        stamp = stat.st_ino, stat.st_mtime_ns, stat.st_size
    return root.stat().st_ino, stamp


def merge_report(root, new):
    """Keep unselected records available to Blender and retain earlier conversion paths."""
    old = json.loads((root/'manifest.json').read_text(encoding='utf8'))
    report = new/'manifest.json'
    current = json.loads(report.read_text(encoding='utf8'))
    allowed = {Path('manifest.json')}
    fields = ('index', 'key', 'offset', 'packed', 'decoded')
    for group in ('entries', 'extras'):
        rows = current[group]
        prior = old.get(group, [])
        if len(rows) != len(prior):
            raise CannotContinue(f'Different archive. Rename "{FOLDER}" first.')
        for i, (row, before) in enumerate(zip(rows, prior)):
            if any(row.get(k) != before.get(k) for k in fields):
                raise CannotContinue(f'Different archive. Rename "{FOLDER}" first.')
            if not before.get('output'):
                continue
            allowed.add(Path(before['output']))
            copies = before.get('converted', [])
            allowed.update(map(Path, copies))
            if row['status'] == 'skipped':
                rows[i] = before
            elif copies and row['sha256'] == before['sha256']:
                row['converted'] = sorted(set(copies + row.get('converted', [])))
    rows = current['entries'] + current['extras']
    totals = Counter(r['status'] for r in rows)
    for status in ('decoded', 'skipped', 'failed', 'unsupported'):
        current['summary'][status] = totals[status]
    current['summary'].update(converted=sum('converted' in r for r in rows),
                              conversion_failed=sum('conversion_error' in r for r in rows))
    report.write_text(json.dumps(current, indent=2), encoding='utf8')
    return allowed


def install_files(root, work, previous, source, stop):
    """Install only completed outputs. Keep replaced files until the report is in place."""
    new = work/'new'
    allowed = merge_report(root, new) if previous else set()
    files = [p.relative_to(new) for p in new.rglob('*') if p.is_file()]
    files.sort(key=lambda p: p == Path('manifest.json'))
    installed, saved, created = [], [], []
    checked = {root}
    base = root.resolve()
    try:
        for rel in files:
            if stop():
                raise CannotContinue('Canceled. The previous files were kept.')
            target = root/rel
            for parent in reversed(rel.parents):
                folder = root/parent
                if folder in checked:
                    continue
                if folder.resolve() != base/parent:
                    raise CannotContinue(f'A linked folder is in the way. Rename "{FOLDER}" first.')
                if not folder.exists():
                    folder.mkdir()
                    created.append(folder)
                checked.add(folder)
            if target.exists() or target.is_symlink():
                if (rel not in allowed or target.is_symlink() or not target.is_file()
                        or target.samefile(source)):
                    raise CannotContinue(f'Cannot replace {rel}. Rename "{FOLDER}" first.')
                backup = work/'previous'/rel
                backup.parent.mkdir(parents=True, exist_ok=True)
                target.rename(backup)
                saved.append((backup, target))
            (new/rel).rename(target)
            installed.append(target)
    except BaseException:
        for target in reversed(installed):
            target.unlink()
        for backup, target in reversed(saved):
            backup.rename(target)
        for folder in reversed(created):
            folder.rmdir()
        raise


def extract_to(source, dest, action, selected, *, existing=None, **options):
    """Reserve the exact GUI destination while preparing the export."""
    root = extended(dest)
    if destination(root) != existing:
        raise CannotContinue('The extraction folder changed. Try again.')
    if existing is None:
        try:
            root.mkdir(parents=True)
        except OSError as exc:
            raise CannotContinue('Cannot create the extraction folder. Move the whole program '
                                 'folder somewhere you can save files.') from exc
    work = root/WORK
    try:
        work.mkdir()
    except OSError as exc:
        raise CannotContinue('Folder busy or unavailable. Check that you can save files '
                             'beside the program.') from exc
    try:
        if existing and destination(root, reserved=True) != existing:
            raise CannotContinue('The extraction folder changed. Try again.')
        result = run(source, work/'new', action, selected, **options)
        if existing and any(result.get(k) for k in (
                'cancelled', 'failed', 'unsupported', 'conversion_failed')):
            raise CannotContinue('Export incomplete. The previous files were kept.')
        if not existing:
            # Preserve partial results in a newly created folder, as in the CLI.
            for child in (work/'new').iterdir():
                child.rename(root/child.name)
        else:
            if destination(root, reserved=True) != existing:
                raise CannotContinue('The extraction folder changed. Try again.')
            install_files(root, work, existing[1], source, options['stop'])
    except BaseException:
        backup = work/'previous'
        if backup.exists() and any(p.is_file() for p in backup.rglob('*')):
            raise CannotContinue(f'Recovery needed. Previous files remain in {WORK}/previous.')
        shutil.rmtree(work, ignore_errors=True)
        raise
    shutil.rmtree(work)
    return result


def check_space(root, converter, wanted, known):
    """Refuse to start when the files cannot fit; the estimate is on the generous side."""
    def room(e):
        kind = e.kind if isinstance(e, Extra) else known.get(e.index)
        if not kind and e.packed >> 30 == 0 and e.size > 1 << 20:
            kind = 'wav'
        if kind:
            return converter.room(kind, e.size)
        return .33*converter.room('btga', e.size) + .09*converter.room('bwav', e.size)

    need = sum(e.size + 4096 + room(e) for e in wanted)
    place = next((p for p in root.parents if p.exists()), None)
    if not place:
        raise ValueError('That location cannot be used. Check the folder name, and that the '
                         'drive is connected.')
    free = shutil.disk_usage(place).free
    if free < need:
        raise ValueError(f'Not enough free space. This needs about {need/1e6:,.0f} MB, and the '
                         f'drive has {free/1e6:,.0f} MB free.')


def run(source, dest, action, selected=None, progress=lambda *args: None, stop=lambda: False,
        known=None, **formats):
    """List, verify or extract; `formats` are the Converter's options.

    `progress` receives the finished part of the whole job, from 0 to 1, and a description.
    `known` may give record types by index, for a better time estimate.
    """
    if not Path(source).is_file():
        raise FileNotFoundError('The game file cannot be found. If it was moved or renamed, open '
                                'it again.')
    with open(source, 'rb') as f:
        stream = Source(f)
        entries = index(stream)
        extras = stream.extras(len(entries))
        if selected and not selected <= {e.index for e in entries + extras}:
            raise ValueError('Selection outside archive')
        if action == 'list':
            return entries + extras
        if action != 'extract' and any(formats.values()):
            raise ValueError('Conversion requires extraction')
        root = extended(dest)
        # Checks formats and the converter before anything is written.
        converter = convert.Converter(root, **formats)
        known = known or {}
        wanted = [e for e in entries + extras if not selected or e.index in selected]
        converter.many = len(wanted) > 200
        if root.exists():
            raise FileExistsError('That folder already exists. Choose a new name.')
        if action == 'extract':
            check_space(root, converter, wanted, known)
        try:
            root.mkdir(parents=True)
        except OSError as exc:
            raise ValueError('That folder could not be created. Check its name, and that you can '
                             f'save files there.\n\n{exc.strerror}') from exc
        matches = listed_matches(entries)
        meter = Meter(progress, sum(
            unpacking(e) + (action == 'extract')*(
                estimate(converter, e, known.get(e.index)) +
                MATCHING*(matches is None)*(known[e.index] == 'bfnanm' if e.index in known
                                            else .2)) for e in wanted))
        keys = Counter(f'{e.key:08x}' for e in entries)
        candidates = defaultdict(set)
        catalogs = {}
        clips = set()
        stems = set()
        made = {root}
        rows = []
        cancelled = False
        for e in entries:
            k = f'{e.key:08x}'
            item = dict(index=e.index, key=k, offset=e.offset, packed=e.packed,
                        decoded=e.size, status='skipped', name=None, confidence='unknown',
                        stored=None, type=None, output=None, sha256=None)
            rows.append(item)
            cancelled |= stop()
            if cancelled or selected and e.index not in selected:
                continue
            try:
                b = decode(stream, e)
                if stream.tell() != e.end:
                    raise ValueError('Record does not fill its physical extent')
                kind, rooms = identify(b)
                if rooms:
                    catalogs[k] = rooms
                if kind in DATA and b'genmale_idle\0' in b:
                    clips.update(x.decode().lower() for x in re.findall(
                        rb'([A-Za-z0-9_]{3,64})\x00', b[:1 << 20])[:2048])
                item.update(stored=stream.tell()-e.offset, type=kind,
                            sha256=hashlib.sha256(b).hexdigest())
                # Looking for names needs the whole game; a selection uses the list alone.
                if not selected and kind in DATA | {'blvl', 'cam', 'loc', 'bxaml'}:
                    stems.update(words(b))
                for ref in () if selected else references(b, kind):
                    for prefix in ('', 'pspdata/', '3dsdata/'):
                        path = prefix + ref
                        if safe(path) and key(path) in keys:
                            candidates[key(path)].add(path)
                if action == 'extract':
                    # A listed name is used right away: renaming later can fail while an
                    # antivirus program still has the new file open.
                    output = keys[k] == 1 and listed_name(k, kind) or f'{e.index:05d}_{k}.{kind}'
                    folder = (root / output).parent
                    if folder not in made:
                        folder.mkdir(parents=True, exist_ok=True)
                        made.add(folder)
                    with (root / output).open('xb') as out:
                        out.write(b)
                    item['output'] = output
                item['status'] = 'decoded'
            except (ValueError, OSError, NotImplementedError, struct.error, IndexError) as exc:
                item.update(status='unsupported' if isinstance(exc, NotImplementedError)
                            else 'failed', error=problem(exc, root))
            meter.add(unpacking(e), 'extracting ' + (listed_name(k, item['type']) or k))
        others = []
        for e in extras:
            item = dict(index=e.index, name=e.name, type=e.kind, offset=e.offset, decoded=e.size,
                        status='skipped', output=None, sha256=None)
            others.append(item)
            cancelled |= stop()
            if cancelled or selected and e.index not in selected:
                continue
            try:
                b = stream.payload(e)
                if action == 'extract':
                    target = root / e.name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open('xb') as out:
                        out.write(b)
                    item['output'] = e.name
                item.update(status='decoded', sha256=hashlib.sha256(b).hexdigest())
            except (ValueError, OSError) as exc:
                item.update(status='failed', error=problem(exc, root))
            meter.add(unpacking(e), 'extracting ' + e.name)
    if not selected:
        extra_names(candidates, keys, catalogs, clips)
        sprite_names(candidates, keys, stems, stream.words)
    for item in rows:
        k = item['key']
        known_name = listed_name(k, item['type'])
        names = [known_name] if known_name else sorted(
            x for x in candidates[k] if x.endswith(suffixes(item['type'])))
        if len(names) == 1 and keys[k] == 1:
            name = names[0]
            item.update(name=name, confidence='candidate path + CRC + type')
            if item['output'] and item['output'] != name:
                target = root / name
                try:
                    if not target.resolve().is_relative_to(root.resolve()) or target.exists():
                        raise ValueError('Output collision or unsafe parent')
                    target.parent.mkdir(parents=True, exist_ok=True)
                    original = root / item['output']
                    if sys.platform == 'win32':
                        original.rename(target)
                    else:
                        target.hardlink_to(original)
                        original.unlink()
                    item['output'] = name
                except (ValueError, OSError) as exc:
                    item.update(status='failed', error=problem(exc, root))
        elif names:
            item.update(candidates=names, confidence='ambiguous')
    if action == 'extract':
        todo = [(row, converter.cost(row['type'], row['decoded'])) for row in rows + others
                if row['output']]
        todo = [(row, cost) for row, cost in todo if cost]
        clips = 0 if matches is not None else sum(row['type'] == 'bfnanm' for row in rows)
        meter.plan(sum(cost for _, cost in todo) + MATCHING*clips)
        if matches is not None:
            apply_matches(matches, rows)
        elif not cancelled:
            cancelled |= animation_models(root, rows, lambda: meter.add(
                MATCHING, 'matching animations to models'), stop)
        if converter:
            cancelled |= media(converter, root, todo, meter, lambda: cancelled or stop())
    totals = Counter(row['status'] for row in rows + others)
    summary = dict(count=len(rows + others), cancelled=cancelled,
                   **{s: totals[s] for s in ('decoded', 'failed', 'unsupported', 'skipped')})
    if converter:
        summary.update(converted=sum('converted' in row for row in rows + others),
                       conversion_failed=sum('conversion_error' in row for row in rows + others))
    with (root / 'manifest.json').open('x', encoding='utf8') as out:
        json.dump(dict(summary=summary, entries=rows, extras=others), out, indent=2)
    return summary


def media(converter, root, todo, meter, stop):
    """Write converted copies; the native files stay unchanged."""
    pending = []
    errors = (ValueError, OSError, struct.error, IndexError)

    def finish(row, cost, items):
        nonlocal cancelled
        jobs = [x for x in items if isinstance(x, Future)]
        note = 'converting ' + row['output']
        while jobs and wait(jobs, timeout=.2)[1]:
            if stop():
                cancelled = True
                return
            meter.add(0, note, sum(c*converter.partial.get(r['output'], 0)
                                   for r, c, _ in pending))
        try:
            paths = converter.outputs(items)
            if paths:
                row['converted'] = paths
        except errors as exc:
            row['conversion_error'] = problem(exc, root)
        meter.add(cost, note)

    cancelled = False
    try:
        for row, cost in todo:
            if cancelled or stop():
                cancelled = True
                break
            try:
                data = (root/row['output']).read_bytes()
                pending.append((row, cost, converter.convert(row['type'], row['output'], data)))
            except errors as exc:
                row['conversion_error'] = problem(exc, root)
                meter.add(cost, 'converting ' + row['output'])
            # Finished files need no waiting; keep only some running ones queued.
            while pending and not cancelled and (len(pending) > 32 or all(
                    not isinstance(x, Future) or x.done() for x in pending[0][2])):
                finish(*pending[0])
                if not cancelled:
                    pending.pop(0)
        while pending and not cancelled:
            finish(*pending[0])
            if not cancelled:
                pending.pop(0)
    except BrokenExecutor as exc:
        cancelled = True
        raise CannotContinue('Part of the program stopped unexpectedly. Extract again into a new '
                             'folder.') from exc
    except BaseException:
        cancelled = True
        raise
    finally:
        converter.close(cancelled)
        for row, _, items in pending:  # after stopping, still note what was finished
            if items and all(not isinstance(x, Future) or not x.cancelled() and
                             not x.exception() for x in items):
                row['converted'] = converter.outputs(items)
    return cancelled


def end_together():
    """Have Windows end everything this process started if it is closed, even by force."""
    if sys.platform != 'win32' or ctypes.sizeof(ctypes.c_void_p) != 8:
        return
    api = ctypes.WinDLL('kernel32')
    api.CreateJobObjectW.restype = ctypes.c_void_p
    job = ctypes.c_void_p(api.CreateJobObjectW(None, None))
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION with only "kill on job close" set. The handle stays
    # open on purpose; it closes when this process ends.
    limits = struct.pack('<16xI124x', 0x2000)
    if job and api.SetInformationJobObject(job, 9, limits, len(limits)):
        api.AssignProcessToJobObject(job, ctypes.c_void_p(-1))


def yield_to_others():
    """Lower this process and everything it starts, so the computer stays responsive."""
    if sys.platform == 'win32':
        api, this = ctypes.windll.kernel32, ctypes.c_void_p(-1)
        if api.GetPriorityClass(this) != 0x40:  # already idle is lower still
            api.SetPriorityClass(this, 0x4000)  # below normal


def export(pipe, stop, *args, **options):
    """Run in its own process, so the window never waits for the work."""
    end_together()
    yield_to_others()
    last = 0

    def progress(part, note):
        nonlocal last
        now = time.monotonic()
        if now - last > .05:
            last = now
            pipe.send(('progress', part, note))

    try:
        pipe.send(('done', extract_to(*args, progress=progress, stop=stop.is_set, **options)))
    except Exception as exc:
        pipe.send(('error', str(exc) or type(exc).__name__))


def scan(pipe, source):
    """Send every record's type in batches, then None. Also runs in its own process."""
    yield_to_others()
    batch = []
    try:
        for item in kinds(source):
            batch.append(item)
            if len(batch) == 200:
                pipe.send(batch)
                batch = []
    except (ValueError, OSError, struct.error):
        pass  # the remaining types stay unknown
    pipe.send(batch)
    pipe.send(None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['list', 'verify', 'extract'])
    parser.add_argument('source')
    parser.add_argument('destination', nargs='?')
    parser.add_argument('--only', type=int, nargs='+', help='zero-based record indices')
    parser.add_argument('--textures', choices=convert.TEXTURES,
                        help='also convert pictures (jpg has no transparency)')
    parser.add_argument('--music', choices=convert.MUSIC,
                        help='also convert music, which is already WAV')
    parser.add_argument('--sounds', choices=convert.SOUNDS, help='also convert sound effects')
    parser.add_argument('--video', choices=convert.VIDEO,
                        help='also convert cutscenes (left-eye picture)')
    parser.add_argument('--tables', choices=convert.TABLES,
                        help='also convert text, spreadsheets and font layouts')
    parser.add_argument('--ffmpeg', help='converter to use for MP4, MP3, OGG and JPEG')
    args = parser.parse_args()
    if args.action != 'list' and not args.destination:
        parser.error('Provide a new destination directory')

    shown = -1

    def report(part, note):
        nonlocal shown
        if int(part*100) > shown:
            shown = int(part*100)
            print(f'{shown}% {note}', file=sys.stderr)

    import signal
    stopped = False

    def cancel(*_):
        nonlocal stopped
        stopped = True

    signal.signal(signal.SIGINT, cancel)
    formats = {name: getattr(args, name) for name in (
        'textures', 'music', 'sounds', 'video', 'tables', 'ffmpeg')}
    try:
        result = run(args.source, args.destination, args.action, set(args.only or []),
                     report, lambda: stopped, **formats)
    except (ValueError, OSError, struct.error, CannotContinue) as error:
        return str(error)
    if args.action == 'list':
        for e in result:
            print(e.index, e.name if isinstance(e, Extra) else f'{e.key:08x}', e.size)
        return 0
    print(result)
    return int(any(result.get(x) for x in ('failed', 'unsupported', 'cancelled',
                                           'conversion_failed')))


if __name__ == '__main__':
    sys.exit(main())
