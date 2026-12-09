"""Render a top-down room/camera map after shot passes, without saving the source set."""
import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import collection, material
from tools.locations.versions import digest


def line(name, points, mat, radius=.025):
    curve = bpy.data.curves.new(name, 'CURVE')
    curve.dimensions = '3D'
    curve.bevel_depth = radius
    path = curve.splines.new('POLY')
    path.points.add(len(points) - 1)
    for point, xyz in zip(path.points, points):
        point.co = (*xyz, 1)
    obj = bpy.data.objects.new(name, curve)
    bpy.context.scene.collection.objects.link(obj)
    obj.data.materials.append(mat)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shot', type=Path, required=True)
    args, _ = parser.parse_known_args(sys.argv[sys.argv.index('--') + 1:])
    out = args.shot.parent
    shot = json.loads(args.shot.read_text())
    spec = json.loads((Path(bpy.data.filepath).parent / 'build_spec.json').read_text())
    before = digest(bpy.data.filepath)
    scene = bpy.context.scene
    scene.use_nodes = False
    collection('STANDINS').hide_render = True
    for obj in bpy.data.objects:
        if 'ceiling' in obj.name.lower():
            obj.hide_render = True
    marker = material('map.actor', (.06, .35, .12))
    camera_mat = material('map.camera', (.1, .2, .9))
    z = spec['playable_bounds']['max'][2] + .15
    for cid, name in shot['marks'].items():
        x, y, _ = spec['marks'][name]['position']
        bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=.12, depth=.025, location=(x, y, z))
        bpy.context.object.data.materials.append(marker)
        bpy.ops.object.text_add(location=(x + .14, y, z + .02))
        label = bpy.context.object
        label.data.body = cid
        label.data.size = .22
        label.data.materials.append(marker)
    frames = shot['camera']['frames']
    line('map.path', [(f['position'][0], f['position'][1], z) for f in frames], camera_mat)
    first = frames[0]
    start = Vector(first['position'][:2])
    direction = Vector(first['target'][:2]) - start
    direction.normalize()
    side = Vector((-direction.y, direction.x))
    a, b = start + direction * .65 + side * .3, start + direction * .65 - side * .3
    line('map.frustum', [(a.x, a.y, z), (*start, z), (b.x, b.y, z)], camera_mat)
    bounds = spec['playable_bounds']
    center = [(bounds['min'][i] + bounds['max'][i]) / 2 for i in range(2)]
    data = bpy.data.cameras.new('map.top')
    cam = bpy.data.objects.new('map.top', data)
    scene.collection.objects.link(cam)
    cam.location = (*center, z + 8)
    data.type = 'ORTHO'
    data.ortho_scale = max(bounds['max'][i] - bounds['min'][i] for i in range(2)) + 1
    scene.camera = cam
    scene.render.resolution_x = scene.render.resolution_y = 320
    scene.cycles.samples = 8
    scene.render.filepath = str(out / 'map.png')
    bpy.ops.render.render(write_still=True)
    if digest(bpy.data.filepath) != before:
        raise RuntimeError('Source set changed while rendering map')
    manifest_path = out / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    manifest['files'].append({'path': 'map.png', 'bytes': (out / 'map.png').stat().st_size,
                              'sha256': digest(out / 'map.png')})
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')


if __name__ == '__main__':
    main()
