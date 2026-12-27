from pathlib import Path
import re
from math import floor, pi
import bpy
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, FloatProperty, StringProperty
from bpy_extras.io_utils import ImportHelper
from mathutils import Matrix, Vector
from . import motion
from .assets import Library
from .native import animation
from .texture import levels, rgba


def image(lib, name, cache):
    if name not in cache:
        ident, data = lib.texture(name)
        mip = levels(data)[0]
        w, h = mip[:2]
        img = bpy.data.images.new(name, width=w, height=h, alpha=True)
        img.colorspace_settings.name = 'Non-Color' if mip[2] == 8 else 'sRGB'
        img.alpha_mode = 'CHANNEL_PACKED'
        img.pixels.foreach_set([v/255 for v in rgba(mip)])
        img.update()
        img.pack()
        img['fuse_key'] = ident
        cache[name] = img
    return cache[name]


def wing_card(part):
    return part.name == 'wings.0' and part.textures in (
        ['geonosian_wing.tga'], ['geonosian_zombie_wing.tga'])


def material(lib, part, cache):
    mat = bpy.data.materials.new(part.textures[0] if part.textures else part.name)
    mat['shader_header'] = part.shader[:16].hex()
    tree = mat.node_tree
    bsdf = tree.nodes.get('Principled BSDF')
    bsdf.inputs['Roughness'].default_value = 0.32
    color = None
    for i, name in enumerate(part.textures):
        node = tree.nodes.new('ShaderNodeTexImage')
        node.image = image(lib, name, cache)
        node.location = (-700, 250 - i*330)
        node.label = name
        if i == 0:
            color = node.outputs['Color']
            if wing_card(part):
                node.extension = 'EXTEND'
                mask = tree.nodes.new('ShaderNodeMath')
                mask.operation = 'GREATER_THAN'
                mask.inputs[1].default_value = part.shader[3] / 255
                mask.location = (-350, -100)
                tree.links.new(node.outputs['Alpha'], mask.inputs[0])
                tree.links.new(mask.outputs[0], bsdf.inputs['Alpha'])
            elif part.shader[6] & 1 or part.shader[9] == 4:
                tree.links.new(node.outputs['Alpha'], bsdf.inputs['Alpha'])
            elif 'fx_psp_specular.tga' in part.textures:
                tree.links.new(node.outputs['Alpha'], bsdf.inputs['Specular IOR Level'])
    if part.colors:
        attr = tree.nodes.new('ShaderNodeVertexColor')
        attr.layer_name = 'Color'
        attr.location = (-680, 500)
        if color is not None:
            mix = tree.nodes.new('ShaderNodeMixRGB')
            mix.blend_type = 'MULTIPLY'
            mix.inputs[0].default_value = 1
            mix.location = (-350, 300)
            tree.links.new(color, mix.inputs[1])
            tree.links.new(attr.outputs[0], mix.inputs[2])
            color = mix.outputs[0]
        else:
            color = attr.outputs[0]
    if color is not None:
        tree.links.new(color, bsdf.inputs['Base Color'])
    return mat


def face_uvs(part):
    """Move connected islands by whole repeat tiles; never wrap individual corners."""
    uv = [(v[3], 1-v[4]) for v in part.vertices]
    neighbors = [set() for _ in uv]
    for a, b, c in part.faces:
        neighbors[a].add(b)
        neighbors[b].add(c)
        neighbors[c].add(a)
    unseen = set(range(len(uv)))
    while unseen:
        stack = [unseen.pop()]
        island = []
        while stack:
            i = stack.pop()
            island.append(i)
            new = neighbors[i] & unseen
            unseen.difference_update(new)
            stack.extend(new)
        du, dv = (floor((min(axis)+max(axis))/2) for axis in zip(*(uv[i] for i in island)))
        for i in island:
            u, v = uv[i]
            uv[i] = (u-du, v-dv)
    return uv


def card_surface(part):
    """A two-sided card can share vertices with its reverse triangles."""
    pairs = {}
    for face in part.faces:
        key = tuple(sorted(part.vertices[i][:5] for i in face))
        pairs.setdefault(key, []).append(face)
    result = []
    for pair in pairs.values():
        if len(pair) != 2:
            return part.faces
        scores = []
        for face in pair:
            a, b, c = (Vector(part.vertices[i][:3]) for i in face)
            normal = (b-a).cross(c-a)
            scores.append(min(normal.dot(Vector(part.vertices[i][-6:-3])) for i in face))
        if not min(scores) < 0 < max(scores):
            return part.faces
        result.append(pair[scores.index(max(scores))])
    return result


