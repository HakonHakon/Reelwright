"""Render a ten-second interior walkthrough from a saved set, with evaluated camera poses and clean reload evidence."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import camera, configure
from tools.locations.versions import assert_unapproved, digest, version_lock


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--frames', type=int, default=120)
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    folder = Path(bpy.data.filepath).parent
    assert_unapproved(folder)
    out = folder / 'previews/walkaround'
    if (folder / 'previews/walkaround.mp4').exists():
        raise RuntimeError('Walkaround already exists; inspect it instead of rerendering')
    missing = [image.filepath for image in bpy.data.images if image.source == 'FILE' and not image.packed_file
               and not Path(bpy.path.abspath(image.filepath)).is_file()]
    if missing:
        raise RuntimeError(f'Fresh reload has missing external images: {missing}')
    report = {'clean_reload': True, 'packed_images': [image.name for image in bpy.data.images if image.packed_file],
              'missing_images': missing, 'source_blend_sha256': digest(bpy.data.filepath), 'cameras': [],
              'object_count': len(bpy.data.objects), 'frame_count': args.frames, 'fps': 12,
              'source_blend_modified': False}
    with version_lock(folder):
        out.mkdir(parents=True, exist_ok=True)
        scene = bpy.context.scene
        configure(scene)
        scene.cycles.samples = 8
        scene.render.resolution_x, scene.render.resolution_y = 768, 432
        scene.render.fps = 12
        cam = camera('preview.walkaround', [0, -2.3, 1.55], [0, .5, 1.2], lens=18, sensor_fit='HORIZONTAL')
        scene.camera = cam
        for frame in range(1, args.frames + 1):
            theta = 2 * math.pi * (frame - 1) / args.frames
            cam.location = (1.8 * math.sin(theta), -.5 - 1.8 * math.cos(theta), 1.55)
            cam.rotation_euler = (Vector((0, .4, 1.25)) - cam.location).to_track_quat('-Z', 'Y').to_euler()
            scene.frame_set(frame)
            bpy.context.view_layer.update()
            report['cameras'].append({'frame': frame, 'matrix_world': [list(row) for row in cam.matrix_world]})
            scene.render.filepath = str(out / f'{frame:04d}.png')
            bpy.ops.render.render(write_still=True)
        ffmpeg = shutil.which('ffmpeg')
        if not ffmpeg:
            raise RuntimeError('ffmpeg is required for the walkthrough artifact')
        subprocess.run([ffmpeg, '-y', '-v', 'error', '-framerate', '12', '-i', str(out / '%04d.png'),
                        '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(folder / 'previews/walkaround.mp4')], check=True)
        if digest(bpy.data.filepath) != report['source_blend_sha256']:
            raise RuntimeError('The saved source set changed during preview rendering')
        (folder / 'reload_and_walkaround.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Clean reload and walkthrough complete', flush=True)


if __name__ == '__main__':
    main()
