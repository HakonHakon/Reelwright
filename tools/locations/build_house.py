"""Phase 9: build a modular multi-room house as one packed .blend.

Rooms are separate collections (ROOM_READING / ROOM_HALL / ROOM_STUDY) with real connected
doorways (wall thickness, both sides modeled). A house plan.json records rooms/doors/connections.
Per-room light presets (day/night) and a walkthrough camera that passes through both doors.

Reuses the approved warm_reading_room v003 geometry (read-only) as one room and the shared kit for
the study props. Never writes into any approved version. Output: studio_data/locations/house/v001/.
"""
import argparse
import copy
import json
import math
from pathlib import Path
import sys

import bpy
from mathutils import Vector

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tools/locations'))
from tools.locations import room_kit
from tools.locations.build_location import camera, collection, configure, material, move, textured_material
from tools.locations.versions import assert_unapproved, digest, version_lock

WALL = 0.2          # wall thickness (m)
DOOR_W = 0.8        # doorway clear width
DOOR_H = 2.1        # doorway clear height
HALL_Y0, HALL_Y1 = 0.35, 1.35     # hall side walls (clear width 1.0)
HALL_X0, HALL_X1 = 2.2, 5.2       # hall runs from reading-room right wall to study wall
STUDY_X0, STUDY_X1 = 5.2, 9.0
STUDY_Y0, STUDY_Y1 = -1.5, 3.0
CEIL = 2.85
DOOR_Y = 0.85       # centre of both doorways (matches reading-room hall opening)


def box(name, center, size, mat, coll, solid=True, bevel=0.0, visible=True):
    bpy.ops.mesh.primitive_cube_add(size=1, location=center)
    obj = bpy.context.object
    obj.name = name
    obj.dimensions = size
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    obj.hide_render = not visible
    obj.data.materials.append(mat)
    obj['solid'] = solid
    obj['room'] = coll
    if bevel:
        b = obj.modifiers.new('edges', 'BEVEL'); b.width = bevel; b.segments = 2
    move(obj, coll)
    return obj


