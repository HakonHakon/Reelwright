"""Render a camera-exact clean sequence, depth, masks, blocking and hashed manifest inside Blender."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import bpy
from mathutils import Vector
from bpy_extras.object_utils import world_to_camera_view

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations import passes
from tools.locations.build_location import camera, collection, configure
from tools.locations.versions import verify


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--samples', type=int, default=16)
    ap.add_argument('--device', choices=['gpu','cpu'], default='gpu')
    ap.add_argument('--static-hold', action='store_true', help='Render one genuinely static pose and hold it at native rate')
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:])
    shot_path = args.shot.resolve()
    shot, out = json.loads(shot_path.read_text()), shot_path.parent
    manifest_path = out / 'manifest.json'
    if manifest_path.exists():
        raise RuntimeError('Rendered shot already has a manifest; use a new shot revision')
    scene = bpy.context.scene
    version_dir = Path(bpy.data.filepath).parent
    if (version_dir / 'approval.json').exists() and not verify(version_dir)['passed']:
        raise ValueError('Approved version artifacts have changed; refusing to render a tampered set')
    if scene.get('location_id') != shot['location']['id'] or scene.get('location_version') != shot['location']['version']:
        raise ValueError('Loaded .blend does not match the pinned shot location/version')
    rng, image, cam = shot['range'], shot['image'], shot['camera']
    state_evidence = []
    if shot.get('prop_state'):
        from tools.locations.prop_states import apply_in_blender
        state_evidence = apply_in_blender(json.loads((version_dir / 'build_spec.json').read_text()), shot['prop_state'])
    expected = list(range(rng['first'], rng['last'] + 1))
    if [f['frame'] for f in cam['frames']] != expected:
        raise ValueError('Camera track must match the exact shot frame range')
    if rng['model'] == 'wan' and (rng['fps'] != 16 or (len(expected) - 1) % 4):
        raise ValueError('Invalid Wan timing')
    if rng['model'] == 'ltx' and (len(expected) - 1) % 8:
        raise ValueError('Invalid LTX frame count')
    if args.static_hold:
        poses = [{k: v for k, v in frame.items() if k not in ('frame', 'time')} for frame in cam['frames']]
        if cam['preset'] != 'locked' or any(pose != poses[0] for pose in poses):
            raise ValueError('Static hold requires an actually identical locked camera at every native frame')
        from tools.locations.static_scene import require_static_scene
        require_static_scene(scene, bpy.data)
    configure(scene)
    if args.device == 'cpu':
        scene.cycles.device = 'CPU'
        scene.render.threads_mode = 'FIXED'
        scene.render.threads = 4
    scene.cycles.samples = args.samples
    scene.render.resolution_x, scene.render.resolution_y = image['width'], image['height']
    scene.render.fps, scene.render.fps_base = int(rng['fps']), 1
    scene.frame_start, scene.frame_end = rng['first'], rng['last']
    from tools.locations.lighting import apply_preset
    apply_preset(shot['light'])
    obj = camera(cam['name'], cam['frames'][0]['position'], cam['frames'][0]['target'], cam['lens_mm'],
                 sensor_fit=cam['sensor_fit'], sensor_height=cam['sensor_height_mm'])
    scene.camera = obj
    obj.data.shift_x, obj.data.shift_y = cam.get('shift', [0, 0])
    for frame in cam['frames']:
        scene.frame_set(frame['frame'])
        obj.location = frame['position']
        obj.rotation_euler = (Vector(frame['target']) - obj.location).to_track_quat('-Z', 'Y').to_euler()
        obj.data.lens = frame['lens_mm']
        obj.keyframe_insert('location', frame=frame['frame'])
        obj.keyframe_insert('rotation_euler', frame=frame['frame'])
        obj.data.keyframe_insert('lens', frame=frame['frame'])
    from tools.locations.blocking_geometry import activate
    actors = activate(shot['marks'], bpy.data.objects, collection('STANDINS').objects)
    for folder in ['rgb_clean', 'blocking', 'actor_masks']:
        (out / folder).mkdir(exist_ok=True)
    if shot.get('contact_shadows'):
        (out / 'rgb_shadow').mkdir(exist_ok=True)
    output_nodes = passes.configure(out, shot['depth'], actors)
    automatic_occlusion = shot.get('occlusion', {}).get('method') == 'blocking_depth_v1' and bool(actors)
    extra_sequences = ['blocking_unoccluded', 'actor_depth_raw', 'mattes/foreground_geometry'] if automatic_occlusion else []
    for name in extra_sequences:
        (out / name).mkdir(parents=True, exist_ok=True)
    occlusion_evidence = []
    # During clean renders stand-ins are excluded. During blocking, only actor masks are written again.
    track = []
    for frame in expected:
        scene.frame_set(frame)
        bpy.context.view_layer.update()
        evaluated = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
        landmarks = {}
        spec = json.loads((Path(bpy.data.filepath).parent / 'build_spec.json').read_text())
        for landmark in spec.get('landmarks', []):
            point = world_to_camera_view(scene, obj, Vector(landmark['world']))
            landmarks[landmark['name']] = {'pixel': [point.x * image['width'], (1 - point.y) * image['height']],
                                          'in_front': point.z > 0}
        track.append({'frame': frame, 'time': (frame - rng['first']) / rng['fps'],
                      'matrix_world': [list(row) for row in evaluated.matrix_world],
                      'lens_mm': evaluated.data.lens, 'shift': [evaluated.data.shift_x, evaluated.data.shift_y],
                      'landmarks': landmarks})
    track_path = out / 'camera_track.json'
    track_path.write_text(json.dumps(track, indent=2) + '\n')
    if shot.get('look'):
        from tools.locations.look_projection import apply_look
        from tools.locations.versions import digest
        binding = shot['look']
        look_path = (version_dir.parent.parent / '_looks' / shot['location']['id'] /
                     shot['location']['version'] / binding['key'] / 'look.json')
        if (digest(look_path) != binding['sha256'] or
                digest(track_path) != binding['approved_camera_track_sha256']):
            raise ValueError('Evaluated camera or approved look changed; refusing unreviewed restyle')
        look = json.loads(look_path.read_text())
        if look['light'] != shot['light'] or look['image'] != image:
            raise ValueError('Restyle light or image size differs from approval')
        apply_look(look_path)
    for frame in expected:
        scene.frame_set(frame)
        if args.static_hold and frame != expected[0]:
            for sequence in ['rgb_clean', 'blocking', *(['rgb_shadow'] if shot.get('contact_shadows') else []), *output_nodes, *extra_sequences]:
                ext = '.exr' if sequence in ('depth_raw', 'actor_depth_raw') else '.png'
                shutil.copy2(out / sequence / f'{expected[0]:04d}{ext}', out / sequence / f'{frame:04d}{ext}')
        else:
            collection('STANDINS').hide_render = True
            for key, node in output_nodes.items():
                node.mute = key.startswith('mattes/actor.')
            scene.render.filepath = str(out / 'rgb_clean' / f'{frame:04d}.png')
            bpy.ops.render.render(write_still=True)
            collection('STANDINS').hide_render = False
            for key, node in output_nodes.items():
                node.mute = not key.startswith('mattes/actor.')
            scene.render.filepath = str(out / 'blocking' / f'{frame:04d}.png')
            bpy.ops.render.render(write_still=True)
            if shot.get('contact_shadows'):
                for node in output_nodes.values():
                    node.mute = True
                properties = ('visible_camera', 'visible_diffuse', 'visible_glossy', 'visible_transmission', 'visible_volume_scatter')
                previous = [(member, {key: getattr(member, key) for key in properties if hasattr(member, key)})
                            for member in collection('STANDINS').objects]
                for member, values in previous:
                    for key in values:
                        setattr(member, key, False)
                scene.render.filepath = str(out / 'rgb_shadow' / f'{frame:04d}.png')
                bpy.ops.render.render(write_still=True)
                for member, values in previous:
                    for key, value in values.items():
                        setattr(member, key, value)
            if automatic_occlusion:
                # Extra proxy-only depth pass; room geometry is hidden in memory and restored.
                visibility = [(member, member.hide_render) for member in bpy.data.objects if member.type == 'MESH']
                standins = collection('STANDINS')
                for member, hidden in visibility:
                    if member.name not in standins.objects:
                        member.hide_render = True
                standins.hide_render = False
                for node in output_nodes.values():
                    node.mute = True
                depth_node = output_nodes['depth_raw']
                previous_path = depth_node.base_path
                depth_node.base_path = str(out / 'actor_depth_raw')
                depth_node.mute = False
                try:
                    scene.render.filepath = str(out / 'blocking_unoccluded' / f'{frame:04d}.png')
                    bpy.ops.render.render(write_still=True)
                finally:
                    depth_node.base_path = previous_path
                    for member, hidden in visibility:
                        member.hide_render = hidden
                    standins.hide_render = True
                from tools.locations.occlusion import render_mask
                evidence = render_mask(out / 'depth_raw' / f'{frame:04d}.exr',
                                       out / 'actor_depth_raw' / f'{frame:04d}.exr',
                                       out / 'mattes/foreground_geometry' / f'{frame:04d}.png',
                                       min(32, max(2, round(image['width']*.015))))
                occlusion_evidence.append({'frame': frame, **evidence})
        print(f'Frame {frame}/{rng["last"]} done', flush=True)
    (out / 'camera_track.json').write_text(json.dumps(track, indent=2) + '\n')
    for label, frame in [('first', expected[0]), ('last', expected[-1])]:
        shutil.copy2(out / 'rgb_clean' / f'{frame:04d}.png', out / f'{label}.png')
    ffmpeg = shutil.which('ffmpeg')
    if ffmpeg:
        subprocess.run([ffmpeg, '-y', '-v', 'error', '-framerate', str(rng['fps']), '-start_number', str(rng['first']),
                        '-i', str(out / 'rgb_clean/%04d.png'), '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p',
                        str(out / 'preview.mp4')], check=True)
    entries = []
    for path in sorted(out.rglob('*')):
        if path.is_file() and path != manifest_path and path.suffix != ".log":
            entries.append({'path': str(path.relative_to(out)), 'bytes': path.stat().st_size,
                            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    manifest = {'schema_version': 1, 'shot_id': shot['shot_id'], 'location': shot['location'],
                'blend_sha256': hashlib.sha256(Path(bpy.data.filepath).read_bytes()).hexdigest(),
                'blender_version': bpy.app.version_string, 'range': rng, 'image': image, 'depth': shot['depth'],
                'render': {'engine': scene.render.engine, 'device': 'CPU' if scene.cycles.device == 'CPU' else 'OPTIX', 'samples': args.samples,
                           'view_transform': scene.view_settings.view_transform, 'exposure': scene.view_settings.exposure},
                'actors': actors, 'floor_scope': 'Union of named struct and room floor meshes', 'created_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'files': entries}
    if automatic_occlusion:
        manifest['occlusion'] = {'method': 'blocking_depth_v1', 'proxy_body_approximation': True,
                                 'rendered_frame_checks': occlusion_evidence}
    if args.static_hold:
        manifest['render'].update(mode='static_frame_hold', unique_rendered_frames=1,
                                  note='Identical locked camera and static scene; native-rate hold, no moving frames resampled')
    if shot.get('prop_state'):
        manifest['prop_state'] = shot['prop_state']
        manifest['prop_state_evidence'] = state_evidence
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')
    print('Rendered manifest:', manifest_path, flush=True)


if __name__ == '__main__':
    main()
