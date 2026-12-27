"""Resolve references against the extractor's local manifest, never by similarity."""
import hashlib
import json
import struct
from pathlib import Path
from math import isclose
from .native import check, definition, key, model, model_path, skeleton, texture_path


def attach_rig(bones, child, joint):
    """Reuse identical bind frames; otherwise graft the accessory's own rig."""
    if len(child) <= len(bones) and all(
            (n, p) == bones[i][:2] and all(isclose(x, y, abs_tol=1e-5)
                                           for x, y in zip(g, bones[i][2]))
            for i, (n, p, g, *_) in enumerate(child)):
        return 0
    names = [b[0].lower() for b in bones]
    check(joint in names, 'Missing joint for accessory skeleton')
    parent = names.index(joint)
    start = len(bones)
    for name, p, *pose in child:
        check(name.lower() not in names, 'Conflicting attachment bone: ' + name)
        bones.append((name, parent if p < 0 else start+p, *pose))
    return start


class Library:
    def __init__(self, root):
        self.root = Path(root).resolve()
        manifest = self.root / 'manifest.json'
        check(manifest.stat().st_size < 128 << 20, 'Oversized manifest')
        rows = json.loads(manifest.read_text(encoding='utf8'))['entries']
        self.rows = {}
        self.paths = {}
        self.head_faces = None
        for row in rows:
            if row['status'] == 'decoded' and row['output']:
                check(row['output'] not in self.paths, 'Duplicate manifest output')
                check(not row['name'] or key(row['name']) == row['key'], 'Wrong resource key')
                self.rows.setdefault(row['key'], []).append(row)
                self.paths[row['output']] = row

    def read(self, row):
        path = (self.root / row['output']).resolve()
        check(path.is_relative_to(self.root) and path.stat().st_size == row['decoded']
              and row['decoded'] <= 128 << 20, 'Invalid resource path or length')
        b = path.read_bytes()
        check(hashlib.sha256(b).hexdigest() == row['sha256'], f"Changed file: {row['output']}")
        return b

    def find(self, logical, required=True):
        suffix = logical.split('/', 1)[1]
        found = [row for prefix in ('pspdata/', '3dsdata/', '')
                 for row in self.rows.get(key(prefix + suffix), [])]
        check(len(found) <= 1, 'Ambiguous resource: ' + suffix)
        if found:
            return found[0]
        check(not required, 'Missing resource: ' + suffix)

    def standalone_face(self, ident):
        """Only substitute when character definitions agree on a face for this model."""
        if self.head_faces is None:
            faces = {}
            for path, row in self.paths.items():
                if row['type'] != 'blvl' or not Path(path).stem.startswith('char_'):
                    continue
                try:
                    props = definition(self.read(row))
                    head = props.get(0x36aa1614)
                    ref = self.find(model_path(head), False) if head else None
                except (OSError, ValueError, struct.error, StopIteration):
                    continue
                if ref:
                    face = props.get(0x6712ca7c) or props.get(0x0f2c436b)
                    faces.setdefault(ref['key'], set()).add(face)
            self.head_faces = faces
        choices = self.head_faces.get(ident, set())
        if len(choices) == 1:
            return next(iter(choices))

    def assemble(self, row, head='', cape='AUTO', rig=True):
        props = {}
        parts = []
        if row['type'] == 'blvl':
            props = definition(self.read(row))
            body = props.get(0xacd1ebb8)
            check(body, 'No primary character model in this definition')
            row = self.find(model_path(body))
            head = head or props.get(0x36aa1614)
            if head and head != '-':
                parts.append((self.find(model_path(head)), 'head'))
            for field, joint in ((0xfb3fb181, None), (0x51bff519, 0x917d2359),
                                 (0xc8b6a4a3, 0x087472e3)):
                if props.get(field):
                    parts.append((self.find(model_path(props[field])), props.get(joint, 'chest')))
        elif row['type'] == 'bfnskl':
            bones = skeleton(self.read(row))
            self.joints = len(bones)
            return bones, []
        else:
            check(row['type'] == 'bfnmdl', 'Choose a character BLVL, BFNMDL or BFNSKL')
            body = Path(row['name']).stem if row['name'] else None
        skl = self.find(model_path(body, 'bfnskl'), False) if body and (rig or props) else None
        if rig and not skl:
            # Equal-length suffix replacement cancels the common CRC prefix.
            sibling = int(row['key'], 16) ^ int(key('mdl'), 16) ^ int(key('skl'), 16)
            matches = self.rows.get(f'{sibling:08x}', [])
            if len(matches) == 1 and matches[0]['type'] == 'bfnskl':
                skl = matches[0]
        bones = skeleton(self.read(skl)) if skl else []
        self.joints = len(bones)  # accessory rigs are appended after these
        swaps = {'head_test.tga': props.get(0x6712ca7c) or props.get(0x0f2c436b),
                 'upper_test.tga': props.get(0x28dc67ea),
                 'lower_test.tga': props.get(0x66bf9bf3),
                 'cape_test.tga': props.get(0xeb36919d)}
        meshes = []
        offset = (0, 0, 0)
        if body == 'char_minifig_small' and parts:
            # Rigid heads were authored in the full-size minifigure's model space.
            reference = skeleton(self.read(self.find(model_path('char_minifig_caped', 'bfnskl'))))
            def pivot(items):
                return next(g[12:15] for n, _, g, *_ in items if n == 'head')
            offset = tuple(x-y for x, y in zip(pivot(bones), pivot(reference)))
        for resource, attach in [(row, None)] + parts:
            draws = list(model(self.read(resource), skin=rig))
            if not props and any('head_test.tga' in m.textures for m in draws):
                swaps['head_test.tga'] = self.standalone_face(resource['key'])
            if attach and any(m.skin for m in draws):
                stem = Path(resource['name'] or resource['output']).stem
                child = skeleton(self.read(self.find(model_path(stem, 'bfnskl'))))
                start = attach_rig(bones, child, attach)
                for mesh in draws:
                    check(all(i < len(child) for w in mesh.skin for i in w),
                          'Attachment palette exceeds its own skeleton')
                    mesh.skin = [{i+start: v for i, v in w.items()} for w in mesh.skin]
            for mesh in draws:
                if 'cape_test.tga' in mesh.textures and (cape == 'OFF' or
                        (props and cape == 'AUTO' and not swaps['cape_test.tga'])):
                    continue
                mesh.textures = [swaps.get(t) or t for t in mesh.textures]
                if attach == 'head' and not mesh.skin:
                    mesh.vertices = [tuple(x+y for x, y in zip(v, offset)) + v[3:]
                                     for v in mesh.vertices]
                if mesh.skin and rig:
                    check(bones and max(max(w, default=-1) for w in mesh.skin) < len(bones),
                          'Missing or incompatible skeleton; check the complete extraction')
                joint = mesh.joint.lower() if mesh.joint else attach
                if props.get(0xfb3fb181) == 'extra_driod_bob' and attach and body == 'char_battledroid':
                    # Bob's two rigid accessories sit on the face and body respectively.
                    joint = 'face' if mesh.name.startswith('LEGOHardhat.') else 'body'
                if body == 'veh_ahsoka_starfighter' and not mesh.skin:
                    joint = 'ship_joint'
                if joint and rig and not mesh.skin:
                    names = [bone[0].lower() for bone in bones]
                    check(joint in names, 'Missing attachment joint: ' + joint)
                    mesh.skin = [{names.index(joint): 1.0}] * len(mesh.vertices)
                meshes.append((resource['key'], mesh))
        check(meshes, 'No drawable meshes')
        return bones if rig else [], meshes

    def texture(self, name):
        row = self.find(texture_path(name))
        return row['key'], self.read(row)
