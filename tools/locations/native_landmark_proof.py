"""Promote the reviewed feature-rich camera scout to a native shot and run the existing actor/video proof."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.metrics import validate_manifest
from tools.locations.evaluate_proof import landmarks


def main():
    source = ROOT / 'studio_data/locations/_shots/demo/e2/S020'
    scout = ROOT / 'studio_data/locations/_shots/demo/camera_scouts_v002/scout_00'
    folder = ROOT / 'studio_data/locations/_shots/demo/e3/S020'
    folder.mkdir(parents=True, exist_ok=True)
    if not (folder / 'shot.json').exists():
        shot = json.loads((source / 'shot.json').read_text())
        camera = json.loads((scout / 'shot.json').read_text())['camera']
        camera['name'] = 'cam.S020_SHIFTED_PUSH'
        shot['camera'] = camera
        shot['camera_selection'] = {'scout': 'scout_00', 'reason': '12 stable genuine background features; shifted intrinsics verified against Blender'}
        (folder / 'shot.json').write_text(json.dumps(shot, indent=2) + '\n')
    blend = ROOT / 'studio_data/locations/blue_training_room/v002/blue_training_room_v002.blend'
    if not (folder / 'manifest.json').exists():
        subprocess.run([str(Path.home() / '.local/bin/blender'), '-b', str(blend), '--python-exit-code', '1', '-P',
                        str(ROOT / 'tools/locations/render_shot.py'), '--', '--shot', str(folder / 'shot.json'), '--samples', '8'], check=True)
    result = validate_manifest(folder)
    if not result['passed']:
        raise RuntimeError(result['errors'])
    shot = json.loads((folder / 'shot.json').read_text())
    track = json.loads((folder / 'camera_track.json').read_text())
    points = landmarks(folder, track, shot)
    if len(points) < 6:
        raise RuntimeError(f'Actual native shot has only {len(points)} stable landmarks; do not spend a video generation yet')
    print('Native shifted camera has sufficient surface landmarks:', len(points), flush=True)
    python = str(ROOT / '.venv/bin/python')
    subprocess.run([python, str(ROOT / 'tools/locations/proof.py'), '--shot', str(folder), '--attempt', 'proof_shifted',
                    '--profile-reference', '--seed', '80206040'], check=True)
    subprocess.run([python, str(ROOT / 'tools/locations/evaluate_proof.py'), '--shot', str(folder), '--attempt', 'proof_shifted',
                    '--out', str(ROOT / 'docs/locations/v002-shifted-camera-proof.json')], check=True)
    print('Native shifted-camera proof complete; inspect actual generation and measured camera coverage', flush=True)


if __name__ == '__main__':
    main()
