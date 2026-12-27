"""Run in a disposable background Blender with the installed extension."""
from collections import Counter, defaultdict
from pathlib import Path
import sys
from types import SimpleNamespace

import bpy
from mathutils import Quaternion, Vector
from bl_ext.user_default.lsw3_3ds import motion, scene


def positions(root):
    bpy.context.view_layer.update()
    graph = bpy.context.evaluated_depsgraph_get()
    return [v.co.copy() for ob in root.children
            for v in ob.evaluated_get(graph).data.vertices]


def pose(root, name):
    before = positions(root)
    bone = root.pose.bones[name]
    saved = bone.matrix_basis.copy()
    bone.rotation_mode = 'XYZ'
    bone.rotation_euler.x += .45
    after = positions(root)
    bone.matrix_basis = saved
    restored = positions(root)
    assert max((a-b).length for a, b in zip(before, after)) > .01, name
    assert max((a-b).length for a, b in zip(before, restored)) < .0001


def validate(root):
    assert root.children or root.data.bones
    collection, = root.users_collection
    assert set(collection.objects) == {root, *root.children}
    if root.name == 'char_chicho':
        hat = next(o for o in root.children if o.name.startswith('polySurface5.'))
        assert min(v.co.y for v in hat.data.vertices) > 1.4
        assert max(v.co.y for v in hat.data.vertices) > 2
    if root.name == 'char_c3po':
        head = next(o for o in root.children if o.name.startswith('C3P1_DUP.'))
        assert abs(sum(v.co.x for v in head.data.vertices) / len(head.data.vertices)) < .01
    if root.name == 'char_plokoon':
        head = next(o for o in root.children
                    if o.name.startswith('m61200_plo_koon_head_2_DUP.0'))
        mouth = next(o for o in root.children
                     if o.name.startswith('m61200_plo_koon_head_2_DUP.1'))
        for obj in (head, mouth):
            assert abs(sum(v.co.x for v in obj.data.vertices) / len(obj.data.vertices)) < .02
        assert 1.35 < min(v.co.y for v in head.data.vertices) < 1.42
        assert 2.05 < max(v.co.y for v in head.data.vertices) < 2.16
        assert 1.20 < min(v.co.y for v in mouth.data.vertices) < 1.27
        assert 1.80 < max(v.co.y for v in mouth.data.vertices) < 1.90
    if root.name == 'char_clone_jet_trooper':
        backpack = next(o for o in root.children if o.name.startswith('Backpack_JangoFett'))
        image = next(n.image for n in backpack.active_material.node_tree.nodes
                     if n.type == 'TEX_IMAGE')
        assert image['fuse_key'] == 'e9225090'
    if root.name == 'char_captainrex':
        rangefinder = next(o for o in root.children if o.name.startswith('pCube2.'))
        image = next(n.image for n in rangefinder.active_material.node_tree.nodes
                     if n.type == 'TEX_IMAGE')
        assert image['fuse_key'] == 'e9225090'
        # On his right, as in the game's own portrait.
        assert max(v.co.x for v in rangefinder.data.vertices) < 0
    # The three TubHat variants share a silhouette, but only two store a lift.
    for hat in root.children:
        if hat.name.startswith('TubHat.') and len(hat.data.vertices) in (249, 305):
            head = next(o for o in root.children if o.name.startswith('noggin.'))
            delta = max(v.co.y for v in hat.data.vertices) - max(v.co.y for v in head.data.vertices)
            assert abs(delta - .290107) < .00001
            if root.name == 'char_tub':
                assert all(hat.vertex_groups[g.group].name == 'head'
                           for v in hat.data.vertices for g in v.groups)
                pose(root, 'head')
    for obj in root.children:
        assert obj.users_collection == (collection,)
        if obj['fuse_key'] == '810e5398' and len(obj.data.polygons) == 24:
            image = next(n.image for n in obj.active_material.node_tree.nodes if n.type == 'TEX_IMAGE')
            assert image['fuse_key'] == 'fbacaed0'
            uv = obj.data.uv_layers.active.data
            assert all(-.04 < corner.uv.x <= 1 for corner in uv)
            assert abs(uv[0].uv.x - .045435) < .00001
        if obj['fuse_key'] == '810e5398':
            mesh = obj.data
            assert mesh.has_custom_normals
            assert all(mesh.corner_normals[i].vector.dot(poly.normal) > 0
                       for poly in mesh.polygons for i in poly.loop_indices)
            if obj.name.startswith('quigon.0'):
                assert len(mesh.polygons) == 13
        assert obj.data.vertices and obj.data.polygons
        assert obj.active_material and obj.active_material.node_tree
        nodes = obj.active_material.node_tree.nodes
        images = [n for n in nodes if n.type == 'TEX_IMAGE']
        if obj['fuse_key'] in ('59590c2a', 'f97f82a5'):
            assert len(obj.data.polygons) == 24
            assert images[0].extension == 'EXTEND'
            mask = nodes['Principled BSDF'].inputs['Alpha'].links[0].from_node
            assert mask.operation == 'GREATER_THAN'
            assert mask.inputs[0].links[0].from_socket == images[0].outputs['Alpha']
            assert all(0 <= corner.uv.y <= 1 for corner in obj.data.uv_layers.active.data)
        if images and images[0].image['fuse_key'] == '9162f536':
            image = images[0].image
            width, height = image.size
            pixels = image.pixels[:]
            arms = set()
            for loop in obj.data.loops:
                groups = obj.data.vertices[loop.vertex_index].groups
                for group in groups:
                    name = obj.vertex_groups[group.group].name
                    if name.endswith(('Shoulder', 'Elbow')):
                        arms.add(name)
                        u, v = obj.data.uv_layers.active.data[loop.index].uv
                        pos = 4 * (int(v*height)*width + int(u*width))
                        assert tuple(round(x*255) for x in pixels[pos:pos+3]) == (158,)*3
            assert arms == {'leftShoulder', 'rightShoulder', 'leftElbow', 'rightElbow'}
        if obj['fuse_key'] == '10056aff':
            assert [n.image['fuse_key'] for n in images] == ['e9225090', '79d5d3a0']
        if images and images[0].image['fuse_key'] in ('2f2a57be', 'b918f4d3'):
            layers = obj.data.uv_layers
            assert layers.active.name == 'Preview UV' and layers.active.active_render
            native = layers['Native UV'].data
            preview = layers.active.data
            if images[0].image['fuse_key'] == '2f2a57be':
                # The two front visor corners must straddle the printed center.
                front = {loop.vertex_index: loop.index for loop in obj.data.loops
                         if loop.vertex_index in (31, 32)}
                assert all(native[i].uv.x > 2 for i in front.values())
                assert preview[front[32]].uv.x < .35 and preview[front[31]].uv.x > .65
            else:
                changed = {loop.vertex_index for loop in obj.data.loops
                           if (native[loop.index].uv - preview[loop.index].uv).length > .001}
                assert len(changed) == 94
                assert all(obj.vertex_groups[g.group].name in
                           ('leftShoulder', 'leftElbow', 'leftElbowLength')
                           for i in changed for g in obj.data.vertices[i].groups)
        if images:
            assert images[0].outputs['Color'].is_linked
            assert nodes['Principled BSDF'].inputs['Base Color'].is_linked
        for node in nodes:
            if node.type == 'TEX_IMAGE':
                assert node.image.packed_file and node.image['fuse_key']
        if obj.modifiers:
            assert obj.modifiers[0].object == root
            unbound = 0
            for vertex in obj.data.vertices:
                if not vertex.groups:
                    unbound += 1
                else:
                    assert abs(sum(g.weight for g in vertex.groups) - 1) < 1e-5
            assert unbound == obj.get('unbound_vertices', 0)


