"""Real headless EEVEE and Cycles/OPTIX render checks; executed inside Blender."""
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector

out = Path(sys.argv[sys.argv.index('--') + 1])
out.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
bpy.ops.mesh.primitive_cube_add(location=(0, 0, .5), scale=(.5, .5, .5))
bpy.ops.mesh.primitive_plane_add(size=10)
bpy.ops.object.camera_add(location=(3, -4, 2.5))
scene.camera = bpy.context.object
scene.camera.rotation_euler = (Vector((0, 0, .4)) - scene.camera.location).to_track_quat('-Z', 'Y').to_euler()
bpy.ops.object.light_add(type='AREA', location=(1, -2, 4))
bpy.context.object.data.energy = 500
bpy.context.object.data.shape = 'DISK'
bpy.context.object.data.size = 3
scene.render.resolution_x = scene.render.resolution_y = 128
scene.render.resolution_percentage = 100
scene.world = bpy.data.worlds.new('smoke_world')
scene.world.use_nodes = True
scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .3
report = {'blender_version': bpy.app.version_string, 'checks': {}}
for engine, key in [('BLENDER_EEVEE_NEXT', 'eevee'), ('CYCLES', 'cycles_optix')]:
    try:
        scene.render.engine = engine
        if engine == 'CYCLES':
            prefs = bpy.context.preferences.addons['cycles'].preferences
            prefs.compute_device_type = 'OPTIX'
            prefs.get_devices()
            devices = []
            for device in prefs.devices:
                device.use = device.type == 'OPTIX'
                devices.append({'name': device.name, 'type': device.type, 'use': bool(device.use)})
            if not any(d['use'] for d in devices):
                raise RuntimeError('No OPTIX device detected')
            report['devices'] = devices
            scene.cycles.device = 'GPU'
            scene.cycles.samples = 8
        scene.render.filepath = str(out / f'{key}.png')
        bpy.ops.render.render(write_still=True)
        report['checks'][key] = {'passed': True, 'image': f'{key}.png'}
    except Exception as exc:
        report['checks'][key] = {'passed': False, 'error': str(exc)}
(out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
print(json.dumps(report), flush=True)
if not all(v['passed'] for v in report['checks'].values()):
    raise RuntimeError('Blender smoke checks failed; inspect report.json')
