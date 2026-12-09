"""Build a packed Blender location from a portable JSON spec; never overwrite an approved version."""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import shutil
import sys
import time

import bpy
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from versions import assert_unapproved, digest, version_lock

COLLECTIONS = ('SET_STRUCTURE', 'SET_PROPS', 'SET_BACKGROUND', 'SET_LIGHTS', 'CAMERAS',
               'ACTOR_MARKS', 'STANDINS', 'OCCLUDERS', 'REF')


def collection(name):
    coll = bpy.data.collections.get(name)
    if coll is None:
        coll = bpy.data.collections.new(name)
        bpy.context.scene.collection.children.link(coll)
    return coll


def move(obj, name):
    for coll in list(obj.users_collection):
        coll.objects.unlink(obj)
    collection(name).objects.link(obj)


def material(name, color, wood=False, emission=False):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*color, 1)
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get('Principled BSDF')
    bsdf.inputs['Base Color'].default_value = (*color, 1)
    bsdf.inputs['Roughness'].default_value = .75
    if emission:
        bsdf.inputs['Emission Color'].default_value = (*color, 1)
        bsdf.inputs['Emission Strength'].default_value = 2.
    else:
        tex = nodes.new('ShaderNodeTexNoise')
        tex.inputs['Scale'].default_value = 7 if wood else 90
        tex.inputs['Detail'].default_value = 3
        coord = nodes.new('ShaderNodeTexCoord')
        mapping = nodes.new('ShaderNodeVectorMath')
        mapping.operation = 'MULTIPLY'
        mapping.inputs[1].default_value = (7., .3, 2.) if wood else (1., 1., 1.)
        links.new(coord.outputs['Object'], mapping.inputs[0])
        links.new(mapping.outputs[0], tex.inputs['Vector'])
        ramp = nodes.new('ShaderNodeValToRGB')
        ramp.color_ramp.elements[0].color = (*(c * .65 for c in color), 1)
        ramp.color_ramp.elements[1].color = (*(min(c * 1.18, 1) for c in color), 1)
        links.new(tex.outputs['Fac'], ramp.inputs[0])
        links.new(ramp.outputs[0], bsdf.inputs['Base Color'])
        bump = nodes.new('ShaderNodeBump')
        bump.inputs['Strength'].default_value = .15
        bump.inputs['Distance'].default_value = .015 if wood else .005
        links.new(tex.outputs['Fac'], bump.inputs['Height'])
        links.new(bump.outputs[0], bsdf.inputs['Normal'])
    return mat


def textured_material(name, spec, base):
    mat = material(name, (.5, .4, .25))
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    bsdf = nodes.get('Principled BSDF')
    coordinates = nodes.new('ShaderNodeTexCoord')
    scale = nodes.new('ShaderNodeVectorMath')
    scale.operation = 'MULTIPLY'
    scale.inputs[1].default_value = (1 / spec.get('repeat_m', 2), 1 / spec.get('repeat_m', 2), 1)
    links.new(coordinates.outputs['Object'], scale.inputs[0])
    for role in ['diffuse', 'normal', 'roughness']:
        if role not in spec:
            continue
        tex = nodes.new('ShaderNodeTexImage')
        tex.image = bpy.data.images.load(str((base / spec[role]).resolve()), check_existing=True)
        tex.image.colorspace_settings.name = 'sRGB' if role == 'diffuse' else 'Non-Color'
        links.new(scale.outputs[0], tex.inputs['Vector'])
        if role == 'normal':
            normal = nodes.new('ShaderNodeNormalMap')
            normal.inputs['Strength'].default_value = .45
            links.new(tex.outputs['Color'], normal.inputs['Color'])
            links.new(normal.outputs[0], bsdf.inputs['Normal'])
        else:
            links.new(tex.outputs['Color'], bsdf.inputs['Base Color' if role == 'diffuse' else 'Roughness'])
    return mat


def camera(name, position=None, target=None, lens=35, matrix=None, sensor_fit='VERTICAL', sensor_height=24, sensor_width=36):
    data = bpy.data.cameras.new(name)
    obj = bpy.data.objects.new(name, data)
    collection('CAMERAS').objects.link(obj)
    data.lens, data.sensor_fit, data.sensor_height, data.sensor_width = lens, sensor_fit, sensor_height, sensor_width
    data.clip_start, data.clip_end = .05, 100
    if matrix is not None:
        obj.matrix_world = Matrix(matrix)
    else:
        obj.location = position
        obj.rotation_euler = (Vector(target) - obj.location).to_track_quat('-Z', 'Y').to_euler()
    return obj