def corpus(base, kind):
    lib = scene.Library(base)
    opts = SimpleNamespace(head='', cape='AUTO', drape=True, single_surface=True, anchor_exhaust=True,
                           scale=1, mesh_only=False, textures=True, detail='HIGH',
                           report=lambda level, msg: print(msg))
    stats = Counter()
    failures = []
    for p, row in lib.paths.items():
        if row['type'] != kind or (kind == 'blvl' and not Path(p).stem.startswith('char_')):
            continue
        old_collections = set(bpy.data.collections)
        try:
            root = scene.build(bpy.context, lib, base/p, opts, (0, 0, 0))
            assert root.users_collection[0].name == Path(p).stem[:63]
            validate(root)
            if root.type == 'ARMATURE':
                for bone in root.data.bones:
                    bind = bone['native_bind']
                    x, y, z = bind[12:15]
                    assert (bone.head_local - Vector((-x, y, z))).length < .001
                sides = {b.name: b.head_local.x for b in root.data.bones}
                if 'leftShoulder' in sides:
                    # Facing -Y in Blender, a character's own left is +X.
                    assert sides['leftShoulder'] > 0 > sides['rightShoulder'], root.name
                if kind == 'blvl':
                    pose(root, root.data.bones[0].name)
                    if 'wingMain' in root.data.bones:
                        assert root.data.bones['wingMain'].parent.name == 'chest'
                        pose(root, 'wing1_1')
                    if root.name == 'char_magnaguard':
                        eyes = [o for o in root.children if o.name.startswith('MagnaGuard_Eye')]
                        assert len(eyes) == 2
                        assert all(2.1 < v.co.y < 2.4 for o in eyes for v in o.data.vertices)
                        pose(root, 'MagnaGuard_Center_JC_1')
                if root['fuse_key'] == '3b22407b':
                    rings = [o for o in root.children if 'native_no_slot' in o]
                    assert len(rings) == 2
                    for ring in rings:
                        assert len(ring['native_no_slot']) == 24
                        assert ring['preview_anchor'] == 'ThrusterRoot'
                    pose(root, 'R_ThrusterMiddle')
                    native = scene.build(bpy.context, lib, base/p,
                                         SimpleNamespace(**{**vars(opts), 'anchor_exhaust': False}),
                                         (0, 0, 0))
                    validate(native)
                    assert sum(o.get('unbound_vertices', 0) for o in native.children) == 48
                stats['rigged'] += 1
            else:
                stats['rigid'] += 1
        except Exception as exc:
            failures.append((p, repr(exc)))
        bpy.data.batch_remove(list(bpy.data.objects))
        bpy.data.batch_remove(list(set(bpy.data.collections) - old_collections))
        bpy.data.orphans_purge(do_recursive=True)
    print(kind, stats, 'failures', len(failures), failures[:15])
    assert not failures and stats.total() == {'blvl': 161, 'bfnmdl': 2270, 'bfnskl': 175}[kind]


