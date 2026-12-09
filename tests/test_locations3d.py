"""Offline safety and geometry checks for the 3D proof tools; no GPU/models required."""
import hashlib
import json

import cv2
import numpy as np
import pytest

from tools.locations.camera_solver import axis_side, segment_box, solve, timing
from tools.locations.metrics import background_metrics, composite, validate_manifest
from tools.locations.masks import isolate_actor


def test_two_person_sole_measurement_detects_floating_and_merged_silhouettes():
    from tools.locations.proof_wide_dialogue import contact_measurements
    alpha = np.zeros((100, 100), np.uint8)
    alpha[10:60, 10:25] = 255
    alpha[10:60, 70:85] = 255
    guides = {'a': np.zeros_like(alpha), 'b': np.zeros_like(alpha)}
    guides['a'][10:60, 10:25] = 255
    guides['b'][10:60, 70:85] = 255
    targets = {'a': [17, 59], 'b': [77, 59]}
    assert all(r['passed'] for r in contact_measurements(alpha, guides, targets, tolerance=4))
    floating = alpha.copy()
    floating[45:60, 70:85] = 0
    assert not contact_measurements(floating, guides, targets, tolerance=4)[1]['passed']
    merged = alpha.copy()
    merged[20:25, 20:75] = 255
    assert not contact_measurements(merged, guides, targets, tolerance=4)[1]['passed']


@pytest.mark.parametrize('bits', [8, 16])
def test_contact_shadow_union_preserves_plate_and_occluders(tmp_path, bits):
    dtype = np.uint16 if bits == 16 else np.uint8
    multiplier = 257 if bits == 16 else 1
    base = np.full((20, 20, 3), 200 * multiplier, dtype)
    actor = np.full((20, 20, 3), 30, np.uint8)
    mask = np.zeros((20, 20), np.uint8)
    mask[2:4, 2:4] = 255
    factor = np.full((20, 20), 65535, np.uint16)
    factor[8:12, 8:12] = 32768
    occluder = np.zeros((20, 20), np.uint8)
    occluder[10, 10] = 255
    for name, value in [('plate', base), ('actor', actor), ('mask', mask), ('factor', factor), ('occluder', occluder)]:
        cv2.imwrite(str(tmp_path / f'{name}.png'), value)
    result = composite(tmp_path / 'plate.png', tmp_path / 'actor.png', tmp_path / 'mask.png',
                       tmp_path / 'out.png', [tmp_path / 'occluder.png'], contact_shadow=tmp_path / 'factor.png')
    actual = cv2.imread(str(tmp_path / 'out.png'), cv2.IMREAD_UNCHANGED)
    union = (mask > 0) | (factor < 65535)
    assert np.array_equal(actual[~union], base[~union])
    assert actual[2, 2].tolist() == [30 * multiplier] * 3
    assert actual[9, 9].tolist() == [100 * multiplier] * 3
    assert np.array_equal(actual[10, 10], base[10, 10])
    assert result['outside_mask_equal']
    assert result['contact_shadow_fraction'] == pytest.approx(16 / 400)


def test_wide_actor_retarget_preserves_proportions_and_rejects_rotated_source():
    from tools.locations.wide_keyframe import two_anchor_transform
    eye, sole = np.array([50, 30]), np.array([50, 230])
    wanted_eye, wanted_sole = np.array([80, 50]), np.array([80, 450])
    transform = two_anchor_transform(eye, sole, wanted_eye, wanted_sole)
    assert transform @ np.append(eye, 1) == pytest.approx(wanted_eye)
    assert transform @ np.append(sole, 1) == pytest.approx(wanted_sole)
    assert np.linalg.svd(transform[:, :2], compute_uv=False) == pytest.approx([2, 2])
    with pytest.raises(ValueError, match='unsuitable'):
        two_anchor_transform(eye, sole, np.array([280, 50]), wanted_sole)


@pytest.mark.parametrize('edge,offset', [('top', (0, 10)), ('bottom', (0, -10)),
                                       ('left', (10, 0)), ('right', (-10, 0))])
