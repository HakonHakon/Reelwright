"""Build the selected second-room specification from visible edges and the shared prop/material kit."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import cv2
import numpy as np
from studio import settings
from tools.locations.camera_kit import create_kit
from tools.locations.room_kit import definitions, instantiate, save_kit
from tools.locations.versions import digest


def main():
    root = Path(settings.DATA_ROOT) / 'locations'
    folder = root / 'warm_reading_room'
    path = folder / 'location.json'
    spec = json.loads(path.read_text())
    if spec.get('objects') or (folder / 'v001').exists():
        raise RuntimeError('Second-room specification already exists; inspect it instead of overwriting work')
    source = folder / spec['source_image']
    selected = spec['source_selection']['source_sha256']
    if digest(source) != selected:
        raise RuntimeError('Selected original source changed')
    # Visible rear-wall corners fit the camera; window opposite corners are held out for scoring.
    world = np.array([[-2, 2.9, 2.85], [2, 2.9, 2.85], [2, 2.9, 0], [-2, 2.9, 0]], float)
    pixels = np.array([[536, 178], [1174, 179], [1174, 647], [535, 628]], float)
    intrinsic = np.array([[1024, 0, 768], [0, 1024, 432], [0, 0, 1]], float)
    ok, rotation, translation = cv2.solvePnP(world, pixels, intrinsic, np.zeros(5))
    if not ok:
        raise RuntimeError('Second-room camera fit failed')
    matrix = cv2.Rodrigues(rotation)[0]
    center = (-matrix.T @ translation).ravel()
    camera_world = np.eye(4)
    camera_world[:3, :3] = matrix.T @ np.diag([1., -1., -1.])
    camera_world[:3, 3] = center
    def rear_point(pixel):
        ray = matrix.T @ np.linalg.inv(intrinsic) @ np.array([*pixel, 1.])
        return center + ray * ((2.9 - center[1]) / ray[1])
    top, bottom = rear_point([726, 256]), rear_point([952, 492])
    x0, x1 = sorted([float(top[0]), float(bottom[0])])
    z0, z1 = sorted([float(top[2]), float(bottom[2])])
    objects, groups = [], {}
    def box(name, pos, size, material='cream', collection='SET_STRUCTURE', solid=True):
        objects.append({'name': name, 'center': pos, 'size': size, 'material': material,
                        'collection': collection, 'solid': solid})
    box('struct.floor', [0, -.8, -.08], [4.4, 7.8, .16], 'floorwood')
    box('struct.ceiling', [0, -.8, 2.93], [4.4, 7.8, .16], 'cream')
    box('struct.wall.left', [-2.1, -.8, 1.425], [.2, 7.8, 2.85])
    box('struct.wall.reverse', [0, -4.6, 1.425], [4.4, .2, 2.85])
    for name, a, b in [('left', -2, x0), ('right', x1, 2)]:
        box('struct.rear.' + name, [(a+b)/2, 3, 1.425], [b-a, .2, 2.85])
    for name, a, b in [('below', 0, z0), ('above', z1, 2.85)]:
        box('struct.rear.' + name, [(x0+x1)/2, 3, (a+b)/2], [x1-x0, .2, b-a])
    box('struct.window.light', [(x0+x1)/2, 3.13, (z0+z1)/2], [x1-x0, .02, z1-z0], 'window', solid=False)
    for i, x in enumerate([x0, (x0+x1)/2, x1]):
        box(f'struct.window.vertical.{i}', [x, 2.87, (z0+z1)/2], [.04, .08, z1-z0+.05], 'frame')
    for i, z in enumerate([z0, (z0+z1)/2, z1]):
        box(f'struct.window.horizontal.{i}', [(x0+x1)/2, 2.87, z], [x1-x0+.05, .08, .04], 'frame')
    # Two actual right-wall openings with real wall thickness. The near passage is widened to80cm,
    # an explicit inferred correction to the generated photo's narrow aperture, not a measured dimension.
    openings = [(.45, 1.25), (1.8, 2.45)]
    for i, (a, b) in enumerate([(-4.5, .45), (1.25, 1.8), (2.45, 2.9)]):
        box(f'struct.right.segment.{i}', [2.1, (a+b)/2, 1.425], [.2, b-a, 2.85])
    for i, (a, b) in enumerate(openings):
        box(f'struct.right.header.{i}', [2.1, (a+b)/2, 2.475], [.2, b-a, .75])
        for j, y in enumerate([a, b]):
            box(f'struct.door.{i}.jamb.{j}', [1.97, y, 1.05], [.12, .045, 2.1], 'darkwood')
    box('hall.floor', [2.7, .85, -.08], [1.2, 1.1, .16], 'floorwood', 'SET_BACKGROUND')
    box('hall.outer', [3.3, .85, 1.425], [.15, 1.1, 2.85], 'cream', 'SET_BACKGROUND')
    for i, y in enumerate([.35, 1.35]):
        box(f'hall.side.{i}', [2.65, y, 1.425], [1.3, .15, 2.85], 'cream', 'SET_BACKGROUND')
    for x in [-1.96, 1.96]:
        if x < 0:
            box('trim.left', [x, -.8, .05], [.035, 7.4, .1], 'darkwood', solid=False)
    box('trim.rear', [0, 2.86, .05], [4, .035, .1], 'darkwood', solid=False)
    assets = definitions()
    kit_records = save_kit(root / '_kit/props')
    for name, prefix, pos, scale, visible in [
        ('bookcase', 'prop.bookcase', [-1.8, -.45, 0], (1, 1, 1), True),
        ('armchair', 'prop.armchair', [-1.35, 1.65, 0], (1, 1, 1), True),
        ('side_table', 'prop.side_table', [-1.45, .65, 0], (1, 1, 1), True),
        ('door', 'prop.door.rear', [1.98, 2.125, 0], (1, .65/.8, 1), True),
        ('door', 'prop.door.hall', [1.98, .85, 0], (1, 1, 1), False)]:
        parts = instantiate(assets[name], prefix, pos, scale=scale, visible=visible)
        objects += parts
        groups[prefix] = [part['name'] for part in parts]
    material = json.loads((root / '_kit/polyhaven/wood_floor_deck/asset.json').read_text())
    textures = {'repeat_m': 2, 'license': material['license'], 'license_url': material['license_url']}
    for role, record in material['files'].items():
        asset = root / '_kit/polyhaven/wood_floor_deck' / record['path']
        if digest(asset) != record['sha256']:
            raise RuntimeError('Shared material pixels changed')
        textures[role] = '../_kit/polyhaven/wood_floor_deck/' + record['path']
    landmarks = [{'name': 'rear.'+str(i), 'world': point.tolist(), 'pixel': pixels[i].tolist(), 'role': 'fit'} for i, point in enumerate(world)]
    for name, point, pixel in [('window.top_right', [x1, 2.9, z1], [952, 256]),
                                ('window.bottom_left', [x0, 2.9, z0], [726, 492])]:
        landmarks.append({'name': name, 'world': point, 'pixel': pixel, 'held_out': True, 'role': 'held_out'})
    spec.update(schema_version=1, units='m', route='assembled', origin='ORIGIN_room_center',
        versions={'v001': {'blend': 'v001/warm_reading_room_v001.blend', 'approved': False}},
        objects=objects, prop_groups=groups, kit_sources=kit_records, material_textures={'floorwood': textures},
        material_colors={'cream': [.66, .6, .46], 'upholstery': [.10, .16, .075], 'metal': [.25, .24, .21]},
        prop_states={'default': {}, 'rear_door_open': {'prop.door.rear': {'rotation_z_deg': 90, 'pivot': [1.98, 2.45, 0]}},
                     'hall_door_closed': {'prop.door.hall': {'visible': True}},
                     'chair_moved': {'prop.armchair': {'translation': [.3, -.15, 0]}}},
        reference_camera={'matrix_world': camera_world.tolist(), 'lens_mm': 24, 'sensor_fit': 'HORIZONTAL',
                          'sensor_height_mm': 24, 'sensor_width_mm': 36, 'image_size': [1536, 864], 'size': [1536, 864]},
        landmarks=landmarks, playable_bounds={'min': [-1.85, -4.35, .15], 'max': [1.85, 2.75, 2.7]},
        marks={'mark.hakon.stand': {'actor': 'hakon', 'position': [-.55, 0, 0], 'eye_height_m': 1.65, 'facing_deg': 90},
               'mark.maryam.stand': {'actor': 'maryam', 'position': [.55, .25, 0], 'eye_height_m': 1.57, 'facing_deg': 270}},
        targets={'detail.bookcase': {'position': [-1.55, -.9, .54], 'object': 'prop.bookcase.shelf.0.52'}},
        lights=[{'name': 'light.window', 'position': [-.1, 2.65, 2.3], 'target': [0, -1, .8], 'energy': 650, 'size': 1.6},
                {'name': 'light.fill', 'position': [0, -3.8, 2.5], 'target': [0, .5, 1], 'energy': 180, 'size': 3},
                {'name': 'light.hall', 'position': [2.7, .85, 2.4], 'target': [1, .85, 1], 'energy': 100, 'size': 1}],
        scale_source='Assumed rear width4.0m/height2.85m; camera fit implies room extends to-4.5m. Not a tape measurement.',
        look_mode='geometry_native_then_approved_camera_look')
    spec['evidence']['inferred'] += ['80cm near passage widened from narrow generated aperture for usable clearance',
                                   'unseen room depth extended to contain fitted reference camera']
    (folder / 'notes/kit_spec_draft.json').write_text(json.dumps(spec, indent=2) + '\n')
    spec['cameras'] = create_kit(spec, scene_id='reading')
    path.write_text(json.dumps(spec, indent=2) + '\n')
    projected = cv2.projectPoints(world, rotation, translation, intrinsic, np.zeros(5))[0].reshape(-1, 2)
    errors = np.linalg.norm(projected-pixels, axis=1)
    report = {'source_sha256': selected, 'reference_fit_px': errors.tolist(), 'mean_reference_fit_px': float(errors.mean()),
              'camera_world_position': center.tolist(), 'objects': len(objects), 'camera_kit': len(spec['cameras']),
              'reused_prop_assets': kit_records, 'materials': material, 'approved': False,
              'remaining': 'Build/reload/reference/reverse/walkthrough/prop-state previews and actual visual review before approval'}
    (folder / 'notes/specification.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    main()