def expected(root, clip, frame):
    """Joint matrices from plain parent-times-child products, without Blender's animation."""
    joints = sorted((b for b in root.data.bones if b['native_index'] < root['native_joints']),
                    key=lambda b: b['native_index'])
    result = {}
    for bone, (channels, stored) in zip(joints, clip.bones):
        x, y, z, w = bone['native_orient']
        orient = Quaternion((w, x, y, z)).inverted().to_matrix()
        local = motion.local_matrix((channels or stored)[frame], orient)
        if bone.parent:
            local = result[bone.parent.name] @ local
        elif clip.trajectory:
            path = clip.trajectory[0] or clip.trajectory[1]
            local = motion.local_matrix(path[min(frame, len(path)-1)]) @ local
        result[bone.name] = local
    return result


def animations(base):
    """Apply every animation that has a known model and compare the resulting joint positions."""
    lib = scene.Library(base)
    opts = SimpleNamespace(head='', cape='AUTO', drape=True, single_surface=True, anchor_exhaust=True,
                           scale=1, mesh_only=False, textures=True, detail='HIGH',
                           report=lambda level, msg: None)
    stats, failures, warned, jobs = Counter(), [], [], defaultdict(list)
    for p, row in lib.paths.items():
        if row['type'] == 'bfnanm':
            model = scene.owner(lib, base/p)
            jobs[model].append(p)
    stats['without a model'] = len(jobs.pop(None, []))
    worst = 0
    for model, files in jobs.items():
        old = set(bpy.data.collections)
        root = scene.build(bpy.context, lib, model, opts, (0, 0, 0))
        for p in files:
            clip = scene.animation((base/p).read_bytes())
            try:
                notes = motion.apply(bpy.context, root, clip, Path(p).stem)
                warned += [(p, model.stem, n) for n in notes]
                if clip.bones:
                    sheared = any(abs(v) > .001 for channels, _ in clip.bones
                                  for row in channels or () for v in row[6:9])
                    frame = clip.samples // 2
                    bpy.context.scene.frame_set(round(frame*motion.FPS/clip.rate) + 1)
                    size = max(b.head_local.length for b in root.data.bones) or 1
                    error = max((root.pose.bones[n].matrix.translation - m.translation).length
                                for n, m in expected(root, clip, frame).items()) / size
                    stats['sheared' if sheared else 'skeletal'] += 1
                    if not sheared:
                        worst = max(worst, error)
                        assert error < .01, f'joint error {error:.4f}'
                else:
                    stats['objects'] += 1
            except (ValueError, AssertionError) as exc:
                failures.append((p, model.stem, str(exc)))
            for action in list(bpy.data.actions):
                bpy.data.actions.remove(action)
        bpy.data.batch_remove(list(bpy.data.objects))
        bpy.data.batch_remove(list(set(bpy.data.collections) - old))
        bpy.data.orphans_purge(do_recursive=True)
    print('bfnanm', dict(stats), f'worst joint error {worst:.6f}')
    for title, rows in (('warnings', warned), ('failures', failures)):
        print(title, len(rows), Counter(r[2][-60:] for r in rows).most_common(8))
        for row in rows[:12]:
            print('  ', *row)