def test_actor_source_crop_must_not_be_moved_inside_output(edge, offset):
    from tools.locations.retarget_actor import reject_exposed_source_crop
    mask = np.zeros((100, 80), np.uint8)
    if edge == 'top':
        mask[:30, 20:60] = 255
    elif edge == 'bottom':
        mask[70:, 20:60] = 255
    elif edge == 'left':
        mask[20:80, :30] = 255
    else:
        mask[20:80, 50:] = 255
    identity = np.array([[1., 0, 0], [0, 1., 0]])
    reject_exposed_source_crop(mask, identity, (80, 100))  # A deliberate camera crop is valid.
    moved = identity.copy()
    moved[:, 2] = offset
    with pytest.raises(ValueError, match=f'cropped at {edge}'):
        reject_exposed_source_crop(mask, moved, (80, 100))
    moved[:, 2] = -np.array(offset)
    reject_exposed_source_crop(mask, moved, (80, 100))  # Source cut remains beyond the frame.


def test_camera_look_cannot_be_approved_from_a_name_without_review(tmp_path):
    from tools.locations.approve_look import approve
    look = tmp_path / 'look.json'
    look.write_text(json.dumps({'key': 'test'}))
    review = tmp_path / 'review.json'
    review.write_text(json.dumps({'look_key': 'test', 'reviewer': 'test'}))
    with pytest.raises(ValueError, match='Missing look review'):
        approve(look, review)
    assert not (tmp_path / 'approval.json').exists()


def test_planar_walkthrough_is_not_accepted_as_depth_reconstruction_input():
    from tools.locations.route_walkthrough import rigid_pair
    rng = np.random.default_rng(8020)
    image = rng.integers(0, 256, (256, 384, 3), dtype=np.uint8)
    moved = cv2.warpAffine(image, np.float32([[1, 0, 12], [0, 1, 4]]), (384, 256))
    result = rigid_pair(image, moved)
    assert result['matches'] > 50
    assert result['homography_inlier_fraction'] > .9
    assert not result['passed']
    assert not rigid_pair(np.zeros_like(image), np.zeros_like(image))['passed']


def test_actor_eye_projection_respects_profile_facing_and_sensor_shift():
    from tools.locations.retarget_actor import face_target
    pose = {'matrix_world': [[1, 0, 0, 0], [0, 0, -1, -4], [0, 1, 0, 1.5], [0, 0, 0, 1]],
            'lens_mm': 24, 'shift': [.12, 0]}
    mark = {'position': [0, 0, 0], 'eye_height_m': 1.5, 'facing_deg': -90}
    pixel, px_per_metre = face_target(mark, pose, (432, 768), 24)
    assert px_per_metre == pytest.approx(192)
    assert pixel.tolist() == pytest.approx([108.48, 384])
    mark['facing_deg'] = 90
    right, _ = face_target(mark, pose, (432, 768), 24)
    assert right[0] - pixel[0] == pytest.approx(.16 * 192)


def test_restyle_rejects_shifted_architecture_and_accepts_fixed_boundaries(tmp_path):
    import OpenEXR
    from tools.locations.layout_check import structural_layout
    (tmp_path / 'depth_raw').mkdir()
    (tmp_path / 'mattes/floor').mkdir(parents=True)
    (tmp_path / 'shot.json').write_text(json.dumps({'range': {'first': 13}}))
    z = np.full((128, 128), 5, np.float32)
    z[:, 64:] = 8
    with OpenEXR.File({}, {'Z': z}) as exr:
        exr.write(str(tmp_path / 'depth_raw/0013.exr'))
    floor = np.zeros((128, 128), np.uint8)
    floor[90:] = 255
    cv2.imwrite(str(tmp_path / 'mattes/floor/0013.png'), floor)
    fixed = np.zeros((128, 128, 3), np.uint8)
    fixed[:, 64:] = 120
    fixed[90:] += 80
    cv2.imwrite(str(tmp_path / 'fixed.png'), fixed)
    moved = np.zeros_like(fixed)
    moved[:, 95:] = 120
    moved[115:] += 80
    cv2.imwrite(str(tmp_path / 'moved.png'), moved)
    assert structural_layout(tmp_path, tmp_path / 'fixed.png')['passed']
    assert not structural_layout(tmp_path, tmp_path / 'moved.png')['passed']


