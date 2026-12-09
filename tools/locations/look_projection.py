"""Apply a camera look only to surfaces visible at its source view, with metric-depth disocclusion fallback.

This modifies the loaded scene in memory only. It never writes an approved .blend or paints unseen geometry.
"""
import json
from pathlib import Path

import bpy
from mathutils import Matrix

from .versions import digest, verify


def apply_look(path, preview=False):
    path = Path(path).resolve()
    look = json.loads(path.read_text())
    folder = path.parent
    if not preview and (not look.get('approved') or not (folder / 'approval.json').exists() or not verify(folder)['passed']):
        raise ValueError('Only an approved, unchanged camera look can be used in production')
    for item in look['files']:
        asset = (folder / item['path']).resolve()
        if not asset.is_relative_to(folder) or not asset.is_file() or digest(asset) != item['sha256']:
            raise ValueError('Camera look input is missing, unsafe or changed')
    scene = bpy.context.scene
    if look['location'] != {'id': scene.get('location_id'), 'version': scene.get('location_version')}:
        raise ValueError('Look belongs to another location/version')
    if digest(bpy.data.filepath) != look['source_blend_sha256']:
        raise ValueError('Look geometry hash differs from the loaded set')
    data = bpy.data.cameras.new('look.reference_camera')
    reference = bpy.data.objects.new('look.reference_camera', data)
    scene.collection.objects.link(reference)
    reference.matrix_world = Matrix(look['reference_camera']['matrix_world'])
    reference.hide_render = True
    width, height = look['image']['width'], look['image']['height']
    focal = height * look['reference_camera']['lens_mm'] / look['sensor_height_mm']
    shift_x, shift_y = look['reference_camera'].get('shift', [0, 0])
    cx, cy = width / 2 - shift_x * height, height / 2 + shift_y * height
    painted = bpy.data.images.load(str(folder / look['painted_image']), check_existing=True)
    depth = bpy.data.images.load(str(folder / look['reference_depth']), check_existing=True)
    depth.colorspace_settings.name = 'Non-Color'
    count = 0
    for obj in list(bpy.data.objects):
        if obj.type != 'MESH' or any(coll.name in ('STANDINS', 'REF') for coll in obj.users_collection):
            continue
        for slot in obj.material_slots:
            material = slot.material.copy()
            slot.material = material
            material.use_nodes = True
            nodes, links = material.node_tree.nodes, material.node_tree.links
            output = next(n for n in nodes if n.type == 'OUTPUT_MATERIAL' and n.is_active_output)
            if not output.inputs['Surface'].links:
                raise ValueError('Source material has no surface')
            original = output.inputs['Surface'].links[0].from_socket
            coordinates = nodes.new('ShaderNodeTexCoord')
            coordinates.object = reference
            separate = nodes.new('ShaderNodeSeparateXYZ')
            links.new(coordinates.outputs['Object'], separate.inputs[0])
            def math_node(operation, first, second=None):
                node = nodes.new('ShaderNodeMath')
                node.operation = operation
                for index, value in enumerate([first, second]):
                    if value is None:
                        continue
                    if isinstance(value, (float, int)):
                        node.inputs[index].default_value = value
                    else:
                        links.new(value, node.inputs[index])
                return node.outputs[0]
            z = math_node('MULTIPLY', separate.outputs['Z'], -1.)
            u = math_node('ADD', math_node('MULTIPLY', math_node('DIVIDE', separate.outputs['X'], z), focal / width), cx / width)
            v = math_node('ADD', math_node('MULTIPLY', math_node('DIVIDE', separate.outputs['Y'], z), focal / height), 1 - cy / height)
            uv = nodes.new('ShaderNodeCombineXYZ')
            links.new(u, uv.inputs[0])
            links.new(v, uv.inputs[1])
            photo = nodes.new('ShaderNodeTexImage')
            photo.image = painted
            photo.extension = 'CLIP'
            links.new(uv.outputs[0], photo.inputs['Vector'])
            source_depth = nodes.new('ShaderNodeTexImage')
            source_depth.image = depth
            source_depth.extension = 'CLIP'
            source_depth.interpolation = 'Closest'
            links.new(uv.outputs[0], source_depth.inputs['Vector'])
            split_depth = nodes.new('ShaderNodeSeparateColor')
            links.new(source_depth.outputs['Color'], split_depth.inputs[0])
            difference = math_node('ABSOLUTE', math_node('SUBTRACT', z, split_depth.outputs[0]))
            mask = math_node('LESS_THAN', difference, look['depth_visibility_tolerance_m'])
            for test in [math_node('GREATER_THAN', u, 0.), math_node('LESS_THAN', u, 1.),
                         math_node('GREATER_THAN', v, 0.), math_node('LESS_THAN', v, 1.), math_node('GREATER_THAN', z, .05)]:
                mask = math_node('MULTIPLY', mask, test)
            emission = nodes.new('ShaderNodeEmission')
            links.new(photo.outputs['Color'], emission.inputs['Color'])
            mix = nodes.new('ShaderNodeMixShader')
            links.new(mask, mix.inputs[0])
            links.new(original, mix.inputs[1])
            links.new(emission.outputs[0], mix.inputs[2])
            links.new(mix.outputs[0], output.inputs['Surface'])
            count += 1
    return {'key': look['key'], 'mesh_material_slots': count, 'projection': 'per-surface depth-tested source camera',
            'unseen_surfaces': 'original material fallback', 'approved': look['approved'], 'preview': preview,
            'look_sha256': digest(path), 'painted_sha256': digest(folder / look['painted_image'])}
