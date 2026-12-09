"""Prepare a new dressed version while preserving every prior version and proof shot."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.camera_kit import create_kit
from tools.locations.camera_solver import solve, timing
from tools.locations.versions import assert_unapproved


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--spec', type=Path, required=True)
    ap.add_argument('--version', default='v002')
    args = ap.parse_args()
    path = args.spec.resolve()
    spec = json.loads(path.read_text())
    if spec['versions'].get(args.version, {}).get('approved'):
        raise RuntimeError('Production version is already approved; choose a new version')
    assert_unapproved(path.parent / args.version)
    kit = path.parent.parent / '_kit/polyhaven/wood_floor_deck'
    asset = json.loads((kit / 'asset.json').read_text())
    spec['schema_version'] = 1
    spec['material_textures'] = {'floorwood': {'repeat_m': 2., 'license': asset['license'],
                                              'license_url': asset['license_url']}}
    for role, item in asset['files'].items():
        spec['material_textures']['floorwood'][role] = str(Path('../_kit/polyhaven/wood_floor_deck') / item['path'])
    spec['prop_groups'] = {'prop.bench': [o['name'] for o in spec['objects'] if o['name'].startswith('prop.bench.')]}
    spec['prop_states'] = {'default': {}, 'bench_moved': {'prop.bench': {'translation': [.2, 0, 0]}}}
    for item in spec['objects']:
        if item['name'] == 'struct.floor':
            item['material'] = 'floorwood'
    # An actual small wall clock is set dressing, not a hidden test marker. Its invented status is explicit.
    spec['objects'] = [o for o in spec['objects'] if not o['name'].startswith('prop.clock.')]
    spec.setdefault('material_colors', {}).update(clock_white=[.8, .78, .7], clock_black=[.015, .02, .025])
    def box(name, center, size, material):
        spec['objects'].append({'name': 'prop.clock.' + name, 'center': center, 'size': size, 'material': material,
                                'collection': 'SET_PROPS', 'solid': False, 'bevel_m': .002})
    box('frame', [1.22, 3.43, 1.75], [.4, .06, .4], 'clock_black')
    box('face', [1.22, 3.39, 1.75], [.36, .02, .36], 'clock_white')
    for name, dx, dz, sx, sz in [('12', 0, .14, .015, .035), ('3', .14, 0, .035, .015),
                                ('6', 0, -.14, .015, .035), ('9', -.14, 0, .035, .015)]:
        box('tick.' + name, [1.22 + dx, 3.375, 1.75 + dz], [sx, .008, sz], 'clock_black')
    box('minute', [1.22, 3.36, 1.8], [.012, .01, .11], 'clock_black')
    box('hour', [1.255, 3.36, 1.75], [.08, .01, .018], 'clock_black')
    spec['prop_groups']['prop.clock'] = [o['name'] for o in spec['objects'] if o['name'].startswith('prop.clock.')]
    if 'wall clock added as set dressing' not in spec['evidence']['invented']:
        spec['evidence']['invented'].append('wall clock added as set dressing')
    spec['targets'] = {'target.bench.detail': {'position': [-2.15, -.15, .56], 'object': 'prop.bench.near'}}
    spec['look_mode'] = 'beauty'
    spec['look_note'] = 'CC0 material plus procedural dressing. Restyle is a separate camera-specific mode, not a claim of generated layout lock.'
    spec['cameras'] = create_kit(spec, scene_id='training')
    spec['versions'][args.version] = {'blend': f'{args.version}/{spec["id"]}_{args.version}.blend', 'approved': False,
                                      'description': 'Packed CC0 floor, complete prop groups, wall-clock dressing and default camera kit'}
    path.write_text(json.dumps(spec, indent=2) + '\n')
    # Use new shot revisions; none of the existing S020 proof files are edited.
    base = path.parent.parent / '_shots/demo/e2'
    requests = [
        ('S010', {'subject': list(spec['marks']), 'size': 'WS', 'lens_mm': 18, 'preset': 'locked'}),
        ('S020', {'subject': ['mark.maryam.stand'], 'size': 'MS', 'lens_mm': 24, 'preset': 'push_in', 'distance_m': .25,
                  'azimuth_deg': -20}),
        ('S030', {'subject': ['mark.hakon.stand'], 'size': 'MCU', 'lens_mm': 35, 'preset': 'locked'}),
    ]
    for sid, request in requests:
        frame_range = timing('wan', 3)
        request.update(name='cam.' + sid, axis=list(spec['marks']), side='right_of_axis')
        camera = solve(spec, request, frame_range, {'width': 432, 'height': 768})
        shot = {'shot_id': sid, 'location': {'id': spec['id'], 'version': args.version}, 'camera': camera,
                'light': 'day', 'range': frame_range, 'image': {'width': 432, 'height': 768},
                'marks': {'hakon': 'mark.hakon.stand', 'maryam': 'mark.maryam.stand'},
                'depth': {'near_m': .1, 'far_m': 15., 'polarity': 'near_white', 'calibrated': False},
                'evaluated_camera': 'camera_track.json'}
        folder = base / sid
        if (folder / 'manifest.json').exists():
            raise RuntimeError('Rendered shot revision already exists; do not overwrite it')
        folder.mkdir(parents=True, exist_ok=True)
        (folder / 'shot.json').write_text(json.dumps(shot, indent=2) + '\n')
    print('Prepared', args.version, 'with', len(spec['cameras']), 'solved library cameras and three new shot specs')


if __name__ == '__main__':
    main()
