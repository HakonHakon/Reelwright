"""Measure native-frame proof takes against the clean sequence, including projected 3D landmarks."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

import cv2
import numpy as np
import OpenEXR

from tools.locations.metrics import background_metrics


def camera_intrinsics(camera, image_size, sensor_height):
    """Blender VERTICAL sensor fit, including its height-relative horizontal/vertical sensor shifts."""
    width, height = image_size
    shift = camera.get('shift', [0, 0])
    return height * camera['lens_mm'] / sensor_height, width / 2 - shift[0] * height, height / 2 + shift[1] * height


def load8(path):
    image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    if image is None:
        raise ValueError(f'Missing image {path}')
    return (image // 257).astype(np.uint8) if image.dtype == np.uint16 else image


def landmarks(folder, track, shot):
    """Lift texture corners from exact metric Z, then project the same 3D points for every shot frame."""
    first = f'{shot["range"]["first"]:04d}'
    image = load8(folder / 'rgb_clean' / f'{first}.png')
    mask = np.full(image.shape[:2], 255, np.uint8)
    for path in (folder / 'mattes').glob(f'actor.*/{first}.png'):
        actor = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        mask[cv2.dilate(actor, np.ones((21, 21), np.uint8)) > 0] = 0
    corners = cv2.goodFeaturesToTrack(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), 256, .03, 12, mask=mask)
    if corners is None:
        return []
    with OpenEXR.File(str(folder / 'depth_raw' / f'{first}.exr')) as exr:
        depth = next(iter(exr.channels().values())).pixels
        if depth.ndim == 3:
            depth = depth[:, :, 0]
    matrix = np.array(track[0]['matrix_world'])
    h, w = image.shape[:2]
    first_camera = {**track[0], 'shift': track[0].get('shift', shot['camera'].get('shift', [0, 0]))}
    f, cx, cy = camera_intrinsics(first_camera, (w, h), shot['camera']['sensor_height_mm'])
    # Select genuine surface features visible throughout the move, not features that leave the frame halfway in.
    samples = sorted({round(t * (len(track) - 1)) for t in [0, .25, .5, .75, 1]})
    visibility = []
    for index in samples:
        frame = track[index]['frame']
        with OpenEXR.File(str(folder / 'depth_raw' / f'{frame:04d}.exr')) as exr:
            z = next(iter(exr.channels().values())).pixels.copy()
            if z.ndim == 3:
                z = z[:, :, 0]
        excluded = np.zeros((h, w), np.uint8)
        for path in (folder / 'mattes').glob(f'actor.*/{frame:04d}.png'):
            excluded = cv2.bitwise_or(excluded, cv2.imread(str(path), cv2.IMREAD_GRAYSCALE))
        excluded = cv2.dilate(excluded, np.ones((21, 21), np.uint8))
        intrinsic = camera_intrinsics({**track[index], 'shift': track[index].get('shift', shot['camera'].get('shift', [0, 0]))},
                                      (w, h), shot['camera']['sensor_height_mm'])
        visibility.append((np.linalg.inv(np.array(track[index]['matrix_world'])), z, excluded, intrinsic))
    points = []
    for x, y in corners.reshape(-1, 2):
        z = float(depth[int(round(y)), int(round(x))])
        if not .1 < z < 100:
            continue
        # Blender Z is optical-axis depth, not Euclidean ray distance (verified against rear-wall geometry).
        local = np.array([(float(x) + .5 - cx) * z / f, -(float(y) + .5 - cy) * z / f, -z, 1.])
        point = matrix @ local
        visible = True
        for inv, observed, excluded, intrinsic in visibility:
            focal, center_x, center_y = intrinsic
            p = inv @ point
            if p[2] >= -.05:
                visible = False
                break
            u, v = center_x + focal * p[0] / -p[2] - .5, center_y - focal * p[1] / -p[2] - .5
            if not 14 < u < w - 14 or not 14 < v < h - 14:
                visible = False
                break
            col, row = int(round(u)), int(round(v))
            if excluded[row, col] or abs(float(observed[row, col]) + p[2]) > max(.05, -.02 * p[2]):
                visible = False
                break
        if not visible:
            continue
        points.append({'name': f'feature.{len(points):02d}', 'world': point[:3].tolist(), 'source_pixel': [float(x), float(y)]})
        if len(points) >= 12:
            break
    return points


def adherence(clean, take, mask, camera, points, sensor_height):
    matrix = np.linalg.inv(np.array(camera['matrix_world']))
    h, w = clean.shape[:2]
    focal, cx, cy = camera_intrinsics(camera, (w, h), sensor_height)
    projected, names = [], []
    for point in points:
        p = matrix @ np.array([*point['world'], 1.])
        if p[2] >= -.05:
            continue
        x, y = cx + focal * p[0] / -p[2] - .5, cy - focal * p[1] / -p[2] - .5
        if 12 < x < w - 12 and 12 < y < h - 12 and not mask[int(y), int(x)]:
            projected.append([x, y])
            names.append(point['name'])
    if not projected:
        return {'mean_error_px': None, 'tracked_landmarks': 0, 'status': 'insufficient_landmarks'}
    initial = np.array(projected, np.float32).reshape(-1, 1, 2)
    a, b = cv2.cvtColor(clean, cv2.COLOR_BGR2GRAY), cv2.cvtColor(take, cv2.COLOR_BGR2GRAY)
    tracked, status, error = cv2.calcOpticalFlowPyrLK(a, b, initial, None, winSize=(25, 25), maxLevel=3)
    back, back_status, _ = cv2.calcOpticalFlowPyrLK(b, a, tracked, None, winSize=(25, 25), maxLevel=3)
    rows = []
    for i, name in enumerate(names):
        valid = bool(status[i, 0] and back_status[i, 0] and np.linalg.norm(back[i] - initial[i]) < 2 and error[i, 0] < 35)
        if valid:
            x, y = tracked[i, 0]
            if not 0 <= x < w or not 0 <= y < h or mask[int(y), int(x)]:
                valid = False
        rows.append({'name': name, 'projected': initial[i, 0].tolist(), 'tracked': tracked[i, 0].tolist(),
                     'reliable': valid, 'error_px': float(np.linalg.norm(tracked[i] - initial[i])) if valid else None})
    errors = [r['error_px'] for r in rows if r['reliable']]
    return {'mean_error_px': float(np.mean(errors)) if errors else None, 'tracked_landmarks': len(errors),
            'status': 'measured' if len(errors) >= 6 else 'insufficient_landmarks', 'landmarks': rows}


def evaluate(folder, attempt='proof'):
    folder = Path(folder)
    shot = json.loads((folder / 'shot.json').read_text())
    track = json.loads((folder / 'camera_track.json').read_text())
    points = landmarks(folder, track, shot)
    proof = folder / attempt
    state = json.loads((proof / 'state.json').read_text())
    count = shot['range']['last'] - shot['range']['first'] + 1
    sampled = sorted({round(v * (count - 1)) for v in [0, .25, .5, .75, 1]})
    report = {'shot': shot['shot_id'], 'fps': shot['range']['fps'], 'frames': count,
              'landmark_method': 'Features lifted with Blender metric Z, projected with evaluated camera matrices, '
                                 'then matched clean-to-take with forward/backward Lucas-Kanade; fewer than 6 reliable tracks is inconclusive.',
              'world_landmarks': points, 'takes': {},
              'keyframe_checks': state['stages'].get('keyframe_checks'),
              'lpips': {'status': 'not_run'},
              'wan_fun_control': {'status': 'not_in_this_take', 'reason': 'See the separate real control comparison; this evaluator measures FLF/composite only.'},
              'ltx_control': {'status': 'not_run', 'reason': 'installed alternative requires runtime proof'},
              'infinitetalk': {'status': 'not_run', 'reason': 'locked dialogue proof pending'}}
    for name, directory in [('wan_flf', 'wan_frames'), ('locked_composite', 'locked_composite')]:
        rows = []
        for index in sampled:
            number = shot['range']['first'] + index
            filename = f'{number:04d}.png'
            clean = load8(folder / 'rgb_clean' / filename)
            take = load8(proof / directory / filename)
            mask = cv2.imread(str(proof / 'video_masks' / filename), cv2.IMREAD_GRAYSCALE)
            if mask is None:
                raise ValueError('Missing actor segmentation for metrics')
            for path in (folder / 'mattes').glob(f'actor.*/{filename}'):
                mask = cv2.bitwise_or(mask, cv2.imread(str(path), cv2.IMREAD_GRAYSCALE))
            rows.append({'frame': number, 'time': index / shot['range']['fps'],
                         **background_metrics(clean, take, mask),
                         'camera_adherence': adherence(clean, take, mask, track[index], points, shot['camera']['sensor_height_mm'])})
        report['takes'][name] = {'samples': rows, 'mean_masked_ssim': float(np.mean([r['masked_ssim'] for r in rows])),
                                 'all_outside_mask_equal': all(r['outside_mask_equal'] for r in rows)}
    # This report cannot approve itself: contacts/eyelines, identity through video, temporal quality and alternate routes remain.
    report['app_gate'] = {'passed': False, 'reason': 'Requires full audiovisual review, identity through video and remaining control/dialogue comparison.'}
    return report


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--attempt', default='proof')
    args = ap.parse_args()
    report = evaluate(args.shot, args.attempt)
    args.out.write_text(json.dumps(report, indent=2) + '\n')
    print('Wrote measured proof:', args.out)


if __name__ == '__main__':
    main()
