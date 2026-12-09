"""Fresh-load prop/light variant checks and a genuine native-frame geometry walkthrough for a draft set."""
import json
from pathlib import Path
import subprocess
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import camera, collection, configure
from tools.locations.camera_solver import segment_box
from tools.locations.lighting import apply_preset
from tools.locations.prop_states import apply_in_blender, geometry_for_state
from tools.locations.review_set import fingerprint
from tools.locations.versions import assert_unapproved, digest


def main():
    blend = Path(bpy.data.filepath)
    folder = blend.parent
    assert_unapproved(folder)
    out = folder / 'previews/validation'
    if (out / 'report.json').exists():
        raise RuntimeError('Room review exists; inspect it rather than overwriting evidence')
    out.mkdir(parents=True, exist_ok=True)
    spec = json.loads((folder / 'build_spec.json').read_text())
    source_hash = digest(blend)
    baseline = fingerprint()
    if baseline['unpacked_images']:
        raise RuntimeError('Draft set depends on unpacked assets')
    rows = []
    for state in spec.get('prop_states', {'default': {}}):
        for light in (('day', 'night') if state == 'default' else ('day',)):
            bpy.ops.wm.open_mainfile(filepath=str(blend))
            configure(bpy.context.scene)
            apply_preset(light)
            changed = apply_in_blender(spec, state)
            expected = {o['name']: o for o in geometry_for_state(spec, state)['objects']}
            checks = []
            for group in changed:
                for name, point in group['members'].items():
                    obj = bpy.data.objects[name]
                    if name not in expected:
                        checks.append(bool(obj.hide_render))
                    else:
                        checks.append(not obj.hide_render and all(abs(point[i]-expected[name]['center'][i]) < 1e-5 for i in range(3)))
            if not all(checks):
                raise RuntimeError('Rendered prop state disagrees with camera solver geometry')
            scene = bpy.context.scene
            scene.camera = bpy.data.objects['REF_MATCH']
            scene.render.resolution_x, scene.render.resolution_y = 768, 432
            scene.cycles.samples = 8
            image = out / f'{state}_{light}.png'
            scene.render.filepath = str(image)
            bpy.ops.render.render(write_still=True)
            rows.append({'state': state, 'light': light, 'geometry_matches_solver': True,
                         'groups': changed, 'image': image.name, 'sha256': digest(image)})
    bpy.ops.wm.open_mainfile(filepath=str(blend))
    if fingerprint()['scene_sha256'] != baseline['scene_sha256']:
        raise RuntimeError('Fresh reload changed saved scene geometry')
    configure(bpy.context.scene)
    collection('STANDINS').hide_render = True
    scene = bpy.context.scene
    scene.render.resolution_x, scene.render.resolution_y = 384, 216
    scene.cycles.samples = 4
    scene.render.fps = 30
    walk = out / 'walkthrough'
    walk.mkdir(exist_ok=True)
    cam = camera('review.walkthrough', [0, -3.4, 1.4], [0, 1, 1.2], 24, sensor_fit='HORIZONTAL')
    scene.camera = cam
    previous = None
    frames = []
    for index in range(120):
        t = index / 119
        ease = t*t*(3-2*t)
        position = Vector([.2*ease, -3.4 + 4.7*ease, 1.4+.15*ease])
        target = Vector([-.7*(1-ease), 1.2-2.7*ease, 1.2])
        if previous is not None and any(segment_box(list(previous), list(position), obj, .12)
                for obj in geometry_for_state(spec)['objects'] if obj.get('solid', True)):
            raise RuntimeError('Walkthrough camera collides with geometry')
        previous = position
        cam.location = position
        cam.rotation_euler = (target-position).to_track_quat('-Z', 'Y').to_euler()
        scene.frame_set(index+1)
        scene.render.filepath = str(walk / f'{index+1:04d}.png')
        bpy.ops.render.render(write_still=True)
        frames.append({'frame': index+1, 'position': list(position), 'target': list(target),
                       'sha256': digest(walk / f'{index+1:04d}.png')})
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-framerate', '30', '-i', str(walk / '%04d.png'),
                    '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(out / 'walkthrough.mp4')], check=True)
    if digest(blend) != source_hash:
        raise RuntimeError('Review modified the saved set')
    report = {'location_id': spec['id'], 'source_blend_sha256': source_hash, 'source_unchanged': True,
              'loaded_fingerprint': baseline, 'clean_reload': True, 'variants': rows,
              'all_state_geometry_matches': all(r['geometry_matches_solver'] for r in rows),
              'walkthrough': {'fps': 30, 'frames': frames, 'camera_clearance_checked': True,
                              'sha256': digest(out / 'walkthrough.mp4'),
                              'note': '120 genuine native geometry frames, not a video-model output or actor-axis dialogue shot'},
              'approved': False, 'remaining': 'Actual visual review, portable rebuild and final version approval'}
    (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Room review rendering complete; visual/rebuild approval still required', flush=True)


if __name__ == '__main__':
    main()