def preview_uvs(mesh, source, part):
    """Display corrections for known model/atlas combinations, not native UVs."""
    fox = (source == '77ca35ab' and part.textures == ['hair_commander_fox.tga']
           and len(part.vertices) == 93)
    shadow = (source == 'c3aec7e9' and part.textures[:1] == ['upper_clonetrooper_shadow.tga']
              and len(part.vertices) == 732)
    wing = wing_card(part)
    if not (fox or shadow or wing):
        return
    mesh.uv_layers[0].name = 'Native UV'
    preview = mesh.uv_layers.new(name='Preview UV', do_init=True)
    for poly in mesh.polygons:
        corners = [(i, part.vertices[mesh.loops[i].vertex_index]) for i in poly.loop_indices]
        front = min(v[2] for _, v in corners) > 0
        for i, vertex in corners:
            x, y, z, u, v = vertex[:5]
            if wing:
                # Move the entire card down one repeat, keeping both endpoints.
                v += 1
            elif fox:
                # Shell, underside and crest occupy separate U tiles in the source.
                if 2 <= u < 3:
                    if front:
                        u = .5 - 1.55*x
                    else:
                        u, v = .8 + x*.15, .15 + (2-y)*.2
                elif u >= 4:
                    u -= 4
                elif u < .2:
                    u = .5 - x
                else:
                    u, v = .8 + x, .15 + (2-y)*.2
            elif .499 <= u <= .502 and .314 < v < .315:
                # The left sleeve straddles the white row of this 64x32
                # atlas. Move it to the dark swatch used by the opposite sleeve.
                v = 6/32
            preview.data[i].uv = (u, 1-v)
    mesh.uv_layers.active_index = 1
    preview.active_render = True


