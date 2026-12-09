"""Background sequence: wait for the existing walkthrough, review the set, rebuild and verify portable equivalence."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--spec', type=Path, required=True)
    ap.add_argument('--version', default='v002')
    ap.add_argument('--wait-unit', default='reelwright-location-walkaround-v002-v2.service')
    args = ap.parse_args()
    # This wait is in a durable worker, never in an HTTP request or a blocking chat tool call.
    while True:
        status = subprocess.check_output(['systemctl', '--user', 'show', args.wait_unit, '-p', 'ActiveState', '-p', 'MainPID', '-p', 'Result'], text=True)
        values = dict(line.split('=', 1) for line in status.splitlines() if '=' in line)
        if values.get('ActiveState') not in ('active', 'activating', 'deactivating'):
            if values.get('Result') != 'success':
                raise RuntimeError('Existing walkthrough job failed; inspect its exact log before continuing')
            break
        print('Waiting for existing walkthrough process', values.get('MainPID'), flush=True)
        time.sleep(15)
    path = args.spec.resolve()
    spec = json.loads(path.read_text())
    version = (path.parent / spec['versions'][args.version]['blend']).parent
    blend = version / Path(spec['versions'][args.version]['blend']).name
    work = ROOT / '.runtime/locations' / (spec['id'] + '_' + args.version + '_checks')
    work.mkdir(exist_ok=True)
    report_path = work / 'result.json'
    if report_path.exists():
        raise RuntimeError('Checks already completed; inspect the existing result')
    blender = str(Path.home() / '.local/bin/blender')
    script = str(ROOT / 'tools/locations/review_set.py')
    subprocess.run([blender, '-b', str(blend), '--python-exit-code', '1', '-P', script, '--', '--previews',
                    '--fingerprint-out', str(work / 'source.json')], check=True)
    # Packed portability: copy only the .blend, no images or relative asset tree.
    portable = work / 'portable'
    portable.mkdir(exist_ok=True)
    shutil.copy2(blend, portable / blend.name)
    subprocess.run([blender, '-b', str(portable / blend.name), '--python-exit-code', '1', '-P', script, '--',
                    '--fingerprint-out', str(work / 'portable.json')], check=True)
    rebuild = work / 'rebuilt'
    subprocess.run([blender, '-b', '--python-exit-code', '1', '-P', str(version / 'build.py'), '--',
                    '--spec', str(version / 'build_spec.json'), '--version', args.version, '--out', str(rebuild), '--no-previews'], check=True)
    subprocess.run([blender, '-b', str(rebuild / blend.name), '--python-exit-code', '1', '-P', script, '--',
                    '--fingerprint-out', str(work / 'rebuilt.json')], check=True)
    fingerprints = {key: json.loads((work / (key + '.json')).read_text()) for key in ['source', 'portable', 'rebuilt']}
    passed = len({item['scene_sha256'] for item in fingerprints.values()}) == 1
    report = {'passed': passed, 'location_id': spec['id'], 'version': args.version, 'fingerprints': fingerprints,
              'method': 'Fresh Blender loads of source, .blend-only copy without asset files, and rebuild using saved generator/inputs.'}
    report_path.write_text(json.dumps(report, indent=2) + '\n')
    (ROOT / 'docs/locations/production-reproducibility.json').write_text(json.dumps(report, indent=2) + '\n')
    if not passed:
        raise RuntimeError('Scene fingerprints differ; do not approve this version')
    print('Portable reload and scene-equivalent saved-generator rebuild passed', flush=True)


if __name__ == '__main__':
    main()