def configure(scene):
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = 16
    scene.cycles.use_denoising = True
    prefs = bpy.context.preferences.addons['cycles'].preferences
    prefs.compute_device_type = 'OPTIX'
    prefs.get_devices()
    if not any(d.type == 'OPTIX' for d in prefs.devices):
        raise RuntimeError('No OPTIX device; choose an explicit CPU fallback rather than silently changing render hardware')
    for d in prefs.devices:
        d.use = d.type == 'OPTIX'
    scene.cycles.device = 'GPU'
    scene.view_settings.view_transform = 'AgX'
    scene.view_settings.look = 'AgX - Medium High Contrast'
    scene.view_settings.exposure = 0
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.color_depth = '16'
    scene.render.resolution_percentage = 100
    scene.world = scene.world or bpy.data.worlds.new('world.day')
    scene.world.use_nodes = True
    scene.world.node_tree.nodes['Background'].inputs['Color'].default_value = (.75, .83, 1., 1)
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .35


def build(spec, base=Path('.')):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for name in COLLECTIONS:
        collection(name)
    mats = {name: material(name, color, wood=name in ('wood', 'darkwood'), emission=name == 'window')
            for name, color in {'blue': (.10, .19, .23), 'plaster': (.65, .61, .52), 'wood': (.40, .26, .12),
                                'darkwood': (.16, .09, .045), 'frame': (.045, .055, .055), 'window': (.9, .93, 1.)}.items()}
    mats.update({name: material(name, color) for name, color in spec.get('material_colors', {}).items()})
    mats.update({name: textured_material(name, data, base) for name, data in spec.get('material_textures', {}).items()})
    for index, item in enumerate(spec['objects'], 1):
        bpy.ops.mesh.primitive_cube_add(size=1, location=item['center'])
        obj = bpy.context.object
        obj.name = item['name']
        obj.dimensions = item['size']
        bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
        obj.rotation_euler.z = math.radians(item.get('rotation_z_deg', 0))
        obj.hide_render = not item.get('visible', True)
        obj.data.materials.append(mats[item['material']])
        obj['solid'] = item.get('solid', True)
        obj.pass_index = 1 if obj.name == 'struct.floor' else 10 + index
        move(obj, item['collection'])
        if item.get('room'):
            collection(item['room']).objects.link(obj)
            obj['room'] = item['room']
        bevel = obj.modifiers.new('soft manufactured edges', 'BEVEL')
        bevel.width = item.get('bevel_m', 0 if item['name'].startswith('struct.rear.') else .008)
        bevel.segments = 2
    for name, members in spec.get('prop_groups', {}).items():
        parent = bpy.data.objects.new(name, None)
        collection('SET_PROPS').objects.link(parent)
        parent['prop_group'] = True
        for member in members:
            bpy.data.objects[member].parent = parent
    bpy.ops.object.empty_add(location=(0, 0, 0))
    bpy.context.object.name = spec['origin']
    move(bpy.context.object, 'ACTOR_MARKS')
    actor_mat = material('standin', (.6, .24, .09))
    actor_counts = {mark['actor']: sum(other['actor'] == mark['actor'] for other in spec['marks'].values())
                    for mark in spec['marks'].values()}
    for index, (name, mark) in enumerate(spec['marks'].items()):
        bpy.ops.object.empty_add(location=mark['position'])
        obj = bpy.context.object
        obj.name = name
        for key, value in mark.items():
            if key != 'position':
                obj[key] = value
        prefix = f'standin.{mark["actor"]}' if actor_counts[mark['actor']] == 1 else f'standin.{name}'
        obj['standin_prefix'] = prefix
        move(obj, 'ACTOR_MARKS')
        eye = mark['eye_height_m']
        angle = math.radians(mark.get('facing_deg', 0))
        parts = [('body', (0, 0, eye * .67), (.21, .13, eye * .21)),
                 ('hips', (0, 0, eye * .47), (.17, .12, eye * .10)),
                 ('neck', (0, 0, eye * .92), (.07, .07, .10)),
                 ('head', (0, 0, eye), (.115, .105, .14))]
        for side, x in [('left', -.1), ('right', .1)]:
            parts.extend([(f'leg.{side}', (x, 0, eye * .23), (.065, .07, eye * .21)),
                          (f'foot.{side}', (x, -.035, .035), (.09, .14, .035)),
                          (f'arm.{side}', (x * 2.8, 0, eye * .65), (.065, .065, eye * .22))])
        for part, offset, scale in parts:
            x, y, z = offset
            rotated = (x * math.cos(angle) - y * math.sin(angle), x * math.sin(angle) + y * math.cos(angle), z)
            bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8,
                                              location=Vector(mark['position']) + Vector(rotated))
            obj = bpy.context.object
            obj.name = prefix + '.' + part
            obj.scale = scale
            obj.rotation_euler.z = angle
            obj.pass_index = 10000 + index
            obj.data.materials.append(actor_mat)
            move(obj, 'STANDINS')
    collection('STANDINS').hide_render = True
    ref = spec['reference_camera']
    camera('REF_MATCH', matrix=ref['matrix_world'], lens=ref['lens_mm'], sensor_fit=ref['sensor_fit'],
           sensor_height=ref['sensor_height_mm'], sensor_width=ref['sensor_width_mm'])
    camera('SIDE_TEST', [1.9, .1, 1.35], [-1., .8, 1.15], lens=20, sensor_fit='HORIZONTAL')
    camera('REVERSE_TEST', [0, 2.7, 1.3], [0, -3.5, 1.2], lens=20, sensor_fit='HORIZONTAL')
    overview = camera('OVERVIEW', [0, -.5, 8], [0, -.5, 0])
    overview.data.type = 'ORTHO'
    overview.data.ortho_scale = 9
    for cam in [*spec.get('cameras', []), *spec.get('walkthroughs', [])]:
        frame = cam['frames'][0]
        obj = camera(cam['name'], frame['position'], frame['target'], frame['lens_mm'],
                     sensor_fit=cam['sensor_fit'], sensor_height=cam['sensor_height_mm'],
                     sensor_width=cam.get('sensor_width_mm', 36))
        obj.data.shift_x, obj.data.shift_y = cam.get('shift', [0, 0])
        if len(cam['frames']) > 1:
            for frame in cam['frames']:
                obj.location = frame['position']
                direction = Vector(frame['target']) - obj.location
                if direction.length < 1e-6:
                    raise ValueError('Camera target coincides with camera position')
                obj.rotation_euler = direction.to_track_quat('-Z', 'Y').to_euler()
                obj.data.lens = frame['lens_mm']
                obj.keyframe_insert(data_path='location', frame=frame['frame'])
                obj.keyframe_insert(data_path='rotation_euler', frame=frame['frame'])
                obj.data.keyframe_insert(data_path='lens', frame=frame['frame'])
        if cam.get('fps'):
            bpy.context.scene.render.fps = cam['fps']
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    if spec.get('source_image') and (base / spec['source_image']).is_file():
        image = bpy.data.images.load(str((base / spec['source_image']).resolve()))
        obj = bpy.data.objects.new('reference.source', None)
        obj.empty_display_type = 'IMAGE'
        obj.data = image
        obj.hide_render = True
        collection('REF').objects.link(obj)
    default_lights = [
        ('light.window', [-.3, 3.35, 2.1], [0, -1, 0], 650, 2),
        ('light.fill', [0, -3.4, 2.6], [0, 1, .8], 130, 3),
        ('light.hall', [1.8, 4.4, 2.5], [1.8, 3, 1], 140, 1)]
    lights = spec.get('lights') or [dict(zip(('name', 'position', 'target', 'energy', 'size'), row)) for row in default_lights]
    for light in lights:
        name, loc, target, power, size = (light[k] for k in ('name', 'position', 'target', 'energy', 'size'))
        bpy.ops.object.light_add(type='AREA', location=loc)
        obj = bpy.context.object
        obj.name = name
        obj.rotation_euler = (Vector(target) - obj.location).to_track_quat('-Z', 'Y').to_euler()
        obj.data.energy, obj.data.shape, obj.data.size = power, 'DISK', size
        obj['day_energy'], obj['night_energy'] = power, light.get('night_energy', power * .12)
        obj['day_color'], obj['night_color'] = light.get('day_color', (1., 1., 1.)), light.get('night_color', (1., .55, .25))
        obj.data.color = obj['day_color']
        move(obj, 'SET_LIGHTS')
        if light.get('room'):
            obj['room'] = light['room']
    configure(bpy.context.scene)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--spec', type=Path, required=True)
    ap.add_argument('--version', default='v001')
    ap.add_argument('--no-previews', action='store_true')
    ap.add_argument('--out', type=Path, help='Reproduce in a new empty directory; never changes the source version')
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:])
    path = args.spec.resolve()
    spec = json.loads(path.read_text())
    version = spec['versions'][args.version]
    if version.get('approved') and not args.out:
        raise RuntimeError('Approved location versions are immutable; create a new version')
    source_dest = (path.parent / version['blend']).resolve()
    dest = (args.out.resolve() / source_dest.name) if args.out else source_dest
    if (not args.out and not dest.is_relative_to(path.parent.resolve())) or dest.suffix != '.blend':
        raise ValueError('Invalid blend destination')
    assert_unapproved(dest.parent)
    if args.out and dest.parent.exists() and any(dest.parent.iterdir()):
        raise ValueError('Reproduction destination must be empty')
    dest.parent.mkdir(parents=True, exist_ok=True)
    with version_lock(dest.parent):
        execute(spec, path, dest, args)