def smoke_animations(base):
    bpy.data.batch_remove(list(bpy.data.objects))
    run = bpy.ops.import_scene.lsw3_3ds
    folder = base/'models/char_minifig_caped'
    names = ['char_minifig_capedgenmale_jumpidle.bfnanm', 'char_minifig_capedgenmale_snowidle.bfnanm']
    assert all((folder/n).is_file() for n in names), 'Expected shared minifigure animations'
    assert bpy.ops.import_scene.lsw3_3ds(
        filepath=str(base/'pspdata/levels/char_anakin.blvl')) == {'FINISHED'}
    anakin = bpy.context.object
    rest = positions(anakin)
    assert run(directory=str(folder), files=[{'name': n} for n in names]) == {'FINISHED'}
    # The first file plays; the second is kept as an action.
    assert anakin.animation_data.action.name.startswith(names[0][:-7])
    assert any(a.name.startswith(names[1][:-7]) and a.use_fake_user for a in bpy.data.actions)
    # 16 samples at 15 per second last as long as 32 frames at 30.
    clip = scene.animation((folder/names[0]).read_bytes())
    assert (clip.rate, clip.samples) == (15, 16)
    assert bpy.context.scene.render.fps == 30 and bpy.context.scene.frame_end == 32
    bpy.context.scene.frame_set(5)
    first = positions(anakin)
    assert max((a-b).length for a, b in zip(rest, first)) > .05
    # Applying it again gives the same pose; a selected part also finds its model.
    bpy.ops.object.select_all(action='DESELECT')
    anakin.children[0].select_set(True)
    bpy.context.view_layer.objects.active = anakin.children[0]
    drop = bpy.ops.import_scene.lsw3_3ds_drop
    assert drop(filepath=str(folder/names[0])) == {'FINISHED'}
    bpy.context.scene.frame_set(5)
    assert max((a-b).length for a, b in zip(first, positions(anakin))) < 1e-4
    # Root Motion only shifts the model as a whole.
    moving = next(p for p in sorted(folder.glob('*.bfnanm')) if (
        lambda c: len(c.bones) == anakin['native_joints'] and c.trajectory and c.samples > 4)(
            scene.animation(p.read_bytes())))
    where = []
    for travel in (True, False):
        assert run(filepath=str(moving), travel=travel) == {'FINISHED'}
        bpy.context.scene.frame_set(bpy.context.scene.frame_end)
        bpy.context.view_layer.update()
        where.append(anakin.pose.bones[0].matrix.translation.copy())
    print('root motion', moving.name, [tuple(round(x, 3) for x in w) for w in where])
    # A different skeleton is refused and leaves the model usable.
    other = next(p for p in sorted((base/'models').rglob('*.bfnanm')) if (
        lambda c: c.bones and len(c.bones) != anakin['native_joints'])(
            scene.animation(p.read_bytes())))
    playing = anakin.animation_data.action
    assert run(filepath=str(other)) == {'CANCELLED'}
    assert playing and anakin.animation_data.action == playing  # what it was playing survives
    # Pieces named after their model break apart; a renamed model moves as a whole.
    for name, parts in (('prop_s1e17r_canopy_radar_destruction', 4), ('prop_s1e05_largecrate', 1)):
        bpy.data.batch_remove(list(bpy.data.objects))
        assert run(filepath=str(base/f'models/{name}/{name}_anim.bfnanm')) == {'FINISHED'}
        root = bpy.context.object
        moved = {o['native_path'] for o in root.children if o.animation_data and o.animation_data.action}
        assert len(moved) == parts, (name, moved)
    # A skeleton without a model still imports and moves.
    name = 'prop_s1e17r_vine'
    bpy.data.batch_remove(list(bpy.data.objects))
    assert run(filepath=str(base/f'models/{name}/{name}_swing.bfnanm')) == {'FINISHED'}
    root = bpy.context.object
    assert root.name.startswith(name) and len(root.data.bones) == 10 and not root.children
    where = []
    for frame in (1, 12):
        bpy.context.scene.frame_set(frame)
        bpy.context.view_layer.update()
        where.append(root.pose.bones[-1].matrix.translation.copy())
    assert (where[0] - where[1]).length > .05
    # With nothing selected, the model it is filed under is imported first.
    bpy.data.batch_remove(list(bpy.data.objects))
    assert run(filepath=str(folder/names[1])) == {'FINISHED'}
    assert bpy.context.object.name.startswith('char_minifig')
    # Every kind of file can be chosen at once, and each animation finds the model it fits.
    bpy.data.batch_remove(list(bpy.data.objects))
    vine = f'models/{name}/{name}'
    assert drop(directory=str(base), files=[{'name': n} for n in (
        f'{vine}_swing.bfnanm', f'models/char_minifig_caped/{names[0]}',
        'pspdata/levels/char_anakin.blvl', f'{vine}.bfnskl')]) == {'FINISHED'}
    moved = {o['native_name']: o.animation_data.action.name for o in bpy.data.objects
             if o.type == 'ARMATURE' and o.animation_data and o.animation_data.action}
    assert moved['char_anakin'].startswith('char_minifig') and moved[name].startswith(name), moved


