"""Render the identical saved test cameras for an imported reconstruction and demonstrate baseline prop editing."""
import argparse
import json
from pathlib import Path
import sys

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import configure


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--spec', type=Path, required=True)
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:])
    spec = json.loads(args.spec.read_text())
    root = args.spec.resolve().parent
    scene = bpy.context.scene
    configure(scene)
    scene.render.resolution_x, scene.render.resolution_y = 768, 432
    scene.cycles.samples = 16
    edit = root / 'routes/assembled_edit'
    edit.mkdir(parents=True, exist_ok=True)
    scene.camera = bpy.data.objects['SIDE_TEST']
    bench = bpy.data.objects['prop.bench.near']
    before = list(bench.location)
    for name, offset in [('before', 0), ('after', .3)]:
        bench.location.x = before[0] + offset
        scene.render.filepath = str(edit / f'{name}.png')
        bpy.ops.render.render(write_still=True)
    bench.location = before
    (edit / 'result.json').write_text(json.dumps({'object': bench.name, 'before': before,
                                                  'after': [before[0] + .3, *before[1:]],
                                                  'source_blend_modified': False}, indent=2) + '\n')
    for name in ['SET_STRUCTURE', 'SET_PROPS', 'SET_BACKGROUND', 'SET_LIGHTS', 'STANDINS', 'REF']:
        bpy.data.collections[name].hide_render = True
    route = root / 'routes/moge_single'
    bpy.ops.wm.ply_import(filepath=str(route / 'mesh.ply'))
    obj = bpy.context.object
    obj.name = 'world.moge_single'
    # Import must not inherit the source room's hidden collection.
    for coll in list(obj.users_collection):
        coll.objects.unlink(obj)
    scene.collection.objects.link(obj)
    mat = bpy.data.materials.new('moge.source_colors')
    mat.use_nodes = True
    nodes, links = mat.node_tree.nodes, mat.node_tree.links
    nodes.clear()
    color = nodes.new('ShaderNodeVertexColor')
    color.layer_name = obj.data.color_attributes[0].name
    emission = nodes.new('ShaderNodeEmission')
    links.new(color.outputs['Color'], emission.inputs['Color'])
    transparent = nodes.new('ShaderNodeBsdfTransparent')
    geometry = nodes.new('ShaderNodeNewGeometry')
    mix = nodes.new('ShaderNodeMixShader')
    links.new(geometry.outputs['Backfacing'], mix.inputs[0])
    links.new(emission.outputs[0], mix.inputs[1])
    links.new(transparent.outputs[0], mix.inputs[2])
    output = nodes.new('ShaderNodeOutputMaterial')
    links.new(mix.outputs[0], output.inputs[0])
    obj.data.materials.append(mat)
    scene.render.film_transparent = True
    scene.render.image_settings.color_mode = 'RGBA'
    report = {'cameras': [], 'mesh': str(route / 'mesh.ply'), 'color_attribute': color.layer_name,
              'source_blend_modified': False, 'backface_policy': 'transparent; unseen surfaces are not invented'}
    for name in ['REF_MATCH', 'SIDE_TEST', 'REVERSE_TEST']:
        scene.camera = bpy.data.objects[name]
        scene.render.filepath = str(route / f'{name}.png')
        bpy.ops.render.render(write_still=True)
        report['cameras'].append({'name': name, 'matrix_world': [list(r) for r in scene.camera.matrix_world],
                                   'lens_mm': scene.camera.data.lens, 'size': [768, 432]})
    (route / 'previews.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Saved identical-camera route renders and real prop edit proof', flush=True)


if __name__ == '__main__':
    main()