def build(context, lib, path, options, location):
    row = lib.paths.get(path.resolve().relative_to(lib.root).as_posix())
    if row is None:
        raise ValueError('This file is not part of the extracted game, or was renamed')
    if row['type'] == 'blvl' and not path.stem.lower().startswith('char_'):
        raise ValueError('This is a level or object. Only characters (char_) can be imported '
                         'from .blvl files')
    bones, meshes = lib.assemble(row, options.head, options.cape, not options.mesh_only)
    arm = bpy.data.armatures.new(path.stem) if bones else None
    root = bpy.data.objects.new(path.stem, arm)
    root['fuse_key'] = row['key']
    root['native_name'] = path.stem
    root['right_handed'] = True
    collection = bpy.data.collections.new(path.stem)
    context.collection.children.link(collection)
    collection.objects.link(root)
    root.rotation_euler.x = pi/2
    root.scale = (options.scale,) * 3
    root.location = location
    if arm:
        root['native_joints'] = lib.joints
        context.view_layer.objects.active = root
        root.select_set(True)
        arm.display_type = 'STICK' if meshes else 'OCTAHEDRAL'
        # Without a mesh for scale, size the bones to the skeleton so they can be seen.
        reach = max(Vector(b[2][12:15]).length for b in bones)
        length = .12 if meshes else max(.12, .06*reach)
        bpy.ops.object.mode_set(mode='EDIT')
        created = []
        try:
            for index, (name, parent, bind, local, orient) in enumerate(bones):
                bone = arm.edit_bones.new(name)
                if parent >= 0:
                    bone.parent = created[parent]
                bone.tail = (0, length, 0)
                bone.matrix = motion.local_matrix(bind)
                bone['native_bind'] = bind
                bone['native_local'] = local
                bone['native_orient'] = orient
                bone['native_index'] = index
                created.append(bone)
            names = [b.name for b in created]
        finally:
            bpy.ops.object.mode_set(mode='OBJECT')
        if options.drape and any(is_cape(m) for _, m in meshes):
            context.view_layer.update()
            for bone in root.pose.bones:
                if bone.name.endswith('_cloakOne') or bone.name.startswith('MagnaGuard_Cape_') and '_JA' in bone.name:
                    pose = bone.matrix.copy()
                    transform = Matrix.Rotation(-1.28, 4, 'X') @ pose
                    transform.translation = pose.translation
                    bone.matrix = transform
    cache = {}
    lods = {int(m[1]) for _, part in meshes if (m := re.match(r'(?i)LOD(\d+)', part.name))}
    for source, part in meshes:
        lod = re.match(r'(?i)LOD(\d+)', part.name)
        if lod and options.detail != 'ALL' and int(lod[1]) != (
                min(lods) if options.detail == 'HIGH' else max(lods)):
            continue
        mesh = bpy.data.meshes.new(part.name)
        faces = part.faces
        hair = part.name == 'quigon.0' and part.textures == ['hair_quigon.tga']
        if (hair or wing_card(part)) and len(part.vertices[0]) == 11 and options.single_surface:
            faces = card_surface(part)
        if is_cape(part) and options.single_surface:
            # The native flat cape is drawn twice with opposite windings.
            def top(face):
                a, b, c = (part.vertices[i] for i in face)
                return (b[2]-a[2])*(c[0]-a[0]) > (b[0]-a[0])*(c[2]-a[2])
            faces = [f for f in faces if top(f)]
        # 38 stored triangles repeat a vertex: collapsed quad halves without area. Blender
        # needs distinct corners, and 5.3 crashes setting normals on these.
        # Negating X turns the game's left-handed space into Blender's, which also reverses winding.
        mesh.from_pydata([(-x, y, z) for x, y, z, *_ in part.vertices], [],
                         [f[::-1] for f in faces if len(set(f)) == 3])
        obj = bpy.data.objects.new(part.name, mesh)
        collapsed = [i for f in part.faces if len(set(f)) < 3 for i in f]
        if collapsed:
            obj['native_collapsed_faces'] = collapsed
        obj['fuse_key'] = source
        obj['native_path'] = '\n'.join(part.path)
        obj['native_slot'] = int(part.name.rpartition('.')[2])
        if part.rest:
            obj['native_rest'] = part.rest
        collection.objects.link(obj)
        obj.parent = root
        length = len(part.vertices[0])
        for channel in range(2 if length == 13 else int(length in (5, 11))):
            uv = mesh.uv_layers.new(name='UVMap')
            face = channel == 0 and part.textures and part.textures[0].startswith('head_')
            shifted = face_uvs(part) if face else None
            for loop in mesh.loops:
                v = part.vertices[loop.vertex_index]
                uv.data[loop.index].uv = shifted[loop.vertex_index] if shifted else (v[3+channel*2], 1-v[4+channel*2])
        if mesh.uv_layers:
            mesh.uv_layers.active_index = 0
            preview_uvs(mesh, source, part)
        if part.colors:
            attr = mesh.color_attributes.new('Color', 'BYTE_COLOR', 'POINT')
            for dest, col in zip(attr.data, part.colors):
                dest.color_srgb = [v/255 for v in col]
        if length >= 8 and (faces is part.faces or not is_cape(part)):
            mesh.polygons.foreach_set('use_smooth', [True]*len(mesh.polygons))
            mesh.normals_split_custom_set_from_vertices(
                [(-x, y, z) for x, y, z in (v[-6:-3] for v in part.vertices)])
        if options.textures:
            mesh.materials.append(material(lib, part, cache))
        if arm and part.skin:
            groups = {}
            fixed = [i for i, w in enumerate(part.skin) if not w]
            if fixed:
                obj['native_no_slot'] = fixed
                if options.anchor_exhaust and names[0] == 'ThrusterRoot':
                    for i in fixed:
                        part.skin[i] = {0: 1.0}
                    obj['preview_anchor'] = names[0]
                else:
                    obj['unbound_vertices'] = len(fixed)
                    options.report({'WARNING'}, f'{part.name}: {len(fixed)} vertices have no joint')
            for i, influences in enumerate(part.skin):
                for index, weight in influences.items():
                    if index not in groups:
                        groups[index] = obj.vertex_groups.new(name=names[index])
                    groups[index].add([i], weight, 'REPLACE')
            obj.modifiers.new('Native skin', 'ARMATURE').object = root
    return root


def is_cape(part):
    return part.name.startswith(('minifig_cape.', 'MagnaGuard_Cape.'))