def wall_x(name, x, y0, y1, mat, coll, door=None):
    """Wall perpendicular to X at position x, spanning y0..y1, optional doorway (yc, width, height)."""
    if door is None:
        box(name, [x, (y0 + y1) / 2, CEIL / 2], [WALL, y1 - y0, CEIL], mat, coll)
        return
    yc, w, h = door
    a, b = yc - w / 2, yc + w / 2
    if a > y0:
        box(name + '.seg0', [x, (y0 + a) / 2, CEIL / 2], [WALL, a - y0, CEIL], mat, coll)
    if b < y1:
        box(name + '.seg1', [x, (b + y1) / 2, CEIL / 2], [WALL, y1 - b, CEIL], mat, coll)
    box(name + '.header', [x, yc, (h + CEIL) / 2], [WALL, w, CEIL - h], mat, coll)
    # jambs modeled on BOTH sides of the wall thickness
    for side, dx in (('hall', -WALL / 2 - 0.03), ('room', WALL / 2 + 0.03)):
        for edge, yy in (('a', a - 0.03), ('b', b + 0.03)):
            box(f'{name}.jamb.{side}.{edge}', [x + dx, yy, h / 2], [0.06, 0.06, h], mat, coll, bevel=0.005)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--version', default='v001')
    args = ap.parse_args(sys.argv[sys.argv.index('--') + 1:] if '--' in sys.argv else [])
    out = ROOT / 'studio_data/locations/house' / args.version
    assert_unapproved(out)
    out.mkdir(parents=True, exist_ok=True)

    bpy.ops.wm.read_factory_settings(use_empty=True)
    for c in ('ROOM_READING', 'ROOM_HALL', 'ROOM_STUDY', 'SET_LIGHTS', 'CAMERAS', 'ACTOR_MARKS', 'STANDINS', 'REF'):
        collection(c)
    mats = {n: material(n, col, wood=n in ('wood', 'darkwood')) for n, col in
            {'cream': (.66, .60, .46), 'wood': (.40, .26, .12), 'darkwood': (.16, .09, .045),
             'frame': (.045, .055, .055), 'upholstery': (.10, .16, .075), 'metal': (.25, .24, .21)}.items()}
    floor_spec = {'repeat_m': 2, 'diffuse': '../../_kit/polyhaven/wood_floor_deck/wood_floor_deck_diff_1k.jpg',
                  'normal': '../../_kit/polyhaven/wood_floor_deck/wood_floor_deck_nor_gl_1k.jpg',
                  'roughness': '../../_kit/polyhaven/wood_floor_deck/wood_floor_deck_rough_1k.jpg'}
    mats['floorwood'] = textured_material('floorwood', floor_spec, out)
    mats['window'] = material('window', (.9, .93, 1.), emission=True)

    # ROOM_READING: reuse approved reading-room geometry read-only (drop its hall glimpse stub).
    reading = json.loads((ROOT / 'studio_data/locations/warm_reading_room/location.json').read_text())
    for item in reading['objects']:
        if item['name'].startswith('hall.'):
            continue
        box('reading.' + item['name'], item['center'], item['size'], mats[item['material']],
            'ROOM_READING', solid=item.get('solid', True), bevel=item.get('bevel_m', 0),
            visible=item.get('visible', True))

    # ROOM_HALL: corridor from reading-room right wall to study wall.
    box('hall.floor', [(HALL_X0 + HALL_X1) / 2, (HALL_Y0 + HALL_Y1) / 2, -0.08],
        [HALL_X1 - HALL_X0, HALL_Y1 - HALL_Y0, 0.16], mats['floorwood'], 'ROOM_HALL')
    box('hall.ceiling', [(HALL_X0 + HALL_X1) / 2, (HALL_Y0 + HALL_Y1) / 2, CEIL + 0.08],
        [HALL_X1 - HALL_X0, HALL_Y1 - HALL_Y0, 0.16], mats['cream'], 'ROOM_HALL')
    box('hall.wall.south', [(HALL_X0 + HALL_X1) / 2, HALL_Y0 - WALL / 2, CEIL / 2],
        [HALL_X1 - HALL_X0, WALL, CEIL], mats['cream'], 'ROOM_HALL')
    box('hall.wall.north', [(HALL_X0 + HALL_X1) / 2, HALL_Y1 + WALL / 2, CEIL / 2],
        [HALL_X1 - HALL_X0, WALL, CEIL], mats['cream'], 'ROOM_HALL')
    # Doorway A threshold + hall-side returns (reading-room wall already has the opening).
    box('hall.doorA.threshold', [HALL_X0, DOOR_Y, 0.01], [WALL + 0.12, DOOR_W, 0.02], mats['darkwood'], 'ROOM_HALL', solid=False)

    # ROOM_STUDY: second room beyond the hall.
    sx, sy = (STUDY_X0 + STUDY_X1) / 2, (STUDY_Y0 + STUDY_Y1) / 2
    box('study.floor', [sx, sy, -0.08], [STUDY_X1 - STUDY_X0, STUDY_Y1 - STUDY_Y0, 0.16], mats['floorwood'], 'ROOM_STUDY')
    box('study.ceiling', [sx, sy, CEIL + 0.08], [STUDY_X1 - STUDY_X0, STUDY_Y1 - STUDY_Y0, 0.16], mats['cream'], 'ROOM_STUDY')
    box('study.wall.south', [sx, STUDY_Y0 - WALL / 2, CEIL / 2], [STUDY_X1 - STUDY_X0, WALL, CEIL], mats['cream'], 'ROOM_STUDY')
    box('study.wall.north', [sx, STUDY_Y1 + WALL / 2, CEIL / 2], [STUDY_X1 - STUDY_X0, WALL, CEIL], mats['cream'], 'ROOM_STUDY')
    box('study.wall.far', [STUDY_X1 + WALL / 2, sy, CEIL / 2], [WALL, STUDY_Y1 - STUDY_Y0, CEIL], mats['cream'], 'ROOM_STUDY')
    # Doorway B wall (hall<->study) with opening, header and both-side jambs.
    wall_x('study.wall.doorB', STUDY_X0, STUDY_Y0, STUDY_Y1, mats['cream'], 'ROOM_STUDY', door=(DOOR_Y, DOOR_W, DOOR_H))
    # study window on far wall (emissive pane + frame)
    box('study.window.light', [STUDY_X1 + 0.05, 1.0, 1.6], [0.02, 1.4, 1.4], mats['window'], 'ROOM_STUDY', solid=False)
    for i, yy in enumerate([0.3, 1.0, 1.7]):
        box(f'study.window.v{i}', [STUDY_X1 - 0.02, yy, 1.6], [0.06, 0.05, 1.5], mats['frame'], 'ROOM_STUDY')
    # study props from the shared kit
    kit = room_kit.definitions()
    for asset, prefix, origin, rot in [(kit['side_table'], 'study.desk', [7.6, 1.0, 0], 0),
                                       (kit['armchair'], 'study.chair', [7.0, 1.0, 0], 90),
                                       (kit['bookcase'], 'study.bookcase', [7.2, -1.2, 0], 0)]:
        for obj in room_kit.instantiate(asset, prefix, origin, rotation_z_deg=rot):
            box(obj['name'], obj['center'], obj['size'], mats[obj['material']], 'ROOM_STUDY', bevel=obj.get('bevel_m', 0))

    # Per-room lights with day/night presets.
    lights = [
        ('light.reading.window', [-0.1, 2.65, 2.3], [0, -1, 0.8], 650, 1.6, 'ROOM_READING'),
        ('light.reading.fill', [0, -3.8, 2.5], [0, 0.5, 1], 180, 3, 'ROOM_READING'),
        ('light.hall', [3.7, DOOR_Y, 2.4], [3.7, DOOR_Y, 0], 120, 1, 'ROOM_HALL'),
        ('light.study.window', [8.6, 1.0, 2.2], [7, 1.0, 0.8], 500, 1.5, 'ROOM_STUDY'),
        ('light.study.fill', [6.5, 0.5, 2.5], [7.5, 1, 1], 150, 2.5, 'ROOM_STUDY')]
    for name, loc, tgt, power, size, room in lights:
        bpy.ops.object.light_add(type='AREA', location=loc)
        obj = bpy.context.object; obj.name = name
        obj.rotation_euler = (Vector(tgt) - obj.location).to_track_quat('-Z', 'Y').to_euler()
        obj.data.energy, obj.data.shape, obj.data.size = power, 'DISK', size
        obj['day_energy'], obj['night_energy'] = power, power * 0.12
        obj['day_color'], obj['night_color'] = (1., 1., 1.), (1., .55, .25)
        obj['room'] = room
        move(obj, 'SET_LIGHTS')

    # House marks + walkthrough camera passing through BOTH doors.
    for name, pos in [('mark.walk.reading', [0, -1.5, 0]), ('mark.walk.hall', [3.7, DOOR_Y, 0]), ('mark.walk.study', [7.0, DOOR_Y, 0])]:
        bpy.ops.object.empty_add(location=pos); o = bpy.context.object; o.name = name; move(o, 'ACTOR_MARKS')
    path = [[0, -1.5, 1.5], [1.4, 0.3, 1.5], [2.1, DOOR_Y, 1.5], [3.7, DOOR_Y, 1.5],
            [5.2, DOOR_Y, 1.5], [6.6, DOOR_Y, 1.5], [7.4, 0.9, 1.5]]
    cam = camera('cam.house.WALKTHROUGH', path[0], [2.1, DOOR_Y, 1.4], lens=20, sensor_fit='HORIZONTAL')
    scene = bpy.context.scene
    scene.render.fps = 30
    n = 90
    for i in range(n):
        t = i / (n - 1)
        seg = t * (len(path) - 1); k = min(int(seg), len(path) - 2); f = seg - k
        pos = [path[k][j] + (path[k + 1][j] - path[k][j]) * f for j in range(3)]
        look = path[min(k + 1, len(path) - 1)]
        cam.location = pos
        cam.rotation_euler = (Vector(look) - Vector(pos)).to_track_quat('-Z', 'Y').to_euler()
        cam.keyframe_insert(data_path='location', frame=i + 1)
        cam.keyframe_insert(data_path='rotation_euler', frame=i + 1)
    camera('cam.house.OVERVIEW', [4.0, -6.5, 7.5], [4.0, 0.5, 0], lens=24, sensor_fit='HORIZONTAL')

    configure(scene)
    scene['location_id'] = 'house'; scene['location_version'] = args.version
    blend = out / f'house_{args.version}.blend'
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))
    bpy.ops.file.pack_all()
    bpy.ops.wm.save_as_mainfile(filepath=str(blend))

    plan = {'schema_version': 1, 'id': 'house', 'version': args.version,
            'rooms': [
                {'id': 'reading', 'collection': 'ROOM_READING', 'source': 'warm_reading_room/v003 (read-only reuse)',
                 'bounds': {'min': [-2.2, -4.7, 0], 'max': [2.2, 3.1, CEIL]}},
                {'id': 'hall', 'collection': 'ROOM_HALL', 'bounds': {'min': [HALL_X0, HALL_Y0, 0], 'max': [HALL_X1, HALL_Y1, CEIL]}},
                {'id': 'study', 'collection': 'ROOM_STUDY', 'bounds': {'min': [STUDY_X0, STUDY_Y0, 0], 'max': [STUDY_X1, STUDY_Y1, CEIL]}}],
            'doors': [
                {'id': 'doorA', 'between': ['reading', 'hall'], 'position': [HALL_X0, DOOR_Y, 0],
                 'width': DOOR_W, 'height': DOOR_H, 'wall_thickness': WALL, 'both_sides_modelled': True},
                {'id': 'doorB', 'between': ['hall', 'study'], 'position': [STUDY_X0, DOOR_Y, 0],
                 'width': DOOR_W, 'height': DOOR_H, 'wall_thickness': WALL, 'both_sides_modelled': True}],
            'connections': [['reading', 'hall', 'doorA'], ['hall', 'study', 'doorB']],
            'walkthrough': {'camera': 'cam.house.WALKTHROUGH', 'frames': n, 'fps': 30, 'path': path,
                            'passes_through': ['doorA', 'doorB']},
            'light_presets': {'day': {}, 'night': {}}, 'per_room_lights': [l[0] for l in lights]}
    (out / 'plan.json').write_text(json.dumps(plan, indent=2) + '\n')
    (out / 'build_spec.json').write_text(json.dumps({'plan': plan, 'reading_source_sha256': digest(
        ROOT / 'studio_data/locations/warm_reading_room/v003/warm_reading_room_v003.blend')}, indent=2) + '\n')
    print('Built modular house', blend, 'rooms=3 doors=2 walkthrough_frames=', n, flush=True)


if __name__ == '__main__':
    main()
