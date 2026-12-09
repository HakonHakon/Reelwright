"""Check actual geometry boundaries after restyling; material texture changes do not count as structural edges."""
import cv2
import json
import numpy as np
import OpenEXR


def structural_layout(shot_folder, candidate, frame=None):
    from pathlib import Path
    folder = Path(shot_folder)
    shot = json.loads((folder / 'shot.json').read_text())
    first = shot['range']['first'] if frame is None else frame
    target = cv2.imread(str(candidate), cv2.IMREAD_COLOR)
    floor = cv2.imread(str(folder / f'mattes/floor/{first:04d}.png'), cv2.IMREAD_GRAYSCALE)
    with OpenEXR.File(str(folder / f'depth_raw/{first:04d}.exr')) as file:
        z = next(iter(file.channels().values())).pixels.copy()
        if z.ndim == 3:
            z = z[:, :, 0]
    if target is None or floor is None or target.shape[:2] != z.shape or floor.shape != z.shape:
        raise ValueError('Restyle/depth/matte dimensions disagree')
    valid = (np.isfinite(z) & (z > .05) & (z < 1000)).astype(np.uint8)
    safe = cv2.erode(valid, np.ones((3, 3), np.uint8)) > 0
    finite = np.where(valid, z, 0)
    dx = cv2.Sobel(finite, cv2.CV_32F, 1, 0, ksize=3) / 8
    dy = cv2.Sobel(finite, cv2.CV_32F, 0, 1, ksize=3) / 8
    expected = ((np.hypot(dx, dy) > .025) & safe).astype(np.uint8) * 255
    expected = cv2.bitwise_or(expected, cv2.Canny(floor, 70, 150))
    expected[:12] = expected[-12:] = 0
    expected[:, :12] = expected[:, -12:] = 0
    count = int((expected > 0).sum())
    if count < 50:
        return {'passed': False, 'status': 'insufficient_structural_boundaries', 'pixels': count}
    observed = cv2.Canny(cv2.cvtColor(target, cv2.COLOR_BGR2GRAY), 70, 150)
    distances = cv2.distanceTransform(255 - observed, cv2.DIST_L2, 5)[expected > 0]
    coverage = float((distances <= 4).mean())
    p95 = float(np.percentile(distances, 95))
    passed = coverage >= .75 and p95 <= .03 * np.hypot(*z.shape)
    return {'passed': bool(passed), 'status': 'measured', 'pixels': count,
            'coverage_within_4px': coverage, 'mean_distance_px': float(distances.mean()), 'p95_distance_px': p95,
            'thresholds': {'minimum_coverage': .75, 'maximum_p95_diagonal_fraction': .03},
            'method': 'Metric-depth discontinuities and floor boundaries against candidate Canny; source wood grain is excluded.'}
