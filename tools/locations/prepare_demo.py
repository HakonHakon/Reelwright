"""Annotate the reviewed source, camera-match its rear wall, and write a reproducible baseline spec."""
from pathlib import Path
import json
import math
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import settings
from tools.locations.camera_solver import solve, timing


def main():
    folder = Path(settings.DATA_ROOT) / 'locations/blue_training_room'
    path = folder / 'location.json'
    spec = json.loads(path.read_text())
    if any(v.get('approved') for v in spec['versions'].values()):
        raise RuntimeError('An approved set already exists; create a new version explicitly')
    # Four structural correspondences fit only the rear wall. Dimensions are assumptions, not recovered scale.
    world = np.array([[-2.5, 3.5, 2.9], [2.5, 3.5, 2.9], [2.5, 3.5, 0], [-2.5, 3.5, 0]], dtype=np.float64)
    pixels = np.array([[465, 115], [1150, 118], [1150, 518], [469, 516]], dtype=np.float64)
    intrinsic = np.array([[1024., 0, 768], [0, 1024., 432], [0, 0, 1]])
    success, rvec, tvec = cv2.solvePnP(world, pixels, intrinsic, np.zeros(5))
    if not success:
        raise RuntimeError('Reference PnP failed')
    rotation = cv2.Rodrigues(rvec)[0]
    center = (-rotation.T @ tvec).ravel()
    camera_world = np.eye(4)
    camera_world[:3, :3] = rotation.T @ np.diag([1., -1., -1.])
    camera_world[:3, 3] = center

    def rear_point(pixel):
        ray = rotation.T @ np.linalg.inv(intrinsic) @ np.array([*pixel, 1.])
        return center + ray * ((3.5 - center[1]) / ray[1])

    # Window/door dimensions are fitted to visible edges; their other corners are held out for scoring.
    w0, w1 = rear_point([625, 180]), rear_point([916, 393])
    d0, d1 = rear_point([1036, 240]), rear_point([1134, 518])
    objects = []

    def box(name, center, size, material, collection='SET_STRUCTURE', solid=True):
        objects.append({'name': name, 'center': center, 'size': size, 'material': material,
                        'collection': collection, 'solid': solid})

    box('struct.floor', [0, -.5, -.1], [5.4, 8.4, .2], 'wood')
    box('struct.ceiling', [0, -.5, 3.], [5.4, 8.4, .2], 'plaster')
    box('struct.wall.left', [-2.6, -.5, 1.45], [.2, 8.4, 2.9], 'blue')
    box('struct.wall.right', [2.6, -.5, 1.45], [.2, 8.4, 2.9], 'blue')
    box('struct.wall.reverse', [0, -4.6, 1.45], [5.4, .2, 2.9], 'blue')
    wx0, wx1 = sorted([float(w0[0]), float(w1[0])])
    wz0, wz1 = sorted([float(w0[2]), float(w1[2])])
    dx0, dx1 = sorted([float(d0[0]), float(d1[0])])
    dz1 = float(d0[2])
    # Rear wall split around actual openings, no wall behind the window or door.
    for name, x0, x1 in [('left', -2.5, wx0), ('middle', wx1, dx0), ('right', dx1, 2.5)]:
        box('struct.rear.' + name, [(x0 + x1) / 2, 3.6, 1.45], [x1 - x0, .2, 2.9], 'blue')
    for name, z0, z1 in [('window.low', 0, wz0), ('window.high', wz1, 2.9)]:
        box('struct.rear.' + name, [(wx0 + wx1) / 2, 3.6, (z0 + z1) / 2], [wx1 - wx0, .2, z1 - z0], 'blue')
    box('struct.rear.door.high', [(dx0 + dx1) / 2, 3.6, (dz1 + 2.9) / 2], [dx1 - dx0, .2, 2.9 - dz1], 'blue')
    box('struct.window.light', [(wx0 + wx1) / 2, 3.85, (wz0 + wz1) / 2], [wx1 - wx0, .02, wz1 - wz0], 'window', solid=False)
    for x in [wx0, (wx0 + wx1) / 2, wx1]:
        box(f'struct.window.mullion.{x:.3f}', [x, 3.48, (wz0 + wz1) / 2], [.045, .09, wz1 - wz0 + .06], 'frame')
    for z in [wz0, wz1, wz0 + .7 * (wz1 - wz0)]:
        box(f'struct.window.rail.{z:.3f}', [(wx0 + wx1) / 2, 3.48, z], [wx1 - wx0 + .06, .09, .045], 'frame')
    for x in [dx0, dx1]:
        box(f'struct.door.jamb.{x:.3f}', [x, 3.47, dz1 / 2], [.055, .16, dz1], 'darkwood')
    box('struct.door.lintel', [(dx0 + dx1) / 2, 3.47, dz1], [dx1 - dx0, .16, .07], 'darkwood')
    box('struct.hall.floor', [(dx0 + dx1) / 2, 4.4, -.06], [1.4, 1.8, .12], 'plaster')
    box('struct.hall.back', [(dx0 + dx1) / 2, 5.2, 1.4], [1.4, .15, 2.8], 'plaster')
    box('struct.hall.side', [dx1 + .15, 4.4, 1.4], [.15, 1.8, 2.8], 'plaster')
    # Bench size and position are inferred from its silhouette and scale, not photo-reconstructed.
    box('prop.bench.near', [-2.15, .9, .48], [.48, 2.5, .09], 'wood', 'SET_PROPS')
    for x in [-2.32, -1.98]:
        for y in [-.15, 1.95]:
            box(f'prop.bench.leg.{x}.{y}', [x, y, .23], [.075, .09, .46], 'darkwood', 'SET_PROPS')
    for x in [-2.48, 2.48]:
        box(f'struct.skirting.{x}', [x, -.5, .055], [.035, 8., .11], 'wood')
    box('struct.skirting.rear', [(-2.5 + dx0) / 2, 3.48, .055], [dx0 + 2.5, .035, .11], 'wood')
    projected = cv2.projectPoints(world, rvec, tvec, intrinsic, np.zeros(5))[0].reshape(-1, 2)
    landmarks = [{'name': f'rear.{i}', 'world': p.tolist(), 'pixel': q.tolist(), 'role': 'camera_fit'}
                 for i, (p, q) in enumerate(zip(world, pixels))]
    heldout = [([wx1, 3.5, wz1], [916, 181], 'window.top_right'),
               ([wx0, 3.5, wz0], [625, 391], 'window.bottom_left'),
               ([dx1, 3.5, dz1], [1134, 240], 'door.top_right'),
               ([dx0, 3.5, 0], [1036, 518], 'door.bottom_left')]
    landmarks += [{'name': name, 'world': p, 'pixel': q, 'role': 'held_out'} for p, q, name in heldout]
    spec.update(route='assembled', origin='ORIGIN_room_center_floor',
                source_status='selected', source_image='source/candidate_00_0.png',
                scale_source='assumed rear wall width 5.0 m and ceiling height 2.9 m; not measured',
                evidence={'visible': ['blue walls', 'rear window with cross mullions', 'rear-right open doorway', 'left bench', 'pale wood floor'],
                          'inferred': ['room length', 'bench dimensions', 'window/door depth'],
                          'invented': ['reverse wall', 'back of props', 'hall depth', 'night lighting']},
                objects=objects, landmarks=landmarks,
                reference_camera={'name': 'REF_MATCH', 'matrix_world': camera_world.tolist(),
                                  'lens_mm': 24., 'sensor_width_mm': 36., 'sensor_height_mm': 20.25,
                                  'sensor_fit': 'HORIZONTAL', 'size': [1536, 864]},
                playable_bounds={'min': [-2.5, -4.5, 0], 'max': [2.5, 3.5, 2.9]},
                marks={'mark.hakon.stand': {'position': [-.65, 0, 0], 'eye_height_m': 1.65, 'actor': 'hakon', 'pose': 'stand', 'facing_deg': 90},
                       'mark.maryam.stand': {'position': [.65, .3, 0], 'eye_height_m': 1.57, 'actor': 'maryam', 'pose': 'stand', 'facing_deg': -90}},
                versions={'v001': {'blend': 'v001/blue_training_room_v001.blend', 'approved': False}})
    path.write_text(json.dumps(spec, indent=2) + '\n')
    (folder / 'notes/reference_notes.md').write_text(
        '# Blue training room source review\n\nCandidate 00 selected from 8 local generations. All appear empty; candidate 00 has readable structure and a clear doorway.\n\n'
        'Camera fitted to four rear-wall corners using OpenCV PnP with an assumed 24 mm / 36 mm sensor. Four window/door corners are held out for scoring. '
        'Scale is assumed, not recovered from a single image. Window and doorway share the rear wall in the source, despite the prompt requesting a right-wall door. '
        'Daylight comes through the rear window and doorway. The source does not prove what is behind the camera or objects.\n\n'
        'Visible: blue walls, pale wooden floor, rear window, rear-right doorway, left bench. Inferred: dimensions, room depth, object depth. '
        'Invented: reverse wall, hidden prop surfaces, hall depth, night light. Full coordinates and evidence are in location.json.\n')
    shot_root = Path(settings.DATA_ROOT) / 'locations/_shots/demo/e1'
    requests = [('S010', ['mark.hakon.stand', 'mark.maryam.stand'], 'MS', 'locked', 24),
                ('S020', ['mark.maryam.stand'], 'MS', 'push_in', 35),
                ('S030', ['mark.hakon.stand'], 'MCU', 'locked', 35)]
    for sid, subjects, size, preset, lens in requests:
        rng = timing('wan', 3.)
        camera = solve(spec, {'name': f'cam.{sid}', 'subject': subjects, 'size': size,
                              'preset': preset, 'lens_mm': lens, 'distance_m': .25 if preset != 'locked' else 0,
                              'axis': list(spec['marks']), 'side': 'right_of_axis'}, rng, {'width': 432, 'height': 768})
        shot = {'shot_id': sid, 'location': {'id': spec['id'], 'version': 'v001'}, 'camera': camera,
                'light': 'day', 'range': rng, 'image': {'width': 432, 'height': 768},
                'marks': {'hakon': 'mark.hakon.stand', 'maryam': 'mark.maryam.stand'},
                'depth': {'near_m': .1, 'far_m': 15., 'polarity': 'near_white', 'calibrated': False},
                'evaluated_camera': 'camera_track.json'}
        dest = shot_root / sid
        dest.mkdir(parents=True, exist_ok=True)
        (dest / 'shot.json').write_text(json.dumps(shot, indent=2) + '\n')
    print('Prepared reference match and S010/S020/S030 specs. Reference fit mean px:',
          float(np.linalg.norm(projected - pixels, axis=1).mean()))


if __name__ == '__main__':
    main()
