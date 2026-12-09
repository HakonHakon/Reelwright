"""Fresh-load geometry plus every evaluated house walkthrough pose and room-light preset."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.review_set import fingerprint


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', type=Path, required=True)
    args = ap.parse_args(sys.argv[sys.argv.index('--')+1:])
    scene = bpy.context.scene
    scene.frame_set(1); bpy.context.view_layer.update()
    result = fingerprint()
    spec = json.loads((Path(bpy.data.filepath).parent / 'build_spec.json').read_text())
    track = []
    for item in spec['walkthroughs']:
        cam = bpy.data.objects[item['name']]
        for frame in item['frames']:
            scene.frame_set(frame['frame']); bpy.context.view_layer.update()
            track.append({'camera': cam.name, 'frame': frame['frame'], 'lens': cam.data.lens,
                          'matrix': [[round(x, 7) for x in row] for row in cam.matrix_world]})
    result['walkthrough_sha256'] = hashlib.sha256(json.dumps(track, sort_keys=True).encode()).hexdigest()
    result['walkthrough_frames'] = len(track)
    result['room_lights'] = {o.name: {'room': o.get('room'), 'day': o.get('day_energy'),
                                    'night': o.get('night_energy')}
                             for o in bpy.data.objects if o.type == 'LIGHT'}
    args.out.write_text(json.dumps(result, indent=2)+'\n')


if __name__ == '__main__': main()