@pytest.fixture
def room():
    return {'marks': {'a': {'position': [-.6, 0, 0], 'eye_height_m': 1.65},
                      'b': {'position': [.6, 0, 0], 'eye_height_m': 1.55}},
            'objects': [], 'playable_bounds': {'min': [-4, -4, 0], 'max': [4, 4, 3]}}


def request(**kwargs):
    return {'subject': ['b'], 'axis': ['a', 'b'], 'size': 'MS', 'side': 'right_of_axis', **kwargs}


def test_native_timing_distinguishes_motion_and_encoded_duration():
    wan = timing('wan', 3)
    assert wan['last'] == 49
    assert wan['motion_seconds'] == 3
    assert wan['encoded_seconds'] == 49 / 16
    assert timing('ltx', 3)['last'] == 73
    with pytest.raises(ValueError):
        timing('wan', 3, 24)


def test_camera_distance_scales_with_lens_and_framing(room):
    a = solve(room, request(lens_mm=24), timing('wan', 3), {'width': 432, 'height': 768})
    b = solve(room, request(lens_mm=48), timing('wan', 3), {'width': 432, 'height': 768})
    assert abs(b['frames'][0]['position'][1]) == pytest.approx(2 * abs(a['frames'][0]['position'][1]))
    assert a['frames'][0]['position'][1] == pytest.approx(-1.15)


@pytest.mark.parametrize('preset', ['locked', 'push_in', 'pull_out', 'truck_left', 'truck_right', 'arc_15', 'arc_30', 'handheld_lite', 'pan'])
def test_whole_move_stays_on_side(room, preset):
    cam = solve(room, request(preset=preset, lens_mm=35), timing('wan', 3), {'width': 432, 'height': 768})
    assert len(cam['frames']) == 49
    assert all(axis_side(f['position'], room['marks']['a']['position'], room['marks']['b']['position']) < 0 for f in cam['frames'])


def test_solver_rejects_occluded_faces(room):
    room['objects'] = [{'center': [0, -.5, 1.5], 'size': [8, .2, 3]}]
    with pytest.raises(ValueError, match='sightline|clearance'):
        solve(room, request(), timing('wan', 3), {'width': 432, 'height': 768})


def test_solver_checks_end_not_just_start(room):
    with pytest.raises(ValueError):
        solve(room, request(preset='push_in', distance_m=4), timing('wan', 3), {'width': 432, 'height': 768})


def test_two_shot_accounts_for_portrait_width(room):
    solo = solve(room, request(lens_mm=24), timing('wan', 3), {'width': 432, 'height': 768})
    pair = solve(room, request(subject=['a', 'b'], lens_mm=24), timing('wan', 3), {'width': 432, 'height': 768})
    assert pair['framing_height_m'] > solo['framing_height_m'] * 2


def test_segment_box_finite_and_parallel():
    box = {'center': [0, 0, 0], 'size': [2, 2, 2]}
    assert segment_box([-3, 0, 0], [3, 0, 0], box)
    assert not segment_box([-3, 0, 0], [-2, 0, 0], box)
    assert not segment_box([-3, 2, 0], [3, 2, 0], box)


def test_composite_preserves_16bit_background_and_occluder(tmp_path):
    rng = np.random.default_rng(8020)
    plate = rng.integers(0, 65535, (64, 64, 3), dtype=np.uint16)
    actor = np.full((64, 64, 3), 240, np.uint8)
    mask = np.zeros((64, 64), np.uint8)
    mask[16:48, 16:48] = 255
    occ = np.zeros_like(mask)
    occ[32:40] = 255
    for name, arr in [('plate', plate), ('actor', actor), ('mask', mask), ('occ', occ)]:
        cv2.imwrite(str(tmp_path / f'{name}.png'), arr)
    result = composite(tmp_path / 'plate.png', tmp_path / 'actor.png', tmp_path / 'mask.png', tmp_path / 'out.png', [tmp_path / 'occ.png'])
    output = cv2.imread(str(tmp_path / 'out.png'), cv2.IMREAD_UNCHANGED)
    assert result['outside_mask_equal']
    assert np.array_equal(output[mask == 0], plate[mask == 0])
    assert np.array_equal(output[occ > 0], plate[occ > 0])
    assert np.all(output[20:25, 20:25] == 240 * 257)


