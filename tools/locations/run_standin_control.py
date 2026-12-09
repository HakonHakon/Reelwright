"""Test the required stand-in-depth variant with the identical calibrated transfer, keyframes, seed and prompt."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
import OpenEXR

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.blender_job import run_blender
from tools.locations.proof import write


def main():
    folder = ROOT / 'studio_data/locations/_shots/demo/e3/S020'
    out = folder / 'standin_depth'
    out.mkdir(exist_ok=True)
    if not (out / 'guides.json').exists():
        run_blender(['-b', str(ROOT / 'studio_data/locations/blue_training_room/v002/blue_training_room_v002.blend'),
                     '--python-exit-code', '1', '-P', str(ROOT / 'tools/locations/render_actor_guides.py'), '--',
                     '--shot', str(folder / 'shot.json'), '--out', str(out), '--native'])
    calibration_path = out / 'calibration.json'
    if not calibration_path.exists():
        clean_path = folder / 'depth_calibration/calibration.json'
        calibration = json.loads(clean_path.read_text())
        fit = calibration['fixed_fit']
        guide = json.loads((out / 'guides.json').read_text())
        controls = out / 'control'
        controls.mkdir(exist_ok=True)
        records = []
        for number in guide['frames']:
            raw_path = out / 'depth_raw' / f'{number:04d}.exr'
            with OpenEXR.File(str(raw_path)) as file:
                raw = next(iter(file.channels().values())).pixels.copy()
                if raw.ndim == 3:
                    raw = raw[:, :, 0]
            clipped = np.clip(raw, calibration['near_m'], calibration['far_m'])
            x = 1 / clipped if fit['curve'] == 'inverse_z' else clipped
            image = np.rint(np.clip(fit['a'] * x + fit['b'], 0, 1) * 65535).astype(np.uint16)
            path = controls / f'{number:04d}.png'
            cv2.imwrite(str(path), image)
            records.append({'file': path.name, 'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                            'raw_depth_sha256': hashlib.sha256(raw_path.read_bytes()).hexdigest()})
        calibration.update(frames=records, includes_standins=True,
                           clean_calibration_sha256=hashlib.sha256(clean_path.read_bytes()).hexdigest(),
                           note='Same fixed physical clipping/transfer as clean-room depth; only actual actor stand-ins added')
        write(calibration_path, calibration)
    python = str(ROOT / '.venv/bin/python')
    subprocess.run([python, str(ROOT / 'tools/locations/compare_video.py'), '--shot', str(folder),
                    '--source', 'proof_retarget_refined', '--out', 'proof_compare_standins', '--seed', '80208100',
                    '--calibration', str(calibration_path), '--control-only'], check=True)
    subprocess.run([python, str(ROOT / 'tools/locations/postprocess_comparison.py'), '--shot', str(folder),
                    '--attempt', 'proof_compare_standins', '--takes', 'wan_fun_control',
                    '--report-out', str(ROOT / 'docs/locations/standin-depth-comparison.json')], check=True)
    print('Actual stand-in-depth variant complete; inspect acting and measured camera/identity against the clean-depth arm', flush=True)


if __name__ == '__main__':
    main()
