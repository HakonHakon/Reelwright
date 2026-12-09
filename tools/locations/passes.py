"""Blender compositor pass setup. Raw depth stays in metres; model depth uses shot-wide bounds."""
from pathlib import Path

import bpy


def configure(out, depth, actors):
    near, far = float(depth['near_m']), float(depth['far_m'])
    if not 0 <= near < far:
        raise ValueError('Depth requires 0 <= near < far')
    if depth['polarity'] not in ('near_white', 'near_black'):
        raise ValueError('Unknown depth polarity')
    scene = bpy.context.scene
    from tools.locations.pass_semantics import floor_indices
    floor_indices(bpy.data.objects)
    scene.use_nodes = True
    layer = scene.view_layers[0]
    layer.use_pass_z = layer.use_pass_object_index = layer.use_pass_normal = True
    nodes, links = scene.node_tree.nodes, scene.node_tree.links
    nodes.clear()
    render = nodes.new('CompositorNodeRLayers')
    composite = nodes.new('CompositorNodeComposite')
    links.new(render.outputs['Image'], composite.inputs[0])

    def file_output(folder, output, file_format='PNG', bits='16', color='BW'):
        path = Path(out) / folder
        path.mkdir(parents=True, exist_ok=True)
        node = nodes.new('CompositorNodeOutputFile')
        node.base_path = str(path)
        node.file_slots[0].path = ''
        node.format.file_format = file_format
        node.format.color_depth = bits
        node.format.color_mode = color
        if file_format == 'OPEN_EXR':
            node.format.exr_codec = 'ZIP'
        # Data passes must not inherit the RGB display transform.
        node.save_as_render = False
        links.new(output, node.inputs[0])
        return node

    outputs = {}
    outputs['depth_raw'] = file_output('depth_raw', render.outputs['Depth'], 'OPEN_EXR', '32', 'RGB')
    mapped = nodes.new('CompositorNodeMapRange')
    mapped.inputs['From Min'].default_value = near
    mapped.inputs['From Max'].default_value = far
    mapped.inputs['To Min'].default_value = 1 if depth['polarity'] == 'near_white' else 0
    mapped.inputs['To Max'].default_value = 0 if depth['polarity'] == 'near_white' else 1
    mapped.use_clamp = True
    links.new(render.outputs['Depth'], mapped.inputs['Value'])
    outputs['depth_model'] = file_output('depth_model', mapped.outputs[0])
    normal = nodes.new('CompositorNodeMixRGB')
    normal.blend_type = 'MULTIPLY'
    normal.inputs[0].default_value = 1
    normal.inputs[2].default_value = (.5, .5, .5, 1)
    links.new(render.outputs['Normal'], normal.inputs[1])
    offset = nodes.new('CompositorNodeMixRGB')
    offset.blend_type = 'ADD'
    offset.inputs[0].default_value = 1
    offset.inputs[2].default_value = (.5, .5, .5, 1)
    links.new(normal.outputs[0], offset.inputs[1])
    outputs['normals'] = file_output('normals', offset.outputs[0], color='RGB')
    masks = {'floor': 1, **{f'actor.{name}': index for name, index in actors.items()}}
    for obj in bpy.data.objects:
        if obj.name.startswith('occ.'):
            masks[obj.name] = obj.pass_index
    for name, index in masks.items():
        node = nodes.new('CompositorNodeIDMask')
        node.index = index
        node.use_antialiasing = True
        links.new(render.outputs['IndexOB'], node.inputs[0])
        outputs[f'mattes/{name}'] = file_output(f'mattes/{name}', node.outputs[0])
    return outputs