def test_background_metrics_ignore_actor_but_detect_drift():
    rng = np.random.default_rng(2)
    base = rng.integers(0, 255, (64, 64, 3), dtype=np.uint8)
    take = base.copy()
    mask = np.zeros((64, 64), np.uint8)
    mask[20:44, 20:44] = 255
    take[20:44, 20:44] = 0
    assert background_metrics(base, take, mask)['masked_ssim'] == pytest.approx(1., abs=1e-5)
    take[:, :5] = 0
    assert background_metrics(base, take, mask)['masked_ssim'] < .99


@pytest.fixture
def rendered_shot(tmp_path):
    """Small real EXR/PNG dataset to test a validator against file corruption and lies in metadata."""
    OpenEXR = pytest.importorskip('OpenEXR')
    image = {'width': 24, 'height': 16}
    rng = timing('wan', .25)
    depth = {'near_m': .1, 'far_m': 15., 'polarity': 'near_white', 'calibrated': False}
    shot = {'shot_id': 'S1', 'location': {'id': 'test', 'version': 'v001'}, 'image': image, 'range': rng,
            'depth': depth, 'marks': {'actor': 'mark.actor'}, 'camera': {'subject': ['mark.actor']}}
    (tmp_path / 'shot.json').write_text(json.dumps(shot))
    (tmp_path / 'camera_track.json').write_text(json.dumps([{'frame': n} for n in range(1, 6)]))
    metric = np.tile(np.linspace(2., 8., 24, dtype=np.float32), (16, 1))
    model = np.rint((1 - (metric - .1) / 14.9) * 65535).astype(np.uint16)
    rgb = np.full((16, 24, 3), 32000, np.uint16)
    for name in ['rgb_clean', 'blocking', 'normals', 'depth_raw', 'depth_model', 'mattes/floor', 'mattes/actor.actor']:
        folder = tmp_path / name
        folder.mkdir(parents=True)
        for frame in range(1, 6):
            if name == 'depth_raw':
                OpenEXR.File({}, {'RGB': np.repeat(metric[:, :, None], 3, axis=2)}).write(str(folder / f'{frame:04d}.exr'))
            else:
                arr = model if name == 'depth_model' else np.ones((16, 24), np.uint16) * 65535 if name.startswith('mattes') else rgb
                cv2.imwrite(str(folder / f'{frame:04d}.png'), arr)
    manifest = {k: shot[k] for k in ('shot_id', 'location', 'image', 'range', 'depth')}
    manifest.update(actors={'actor': 100}, files=[])
    for path in sorted(tmp_path.rglob('*')):
        if path.is_file():
            manifest['files'].append({'path': str(path.relative_to(tmp_path)), 'bytes': path.stat().st_size,
                                      'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    return tmp_path


def test_manifest_accepts_complete_real_passes(rendered_shot):
    assert validate_manifest(rendered_shot)['passed']


def test_manifest_rejects_unhashed_pass(rendered_shot):
    path = rendered_shot / 'manifest.json'
    manifest = json.loads(path.read_text())
    manifest['files'] = [f for f in manifest['files'] if f['path'] != 'depth_model/0001.png']
    path.write_text(json.dumps(manifest))
    result = validate_manifest(rendered_shot)
    assert not result['passed']
    assert any('not covered' in e for e in result['errors'])


def test_manifest_rejects_depth_normalized_differently(rendered_shot):
    path = rendered_shot / 'depth_model/0001.png'
    arr = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
    cv2.imwrite(str(path), 65535 - arr)
    result = validate_manifest(rendered_shot)
    assert any('fixed metric mapping' in e for e in result['errors'])


def test_manifest_rejects_metadata_timing_drift(rendered_shot):
    path = rendered_shot / 'manifest.json'
    manifest = json.loads(path.read_text())
    manifest['range']['fps'] = 24
    path.write_text(json.dumps(manifest))
    result = validate_manifest(rendered_shot)
    assert not result['passed']
    assert 'invalid model timing' in result['errors']


def test_background_sentinel_does_not_make_flat_depth_pass(rendered_shot):
    import OpenEXR
    metric = np.full((16, 24, 3), 4., np.float32)
    metric[0, 0] = 1e10
    OpenEXR.File({}, {'RGB': metric}).write(str(rendered_shot / 'depth_raw/0001.exr'))
    result = validate_manifest(rendered_shot)
    assert any('flat metric depth' in e for e in result['errors'])


def test_actor_mask_removes_disconnected_hand():
    mask = np.zeros((100, 100), np.uint8)
    mask[10:100, 40:80] = 255
    mask[20:25, :10] = 255
    cleaned, report = isolate_actor(mask)
    assert not np.any(cleaned[20:25, :10])
    assert np.array_equal(cleaned[:, 40:80], mask[:, 40:80])
    assert report['removed_pixels'] == 50


def test_actor_mask_rejects_another_large_person():
    mask = np.zeros((100, 100), np.uint8)
    mask[10:100, 40:80] = 255
    mask[20:70, :20] = 255
    with pytest.raises(ValueError, match='extra person'):
        isolate_actor(mask)


def test_fun_control_uses_complete_ordered_native_depth_sequence():
    from studio import settings
    from tools.locations.compare_video import control_workflow
    names = [f'depth_{i}.png' for i in range(5)]
    graph = control_workflow(settings.load(), 'first.png', names, 'push in', 1, (432, 768), 5, [])
    conditioning = graph['12']
    assert conditioning['class_type'] == 'Wan22FunControlToVideo'
    assert conditioning['inputs']['ref_image'] == ['11', 0]
    assert conditioning['inputs']['length'] == 5
    assert 'end_image' not in conditioning['inputs']
    previous = conditioning['inputs']['control_video'][0]
    collected = []
    while graph[previous]['class_type'] == 'ImageBatch':
        node = graph[previous]['inputs']
        collected.append(graph[node['image2'][0]]['inputs']['image'])
        previous = node['image1'][0]
    collected.append(graph[previous]['inputs']['image'])
    assert collected[::-1] == names
    assert graph['1']['inputs']['unet_name'] == 'wan2.2_fun_control_high_noise_14B_fp8_scaled.safetensors'


def test_fun_control_rejects_missing_or_resampled_depth():
    from studio import settings
    from tools.locations.compare_video import control_workflow
    with pytest.raises(ValueError, match='native Wan'):
        control_workflow(settings.load(), 'first.png', ['depth.png'] * 4, 'push in', 1, (432, 768), 5, [])


def test_camera_kit_has_singles_ots_and_insert(room):
    from tools.locations.camera_kit import create_kit
    for name, mark in room['marks'].items():
        mark['actor'] = name
    room['targets'] = {'detail': {'position': [0, -.5, .6]}}
    kit = create_kit(room)
    assert [c['role'] for c in kit] == ['master', 'single', 'ots', 'single', 'ots', 'insert']
    assert kit[-1]['subject'] == ['detail']
    for cam in kit:
        assert all(axis_side(f['position'], room['marks']['a']['position'], room['marks']['b']['position']) < 0 for f in cam['frames'])


@pytest.fixture
def approval_version(tmp_path):
    from tools.locations.versions import digest
    folder = tmp_path / 'v001'
    folder.mkdir()
    artifact = folder / 'room.blend'
    artifact.write_bytes(b'version artifact')
    location = tmp_path / 'location.json'
    location.write_text(json.dumps({'id': 'test', 'versions': {'v001': {'blend': 'v001/room.blend', 'approved': False}}}))
    evidence = tmp_path / 'review.json'
    evidence.write_text(json.dumps({'location_id': 'test', 'version': 'v001', 'reviewer': 'test reviewer',
        'checks': {k: True for k in ['packed_assets', 'reference_match', 'reverse_angle', 'walkthrough', 'prop_edit', 'clean_reload']},
        'artifacts': [{'path': 'room.blend', 'sha256': digest(artifact)}]}))
    return location, folder, evidence


def test_approved_tree_remains_protected_if_metadata_flag_is_changed(approval_version):
    from tools.locations.versions import approve, assert_unapproved, verify
    location, folder, evidence = approval_version
    approve(location, 'v001', evidence)
    assert verify(folder)['passed']
    data = json.loads(location.read_text())
    data['versions']['v001']['approved'] = False
    location.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='immutable'):
        assert_unapproved(folder / 'previews')
    (folder / 'room.blend').write_bytes(b'tampered')
    assert not verify(folder)['passed']


def test_approval_requires_complete_and_matching_evidence(approval_version):
    from tools.locations.versions import approve
    location, folder, evidence = approval_version
    data = json.loads(evidence.read_text())
    data['checks']['walkthrough'] = False
    evidence.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='incomplete'):
        approve(location, 'v001', evidence)
    assert not (folder / 'approval.json').exists()


