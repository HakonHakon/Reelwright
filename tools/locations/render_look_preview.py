"""Render an unapproved look candidate at five actual camera poses without changing the source set."""
import argparse
import json
from pathlib import Path
import sys
import subprocess

import bpy
from mathutils import Matrix

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import camera, configure
from tools.locations.look_projection import apply_look
from tools.locations.versions import digest


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--look', type=Path, required=True)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--native', action='store_true', help='Render every evaluated native camera pose, no resampling')
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:])
    look_path = args.look.resolve()
    out = look_path.parent / ('native_preview' if args.native else 'motion_preview')
    if (out / 'report.json').exists():
        raise RuntimeError('Preview exists; inspect it rather than overwriting evidence')
    out.mkdir(exist_ok=True)
    before = digest(bpy.data.filepath)
    scene = bpy.context.scene
    configure(scene)
    scene.cycles.samples = 16
    report = apply_look(look_path, preview=True)
    shot = json.loads(args.shot.read_text())
    track = json.loads((args.shot.parent / 'camera_track.json').read_text())
    cam_spec = shot['camera']
    cam = camera('look.preview', cam_spec['frames'][0]['position'], cam_spec['frames'][0]['target'], cam_spec['lens_mm'],
                 sensor_height=cam_spec['sensor_height_mm'])
    cam.data.shift_x, cam.data.shift_y = cam_spec.get('shift', [0, 0])
    scene.camera = cam
    scene.render.resolution_x, scene.render.resolution_y = shot['image']['width'], shot['image']['height']
    poses = list(range(len(track))) if args.native else [0, len(track) // 4, len(track) // 2, 3 * len(track) // 4, len(track) - 1]
    for index in poses:
        pose = track[index]
        cam.matrix_world = Matrix(pose['matrix_world'])
        cam.data.lens = pose['lens_mm']
        scene.frame_set(pose['frame'])
        scene.render.filepath = str(out / f'{pose["frame"]:04d}.png')
        bpy.ops.render.render(write_still=True)
    if args.native:
        subprocess.run(['ffmpeg', '-y', '-v', 'error', '-framerate', str(shot['range']['fps']),
                        '-start_number', str(track[0]['frame']), '-i', str(out / '%04d.png'),
                        '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(out / 'preview.mp4')], check=True)
    report.update(frames=[track[i]['frame'] for i in poses], source_blend_unchanged=digest(bpy.data.filepath) == before,
                  color_management={'view_transform': scene.view_settings.view_transform, 'exposure': scene.view_settings.exposure},
                  fps=shot['range']['fps'] if args.native else None,
                  note='Complete native camera preview; approval still required' if args.native else
                       'Five-pose geometry preview, not a complete video sequence or approval')
    (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Rendered depth-tested camera look preview', flush=True)


if __name__ == '__main__':
    main()
