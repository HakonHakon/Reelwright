"""Run the installed depth preprocessor and fit one fixed transfer from metric Blender Z for a whole shot."""
import argparse
import hashlib
import json
from pathlib import Path
import sys

import cv2
import numpy as np
import OpenEXR
import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, settings
from tools.locations.metrics import validate_manifest


def raw_depth(path):
    with OpenEXR.File(str(path)) as file:
        arr = next(iter(file.channels().values())).pixels.copy()
    return arr[:, :, 0] if arr.ndim == 3 else arr


def calibrate(folder, c, *, run=None):
    """Calibrate a validated shot with the caller's Comfy client/cancellation policy."""
    folder = Path(folder).resolve()
    dest = folder / 'depth_calibration'
    if (dest / 'calibration.json').exists():
        raise RuntimeError('Calibration exists; inspect it rather than submitting a duplicate run')
    result = validate_manifest(folder)
    if not result['passed']:
        raise RuntimeError(result['errors'])
    dest.mkdir(exist_ok=True)
    image_name = c.upload(str(folder / 'first.png'), f'locations_{folder.name}_depth_reference.png')
    workflow = {'1': {'class_type': 'LoadImage', 'inputs': {'image': image_name}},
                '2': {'class_type': 'DepthAnythingV2Preprocessor', 'inputs': {
                    'image': ['1', 0], 'ckpt_name': 'depth_anything_v2_vits.pth', 'resolution': 512}},
                '3': {'class_type': 'SaveImage', 'inputs': {'images': ['2', 0], 'filename_prefix': 'locations/depth_calibration'}}}
    generated = (run or c.run)(workflow)
    c.download(generated['images'][0], str(dest / 'preprocessor.png'))
    manifest = json.loads((folder / 'manifest.json').read_text())
    shot = json.loads((folder / 'shot.json').read_text())
    first = manifest['range']['first']
    raw = raw_depth(folder / 'depth_raw' / f'{first:04d}.exr')
    target = cv2.imread(str(dest / 'preprocessor.png'), cv2.IMREAD_GRAYSCALE)
    target = cv2.resize(target, (raw.shape[1], raw.shape[0]), interpolation=cv2.INTER_LINEAR).astype(np.float64) / 255
    valid = np.isfinite(raw) & (raw > .05) & (raw < 1000)
    z, y = raw[valid].astype(np.float64), target[valid]
    candidates = []
    for curve, x in [('linear_z', z), ('inverse_z', 1 / z)]:
        corr = float(np.corrcoef(x, y)[0, 1])
        matrix = np.stack([x, np.ones_like(x)], axis=1)
        coeff, *_ = np.linalg.lstsq(matrix, y, rcond=None)
        mae = float(np.mean(np.abs(matrix @ coeff - y)))
        candidates.append({'curve': curve, 'a': float(coeff[0]), 'b': float(coeff[1]),
                           'correlation': corr, 'mae_8bit': mae * 255})
    fit = min(candidates, key=lambda row: row['mae_8bit'])
    if not np.isfinite(fit['correlation']) or abs(fit['correlation']) < .4:
        raise RuntimeError(f'Depth/preprocessor relationship is too weak to calibrate: {candidates}')
    # The same physical clipping bounds and coefficients are used for every frame, without per-frame normalization.
    near, far = shot['depth']['near_m'], shot['depth']['far_m']
    outputs = dest / 'control'
    outputs.mkdir(exist_ok=True)
    records = []
    for path in sorted((folder / 'depth_raw').glob('*.exr')):
        raw = raw_depth(path)
        clipped = np.clip(raw, near, far)
        x = 1 / clipped if fit['curve'] == 'inverse_z' else clipped
        mapped = np.clip(fit['a'] * x + fit['b'], 0, 1)
        # Out-of-world background is the far-depth value, never a per-frame contrast extremum.
        image = np.rint(mapped * 65535).astype(np.uint16)
        output = outputs / (path.stem + '.png')
        cv2.imwrite(str(output), image)
        records.append({'file': output.name, 'sha256': hashlib.sha256(output.read_bytes()).hexdigest()})
    report = {'passed': True, 'preprocessor': 'DepthAnythingV2Preprocessor', 'checkpoint': 'depth_anything_v2_vits.pth',
              'prompt_ids': c.run_log, 'candidates': candidates, 'fixed_fit': fit,
              'near_m': near, 'far_m': far, 'per_frame_normalization': False,
              'polarity': 'near_white' if (fit['a'] > 0) == (fit['curve'] == 'inverse_z') else 'near_black',
              'source_manifest_sha256': hashlib.sha256((folder / 'manifest.json').read_bytes()).hexdigest(),
              'frames': records, 'note': 'External calibration revision; original shot/pass manifest remains unchanged.'}
    (dest / 'calibration.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Calibrated real preprocessor against metric depth:', fit, flush=True)
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--report-out', type=Path, default=ROOT / 'docs/locations/depth-calibration.json')
    args = ap.parse_args()
    s = settings.load()
    c = beatfilm._comfy(s)
    queue = requests.get(f'{c.base}/queue', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI is busy; leave the existing job running')
    report = calibrate(args.shot, c)
    args.report_out.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