def execute(spec, path, dest, args):
    assert_unapproved(dest.parent)
    start = time.monotonic()
    # Freeze all build inputs in the version: the copied generator can reproduce with just build_spec + assets.
    frozen = copy.deepcopy(spec)
    assets = dest.parent / 'assets'
    assets.mkdir(exist_ok=True)
    def freeze(relative):
        original = (path.parent / relative).resolve()
        target = assets / (digest(original)[:12] + '_' + original.name)
        if original != target:
            shutil.copy2(original, target)
        return str(target.relative_to(dest.parent))
    for mat in frozen.get('material_textures', {}).values():
        for role in ['diffuse', 'normal', 'roughness']:
            if mat.get(role):
                mat[role] = freeze(mat[role])
    if frozen.get('source_image'):
        frozen['source_image'] = freeze(frozen['source_image'])
    snapshot = dest.parent / 'build_spec.json'
    snapshot.write_text(json.dumps(frozen, indent=2) + '\n')
    if frozen.get('house_plan'):
        (dest.parent / 'plan.json').write_text(json.dumps(frozen['house_plan'], indent=2) + '\n')
    build(frozen, dest.parent)
    scene = bpy.context.scene
    scene['location_id'], scene['location_version'] = spec['id'], args.version
    scene['spec_sha256'] = digest(snapshot)
    bpy.ops.file.pack_all()
    bpy.context.preferences.filepaths.save_version = 0
    bpy.ops.wm.save_as_mainfile(filepath=str(dest))
    for source, name in [(Path(__file__).resolve(), 'build.py'), (Path(__file__).resolve().with_name('versions.py'), 'versions.py')]:
        if source != dest.parent / name:
            shutil.copy2(source, dest.parent / name)
    if not args.no_previews:
        previews = dest.parent / 'previews'
        previews.mkdir(exist_ok=True)
        for name in ['REF_MATCH', 'SIDE_TEST', 'REVERSE_TEST', 'OVERVIEW'] + [cam['name'] for cam in spec.get('cameras', [])]:
            scene.render.resolution_x, scene.render.resolution_y = (432, 768) if name.startswith('cam.') else (768, 432)
            scene.camera = bpy.data.objects[name]
            ceiling = bpy.data.objects.get('struct.ceiling')
            if name == 'OVERVIEW' and ceiling:
                ceiling.hide_render = True
                collection('STANDINS').hide_render = False
            scene.render.filepath = str(previews / ('overview.png' if name == 'OVERVIEW' else f'{name}.png'))
            bpy.ops.render.render(write_still=True)
            if name == 'OVERVIEW' and ceiling:
                ceiling.hide_render = False
                collection('STANDINS').hide_render = True
    report = {'location_id': spec['id'], 'version': args.version, 'blender_version': bpy.app.version_string,
              'created_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'elapsed_seconds': time.monotonic() - start,
              'generator_sha256': digest(dest.parent / 'build.py'), 'build_spec_sha256': digest(snapshot),
              'blend_sha256': digest(dest), 'assets': [{'file': p.name, 'sha256': digest(p)} for p in sorted(assets.iterdir())]}
    (dest.parent / 'build_report.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Built', dest, flush=True)


if __name__ == '__main__':
    main()
