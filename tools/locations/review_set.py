"""Fresh-load scene fingerprint, complete prop-edit check and blocking previews for a production version."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import collection, configure
from tools.locations.versions import assert_unapproved, version_lock


def fingerprint():
    objects = []
    for obj in sorted(bpy.data.objects, key=lambda o: o.name):
        row = {'name': obj.name, 'type': obj.type, 'matrix': [[round(x, 7) for x in r] for r in obj.matrix_world],
               'parent': obj.parent.name if obj.parent else None,
               'collections': sorted(c.name for c in obj.users_collection)}
        if obj.type == 'MESH':
            row['vertices'] = [[round(x, 7) for x in v.co] for v in obj.data.vertices]
            row['materials'] = [m.name for m in obj.data.materials]
        elif obj.type == 'CAMERA':
            row['camera'] = {'type': obj.data.type, 'lens': obj.data.lens, 'sensor_fit': obj.data.sensor_fit,
                             'sensor_height': obj.data.sensor_height, 'sensor_width': obj.data.sensor_width}
        elif obj.type == 'LIGHT':
            row['light'] = {'type': obj.data.type, 'energy': obj.data.energy, 'color': list(obj.data.color)}
        objects.append(row)
    packed, missing = [], []
    for image in bpy.data.images:
        if image.source != 'FILE':
            continue
        if image.packed_file:
            packed.append(hashlib.sha256(image.packed_file.data).hexdigest())
        else:
            missing.append(image.filepath)
    scene = {'objects': objects, 'packed_image_hashes': sorted(packed)}
    return {'scene_sha256': hashlib.sha256(json.dumps(scene, sort_keys=True).encode()).hexdigest(),
            'packed_image_hashes': sorted(packed), 'unpacked_images': missing, 'objects': len(objects),
            'location_id': bpy.context.scene.get('location_id'), 'version': bpy.context.scene.get('location_version')}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--fingerprint-out', type=Path)
    ap.add_argument('--previews', action='store_true')
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    result = fingerprint()
    if result['unpacked_images']:
        raise RuntimeError('The production set depends on unpacked image files')
    if args.fingerprint_out:
        args.fingerprint_out.parent.mkdir(parents=True, exist_ok=True)
        args.fingerprint_out.write_text(json.dumps(result, indent=2) + '\n')
    if not args.previews:
        print(json.dumps(result), flush=True)
        return
    folder = Path(bpy.data.filepath).parent
    assert_unapproved(folder)
    with version_lock(folder):
        out = folder / 'previews/review'
        out.mkdir(parents=True, exist_ok=True)
        configure(bpy.context.scene)
        scene = bpy.context.scene
        scene.cycles.samples = 8
        spec = json.loads((folder / 'build_spec.json').read_text())
        scene.render.resolution_x, scene.render.resolution_y = 768, 432
        scene.camera = bpy.data.objects['SIDE_TEST']
        group = bpy.data.objects['prop.bench']
        bpy.context.view_layer.update()
        original = group.location.copy()
        before = {c.name: list(c.matrix_world.translation) for c in group.children}
        for label, offset in [('before', 0), ('after', .3)]:
            group.location.x = original.x + offset
            bpy.context.view_layer.update()
            scene.render.filepath = str(out / f'bench_group_{label}.png')
            bpy.ops.render.render(write_still=True)
        after = {c.name: list(c.matrix_world.translation) for c in group.children}
        moved = all(abs(after[name][0] - point[0] - .3) < 1e-5 for name, point in before.items())
        if not moved or len(before) != 5:
            raise RuntimeError('The complete five-part bench did not move together')
        group.location = original
        collection('STANDINS').hide_render = False
        scene.render.resolution_x, scene.render.resolution_y = 432, 768
        for cam in spec['cameras']:
            scene.camera = bpy.data.objects[cam['name']]
            scene.render.filepath = str(out / f'{cam["name"]}.blocking.png')
            bpy.ops.render.render(write_still=True)
        result.update(prop_edit={'passed': moved, 'members': list(before), 'translation_m': [.3, 0, 0]},
                      camera_count=len(spec['cameras']), source_blend_modified=False)
        (folder / 'production_review.json').write_text(json.dumps(result, indent=2) + '\n')
        print('Saved full prop and blocking review', flush=True)


if __name__ == '__main__':
    main()
