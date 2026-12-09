"""Prepare a higher-resolution native locked wide, preserving small-face checks rather than relaxing them."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.blender_job import run_blender
from tools.locations.metrics import validate_manifest
from tools.locations.proof import write


def main():
    source = ROOT / 'studio_data/locations/_shots/demo/e2/S010'
    target = ROOT / 'studio_data/locations/_shots/demo/e4/S010_LOCKED'
    target.mkdir(parents=True, exist_ok=True)
    if not (target / 'shot.json').exists():
        shot = json.loads((source / 'shot.json').read_text())
        shot['shot_id'] = 'S010_LOCKED_WIDE'
        shot['range'] = {'model': 'infinitetalk', 'first': 1, 'last': 75, 'fps': 25,
                         'motion_seconds': 74 / 25, 'encoded_seconds': 3.}
        shot['image'] = {'width': 576, 'height': 1024}
        first = shot['camera']['frames'][0]
        shot['camera'].update(name='cam.S010_DIALOGUE_WIDE', preset='locked')
        shot['camera']['frames'] = [{**first, 'frame': frame, 'time': (frame - 1) / 25} for frame in range(1, 76)]
        shot['resolution_reason'] = 'Original wide face widths31–32px fell below existing MIN_FACE32. Increase native render/model resolution instead of lowering the face quality threshold.'
        write(target / 'shot.json', shot)
    if not (target / 'manifest.json').exists():
        run_blender(['-b', str(ROOT / 'studio_data/locations/blue_training_room/v002/blue_training_room_v002.blend'),
                     '--python-exit-code', '1', '-P', str(ROOT / 'tools/locations/render_shot.py'), '--',
                     '--shot', str(target / 'shot.json'), '--samples', '16', '--static-hold'])
    report = validate_manifest(target)
    write(ROOT / 'docs/locations/wide-native-passes.json', report)
    if not report['passed']:
        raise RuntimeError(report['errors'])
    subprocess.run([str(ROOT / '.venv/bin/python'), str(ROOT / 'tools/locations/wide_keyframe.py'),
                    '--shot', str(target), '--attempt', 'wide_proof02',
                    '--reuse-raw', str(source / 'wide_proof01/people.png')], check=True)
    print('Native wide keyframe complete; inspect unchanged identity thresholds, contact and final pixels', flush=True)


if __name__ == '__main__':
    main()
