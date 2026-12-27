"""Turn decoded BFNANM tracks into Blender actions."""
from math import cos, sin
from statistics import median
import bpy
from mathutils import Matrix, Quaternion, Vector

from .native import bind

FPS = 30  # how often the game draws; slower animations are blended up to it


def mirror(matrix):
    """The game is left-handed and Blender right-handed: express a transform with X negated."""
    flip = Matrix.Diagonal((-1, 1, 1, 1))
    return flip @ matrix @ flip


def local_matrix(values, orient=None):
    """One sample of 12 channels, or a stored matrix, as a Blender transform."""
    if len(values) == 16:
        return mirror(Matrix([values[i:i+4] for i in range(0, 16, 4)]).transposed())
    x, y, z = values[:3]
    a, b, c, d, e, f = sin(x), cos(x), sin(y), cos(y), sin(z), cos(z)
    turn = Matrix(((d*f, -d*e, c),
                   (a*c*f + b*e, b*f - a*c*e, -a*d),
                   (a*e - b*c*f, a*f + b*c*e, b*d)))
    if orient:
        turn = orient @ turn
    axes = [turn.col[i].copy() for i in range(3)]
    shear = values[6:9]
    axes[2] += axes[1]*shear[2]
    axes[1] += axes[0]*shear[1]
    axes[0] += axes[2]*shear[0]
    result = Matrix.Identity(4)
    for i, scale in enumerate(values[3:6]):
        result.col[i] = (*(axes[i]*scale), 0)
    result.col[3] = (*values[9:12], 1)
    return mirror(result)


def matrices(track, orient=None):
    channels, stored = track
    return [local_matrix(v, orient) for v in channels or stored]


def target(context):
    """The imported model behind the current selection."""
    chosen = [context.view_layer.objects.active, *context.selected_objects]
    for obj in chosen:
        while obj:
            if obj.select_get() and 'fuse_key' in obj and obj.parent is None:
                return obj
            obj = obj.parent
            if obj and 'fuse_key' in obj and obj.parent is None:
                return obj


def curves(owner, name, duration):
    """Give an ID a fresh action and return its F-curve collection."""
    action = bpy.data.actions.new(name)
    action['fuse_duration'] = duration
    action.use_fake_user = True
    data = owner.animation_data_create()
    data.action = action
    slot = action.slots.new(owner.id_type, owner.name)
    strip = action.layers.new('Layer').strips.new(type='KEYFRAME')
    data.action_slot = slot
    return strip.channelbag(slot, ensure=True).fcurves


def repeat(group, duration):
    """Repeat after `duration` frames. Transforms already end with a pose to blend toward."""
    for curve in group:
        points = curve.keyframe_points
        if len(points) < 2:
            continue
        if points[-1].co.x > duration:
            # Blend up to the last frame, then restart at once. The next cycle can begin
            # somewhere else (root motion) or on the opposite sign of the same rotation.
            points.insert(duration, curve.evaluate(duration)).interpolation = 'CONSTANT'
        points.insert(duration + 1, points[0].co.y)
        curve.modifiers.new('CYCLES')


def active_duration(owner):
    data = owner.animation_data
    return data.action.get('fuse_duration', 0) if data and data.action else 0


def playback_length(scene):
    """Count assigned actions, including hidden models, but skip unused or replaced actions."""
    longest = 1
    for obj in scene.objects:
        longest = max(longest, active_duration(obj))
        if 'native_path' in obj and obj.active_material and obj.active_material.node_tree:
            longest = max(longest, active_duration(obj.active_material.node_tree))
    return longest


def key(group, path, index, values, gap, step=False):
    """Key one value every `gap` scene frames."""
    curve = group.new(path, index=index)
    if all(abs(v-values[0]) < 1e-6 for v in values):
        values = values[:1]
    points = curve.keyframe_points
    points.add(len(values))
    points.foreach_set('co', [x for i, v in enumerate(values) for x in (i*gap + 1, v)])
    points.foreach_set('interpolation', [0 if step else 1]*len(values))  # constant or linear
    curve.update()


