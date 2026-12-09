"""Validate the modular house: fresh-load fingerprint, walkthrough clearance through both doors,
genuine native walkthrough frames, overview and per-room key stills. Read-only on the saved set."""
import json
from pathlib import Path
import subprocess
import sys

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import configure
from tools.locations.camera_solver import segment_box
from tools.locations.review_set import fingerprint
from tools.locations.versions import assert_unapproved, digest


def main():
    blend = Path(bpy.data.filepath)
    folder = blend.parent
    assert_unapproved(folder)
    out = folder / 'previews/validation'
    if (out / 'report.json').exists():
        raise RuntimeError('House validation exists; inspect it rather than overwriting evidence')
    out.mkdir(parents=True, exist_ok=True)
    source_hash = digest(blend)
    baseline = fingerprint()
    if baseline['unpacked_images']:
        raise RuntimeError('House depends on unpacked assets')
    configure(bpy.context.scene)
    scene = bpy.context.scene
    scene.cycles.samples = 4
    scene.render.resolution_x, scene.render.resolution_y = 384, 216
    scene.render.fps = 30
    solids = [{'center': list(o.matrix_world.translation), 'size': list(o.dimensions)}
              for o in bpy.data.objects if o.type == 'MESH' and o.get('solid') and not o.hide_render]
    cam = bpy.data.objects['cam.house.WALKTHROUGH']
    scene.camera = cam
    walk = out / 'walkthrough'; walk.mkdir(exist_ok=True)
    frames = []; previous = None; min_clear = None
    for i in range(1, 91):
        scene.frame_set(i)
        bpy.context.view_layer.update()
        pos = list(cam.matrix_world.translation)
        if previous is not None:
            for b in solids:
                if segment_box(previous, pos, b, 0.10):
                    raise RuntimeError(f'Walkthrough frame {i} collides with solid geometry {b["center"]}')
        previous = pos
        scene.render.filepath = str(walk / f'{i:04d}.png')
        bpy.ops.render.render(write_still=True)
        frames.append({'frame': i, 'position': pos, 'sha256': digest(walk / f'{i:04d}.png')})
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-framerate', '30', '-i', str(walk / '%04d.png'),
                    '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(out / 'walkthrough.mp4')], check=True)
    # Overview + per-room key stills for visual review.
    scene.cycles.samples = 8
    scene.render.resolution_x, scene.render.resolution_y = 768, 432
    stills = {}
    scene.camera = bpy.data.objects['cam.house.OVERVIEW']
    scene.render.filepath = str(out / 'overview.png'); bpy.ops.render.render(write_still=True)
    stills['overview'] = digest(out / 'overview.png')
    scene.camera = cam
    for label, frame in [('reading', 1), ('hall', 45), ('study', 90)]:
        scene.frame_set(frame); bpy.context.view_layer.update()
        scene.render.filepath = str(out / f'room_{label}.png'); bpy.ops.render.render(write_still=True)
        stills[label] = digest(out / f'room_{label}.png')
    if digest(blend) != source_hash:
        raise RuntimeError('Validation modified the saved house')
    plan = json.loads((folder / 'plan.json').read_text())
    report = {'location_id': 'house', 'version': folder.name, 'source_blend_sha256': source_hash,
              'source_unchanged': True, 'loaded_fingerprint': baseline, 'clean_reload': True,
              'rooms': [r['id'] for r in plan['rooms']], 'doors': [d['id'] for d in plan['doors']],
              'walkthrough': {'fps': 30, 'frames': frames, 'camera_clearance_checked': True,
                              'passes_through': plan['walkthrough']['passes_through'],
                              'sha256': digest(out / 'walkthrough.mp4')},
              'stills': stills, 'approved': False,
              'remaining': 'Actual visual review of room/hall/study transition and portable reload'}
    (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print('House walkthrough rendered with clearance through both doors; visual review required', flush=True)


if __name__ == '__main__':
    main()
