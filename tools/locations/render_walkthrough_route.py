"""Align the actual multi-view mesh to the assumed source camera and render identical route cameras."""
import json
from pathlib import Path
import sys

import bpy
from mathutils import Matrix
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / '.runtime/locations/pycolmap'))
# Blender's bundled interpreter cannot load CPython 3.14 COLMAP. Alignment is prepared separately.
from tools.locations.build_location import configure
from tools.locations.versions import digest


def main():
    route = ROOT / 'studio_data/locations/blue_training_room/routes/generated_walkthrough'
    alignment = json.loads((route / 'alignment.json').read_text())
    out = route / 'comparison'
    out.mkdir(exist_ok=True)
    if (out / 'report.json').exists():
        raise RuntimeError('Completed route renders retained')
    before = digest(bpy.data.filepath)
    scene = bpy.context.scene
    configure(scene)
    scene.cycles.samples = 8
    scene.render.resolution_x, scene.render.resolution_y = 768, 432
    for name in ['SET_STRUCTURE', 'SET_PROPS', 'SET_BACKGROUND', 'SET_LIGHTS', 'STANDINS', 'REF']:
        bpy.data.collections[name].hide_render = True
    mesh_path = route / 'dense/mesh_trim5.ply'
    bpy.ops.wm.ply_import(filepath=str(mesh_path))
    obj = bpy.context.object
    obj.name = 'world.generated_walkthrough'
    for coll in list(obj.users_collection):
        coll.objects.unlink(obj)
    scene.collection.objects.link(obj)
    obj.matrix_world = Matrix(alignment['world_from_reconstruction'])
    material = bpy.data.materials.new('walkthrough.vertex_colors')
    material.use_nodes = True
    nodes, links = material.node_tree.nodes, material.node_tree.links
    nodes.clear()
    color = nodes.new('ShaderNodeVertexColor')
    if not obj.data.color_attributes:
        raise RuntimeError('Reconstructed mesh is missing observed vertex colours')
    color.layer_name = obj.data.color_attributes[0].name
    emission = nodes.new('ShaderNodeEmission')
    links.new(color.outputs['Color'], emission.inputs['Color'])
    output = nodes.new('ShaderNodeOutputMaterial')
    links.new(emission.outputs[0], output.inputs['Surface'])
    obj.data.materials.clear()
    obj.data.materials.append(material)
    scene.render.film_transparent = True
    scene.render.image_settings.color_mode = 'RGBA'
    results = []
    for name in ['REF_MATCH', 'SIDE_TEST', 'REVERSE_TEST']:
        cam = bpy.data.objects[name]
        scene.camera = cam
        scene.render.filepath = str(out / f'{name}.png')
        bpy.ops.render.render(write_still=True)
        results.append({'camera': name, 'matrix_world': [list(row) for row in cam.matrix_world], 'lens_mm': cam.data.lens})
    if digest(bpy.data.filepath) != before:
        raise RuntimeError('Frozen source was changed')
    (out / 'report.json').write_text(json.dumps({'cameras': results, 'vertices': len(obj.data.vertices),
        'triangles': len(obj.data.polygons), 'source_blend_unchanged': True,
        'note': 'Actual COLMAP dense/Poisson mesh; unseen interpolated surfaces are not observed evidence',
        'mesh_sha256': digest(mesh_path), 'mesh_file': mesh_path.name}, indent=2) + '\n')


if __name__ == '__main__':
    main()