def key_transform(group, prefix, poses, gap):
    parts = [m.decompose() for m in poses]
    turns = []
    for _, turn, _ in parts:
        if turns:
            turn.make_compatible(turns[-1])
        turns.append(turn)
    for name, rows, size in (('location', [p[0] for p in parts], 3),
                             ('rotation_quaternion', turns, 4),
                             ('scale', [p[2] for p in parts], 3)):
        for i in range(size):
            key(group, prefix+name, i, [row[i] for row in rows], gap)


def reset(root):
    """Remove whatever an earlier animation left behind."""
    if root.animation_data and root.animation_data.action:
        root.animation_data.action = None
        for bone in root.pose.bones:
            if bone.bone.get('native_index', 1 << 30) < root['native_joints']:
                bone.matrix_basis.identity()
    for obj in root.children:
        if 'native_path' not in obj:
            continue
        if obj.animation_data:
            obj.animation_data.action = None
        obj.matrix_basis.identity()
        obj.hide_viewport = obj.hide_render = False
        for slot in obj.material_slots:
            tree = slot.material and slot.material.node_tree
            if tree and tree.animation_data:
                tree.animation_data.action = None
            for node in tree.nodes if tree else ():
                if node.name.startswith('UV scroll'):
                    node.inputs['Location'].default_value = (0, 0, 0)


def skeletal(root, clip, name, travel, loop, gap, group):
    joints = native_joints(root)
    path = matrices(clip.trajectory) if clip.trajectory and travel else None
    drift = []
    for index, bone in joints.items():
        x, y, z, w = bone['native_orient']
        orient = Quaternion((w, x, y, z)).inverted().to_matrix()
        poses = matrices(clip.bones[index], orient)
        spare = poses[clip.samples:]  # looping files store where the next cycle begins
        poses = poses[:clip.samples]
        spare = spare or poses[:1]
        rest = bone.matrix_local
        if bone.parent:
            rest = bone.parent.matrix_local.inverted() @ rest
            drift.append((poses[0].translation - rest.translation).length)
        elif path:
            # Without a spare sample, hold the last place instead of sliding back.
            spare = [path[clip.samples] @ spare[0] if len(path) > clip.samples
                     else path[-1] @ poses[-1]]
            poses = [path[min(i, len(path)-1)] @ m for i, m in enumerate(poses)]
        if loop:
            poses = poses + spare
        undo = rest.inverted()
        pose = root.pose.bones[bone.name]
        pose.rotation_mode = 'QUATERNION'
        key_transform(group, pose.path_from_id() + '.', [undo @ m for m in poses], gap)
    size = max(bone.head_local.length for bone in joints.values())
    if drift and median(drift) > .1*size:
        return [f'{name} may belong to a different model with the same number of joints']
    return []


def native_joints(root):
    """The model's own joints by index, without those of attached accessories."""
    return {b['native_index']: b for b in root.data.bones
            if b.get('native_index', 1 << 30) < root.get('native_joints', 0)}


def scroll_node(tree, layer):
    """Insert one mapping node in front of the images that share a UV layer."""
    label = f'UV scroll {layer}'
    if label in tree.nodes:
        return tree.nodes[label]
    images = sorted((n for n in tree.nodes if n.type == 'TEX_IMAGE'), key=lambda n: -n.location.y)
    if layer >= len(images):
        return None
    mapping = tree.nodes.new('ShaderNodeMapping')
    mapping.name = mapping.label = label
    mapping.location = images[layer].location.x - 250, images[layer].location.y
    source = tree.nodes.get('UV source') or tree.nodes.new('ShaderNodeTexCoord')
    source.name = 'UV source'
    source.location = mapping.location.x - 250, mapping.location.y
    tree.links.new(source.outputs['UV'], mapping.inputs['Vector'])
    tree.links.new(mapping.outputs[0], images[layer].inputs['Vector'])
    return mapping


