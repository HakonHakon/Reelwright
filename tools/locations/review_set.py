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
from tools.locations.mesh_fingerprint import canonical_faces


def serial(value):
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return round(value, 7)
    return [serial(x) for x in value]


def material_state(material):
    row = {'name':material.name, 'diffuse':serial(material.diffuse_color), 'nodes':[], 'links':[]}
    if not material.use_nodes:
        return row
    for node in sorted(material.node_tree.nodes, key=lambda n:n.name):
        item = {'name':node.name, 'type':node.bl_idname,
                'inputs':{str(i)+':'+socket.name:serial(socket.default_value)
                          for i,socket in enumerate(node.inputs) if hasattr(socket,'default_value')
                          and not hasattr(socket.default_value,'bl_rna')}}
        for key in ('operation','blend_type','interpolation','projection','extension'):
            if hasattr(node,key):item[key]=getattr(node,key)
        if getattr(node,'color_ramp',None):
            item['ramp']=[{'position':serial(e.position),'color':serial(e.color)} for e in node.color_ramp.elements]
            item['ramp_interpolation']=node.color_ramp.interpolation
        image=getattr(node,'image',None)
        if image is not None:
            item['image']={'packed_sha256':hashlib.sha256(image.packed_file.data).hexdigest() if image.packed_file else None,
                           'colorspace':image.colorspace_settings.name}
        row['nodes'].append(item)
    row['links']=sorted((link.from_node.name,link.from_socket.identifier,link.to_node.name,link.to_socket.identifier)
                        for link in material.node_tree.links)
    return row


def fingerprint(details_out=None):
    objects = []
    for obj in sorted(bpy.data.objects, key=lambda o: o.name):
        row = {'name': obj.name, 'type': obj.type, 'matrix': [[round(x, 7) for x in r] for r in obj.matrix_world],
               'parent': obj.parent.name if obj.parent else None,
               'collections': sorted(c.name for c in obj.users_collection),
               'pass_index':obj.pass_index,'hide_render':obj.hide_render,
               'properties':{key:serial(obj[key]) for key in
                   ('actor','pose','eye_height_m','facing_deg','standin_prefix','room','solid','prop_group',
                    'day_energy','night_energy','day_color','night_color') if key in obj}}
        if obj.type == 'MESH':
            row['vertices'] = [[round(x, 7) for x in v.co] for v in obj.data.vertices]
            row['materials'] = [m.name for m in obj.data.materials]
            row['polygons'] = canonical_faces((p.vertices,p.material_index,p.use_smooth) for p in obj.data.polygons)
            row['modifiers'] = [{'name':m.name,'type':m.type,'render':m.show_render,
                 **{k:serial(getattr(m,k)) for k in ('width','segments','levels','render_levels') if hasattr(m,k)}}
                for m in obj.modifiers]
        elif obj.type == 'CAMERA':
            row['camera'] = {'type': obj.data.type, 'lens': obj.data.lens, 'sensor_fit': obj.data.sensor_fit,
                             'sensor_height': obj.data.sensor_height, 'sensor_width': obj.data.sensor_width,
                             'shift_x':obj.data.shift_x,'shift_y':obj.data.shift_y,
                             'clip_start':obj.data.clip_start,'clip_end':obj.data.clip_end}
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
    source=bpy.context.scene
    scene = {'objects': objects, 'packed_image_hashes': sorted(packed),
             'materials':[material_state(m) for m in sorted(bpy.data.materials,key=lambda m:m.name)],
             'color_management':{'transform':source.view_settings.view_transform,'look':source.view_settings.look,
                                 'exposure':source.view_settings.exposure,'gamma':source.view_settings.gamma},
             'world_strength':source.world.node_tree.nodes['Background'].inputs['Strength'].default_value}

    if details_out:
        Path(details_out).write_text(json.dumps(scene,indent=2)+'\n')
    return {'fingerprint_schema':3,'scene_sha256': hashlib.sha256(json.dumps(scene, sort_keys=True).encode()).hexdigest(),
            'packed_image_hashes': sorted(packed), 'unpacked_images': missing, 'objects': len(objects),
            'location_id': bpy.context.scene.get('location_id'), 'version': bpy.context.scene.get('location_version')}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--fingerprint-out', type=Path)
    ap.add_argument('--previews', action='store_true')
    ap.add_argument('--details-out',type=Path)
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    result = fingerprint(args.details_out)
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