class ImportPaths:
    # Blender otherwise remembers the previous selection on the next invocation.
    filepath: StringProperty(subtype='FILE_PATH', options={'HIDDEN', 'SKIP_SAVE'})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'HIDDEN', 'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'HIDDEN', 'SKIP_SAVE'})


def extraction(path):
    """The extracted folder a file belongs to."""
    return next((p for p in path.resolve().parents if (p/'manifest.json').is_file()), None)


def owner(lib, path):
    """The model an animation is filed under, or the best match noted by the extractor.

    When the game has only a skeleton for it, that skeleton.
    """
    name = path.parent.name
    row = lib.paths.get(path.relative_to(lib.root).as_posix(), {})
    found = [lib.root/model for model in row.get('models', [])]
    found += [lib.root/prefix/'models'/name/f'{name}.bfnmdl' for prefix in ('', 'pspdata', '3dsdata')]
    if row.get('skeleton'):
        found.append(lib.root/row['skeleton'])
    return next((p for p in found if p.is_file()), None)


class Import3DS(bpy.types.Operator, ImportPaths, ImportHelper):
    bl_idname = 'import_scene.lsw3_3ds'
    bl_label = 'Import LEGO Star Wars III: The Clone Wars (3DS)'
    bl_description = ('Import characters, models, skeletons and animations extracted from '
                      'LEGO Star Wars III: The Clone Wars (Nintendo 3DS)')
    bl_options = {'REGISTER', 'UNDO'}
    filename_ext = '.blvl'
    filter_glob: StringProperty(default='*.blvl;*.bfnmdl;*.bfnskl;*.bfnanm', options={'HIDDEN'})
    detail: EnumProperty(name='LODs', description='Which levels of detail to import when a model has several',
                         items=[('HIGH', 'Highest', 'Most detailed version'),
                                ('LOW', 'Lowest', 'Least detailed version'),
                                ('ALL', 'All', 'Import overlapping versions together')])
    travel: BoolProperty(name='Root Motion', default=True,
                         description='Move the model through space when the animation does. '
                                     'Turn off to play it on the spot')
    loop: BoolProperty(name='Loop', default=True,
                       description='Repeat this animation at its own length. '
                                   'Turn off to hold the last pose')

    # Script-only overrides for inspecting native data. Never inherit them from a previous run.
    mesh_only: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    anchor_exhaust: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    drape: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    single_surface: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    textures: BoolProperty(default=True, options={'HIDDEN', 'SKIP_SAVE'})
    head: StringProperty(options={'HIDDEN', 'SKIP_SAVE'})
    cape: EnumProperty(items=[('AUTO', 'From Definition', ''), ('OFF', 'Hide', ''),
                              ('ON', 'Show', '')], options={'HIDDEN', 'SKIP_SAVE'})
    scale: FloatProperty(min=.00001, default=1, options={'HIDDEN', 'SKIP_SAVE'})
    cursor: BoolProperty(options={'HIDDEN', 'SKIP_SAVE'})
    spacing: FloatProperty(min=0, default=0, options={'HIDDEN', 'SKIP_SAVE'})

    @classmethod
    def poll(cls, context):
        if context.mode != 'OBJECT':
            cls.poll_message_set('Switch to Object Mode to import')
            return False
        return True

    def draw(self, context):
        self.layout.prop(self, 'detail')
        self.layout.prop(self, 'travel')
        self.layout.prop(self, 'loop')

    def models(self, context, paths, failures):
        libs, roots = {}, []
        groups = [bpy.data.objects, bpy.data.meshes, bpy.data.armatures,
                  bpy.data.materials, bpy.data.images, bpy.data.collections]
        for path in paths:
            active = context.view_layer.objects.active
            before = [set(group) for group in groups]
            try:
                base = extraction(path)
                if base is None:
                    raise ValueError('Keep files in the folder made by Extract all; '
                                     'the addon finds textures through it')
                if base not in libs:
                    libs[base] = Library(base)
                x, y, z = context.scene.cursor.location if self.cursor else (0, 0, 0)
                x += self.spacing * self.scale * len(roots)
                roots.append(build(context, libs[base], path, self, (x, y, z)))
            except Exception as exc:
                for group, old in zip(groups, before):
                    for item in set(group) - old:
                        group.remove(item, do_unlink=True)
                context.view_layer.objects.active = active
                failures.append(f'{path.name}: {exc}')
        if roots:
            bpy.ops.object.select_all(action='DESELECT')
            for root in roots:
                root.select_set(True)
            context.view_layer.objects.active = roots[0]
        return roots

    def animations(self, context, paths, roots, failures, notes):
        """Animate the given models; each file goes to the first one it fits."""
        done = 0
        # The first file chosen ends up active; the others stay available as actions.
        for path, clip in reversed(paths):
            reason = None
            for root in roots:
                try:
                    notes += motion.apply(context, root, clip, path.stem, self.travel, self.loop)
                    done += 1
                    break
                except ValueError as exc:
                    reason = reason or exc
            else:
                failures.append(f'{path.name}: {reason}')
        return done

    def execute(self, context):
        paths = [Path(self.directory or Path(self.filepath).parent)/f.name for f in self.files]
        paths = paths or [Path(self.filepath)]
        moving = [p for p in paths if p.suffix.lower() == '.bfnanm']
        still = [p for p in paths if p not in moving]
        failures, notes, clips, done = [], [], [], 0
        roots = self.models(context, still, failures)
        for path in moving:
            try:
                clips.append((path, animation(path.read_bytes())))
            except Exception as exc:
                failures.append(f'{path.name}: {exc}')
        if clips:
            # Models chosen together with animations come first, then the selected model.
            targets = roots
            if not still:
                chosen = motion.target(context)
                targets = [chosen] if chosen else []
                if not targets:
                    base = extraction(clips[0][0])
                    model = owner(Library(base), clips[0][0].resolve()) if base else None
                    if model:
                        targets = roots = self.models(context, [model], failures)
            if targets:
                done = self.animations(context, clips, targets, failures, notes)
            elif not failures:
                self.report({'ERROR'}, 'No model is known for this animation. Select an imported '
                                       'model to try it on')
                return {'CANCELLED'}
        counts = ' and '.join(f'{n} {word}{"" if n == 1 else "s"}' for n, word in (
            (len(roots), 'model'), (done, 'animation')) if n)
        message = f'Imported {counts or "nothing"}'
        if failures:
            message += f', {len(failures)} failed'
        self.report({'WARNING' if failures or notes else 'INFO'},
                    '. '.join([message, '; '.join(failures + notes)[:500]]).rstrip('. '))
        return {'FINISHED'} if roots or done else {'CANCELLED'}


