"""Place a segmented 2D actor at the projected blocking mark with a fixed physical face scale.

Similarity transforms preserve the generated pose/proportions. This is a planar actor approximation,
not recovered 3D anatomy. Identity/gaze checks and the native video experiment still have to pass.
"""
import json
import itertools
import math
from pathlib import Path
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import detect
from tools.locations.evaluate_proof import camera_intrinsics
from tools.locations.metrics import composite
from tools.locations.proof import write
from tools.locations.versions import digest


def face_target(mark, pose, size, sensor_height, front_offset_m=.08):
    angle = math.radians(mark.get('facing_deg', 0))
    eye = np.array([*mark['position'], 1.], dtype=float)
    eye[:2] += front_offset_m * np.array([math.sin(angle), -math.cos(angle)])
    eye[2] += mark['eye_height_m']
    local = np.linalg.inv(np.array(pose['matrix_world'])) @ eye
    if local[2] >= 0:
        raise ValueError('Actor eye anchor behind camera')
    f, cx, cy = camera_intrinsics(pose, size, sensor_height)
    return np.array([cx + f * local[0] / -local[2], cy - f * local[1] / -local[2]]), f / -local[2]


def similarity(source_anchor, target_anchor, scale):
    if not .5 <= scale <= 2:
        raise ValueError('Excessive actor resize; regenerate a suitable source')
    offset = np.asarray(target_anchor) - scale * np.asarray(source_anchor)
    return np.array([[scale, 0, offset[0]], [0, scale, offset[1]]], dtype=np.float64)


def reject_exposed_source_crop(mask, transform, size):
    """A source-frame cut may stay offscreen, but must not become a body edge inside the shot."""
    height, width = mask.shape
    edges = [('top', np.column_stack([np.arange(width), np.zeros(width)]), mask[0]),
             ('bottom', np.column_stack([np.arange(width), np.full(width, height - 1)]), mask[-1]),
             ('left', np.column_stack([np.zeros(height), np.arange(height)]), mask[:, 0]),
             ('right', np.column_stack([np.full(height, width - 1), np.arange(height)]), mask[:, -1])]
    out_width, out_height = size
    for name, points, alpha in edges:
        points = points[alpha > 127]
        if not len(points):
            continue
        moved = points @ transform[:, :2].T + transform[:, 2]
        inside = ((moved[:, 0] > 2) & (moved[:, 0] < out_width - 3) &
                  (moved[:, 1] > 2) & (moved[:, 1] < out_height - 3))
        if int(inside.sum()) >= 8:
            raise ValueError(f'Source actor cropped at {name}; alignment exposes the cut inside the shot. '
                             'Regenerate with body coverage beyond the intended frame')


def align_single(image, mask, mark, pose, sensor_height, *, physical_face_height=.228):
    """Align an isolated detectable face to its mark; independently re-detect after resampling.

    Face height is an explicit anatomical approximation, not measured/reconstructed anatomy.
    Back-facing or undetectable actors retain their pixels and still require the caller's checks.
    """
    faces = detect.faces(image)
    if len(faces) != 1:
        return image, mask, {'aligned': False, 'reason': 'Requires exactly one detectable isolated face'}
    size = image.shape[1], image.shape[0]
    face = faces[0]
    anchor = (face[4:6] + face[6:8]) / 2
    target, pixels_per_metre = face_target(mark, pose, size, sensor_height)
    physical_face_height = float(mark.get('face_height_m', physical_face_height))
    if not .16 <= physical_face_height <= .29:
        raise ValueError('Actor face-height assumption is outside the supported range')
    transform = similarity(anchor, target, physical_face_height * pixels_per_metre / float(face[3]))
    for attempt in range(4):
        moved = cv2.warpAffine(image, transform, size, flags=cv2.INTER_CUBIC)
        detected = detect.faces(moved)
        if len(detected) != 1:
            raise ValueError('Aligned actor face is not independently detectable')
        result = detected[0]
        measured = (result[4:6] + result[6:8]) / 2
        if np.linalg.norm(measured - target) <= 4 or attempt == 3:
            break
        transform[:, 2] += target - measured
    error = float(np.linalg.norm(measured - target))
    scale_error = abs(float(result[3] / pixels_per_metre) / physical_face_height - 1)
    if error > 8 or scale_error > .15:
        raise ValueError(f'Actor placement failed independent detection: {error:.2f}px, scale error{scale_error:.1%}')
    reject_exposed_source_crop(mask, transform, size)
    moved_mask = cv2.warpAffine(mask, transform, size, flags=cv2.INTER_NEAREST)
    return moved, moved_mask, {'aligned': True, 'method': 'Planar whole-actor similarity transform',
        'target_eye_px': target.tolist(), 'detected_eye_px': measured.tolist(), 'eye_error_px': error,
        'relative_scale_error': scale_error, 'physical_face_height_m': physical_face_height,
        'assumptions': '8cm eye-front offset and configured/default22.8cm face height; not recovered anatomy',
        'matrix': transform.tolist()}


