"""Sequential real fair comparison after physical placement, matte refinement and the existing GPU work."""
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]


def main():
    for unit in ['reelwright-location-retarget-refine.service', 'reelwright-location-walkthrough-dense.service']:
        while True:
            raw = subprocess.check_output(['systemctl', '--user', 'show', unit, '-p', 'ActiveState'], text=True).strip()
            if raw not in ('ActiveState=active', 'ActiveState=activating', 'ActiveState=deactivating'):
                break
            print('Waiting for existing unit', unit, flush=True)
            time.sleep(15)
    shot = ROOT / 'studio_data/locations/_shots/demo/e3/S020'
    refined = json.loads((shot / 'proof_retarget_refined/result.json').read_text())
    if not refined['identity_all_frames_passed'] or not refined['outside_mask_equal']:
        raise RuntimeError('Refined native take failed its identity/background checks')
    python = str(ROOT / '.venv/bin/python')
    if not (shot / 'depth_calibration/calibration.json').exists():
        subprocess.run([python, str(ROOT / 'tools/locations/calibrate_depth.py'), '--shot', str(shot),
                        '--report-out', str(ROOT / 'docs/locations/e3-depth-calibration.json')], check=True)
    subprocess.run([python, str(ROOT / 'tools/locations/compare_video.py'), '--shot', str(shot),
                    '--source', 'proof_retarget_refined', '--out', 'proof_compare_retarget', '--seed', '80208100'], check=True)
    # Keep model output and later matte processing as distinct, inspectable stages.
    print('Improved fair model comparison complete. Run native postprocessing and stand-in-depth variant next.', flush=True)


if __name__ == '__main__':
    main()