def mixed_playback(base):
    """Four copies of the same droid with different rates and loop lengths."""
    bpy.data.batch_remove(list(bpy.data.objects))
    context = bpy.context
    folder = base/'models/char_baseball_sbd'
    run = bpy.ops.import_scene.lsw3_3ds

    def load(name, **options):
        path = folder/f'char_baseball_sbd_{name}.bfnanm'
        assert run(filepath=str(path), **options) == {'FINISHED'}
        return context.object

    def pose_at(obj, frame):
        context.scene.frame_set(frame)
        return [v for bone in obj.pose.bones for row in bone.matrix_basis for v in row]

    def difference(a, b):
        return max(abs(x-y) for x, y in zip(a, b))

    idle = load('bballidle')
    idle.users_collection[0].hide_viewport = True
    others = []
    for name in ('gunout', 'pitchidle', 'pitchrelease'):
        bpy.ops.object.select_all(action='DESELECT')
        others.append(load(name))
        assert context.scene.frame_end == 30
    idle.users_collection[0].hide_viewport = False
    context.view_layer.update()
    assert len(set([idle, *others])) == 4
    for obj, period in zip([idle, *others], (30, 18, 11, 10)):
        first = pose_at(obj, 1)
        assert difference(first, pose_at(obj, period//2 + 1)) > .0001
        for frame in (1, 3, period):
            assert difference(pose_at(obj, frame), pose_at(obj, frame + period)) < .00001
    held = load('pitchrelease', loop=False)
    assert difference(pose_at(held, 10), pose_at(held, 17)) < .00001
    assert context.scene.frame_end == 30
    bpy.ops.object.select_all(action='DESELECT')
    idle.select_set(True)
    context.view_layer.objects.active = idle
    assert load('pitchidle') == idle
    assert context.scene.frame_end == 18
    print('Mixed playback passed: 30, 18, 11 and 10 frames; hold and replacement')


def loop_ends(base):
    """Slower loops blend into the next cycle, as in the game, and odd files behave."""
    context, run = bpy.context, bpy.ops.import_scene.lsw3_3ds

    def heads(root, frame):
        context.scene.frame_set(frame)
        return [b.matrix.translation.copy() for b in root.pose.bones]

    bpy.data.batch_remove(list(bpy.data.objects))
    name = 'models/char_minifig_caped/char_minifig_capedgenmale_idle.bfnanm'
    clip = scene.animation((base/name).read_bytes())
    assert (clip.rate, clip.samples) == (15, 18)
    assert run(filepath=str(base/name)) == {'FINISHED'}
    root = context.object
    assert context.scene.frame_end == 36
    last, between, start, second = (heads(root, f) for f in (35, 36, 37, 1))
    moved = max(range(len(last)), key=lambda i: (last[i]-start[i]).length)
    step = (last[moved] - start[moved]).length
    assert step > .001
    assert (between[moved] - (last[moved]+start[moved])/2).length < .1*step
    assert max((a-b).length for a, b in zip(start, second)) < 1e-5
    # With root motion, the last frame moves on instead of sliding back to the start.
    path = next(p for p in sorted((base/'models/char_minifig_caped').glob('*.bfnanm')) if (
        lambda c: c.rate == 15 and c.trajectory and c.samples > 6 and
        len(c.trajectory[0] or ()) > c.samples and
        (Vector(c.trajectory[0][-1][9:]) - Vector(c.trajectory[0][0][9:])).length > 1)(
            scene.animation(p.read_bytes())))
    assert run(filepath=str(path)) == {'FINISHED'}
    end = context.scene.frame_end
    a, b, c = (heads(root, f)[0] for f in (end-3, end-1, end))
    assert (c-b).length < 1.5*(b-a).length + .01, path.name
    # Skinned parts still move when a file has no joints.
    bpy.data.batch_remove(list(bpy.data.objects))
    path = next(base.rglob('*_2a0b1f84.bfnanm'))
    assert run(filepath=str(path)) == {'FINISHED'}
    assert context.scene.frame_end == 82
    assert any(o.animation_data and o.animation_data.action for o in context.object.children)
    # A file for a material slot the model does not have says so.
    bpy.data.batch_remove(list(bpy.data.objects))
    assert run(filepath=str(next(base.rglob('*_2206d7c9.bfnanm')))) == {'FINISHED'}
    assert not any(t.animation_data for m in bpy.data.materials if (t := m.node_tree))
    print('Loop ends passed')


def mistakes(base):
    """Common wrong choices explain themselves."""
    lib = scene.Library(base)
    level = next(p for p in lib.paths if Path(p).name.startswith('lvl_') and p.endswith('.blvl'))
    for path, words in ((base/level, 'level or object'), (base/'missing.bfnmdl', 'not part of'),
                        (base.parent/'loose.bfnmdl', 'Extract all')):
        failures = []
        options = SimpleNamespace(cursor=False, spacing=0, scale=1)
        assert not scene.Import3DS.models(options, bpy.context, [path], failures)
        print('message', failures[0])
        assert words in failures[0], failures


def interface():
    """One File > Import entry for every format, and a tooltip on everything visible."""
    formats = {'.blvl', '.bfnmdl', '.bfnskl', '.bfnanm'}
    entries = []
    layout = SimpleNamespace(operator=lambda ident, text='': entries.append((ident, text)))
    scene.menu(SimpleNamespace(layout=layout), None)
    assert len(entries) == 1 and all(x in entries[0][1] for x in formats)
    patterns = scene.Import3DS.__annotations__['filter_glob'].keywords['default']
    assert {x[1:] for x in patterns.split(';')} == formats
    handlers = [c for c in scene.CLASSES if issubclass(c, bpy.types.FileHandler)]
    assert len(handlers) == 1 and set(handlers[0].bl_file_extensions.split(';')) == formats
    for item in scene.CLASSES:
        if not issubclass(item, bpy.types.Operator):
            continue
        group, name = item.bl_idname.split('.')
        rna = getattr(getattr(bpy.ops, group), name).get_rna_type()
        print('tooltip', item.bl_idname, '|', rna.description)
        assert rna.description and 'undocumented' not in rna.description.lower()
        for prop in rna.properties:
            if prop.is_hidden or prop.identifier == 'rna_type':
                continue
            print('tooltip', prop.name, '|', prop.description)
            assert prop.name and prop.description, prop.identifier
            assert prop.type != 'ENUM' or all(i.description for i in prop.enum_items)


def smoke(base, output):
    levels = base / 'pspdata/levels'
    props = bpy.ops.import_scene.lsw3_3ds.get_rna_type().properties
    assert [p.name for p in props if not p.is_hidden] == ['LODs', 'Root Motion', 'Loop']
    assert all(props[k].is_skip_save for k in ('directory', 'files', 'filepath'))
    # A previous selection must not route the menu to the drop handler.
    opened = []
    context = SimpleNamespace(window_manager=SimpleNamespace(fileselect_add=opened.append))
    previous = SimpleNamespace(filepath=str(levels/'char_anakin.blvl'))
    assert scene.Import3DS.invoke(previous, context, None) == {'RUNNING_MODAL'}
    assert opened == [previous]
    bpy.context.scene.cursor.location = (5, 2, 1)
    result = bpy.ops.import_scene.lsw3_3ds(
        directory=str(levels), files=[{'name': name} for name in
        ('char_anakin.blvl', 'bad.blvl', 'char_yoda.blvl')], spacing=3)
    assert result == {'FINISHED'} and len(bpy.data.armatures) == 2
    root = bpy.data.objects['char_anakin']
    assert len(root.data.bones) == 28 and len(root.children) == 5
    assert bpy.data.objects['char_yoda'].location.x == 3
    assert tuple(root.location) == (0, 0, 0)
    drop = bpy.ops.import_scene.lsw3_3ds_drop
    assert drop(filepath=str(levels/'char_captainrex.blvl')) == {'FINISHED'}
    assert drop(directory=str(levels), files=[{'name': 'char_magnaguard.blvl'},
                                              {'name': 'char_geonosian.blvl'}]) == {'FINISHED'}
    assert len(bpy.data.armatures) == 5
    for name in ('char_captainrex', 'char_magnaguard', 'char_geonosian'):
        obj = bpy.data.objects[name]
        assert tuple(obj.location) == (0, 0, 0)
        validate(obj)
    # Exercise rollback *after* object, rig and image creation.
    groups = [bpy.data.objects, bpy.data.meshes, bpy.data.images, bpy.data.materials,
              bpy.data.armatures, bpy.data.collections]
    old = [set(group) for group in groups]
    original = scene.Library.texture

    def missing(self, name):
        if name == 'hair_anakin.tga':
            raise ValueError('Injected missing texture')
        return original(self, name)

    scene.Library.texture = missing
    try:
        assert bpy.ops.import_scene.lsw3_3ds(filepath=str(levels/'char_anakin.blvl')) == {'CANCELLED'}
    finally:
        scene.Library.texture = original
    assert all(set(g) == snapshot for g, snapshot in zip(groups, old))
    head = base/'models/char_head_quigon/char_head_quigon.bfnmdl'
    for suffix in ('', '.001'):
        assert bpy.ops.import_scene.lsw3_3ds(filepath=str(head)) == {'FINISHED'}
        imported = bpy.context.object
        assert imported.users_collection[0].name == head.stem + suffix
        validate(imported)
    for obj in (root, bpy.data.objects['char_yoda']):
        validate(obj)
        pose(obj, 'head')
        pose(obj, 'leftShoulder')
    assert not output.exists()
    bpy.ops.wm.save_as_mainfile(filepath=str(output))


if __name__ == '__main__':
    assert bpy.app.background
    command, *args = sys.argv[sys.argv.index('--')+1:]
    bpy.data.batch_remove(list(bpy.data.objects))
    bpy.data.orphans_purge(do_recursive=True)
    if command == 'smoke':
        interface()
        mistakes(Path(args[0]).resolve())
        smoke(*[Path(arg).resolve() for arg in args])
        smoke_animations(Path(args[0]).resolve())
        mixed_playback(Path(args[0]).resolve())
        loop_ends(Path(args[0]).resolve())
    elif command == 'bfnanm':
        animations(Path(args[0]).resolve())
    elif command == 'reopen':
        bpy.ops.wm.open_mainfile(filepath=str(Path(args[0]).resolve()))
        obj = bpy.data.objects['char_anakin']
        validate(obj)
        pose(obj, 'head')
        pose(obj, 'leftShoulder')
    else:
        assert command in ('blvl', 'bfnmdl', 'bfnskl')
        corpus(Path(args[0]).resolve(), command)