def two_anchor_transform(eye, foot, target_eye, target_foot):
    original, wanted = np.asarray(eye) - foot, np.asarray(target_eye) - target_foot
    scale = np.linalg.norm(wanted) / np.linalg.norm(original)
    angle = np.arctan2(wanted[1], wanted[0]) - np.arctan2(original[1], original[0])
    angle = (angle + np.pi) % (2 * np.pi) - np.pi
    if not .5 <= scale <= 2 or abs(angle) > np.deg2rad(12):
        raise ValueError('Source stance unsuitable for a proportional eye/sole retarget')
    rotation = scale * np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
    return np.column_stack([rotation, np.asarray(target_foot) - rotation @ foot])


def sole_targets(marks, pose, size, sensor_height):
    inverse = np.linalg.inv(np.array(pose['matrix_world']))
    focal, cx, cy = camera_intrinsics(pose, size, sensor_height)
    targets = {}
    for cid, mark in marks.items():
        local = inverse @ np.array([*mark['position'], 1.])
        if local[2] >= 0:
            raise ValueError('Actor sole is behind camera')
        targets[cid] = [cx + focal * local[0] / -local[2], cy - focal * local[1] / -local[2]]
    return targets


def align_cast(image, mask, marks, pose, sensor_height, identities, *, full_body=False):
    """Align separate identity-assigned actor layers; touching bodies require a layered source.

    The full-body route is the measured external proof's eye/sole transform. It does not
    invent cropped shoes, divide merged actors, or choose an arbitrary overlap order.
    """
    from tools.locations.masks import refine_actor_edges
    faces = detect.faces(image)
    cast = list(marks)
    if not 1 <= len(cast) <= 4 or len(faces) != len(cast) or len(identities) != len(cast):
        raise ValueError('Actor alignment needs one independently identifiable visible face per cast member')
    ordered = [min(identities, key=lambda row: np.linalg.norm(np.asarray(row['box']) - face[:4])) for face in faces]
    assignment = max(itertools.permutations(cast), key=lambda ids: sum(ordered[i]['sims'].get(cid, -1) for i, cid in enumerate(ids)))
    if any(ordered[i]['sims'].get(cid, -1) < (.3 if full_body else .42) for i, cid in enumerate(assignment)):
        raise ValueError('An actor identity fails before geometric alignment')
    _, components = cv2.connectedComponents((mask > 127).astype(np.uint8))
    size = image.shape[1], image.shape[0]
    layer, combined = np.zeros_like(image), np.zeros(mask.shape, np.uint8)
    reports, chosen = [], set()
    for face, cid in zip(faces, assignment):
        guide = np.zeros(mask.shape, np.uint8)
        cv2.ellipse(guide, tuple(np.rint(face[:2] + face[2:4] / 2).astype(int)),
                    tuple(np.maximum(2, np.rint(face[2:4] * .35)).astype(int)), 0, 0, 360, 255, -1)
        labels = components[(guide > 0) & (components > 0)]
        if not labels.size:
            raise ValueError('An identified face has no actor matte component')
        component = int(np.bincount(labels).argmax())
        if component in chosen:
            raise ValueError('Touching actor bodies require separate layers before alignment')
        chosen.add(component)
        alpha, _ = refine_actor_edges(image, (components == component).astype(np.uint8) * 255)
        eye = (face[4:6] + face[6:8]) / 2
        mark = marks[cid]
        target_eye, ppm = face_target(mark, pose, size, sensor_height)
        row = {'actor': cid, 'target_eye_px': target_eye.tolist()}
        if full_body:
            y, x = np.nonzero(alpha > 127)
            if not y.size or y.max() >= image.shape[0] - 4:
                raise ValueError('Source shoes cropped; cannot infer missing sole contact')
            foot = np.array([np.median(x[y >= y.max() - 2]), y.max()], dtype=float)
            local = np.linalg.inv(np.array(pose['matrix_world'])) @ np.array([*mark['position'], 1.])
            if local[2] >= 0:
                raise ValueError('Actor sole is behind camera')
            f, cx, cy = camera_intrinsics(pose, size, sensor_height)
            target_foot = np.array([cx + f * local[0] / -local[2], cy - f * local[1] / -local[2]])
            transform = two_anchor_transform(eye, foot, target_eye, target_foot)
            row.update(source_sole_px=foot.tolist(), target_sole_px=target_foot.tolist())
        else:
            transform = similarity(eye, target_eye, float(mark.get('face_height_m', .228)) * ppm / float(face[3]))
        reject_exposed_source_crop(alpha, transform, size)
        moved = cv2.warpAffine(image, transform, size, flags=cv2.INTER_CUBIC)
        moved_alpha = cv2.warpAffine(alpha, transform, size, flags=cv2.INTER_LINEAR)
        support = moved_alpha > 0
        if np.any((combined > 0) & support):
            raise ValueError('Aligned actors overlap; depth-ordered separate layers required')
        layer[support] = moved[support]
        combined = np.maximum(combined, moved_alpha)
        row['matrix'] = transform.tolist()
        reports.append(row)
    # A new detection measures the image, rather than accepting the affine transform's own prediction.
    detected = detect.faces(layer)
    if len(detected) != len(cast):
        raise ValueError('Aligned cast is not independently detectable')
    eyes = [(face[4:6] + face[6:8]) / 2 for face in detected]
    pairing = min(itertools.permutations(range(len(eyes))), key=lambda order: sum(
        np.linalg.norm(eyes[index] - np.asarray(row['target_eye_px'])) for row, index in zip(reports, order)))
    for row, index in zip(reports, pairing):
        row['detected_eye_px'] = eyes[index].tolist()
        row['eye_error_px'] = float(np.linalg.norm(eyes[index] - np.asarray(row['target_eye_px'])))
        if row['eye_error_px'] > 8:
            raise ValueError('Aligned cast fails independent eye placement check')
    return layer, combined, {'aligned': True, 'actors': reports,
        'method': 'Separate identity-assigned planar actor layers; eye/sole anchors' if full_body else
                  'Separate identity-assigned planar actor layers; eye/face-scale anchors',
        'limitations': '2D proportional placement, not recovered anatomy; likeness, pose and video checks still required'}