def test_nested_files_and_symlinks_cannot_escape_approval_hashes(approval_version):
    from tools.locations.versions import approve, verify
    location, folder, evidence = approval_version
    approve(location, 'v001', evidence)
    nested = folder / 'nested'
    nested.mkdir()
    (nested / 'approval.json').write_text('{}')
    assert not verify(folder)['passed']
    (nested / 'approval.json').unlink()
    (nested / 'linked').symlink_to(evidence)
    with pytest.raises(ValueError, match='symlink'):
        verify(folder)


def test_cast_mask_preserves_two_people_and_rejects_a_missing_cast_member():
    from tools.locations.masks import isolate_cast
    left = np.zeros((100, 100), np.uint8)
    right = left.copy()
    left[10:95, 10:35] = 255
    right[10:95, 65:90] = 255
    cleaned, report = isolate_cast(left | right, [left, right])
    assert np.array_equal(cleaned, left | right)
    assert report['selected_components'] == 2
    with pytest.raises(ValueError, match='misses'):
        isolate_cast(left, [left, right])


def test_cast_mask_allows_touching_actors_without_keeping_unrelated_fragments():
    from tools.locations.masks import isolate_cast
    left = np.zeros((100, 100), np.uint8)
    right = left.copy()
    left[10:95, 10:35] = 255
    right[10:95, 65:90] = 255
    mask = left | right
    mask[50:55, 35:65] = 255
    mask[:3, :3] = 255
    cleaned, report = isolate_cast(mask, [left, right])
    assert report['selected_components'] == 1
    assert not cleaned[:3, :3].any()
    assert np.all(cleaned[50:55, 35:65] == 255)