def apply(context, root, clip, name, travel=True, loop=True):
    """Apply one animation to an imported model. Returns warnings."""
    if not root.get('right_handed'):  # versions before 0.4.1 imported mirror images
        raise ValueError('Import this model again with the current addon first')
    parts = [o for o in root.children if 'native_path' in o]
    if clip.bones and root.type != 'ARMATURE':
        raise ValueError(f'needs a model with a skeleton; {root.name} has none')
    if clip.bones and len(native_joints(root)) != len(clip.bones):
        raise ValueError(f'made for a skeleton with {len(clip.bones)} joints, but '
                         f'{root.name} has {len(native_joints(root))}')
    paths = {o: o['native_path'].lower().split('\n') for o in parts}
    known = {p[0] for p in paths.values()}
    tracks = {o[0].lower(): o for o in clip.objects}
    stem = root.get('native_name', root.name)
    links = bind([o[0] for o in clip.objects], {p for path in paths.values() for p in path}, stem)
    if not links and len(tracks) == len(known) == 1 and name.startswith(stem):
        links = {next(iter(tracks)): ''}  # its only part was renamed
    nodes = {node: tracks[track] for track, node in links.items()}
    if '' in nodes:  # the model moves as a whole
        paths = {o: [*path, ''] for o, path in paths.items()}
    slots = {(paths[o][0], o.get('native_slot', 0)) for o in parts}
    moves = [m for m in clip.scrolls if (m[0].lower(), m[1]) in slots]
    if not clip.bones and not any(set(p) & set(nodes) for p in paths.values()) and not moves:
        if clip.objects or clip.scrolls:
            raise ValueError(f'its parts do not exist in {root.name}')
        raise ValueError('this animation holds timing only, with nothing to move')
    reset(root)
    gap = FPS/clip.rate
    length = clip.samples if clip.bones else clip.frames
    duration = max(round(length*gap), 1)
    notes = []
    if clip.bones:
        group = curves(root, name, duration)
        notes = skeletal(root, clip, name, travel, loop, gap, group)
        if loop:
            repeat(group, duration)
    if clip.damaged:
        notes.append(f'{name}: skipped a track that is damaged in the game files')
    for obj, path in paths.items():
        # Skinned parts follow the skeleton when it moves. A part without a track follows
        # its parent node.
        moving = None if obj.modifiers and clip.bones else next(
            (nodes[p] for p in path if p in nodes and any(nodes[p][1:3])), None)
        shown = nodes[path[0]][3] if path[0] in nodes else None
        if not moving and (shown is None or all(shown)):
            continue
        group = curves(obj, f'{name}:{obj.name}', duration)
        if moving:
            poses = matrices(moving[1:3])
            rest = next((o.get('native_rest') for o in parts
                         if nodes.get(paths[o][0]) is moving and 'native_rest' in o), None)
            if rest:
                undo = local_matrix(tuple(rest)).inverted()
                poses = [m @ undo for m in poses]
            if loop:
                poses = poses + poses[:1]
            obj.rotation_mode = 'QUATERNION'
            key_transform(group, '', poses, gap)
        if shown is not None:
            for field in ('hide_viewport', 'hide_render'):
                key(group, field, 0, [float(not v) for v in shown], gap, step=True)
        if loop:
            repeat(group, duration)
    for node, slot, layer, _, offsets in moves:
        for obj in parts:
            if (paths[obj][0] != node.lower() or not obj.active_material
                    or obj.get('native_slot', 0) != slot):
                continue
            tree = obj.active_material.node_tree
            mapping = scroll_node(tree, layer)
            if mapping:
                group = curves(tree, f'{name}:{obj.name}:UV', duration)
                base = mapping.inputs['Location'].path_from_id('default_value')
                # Many of these jump between images, so hold each value.
                key(group, base, 0, [u for u, _ in offsets], gap, step=True)
                key(group, base, 1, [-v for _, v in offsets], gap, step=True)
                if loop:
                    repeat(group, duration)
    scene = context.scene
    scene.render.fps, scene.render.fps_base = FPS, 1
    scene.frame_start, scene.frame_end = 1, playback_length(scene)
    scene.frame_set(1)
    return notes