def main():
    folder = ROOT / 'studio_data/locations/_shots/demo/e3/S020'
    source = folder / 'controlled_actor02'
    out = folder / 'proof_retarget'
    out.mkdir(exist_ok=True)
    if (out / 'state.json').exists():
        raise RuntimeError('Existing proof retained; inspect and resume its exact stage')
    # Actual CPU segmentation, retaining the existing component rejection policy.
    subprocess.run([str(Path.home() / 'venvs/ai/bin/python'), str(ROOT / 'tools/locations/segment_actor.py'),
                    '--input', str(source), '--out', str(out / 'source_masks')], check=True)
    shot = json.loads((folder / 'shot.json').read_text())
    spec = json.loads((ROOT / 'studio_data/locations/blue_training_room/v002/build_spec.json').read_text())
    mark = spec['marks'][shot['marks']['maryam']]
    track = json.loads((folder / 'camera_track.json').read_text())
    size = (shot['image']['width'], shot['image']['height'])
    states, reports, physical_face_height = {}, [], None
    for label, pose in [('first', track[0]), ('last', track[-1])]:
        raw = source / f'{label}.png'
        img = cv2.imread(str(raw))
        faces = detect.faces(img)
        if len(faces) != 1:
            raise RuntimeError('Exactly one detectable source face is required')
        face = faces[0]
        anchor = (face[4:6] + face[6:8]) / 2
        target, pixels_per_metre = face_target(mark, pose, size, shot['camera']['sensor_height_mm'])
        if physical_face_height is None:
            physical_face_height = float(face[3] / pixels_per_metre)
            if not .16 <= physical_face_height <= .29:
                raise RuntimeError('Source face has implausible physical height at this mark')
        scale = physical_face_height * pixels_per_metre / float(face[3])
        transform = similarity(anchor, target, scale)
        mask = cv2.imread(str(out / 'source_masks' / raw.name), cv2.IMREAD_GRAYSCALE)
        # The detector can move a few pixels after resampling. Correct the measured image anchor,
        # rather than accepting the matrix's own prediction as evidence of pixel placement.
        for refinement in range(4):
            moved = cv2.warpAffine(img, transform, size, flags=cv2.INTER_CUBIC)
            result_faces = detect.faces(moved)
            if len(result_faces) != 1:
                raise RuntimeError('Retargeted face is not independently detectable')
            result = result_faces[0]
            measured = (result[4:6] + result[6:8]) / 2
            if np.linalg.norm(measured - target) <= 4 or refinement == 3:
                break
            transform[:, 2] += target - measured
        mask = cv2.warpAffine(mask, transform, size, flags=cv2.INTER_NEAREST)
        error = float(np.linalg.norm(measured - target))
        scale_error = abs(float(result[3] / pixels_per_metre) / physical_face_height - 1)
        if error > 8 or scale_error > .15:
            raise RuntimeError(f'Independent placement check failed: {error}px, relative scale error {scale_error}')
        image_path = out / f'{label}_retargeted.png'
        mask_path = out / f'{label}_retargeted_mask.png'
        cv2.imwrite(str(image_path), moved)
        cv2.imwrite(str(mask_path), mask)
        dest = out / f'{label}_composite.png'
        stats = composite(folder / f'{label}.png', image_path, mask_path, dest,
                          [p / f'{pose["frame"]:04d}.png' for p in (folder / 'mattes').glob('occ.*')])
        states[f'{label}_keyframe'] = {'raw': image_path.name, 'source': str(raw), 'source_sha256': digest(raw),
                                      'method': 'Actual Qwen2511 controlled-body repair + planar actor retarget'}
        states[f'{label}_composite'] = {'file': dest.name, **stats}
        reports.append({'frame': label, 'source_eye_pixel': anchor.tolist(), 'target_eye_pixel': target.tolist(),
                        'measured_eye_pixel': measured.tolist(), 'independent_eye_error_px': error,
                        'source_face_height_px': float(face[3]), 'physical_face_height_m': physical_face_height,
                        'relative_scale_error': scale_error, 'similarity_transform': transform.tolist()})
    write(out / 'placement.json', {'approved': False, 'frames': reports,
          'assumptions': {'eye_front_offset_m': .08, 'face_height': 'estimated from first generated frame at the mark'},
          'limitations': 'Planar 2D actor, not reconstructed anatomy; full-body/contact and temporal validation still required'})
    write(out / 'state.json', {'stages': states, 'errors': [], 'provenance': 'retarget_actor.py; existing likeness/gaze checks remain pending'})
    dependency = 'reelwright-location-route-walkthrough.service'
    while True:
        status = subprocess.check_output(['systemctl', '--user', 'show', dependency, '-p', 'ActiveState'], text=True).strip()
        if status not in ('ActiveState=active', 'ActiveState=activating', 'ActiveState=deactivating'):
            break
        time.sleep(15)
    subprocess.run([str(ROOT / '.venv/bin/python'), str(ROOT / 'tools/locations/proof.py'), '--shot', str(folder),
                    '--attempt', 'proof_retarget', '--seed', '80208050'], check=True)
    subprocess.run([str(ROOT / '.venv/bin/python'), str(ROOT / 'tools/locations/evaluate_proof.py'), '--shot', str(folder),
                    '--attempt', 'proof_retarget', '--out', str(ROOT / 'docs/locations/retarget-camera-proof.json')], check=True)


if __name__ == '__main__':
    main()