class Drop3DS(bpy.types.Operator, ImportPaths):
    # Dropped files are already chosen, so this skips the file browser that ImportHelper opens.
    bl_idname = 'import_scene.lsw3_3ds_drop'
    bl_label = 'Import LEGO Star Wars III: The Clone Wars (3DS)'
    bl_description = ('Import the dropped LEGO Star Wars III: The Clone Wars files. '
                      'Animations go to the selected model')
    bl_options = {'INTERNAL'}

    def execute(self, context):
        return bpy.ops.import_scene.lsw3_3ds(
            filepath=self.filepath, directory=self.directory,
            files=[{'name': f.name} for f in self.files])


class LSW3_FH_files(bpy.types.FileHandler):
    bl_idname = 'LSW3_FH_files'
    bl_label = 'LEGO Star Wars III: The Clone Wars (3DS)'
    bl_import_operator = Drop3DS.bl_idname
    bl_file_extensions = '.blvl;.bfnmdl;.bfnskl;.bfnanm'

    @classmethod
    def poll_drop(cls, context):
        return context.area and context.area.type == 'VIEW_3D' and context.mode == 'OBJECT'


CLASSES = (Import3DS, Drop3DS, LSW3_FH_files)


def menu(self, context):
    self.layout.operator(Import3DS.bl_idname,
                         text='LEGO Star Wars III: The Clone Wars (3DS) '
                              '(.blvl/.bfnmdl/.bfnskl/.bfnanm)')


def register():
    for item in CLASSES:
        bpy.utils.register_class(item)
    bpy.types.TOPBAR_MT_file_import.append(menu)


def unregister():
    bpy.types.TOPBAR_MT_file_import.remove(menu)
    for item in reversed(CLASSES):
        bpy.utils.unregister_class(item)
