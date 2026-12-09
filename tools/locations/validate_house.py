"""Validate the modular house: fresh-load fingerprint, walkthrough clearance through both doors,
genuine native walkthrough frames, overview and per-room key stills. Read-only on the saved set."""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.build_location import configure, camera
from tools.locations.camera_solver import segment_box
from tools.locations.review_set import fingerprint
from tools.locations.versions import assert_unapproved, digest, verify
from tools.locations.lighting import apply_preset


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--out', type=Path)
    ap.add_argument('--device', choices=['gpu','cpu'], default='gpu')
    args = ap.parse_args(sys.argv[sys.argv.index('--')+1:] if '--' in sys.argv else [])
    blend = Path(bpy.data.filepath)
    folder = blend.parent
    out = args.out.resolve() if args.out else folder / 'previews/validation'
    assert_unapproved(out)
    if (out / 'report.json').exists():
        raise RuntimeError('House validation exists; inspect it rather than overwriting evidence')
    out.mkdir(parents=True, exist_ok=True)
    if (folder / 'approval.json').exists() and not verify(folder)['passed']:
        raise ValueError('Approved house artifacts changed')
    source_hash = digest(blend)
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    baseline = fingerprint()
    from tools.locations.blocking_geometry import activate
    from mathutils import Vector
    proxies = bpy.data.collections['STANDINS'].objects
    visibility = [(o, o.hide_render) for o in proxies]
    blocking_marks = []
    for mark in bpy.data.collections['ACTOR_MARKS'].objects:
        if not mark.get('actor'): continue
        indices = activate({'probe':mark.name},bpy.data.objects,proxies)
        prefix = mark.get('standin_prefix') or 'standin.'+mark['actor']
        head = bpy.data.objects[prefix+'.head']
        target = mark.matrix_world.translation+Vector((0,0,mark['eye_height_m']))
        error = (head.matrix_world.translation-target).length
        if error > .00001: raise ValueError('Wrong-room blocking head: '+mark.name)
        blocking_marks.append({'mark':mark.name,'actor':mark['actor'],'prefix':prefix,
            'index':indices['probe'],'head_position':list(head.matrix_world.translation),'error_m':error})
    if len({row['prefix'] for row in blocking_marks}) != len(blocking_marks):
        raise ValueError('Saved marks share proxy geometry')
    for obj,hidden in visibility: obj.hide_render=hidden
    if baseline['unpacked_images']:
        raise RuntimeError('House depends on unpacked assets')
    configure(bpy.context.scene)
    scene = bpy.context.scene
    if args.device == 'cpu':
        scene.cycles.device = 'CPU'
        scene.render.threads_mode = 'FIXED'
        scene.render.threads = 4
    print('House review device:', 'CPU' if scene.cycles.device == 'CPU' else 'OPTIX', flush=True)
    scene.cycles.samples = 4
    scene.render.resolution_x, scene.render.resolution_y = 384, 216
    scene.render.fps = 30
    plan = json.loads((folder / 'plan.json').read_text())
    count = plan['walkthrough']['frames']
    solids = [o for o in bpy.data.objects if o.type == 'MESH' and o.get('solid') and not o.hide_render]
    def collision(a, b, obj):
        # Transform segments into each object's local coordinates; rotated props stay oriented.
        from mathutils import Vector
        inverse = obj.matrix_world.inverted()
        bounds = list(zip(*obj.bound_box))
        box = {'center': [(min(v)+max(v))/2 for v in bounds],
               'size': [max(v)-min(v) for v in bounds]}
        return segment_box(list(inverse @ Vector(a)), list(inverse @ Vector(b)), box, .10)

    cam = bpy.data.objects['cam.house.WALKTHROUGH']
    scene.camera = cam
    walk = out / 'walkthrough'; walk.mkdir(exist_ok=True)
    frames = []; previous = None
    for i in range(1, count + 1):
        scene.frame_set(i)
        bpy.context.view_layer.update()
        pos = list(cam.matrix_world.translation)
        if previous is not None:
            for b in solids:
                if collision(previous, pos, b):
                    raise RuntimeError(f'Walkthrough frame {i} collides with {b.name}')
        previous = pos
        scene.render.filepath = str(walk / f'{i:04d}.png')
        bpy.ops.render.render(write_still=True)
        frames.append({'frame': i, 'position': pos, 'sha256': digest(walk / f'{i:04d}.png')})
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-framerate', '30', '-i', str(walk / '%04d.png'),
                    '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(out / 'walkthrough.mp4')], check=True)
    # Overview + per-room key stills for visual review.
    scene.cycles.samples = 8
    scene.render.resolution_x, scene.render.resolution_y = 768, 432
    stills = {}
    scene.camera = camera('cam.house.review.OVERVIEW', [4, .3, 15], [4, .3, 0], lens=18, sensor_fit='HORIZONTAL')
    ceilings = [o for o in bpy.data.objects if 'ceiling' in o.name]
    for obj in ceilings: obj.hide_render = True
    scene.render.filepath = str(out / 'overview.png'); bpy.ops.render.render(write_still=True)
    stills['overview'] = digest(out / 'overview.png')
    for obj in ceilings: obj.hide_render = False
    scene.camera = cam
    for label, frame in [('reading', 1), ('hall', count // 2), ('study', count)]:
        scene.frame_set(frame); bpy.context.view_layer.update()
        scene.render.filepath = str(out / f'room_{label}.png'); bpy.ops.render.render(write_still=True)
        stills[label] = digest(out / f'room_{label}.png')
    # Render the same study frame at night using the production light adapter.
    apply_preset('night')
    scene.render.filepath = str(out / 'room_study_night.png'); bpy.ops.render.render(write_still=True)
    stills['study_night'] = digest(out / 'room_study_night.png')
    room_light_checks = {}
    spec = json.loads((folder/'build_spec.json').read_text())
    for preset, mapping in spec.get('room_light_presets',{}).items():
        apply_preset('day')
        apply_preset(preset)
        checked = []
        for light in bpy.data.collections['SET_LIGHTS'].objects:
            room = light.get('room')
            expected_mode = mapping.get(room,'day')
            expected = light[expected_mode+'_energy']
            if abs(light.data.energy-expected) > .001:
                raise ValueError('Room light state leaked to another room: '+light.name)
            checked.append({'light':light.name,'room':room,'mode':expected_mode,'energy':light.data.energy})
        room_light_checks[preset] = {'passed':True,'lights':checked}
        if preset == 'study_night':
            for label, frame in [('study_only_night',count),('reading_stays_day',1)]:
                scene.frame_set(frame);bpy.context.view_layer.update()
                scene.render.filepath=str(out/f'room_{label}.png');bpy.ops.render.render(write_still=True)
                stills[label]=digest(out/f'room_{label}.png')
    crossings = []
    for door in plan['doors']:
        x, y, z = door['position']
        hits = []
        for a, b in zip(frames, frames[1:]):
            p, q = a['position'], b['position']
            if (p[0]-x)*(q[0]-x) <= 0 and abs(q[0]-p[0]) > 1e-8:
                t = (x-p[0])/(q[0]-p[0]); yy = p[1]+t*(q[1]-p[1]); zz = p[2]+t*(q[2]-p[2])
                if abs(yy-y) < door['width']/2-.10 and .10 < zz < door['height']-.10:
                    hits.append(a['frame'])
        if not hits: raise RuntimeError('Walkthrough did not cross the clear opening: '+door['id'])
        crossings.append({'door':door['id'], 'frames_before_crossing':hits})
    if digest(blend) != source_hash:
        raise RuntimeError('Validation modified the saved house')
    plan = json.loads((folder / 'plan.json').read_text())
    report = {'location_id': 'house', 'version': folder.name, 'source_blend_sha256': source_hash,
              'source_unchanged': True, 'render_device': 'CPU' if scene.cycles.device == 'CPU' else 'OPTIX',
              'loaded_fingerprint': baseline, 'clean_reload': True,
              'rooms': [r['id'] for r in plan['rooms']], 'doors': [d['id'] for d in plan['doors']],
              'walkthrough': {'fps': 30, 'frames': frames, 'camera_clearance_checked': True,
                              'passes_through': [c['door'] for c in crossings], 'verified_crossings': crossings,
                              'sha256': digest(out / 'walkthrough.mp4')},
              'stills': stills, 'blocking_marks':blocking_marks, 'room_light_checks':room_light_checks, 'approved': False,
              'remaining': 'Actual visual review of room/hall/study transition and portable reload'}
    (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n')
    print('House walkthrough rendered with clearance through both doors; visual review required', flush=True)


if __name__ == '__main__':
    main()
