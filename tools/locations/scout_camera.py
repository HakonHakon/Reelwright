"""Render honest five-pose camera scouts to select sufficient visible background features before video generation."""
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector
from bpy_extras.object_utils import world_to_camera_view

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import camera, collection, configure
from tools.locations.camera_solver import solve, timing
from tools.locations import passes
from tools.locations.versions import verify


def main():
    version = Path(bpy.data.filepath).parent
    if not verify(version)['passed']:
        raise RuntimeError('Frozen source version has changed')
    spec = json.loads((version / 'build_spec.json').read_text())
    root = ROOT / 'studio_data/locations/_shots/demo/camera_scouts_v002'
    scene = bpy.context.scene
    configure(scene)
    scene.cycles.samples = 8
    scene.render.resolution_x, scene.render.resolution_y = 432, 768
    frame_range = timing('wan', 3)
    report = []
    candidates = [(24, 1.5, .12, 0), (24, 1.5, .12, 10), (24, 1.5, .12, -10),
                  (28, 1.5, .14, 0), (24, 1.8, .14, 0), (18, 1.15, .07, 0)]
    for number, (lens, framing, shift, angle) in enumerate(candidates):
        folder = root / f'scout_{number:02d}'
        if (folder / 'scout.json').exists():
            print('Existing scout retained:', folder, flush=True)
            continue
        request = {'subject': ['mark.maryam.stand'], 'axis': list(spec['marks']), 'side': 'right_of_axis',
                   'size': 'MS', 'framing_height_m': framing, 'lens_mm': lens, 'shift': [shift, 0],
                   'azimuth_deg': angle, 'preset': 'push_in', 'distance_m': .25, 'name': f'cam.scout.{number}'}
        cam = solve(spec, request, frame_range, {'width': 432, 'height': 768})
        folder.mkdir(parents=True, exist_ok=True)
        for sub in ['rgb_clean', 'blocking']:
            (folder / sub).mkdir(exist_ok=True)
        obj = camera(cam['name'], cam['frames'][0]['position'], cam['frames'][0]['target'], cam['lens_mm'],
                     sensor_height=cam['sensor_height_mm'])
        obj.data.shift_x, obj.data.shift_y = cam['shift']
        scene.camera = obj
        actors = {actor: bpy.data.objects[f'standin.{actor}.head'].pass_index for actor in ['hakon', 'maryam']}
        outputs = passes.configure(folder, {'near_m': .1, 'far_m': 15, 'polarity': 'near_white'}, actors)
        track = []
        errors = []
        for index in [0, 12, 24, 36, 48]:
            pose = cam['frames'][index]
            scene.frame_set(pose['frame'])
            obj.location = pose['position']
            obj.rotation_euler = (Vector(pose['target']) - obj.location).to_track_quat('-Z', 'Y').to_euler()
            bpy.context.view_layer.update()
            # Verify the shift-aware metric formula against Blender itself, not just its own inverse.
            eye = Vector(spec['marks']['mark.maryam.stand']['position']) + Vector((0, 0, 1.57))
            p = obj.matrix_world.inverted() @ eye
            actual = world_to_camera_view(scene, obj, eye)
            focal = 768 * lens / cam['sensor_height_mm']
            predicted = [216 - shift * 768 + focal * p.x / -p.z, 384 - focal * p.y / -p.z]
            errors.append(abs(predicted[0] - actual.x * 432) + abs(predicted[1] - (1 - actual.y) * 768))
            track.append({'frame': pose['frame'], 'matrix_world': [list(r) for r in obj.matrix_world],
                          'lens_mm': lens, 'shift': cam['shift']})
            collection('STANDINS').hide_render = True
            for key, node in outputs.items():
                node.mute = key.startswith('mattes/actor.')
            scene.render.filepath = str(folder / 'rgb_clean' / f'{pose["frame"]:04d}.png')
            bpy.ops.render.render(write_still=True)
            collection('STANDINS').hide_render = False
            for key, node in outputs.items():
                node.mute = not key.startswith('mattes/actor.')
            scene.render.filepath = str(folder / 'blocking' / f'{pose["frame"]:04d}.png')
            bpy.ops.render.render(write_still=True)
        if max(errors) > .01:
            raise RuntimeError(f'Shifted camera intrinsics disagree with Blender: {errors}')
        shot = {'shot_id': f'scout_{number:02d}', 'camera': cam, 'image': {'width': 432, 'height': 768}, 'range': frame_range,
                'location': {'id': spec['id'], 'version': 'v002'}}
        (folder / 'shot.json').write_text(json.dumps(shot, indent=2) + '\n')
        (folder / 'camera_track.json').write_text(json.dumps(track, indent=2) + '\n')
        result = {'kind': 'five_pose_scout_not_complete_native_shot', 'request': request,
                  'sampled_frames': [1, 13, 25, 37, 49], 'intrinsic_projection_error_px_max': max(errors)}
        (folder / 'scout.json').write_text(json.dumps(result, indent=2) + '\n')
        report.append(result)
        print('Completed geometry-only scout', number, flush=True)
    (root / 'scouts.json').write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
