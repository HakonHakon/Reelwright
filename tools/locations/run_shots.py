"""Durable batch for the three production-version shot passes; validates completed work instead of rerendering it."""
import argparse
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.metrics import validate_manifest


def wait_for_unit(unit):
    while True:
        text = subprocess.check_output(['systemctl', '--user', 'show', unit, '-p', 'ActiveState', '-p', 'MainPID', '-p', 'Result'], text=True)
        values = dict(line.split('=', 1) for line in text.splitlines() if '=' in line)
        if values.get('ActiveState') not in ('active', 'activating', 'deactivating'):
            if values.get('Result') != 'success':
                raise RuntimeError(f'Existing dependency {unit} failed; inspect its log')
            return
        print('Waiting on existing', unit, 'PID', values.get('MainPID'), flush=True)
        time.sleep(15)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--spec', type=Path, required=True)
    ap.add_argument('--version', default='v002')
    ap.add_argument('--shots', type=Path, required=True)
    ap.add_argument('--wait-unit')
    args = ap.parse_args()
    if args.wait_unit:
        wait_for_unit(args.wait_unit)
    spec = json.loads(args.spec.read_text())
    blend = args.spec.resolve().parent / spec['versions'][args.version]['blend']
    report = {}
    for sid in ['S010', 'S020', 'S030']:
        folder = args.shots.resolve() / sid
        if not (folder / 'manifest.json').exists():
            print('Rendering', sid, args.version, flush=True)
            subprocess.run([str(Path.home() / '.local/bin/blender'), '-b', str(blend), '--python-exit-code', '1', '-P',
                            str(ROOT / 'tools/locations/render_shot.py'), '--', '--shot', str(folder / 'shot.json'), '--samples', '8'], check=True)
        report[sid] = validate_manifest(folder)
        if not report[sid]['passed']:
            raise RuntimeError(f'{sid} pass validation failed: {report[sid]["errors"]}')
        print('Verified', sid, flush=True)
    (ROOT / 'docs/locations/production-three-shot-passes.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Three production shot manifests verified', flush=True)


if __name__ == '__main__':
    main()
