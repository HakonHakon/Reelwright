"""Validate rendered files, quantify reference match and compare masked video backgrounds."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import cv2
import numpy as np


def validate_manifest(folder):
    folder = Path(folder).resolve()
    manifest = json.loads((folder / 'manifest.json').read_text())
    errors = []
    entries = manifest['files']
    paths = [f['path'] for f in entries]
    if len(paths) != len(set(paths)):
        errors.append('duplicate paths')
    for item in entries:
        path = (folder / item['path']).resolve()
        if not path.is_relative_to(folder) or not path.is_file():
            errors.append(f'missing or unsafe file: {item["path"]}')
        elif hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
            errors.append(f'hash mismatch: {item["path"]}')
    rng, image = manifest['range'], manifest['image']
    numbers = set(range(rng['first'], rng['last'] + 1))
    sequences = ['rgb_clean', 'blocking', 'depth_raw', 'depth_model', 'normals', 'mattes/floor']
    sequences += [f'mattes/actor.{actor}' for actor in manifest.get('actors', {})]
    sequences += [str(p.relative_to(folder)) for p in (folder / 'mattes').glob('occ.*') if p.is_dir()]
    shot = json.loads((folder / 'shot.json').read_text())
    if shot.get('contact_shadows'):
        sequences += ['rgb_shadow', 'contact_shadow']
    if shot.get('occlusion', {}).get('method') == 'blocking_depth_v1' and manifest.get('actors'):
        sequences += ['blocking_unoccluded', 'actor_depth_raw', 'mattes/foreground_geometry']
        if manifest.get('occlusion', {}).get('method') != 'blocking_depth_v1':
            errors.append('missing automatic foreground evidence')
    for key in ('range', 'image', 'location', 'shot_id', 'depth'):
        if manifest.get(key) != shot.get(key):
            errors.append(f'manifest disagrees with shot: {key}')
    if manifest.get('prop_state', 'default') != shot.get('prop_state', 'default'):
        errors.append('manifest disagrees with shot: prop_state')
    count = len(numbers)
    if (rng.get('model') == 'wan' and (rng.get('fps') != 16 or (count - 1) % 4)
            or rng.get('model') == 'ltx' and (count - 1) % 8):
        errors.append('invalid model timing')
    near, far = manifest['depth']['near_m'], manifest['depth']['far_m']
    if not 0 <= near < far or manifest['depth']['polarity'] not in ('near_white', 'near_black'):
        errors.append('invalid fixed depth mapping')
        return {'passed': False, 'errors': errors, 'sequences': {}}
    expected_actors = {name for name, mark in shot['marks'].items() if mark in shot['camera']['subject']}
    samples = {}
    for sequence in sequences:
        ext = '.exr' if sequence in ('depth_raw', 'actor_depth_raw') else '.png'
        files = sorted((folder / sequence).glob('*' + ext))
        try:
            actual = {int(p.stem) for p in files}
        except ValueError:
            errors.append(f'invalid frame names: {sequence}')
            continue
        if actual != numbers or len(files) != len(numbers):
            errors.append(f'frame range mismatch: {sequence}')
        nonempty, ranges = [], []
        for path in files:
            if str(path.relative_to(folder)) not in paths:
                errors.append(f'pass not covered by manifest hashes: {path.relative_to(folder)}')
            if path.suffix == '.exr':
                import OpenEXR
                try:
                    with OpenEXR.File(str(path)) as exr:
                        arr = next(iter(exr.channels().values())).pixels
                        if arr.ndim == 3:
                            arr = arr[:, :, 0]
                        if arr.shape != (image['height'], image['width']):
                            errors.append(f'raw depth size mismatch: {path.name}')
                            continue
                        valid = np.isfinite(arr) & (arr > 0) & (arr < 1e8)
                        if sequence == 'actor_depth_raw':
                            if not np.all(np.isfinite(arr)) or valid.mean() <= .001:
                                errors.append(f'invalid actor-only depth: {path.name}')
                            from tools.locations.occlusion import foreground_mask
                            with OpenEXR.File(str(folder / 'depth_raw' / path.name)) as clean_exr:
                                clean = next(iter(clean_exr.channels().values())).pixels
                                if clean.ndim == 3:
                                    clean = clean[:, :, 0]
                            expected_mask = foreground_mask(clean, arr, radius=min(32, max(2, round(image['width']*.015))))
                            saved_mask = cv2.imread(str(folder / 'mattes/foreground_geometry' / (path.stem+'.png')), cv2.IMREAD_GRAYSCALE)
                            if saved_mask is None or not np.array_equal(saved_mask, expected_mask):
                                errors.append(f'foreground matte disagrees with metric depth: {path.name}')
                            continue
                        # Blender's background sentinel is 1e10: it must not make flat geometry pass.
                        if not np.all(np.isfinite(arr)) or valid.mean() < .95 or np.ptp(arr[valid]) < .01:
                            errors.append(f'invalid or flat metric depth: {path.name}')
                        model = cv2.imread(str(folder / 'depth_model' / (path.stem + '.png')), cv2.IMREAD_UNCHANGED)
                        if model is not None and model.shape == arr.shape:
                            expected = np.clip((arr - near) / (far - near), 0, 1)
                            if manifest['depth']['polarity'] == 'near_white':
                                expected = 1 - expected
                            error = np.mean(np.abs(model.astype(np.float64) - expected * 65535))
                            if not np.isfinite(error) or error > 2:
                                errors.append(f'model depth disagrees with fixed metric mapping: {path.name}')
                except (OSError, RuntimeError, ValueError, StopIteration) as exc:
                    errors.append(f'unreadable metric depth: {path.name}: {exc}')
                continue
            arr = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
            if arr is None or arr.shape[:2] != (image['height'], image['width']):
                errors.append(f'invalid image size: {sequence}/{path.name}')
                continue
            nonempty.append(float((arr > 0).mean()))
            if sequence in ('rgb_clean', 'blocking', 'rgb_shadow', 'blocking_unoccluded') and (arr.ndim != 3 or arr.shape[2] != 3 or arr.dtype != np.uint16):
                errors.append(f'expected 16-bit RGB: {sequence}/{path.name}')
            if sequence == 'contact_shadow':
                floor = cv2.imread(str(folder / 'mattes/floor' / path.name), cv2.IMREAD_GRAYSCALE)
                if arr.ndim != 2 or arr.dtype != np.uint16 or arr.min() < round(.3 * 65535):
                    errors.append(f'invalid16-bit contact factor: {path.name}')
                elif floor is None or floor.shape != arr.shape or np.any(arr[floor == 0] != 65535):
                    errors.append(f'contact shadow leaves the floor: {path.name}')
            if sequence == 'depth_model':
                ranges.append(int(arr.max()) - int(arr.min()))
                if arr.dtype != np.uint16:
                    errors.append('model depth is not 16-bit')
        if ranges and min(ranges) < 256:
            errors.append('flat model depth')
        if sequence.removeprefix('mattes/actor.') in expected_actors and nonempty and min(nonempty) <= .001:
            errors.append(f'actor outside framing: {sequence}')
        if shot.get('contact_shadows') and sequence == 'mattes/floor' and nonempty and max(nonempty) == 0:
            errors.append('contact-shadow shot has no visible floor matte')
        if sequence.startswith('mattes/occ.') and nonempty and max(nonempty) == 0:
            errors.append(f'empty expected occluder: {sequence}')
        samples[sequence] = {'frames': len(files), 'minimum_nonzero_fraction': min(nonempty, default=None),
                             'minimum_range': min(ranges, default=None)}
    track = json.loads((folder / 'camera_track.json').read_text())
    if [f['frame'] for f in track] != sorted(numbers):
        errors.append('camera track does not match rendered frames')
    return {'passed': not errors, 'errors': errors, 'sequences': samples,
            'depth_calibrated': manifest['depth'].get('calibrated', False)}


def reference_match(spec):
    camera = spec['reference_camera']
    matrix = np.array(camera['matrix_world'])
    inv = np.linalg.inv(matrix)
    width, height = camera['size']
    fx = width * camera['lens_mm'] / camera['sensor_width_mm']
    errors, rows = [], []
    for point in spec['landmarks']:
        p = inv @ np.array([*point['world'], 1])
        if p[2] >= 0:
            raise ValueError('Landmark is behind the reference camera')
        pixel = [width / 2 + fx * p[0] / -p[2], height / 2 - fx * p[1] / -p[2]]
        error = float(np.linalg.norm(np.array(pixel) - point['pixel']))
        rows.append({'name': point['name'], 'role': point['role'], 'projected': pixel, 'error_px': error})
        errors.append(error)
    diagonal = float(np.hypot(width, height))
    mean = float(np.mean(errors))
    held = [r['error_px'] for r in rows if r['role'] == 'held_out']
    return {'passed': mean / diagonal < .03 and max(errors) / diagonal < .03,
            'mean_error_px': mean, 'held_out_mean_px': float(np.mean(held)) if held else None,
            'mean_error_diagonal_fraction': mean / diagonal, 'landmarks': rows}


def composite(plate, actor, mask, dest, occluders=None, contact_shadow=None):
    """Paste actors and an optional rendered floor-shadow factor; preserve all pixels outside their union."""
    base = cv2.imread(str(plate), cv2.IMREAD_UNCHANGED)
    edited = cv2.imread(str(actor), cv2.IMREAD_COLOR)
    alpha = cv2.imread(str(mask), cv2.IMREAD_GRAYSCALE)
    if base is None or edited is None or alpha is None or base.shape[:2] != edited.shape[:2] or alpha.shape != base.shape[:2]:
        raise ValueError('Plate, generated actor and mask must have the same dimensions')
    if not np.any(alpha):
        raise ValueError('Empty actor mask')
    if base.dtype == np.uint16:
        edited = edited.astype(np.uint16) * 257
    alpha = alpha.astype(np.float32) / 255
    allowed = alpha > 0
    background = base
    shadow_fraction = 0.
    if contact_shadow is not None:
        factor = cv2.imread(str(contact_shadow), cv2.IMREAD_UNCHANGED)
        if factor is None or factor.shape != alpha.shape or factor.dtype not in (np.uint8, np.uint16):
            raise ValueError('Contact shadow must be a matching grayscale8/16-bit factor image')
        factor = factor.astype(np.float32) / (65535 if factor.dtype == np.uint16 else 255)
        shadowed = factor < 1
        allowed |= shadowed
        shadow_fraction = float(shadowed.mean())
        background = np.rint(base * factor[..., None]).astype(base.dtype)
    result = np.rint(background * (1 - alpha[..., None]) + edited * alpha[..., None]).astype(base.dtype)
    for occ_path in occluders or []:
        occ = cv2.imread(str(occ_path), cv2.IMREAD_GRAYSCALE)
        if occ is None or occ.shape != alpha.shape:
            raise ValueError('Invalid occluder matte')
        cover = occ.astype(np.float32)[..., None] / 255
        result = np.rint(result * (1 - cover) + base * cover).astype(base.dtype)
    if not np.array_equal(result[~allowed], base[~allowed]):
        raise RuntimeError('Paste-back modified pixels outside the actor mask')
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not cv2.imwrite(str(dest), result):
        raise RuntimeError('Failed to save composite')
    return {'outside_mask_equal': True, 'allowed_fraction': float(allowed.mean()),
            'bit_depth': 16 if base.dtype == np.uint16 else 8, 'contact_shadow_fraction': shadow_fraction}


def background_metrics(reference, candidate, actor_mask):
    """Masked SSIM and MAE. Gaussian support around actor edges is excluded to avoid contamination."""
    ref = np.asarray(reference, dtype=np.float32)
    take = np.asarray(candidate, dtype=np.float32)
    if ref.shape != take.shape or actor_mask.shape != ref.shape[:2]:
        raise ValueError('Metric input sizes must agree')
    mask = cv2.dilate((actor_mask > 0).astype(np.uint8), np.ones((11, 11), np.uint8)) == 0
    if mask.mean() < .05:
        raise ValueError('Too little unmasked background to measure')
    mu1, mu2 = cv2.GaussianBlur(ref, (11, 11), 1.5), cv2.GaussianBlur(take, (11, 11), 1.5)
    var1 = cv2.GaussianBlur(ref * ref, (11, 11), 1.5) - mu1 * mu1
    var2 = cv2.GaussianBlur(take * take, (11, 11), 1.5) - mu2 * mu2
    cov = cv2.GaussianBlur(ref * take, (11, 11), 1.5) - mu1 * mu2
    ssim = ((2 * mu1 * mu2 + 6.5025) * (2 * cov + 58.5225)) / ((mu1 * mu1 + mu2 * mu2 + 6.5025) * (var1 + var2 + 58.5225))
    return {'masked_ssim': float(ssim[mask].mean()), 'masked_mae_8bit': float(np.abs(ref - take)[mask].mean()),
            'background_fraction': float(mask.mean()), 'outside_mask_equal': bool(np.array_equal(ref[mask], take[mask]))}


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    group = ap.add_mutually_exclusive_group(required=True)
    group.add_argument('--shot', type=Path)
    group.add_argument('--reference', type=Path)
    ap.add_argument('--out', type=Path)
    args = ap.parse_args()
    report = validate_manifest(args.shot) if args.shot else reference_match(json.loads(args.reference.read_text()))
    if args.out:
        args.out.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
