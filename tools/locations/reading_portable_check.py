"""Portable reproduction check for the warm reading room before approval.

Verifies three fresh Blender loads share one scene fingerprint:
  1. the saved source .blend,
  2. a .blend-only copy with no asset tree (packed portability),
  3. a rebuild from the saved generator + build_spec.json.

Room-agnostic: uses the generic scene fingerprint, not the blue-room bench preview.
Writes reading-specific evidence so the blue-room production-reproducibility.json is untouched.
"""
import argparse
import json
from pathlib import Path
import shutil
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.blender_job import run_blender


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--version', default='v003')
    ap.add_argument('--state', type=Path, default=ROOT / '.runtime/locations/reading-portable-state.json')
    args = ap.parse_args()
    state_path = args.state.resolve()
    if state_path.exists():
        raise RuntimeError('Reading portable check exists; inspect its exact result before recovery')

    spec_path = ROOT / 'studio_data/locations/warm_reading_room/location.json'
    spec = json.loads(spec_path.read_text())
    version = (spec_path.parent / spec['versions'][args.version]['blend']).parent
    blend = version / Path(spec['versions'][args.version]['blend']).name
    work = ROOT / '.runtime/locations' / (spec['id'] + '_' + args.version + '_portable')
    work.mkdir(parents=True, exist_ok=True)
    report_path = work / 'result.json'
    if report_path.exists():
        raise RuntimeError('Portable result already exists; inspect it rather than overwriting evidence')

    state = {'status': 'fingerprinting_source', 'location_id': spec['id'], 'version': args.version}

    def save():
        state_path.write_text(json.dumps(state, indent=2) + '\n')

    save()
    script = str(ROOT / 'tools/locations/review_set.py')
    try:
        run_blender(['-b', str(blend), '--python-exit-code', '1', '-P', script, '--',
                     '--fingerprint-out', str(work / 'source.json')])
        state['status'] = 'fingerprinting_portable_copy'
        save()
        portable = work / 'portable'
        portable.mkdir(exist_ok=True)
        shutil.copy2(blend, portable / blend.name)
        run_blender(['-b', str(portable / blend.name), '--python-exit-code', '1', '-P', script, '--',
                     '--fingerprint-out', str(work / 'portable.json')])
        state['status'] = 'rebuilding_from_saved_generator'
        save()
        rebuild = work / 'rebuilt'
        run_blender(['-b', '--python-exit-code', '1', '-P', str(version / 'build.py'), '--',
                     '--spec', str(version / 'build_spec.json'), '--version', args.version,
                     '--out', str(rebuild), '--no-previews'])
        run_blender(['-b', str(rebuild / blend.name), '--python-exit-code', '1', '-P', script, '--',
                     '--fingerprint-out', str(work / 'rebuilt.json')])
        fingerprints = {key: json.loads((work / (key + '.json')).read_text())
                        for key in ('source', 'portable', 'rebuilt')}
        packed_ok = all(not item['unpacked_images'] for item in fingerprints.values())
        passed = packed_ok and len({item['scene_sha256'] for item in fingerprints.values()}) == 1
        report = {'passed': passed, 'packed_assets': packed_ok, 'location_id': spec['id'],
                  'version': args.version, 'fingerprints': fingerprints,
                  'method': 'Fresh Blender loads of source, .blend-only copy without asset files, '
                            'and rebuild using the saved generator/inputs; generic scene fingerprint.'}
        report_path.write_text(json.dumps(report, indent=2) + '\n')
        (ROOT / 'docs/locations/reading-reproducibility.json').write_text(json.dumps(report, indent=2) + '\n')
        state.update(status='passed' if passed else 'failed', report=str(report_path))
        save()
        if not passed:
            raise RuntimeError('Scene fingerprints differ or assets unpacked; do not approve this version')
        print('Reading-room portable reload and saved-generator rebuild passed', flush=True)
    except BaseException as exc:
        state.update(status='failed', error=str(exc), traceback=traceback.format_exc())
        save()
        raise


if __name__ == '__main__':
    main()
