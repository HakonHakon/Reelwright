"""Durable second-room metadata rebuild and full variant/walkthrough verification, before approval."""
import json
import argparse
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.blender_job import run_blender


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--version', default='v002')
    parser.add_argument('--state', type=Path, default=ROOT / '.runtime/locations/reading-validation-state.json')
    args = parser.parse_args()
    path = args.state.resolve()
    if path.exists():
        raise RuntimeError('Reading validation exists; inspect its exact job before recovery')
    spec = ROOT / 'studio_data/locations/warm_reading_room/location.json'
    folder = spec.parent / args.version
    state = {'status': 'rebuilding_metadata', 'location_id': 'warm_reading_room', 'version': args.version}
    def save():
        path.write_text(json.dumps(state, indent=2) + '\n')
    save()
    try:
        run_blender(['-b', '--python-exit-code', '1', '-P', str(ROOT / 'tools/locations/build_location.py'),
                     '--', '--spec', str(spec), '--version', args.version, '--no-previews'])
        state['status'] = 'rendering_states_and_walkthrough'
        save()
        run_blender(['-b', str(folder / f'warm_reading_room_{args.version}.blend'), '--python-exit-code', '1',
                     '-P', str(ROOT / 'tools/locations/review_room.py')])
        state['status'] = 'rendered_needs_visual_portable_rebuild_and_approval'
        state['report'] = str(folder / 'previews/validation/report.json')
        save()
    except BaseException as exc:
        state.update(status='failed', error=str(exc), traceback=traceback.format_exc())
        save()
        raise


if __name__ == '__main__':
    main()
