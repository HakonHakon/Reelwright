"""Render endpoint depth with the actual blocking geometry visible, outside the frozen set."""
import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Matrix

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import camera, collection, configure
from tools.locations import passes
from tools.locations.versions import assert_unapproved, digest, verify


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--native', action='store_true')
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:])
    if not verify(Path(bpy.data.filepath).parent)['passed']:
        raise RuntimeError('Frozen source verification failed')
    assert_unapproved(args.out.resolve())
    args.out.mkdir(parents=True, exist_ok=True)
    if (args.out / 'guides.json').exists():
        raise RuntimeError('Guides already exist; retain evidence')
    before = digest(bpy.data.filepath)
    shot = json.loads(args.shot.read_text())
    track = json.loads((args.shot.parent / 'camera_track.json').read_text())
    scene = bpy.context.scene
    configure(scene)
    scene.cycles.samples = 8
    scene.render.resolution_x = shot['image']['width']
    scene.render.resolution_y = shot['image']['height']
    c = shot['camera']
    cam = camera('blocking.control', c['frames'][0]['position'], c['frames'][0]['target'], c['lens_mm'],
                 sensor_height=c['sensor_height_mm'], sensor_fit=c['sensor_fit'])
    cam.data.shift_x, cam.data.shift_y = c.get('shift', [0, 0])
    scene.camera = cam
    from tools.locations.blocking_geometry import activate
    activate(shot['marks'], bpy.data.objects, collection('STANDINS').objects)
    collection('STANDINS').hide_render = False
    nodes = passes.configure(args.out, shot['depth'], {})
    for key, node in nodes.items():
        node.mute = key != 'depth_raw'
    poses = track if args.native else [track[0], track[-1]]
    for pose in poses:
        scene.frame_set(pose['frame'])
        cam.matrix_world = Matrix(pose['matrix_world'])
        cam.data.lens = pose['lens_mm']
        scene.render.filepath = str(args.out / f'{pose["frame"]:04d}.png')
        bpy.ops.render.render(write_still=True)
    if digest(bpy.data.filepath) != before:
        raise RuntimeError('Frozen source changed')
    (args.out / 'guides.json').write_text(json.dumps({'source_blend_sha256': before,
        'frames': [p['frame'] for p in poses], 'source_unchanged': True,
        'method': 'Actual evaluated cameras and visible 3D actor stand-ins; metric axial depth'}, indent=2) + '\n')


if __name__ == '__main__':
    main()
