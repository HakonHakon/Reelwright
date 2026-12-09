"""Render a matched clean/shadow-only pair from actual stand-ins at the locked camera's first pose."""
import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Matrix

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import camera, collection, configure
from tools.locations.versions import assert_unapproved, digest, verify


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shot', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index('--') + 1:])
    assert_unapproved(args.out)
    if not verify(Path(bpy.data.filepath).parent)['passed']:
        raise RuntimeError('Frozen source verification failed')
    args.out.mkdir(parents=True, exist_ok=True)
    if (args.out / 'render.json').exists():
        raise RuntimeError('Existing shadow renders retained')
    before = digest(bpy.data.filepath)
    shot = json.loads(args.shot.read_text())
    if shot['camera']['preset'] != 'locked':
        raise ValueError('A static contact shadow requires a locked camera')
    pose = json.loads((args.shot.parent / 'camera_track.json').read_text())[0]
    scene = bpy.context.scene
    configure(scene)
    scene.use_nodes = False
    scene.cycles.samples = 32
    scene.cycles.seed = 0
    scene.render.resolution_x, scene.render.resolution_y = shot['image']['width'], shot['image']['height']
    c = shot['camera']
    cam = camera('contact.camera', c['frames'][0]['position'], c['frames'][0]['target'], c['lens_mm'],
                 sensor_height=c['sensor_height_mm'], sensor_fit=c['sensor_fit'])
    cam.data.shift_x, cam.data.shift_y = c.get('shift', [0, 0])
    cam.matrix_world = Matrix(pose['matrix_world'])
    scene.camera = cam
    standins = collection('STANDINS')
    from tools.locations.blocking_geometry import activate
    activate(shot['marks'], bpy.data.objects, standins.objects)
    standins.hide_render = True
    scene.render.filepath = str(args.out / 'without_standins.png')
    bpy.ops.render.render(write_still=True)
    standins.hide_render = False
    for obj in standins.objects:
        for property in ['visible_camera', 'visible_diffuse', 'visible_glossy', 'visible_transmission', 'visible_volume_scatter']:
            if hasattr(obj, property):
                setattr(obj, property, False)
        obj.visible_shadow = True
    scene.render.filepath = str(args.out / 'shadow_only.png')
    bpy.ops.render.render(write_still=True)
    if before != digest(bpy.data.filepath):
        raise RuntimeError('Frozen source changed')
    (args.out / 'render.json').write_text(json.dumps({'source_unchanged': True, 'source_blend_sha256': before,
        'method': 'Same seed/camera/samples; actor stand-ins invisible except to shadow rays', 'samples': 32}, indent=2) + '\n')


if __name__ == '__main__':
    main()