def test_sensor_shift_is_explicit_and_used_by_metric_intrinsics(room):
    from tools.locations.evaluate_proof import camera_intrinsics
    camera = solve(room, request(shift=[.12, -.03]), timing('wan', 3), {'width': 432, 'height': 768})
    focal, cx, cy = camera_intrinsics({**camera['frames'][0], 'shift': camera['shift']}, (432, 768), 24)
    assert cx == pytest.approx(216 - .12 * 768)
    assert cy == pytest.approx(384 - .03 * 768)
    assert focal == pytest.approx(768 * 50 / 24)
    with pytest.raises(ValueError, match='shift'):
        solve(room, request(shift=[float('nan'), 0]), timing('wan', 3), {'width': 432, 'height': 768})


def test_image_controls_both_reach_the_sampler_after_identity_lora():
    from studio import settings
    from tools.locations.controlled_image import workflow
    graph = workflow(settings.load(), 'room', 42, (432, 768), 'depth.png', 'edges.png', initial_image='draft.png',
                     loras=[{'name': 'identity.safetensors', 'strength': 1.}])
    assert graph['8']['inputs']['model'] == ['cn_apply_edges', 0]
    assert graph['cn_apply_edges']['inputs']['model'] == ['cn_apply_depth', 0]
    assert graph['cn_apply_depth']['inputs']['model'] == ['11', 0]
    assert graph['11']['inputs']['model'] == ['300', 0]
    assert graph['cn_apply_depth']['inputs']['image'] == ['cn_depth', 0]
    assert graph['cn_apply_edges']['inputs']['image'] == ['cn_edges', 0]
    assert graph['8']['inputs']['denoise'] == .45
