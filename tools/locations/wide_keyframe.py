"""External two-person full-body proof: actual Qwen identities, mark-aligned soles, floor shadows and checks."""
import itertools
import argparse
import json
from pathlib import Path
import subprocess
import shutil
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, detect, settings, store, workflows
from tools.locations.blender_job import gpu_slot, prepare_gpu, run_blender
from tools.locations.masks import refine_actor_edges
from tools.locations.metrics import composite, validate_manifest
from tools.locations.proof import write
from tools.locations.retarget_actor import face_target, two_anchor_transform
from tools.locations.versions import digest
from tools.locations.evaluate_proof import camera_intrinsics


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--shot', type=Path, default=ROOT / 'studio_data/locations/_shots/demo/e2/S010')
    parser.add_argument('--attempt', default='wide_proof01')
    parser.add_argument('--reuse-raw', type=Path)
    args = parser.parse_args()
    dependency = 'reelwright-location-temporal-review.service'
    while True:
        state = subprocess.check_output(['systemctl', '--user', 'show', dependency, '-p', 'ActiveState'], text=True).strip()
        if state not in ('ActiveState=active', 'ActiveState=activating', 'ActiveState=deactivating'):
            break
        time.sleep(15)
    folder = args.shot.resolve()
    if not validate_manifest(folder)['passed']:
        raise RuntimeError('Wide source passes failed validation')
    if not args.attempt.replace('_', '').isalnum():
        raise ValueError('Invalid attempt name')
    out = folder / args.attempt
    out.mkdir(exist_ok=True)
    state_path = out / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'stages': {}}
    if state.get('active_stage'):
        raise RuntimeError('Inspect existing model process/queue/history before recovering')
    if state.get('complete'):
        print('Existing wide keyframe retained for visual review', flush=True)
        return
    shadow = out / 'contact_shadow'
    if not (shadow / 'render.json').exists():
        run_blender(['-b', str(ROOT / 'studio_data/locations/blue_training_room/v002/blue_training_room_v002.blend'),
                     '--python-exit-code', '1', '-P', str(ROOT / 'tools/locations/render_contact_shadow.py'), '--',
                     '--shot', str(folder / 'shot.json'), '--out', str(shadow)])
    shot = json.loads((folder / 'shot.json').read_text())
    size = (shot['image']['width'], shot['image']['height'])
    actors = {cid: store.get_character('bench_walk', cid) for cid in ['hakon', 'maryam']}
    refs = {cid: [store.abs_media(p) for p in actor['refs']] for cid, actor in actors.items()}
    selected = [next(p for p in refs['hakon'] if 'angled_right' in p),
                next(p for p in refs['maryam'] if 'profile_left' in p)]
    s = settings.load()
    s['film'] = {**(s.get('film') or {}), 'checker': 'ollama:qwen3.6:27b'}
    raw = out / 'people.png'
    if args.reuse_raw and 'qwen' not in state['stages']:
        shutil.copy2(args.reuse_raw, raw)
        state['stages']['qwen'] = {'method': 'Reused actual Qwen source; no new generation',
                                  'source': str(args.reuse_raw.resolve()), 'sha256': digest(raw)}
        write(state_path, state)
    if 'qwen' not in state['stages']:
        with gpu_slot():
            prepare_gpu()
            c = beatfilm._comfy(s)
            inputs = [c.upload(str(path), f'wide01_{i}.png') for i, path in enumerate(
                [folder / 'blocking/0001.png', *map(Path, selected)])]
            prompt = ('Edit image 1, keeping its exact full-room camera, full-body framing and floor. '
                      'Replace the entire LEFT mannequin with the real bald bearded man from image 2, '
                      'wearing his plaid shirt, dark trousers, thin silver glasses and dark shoes. '
                      'Replace the entire RIGHT mannequin with the real woman from image 3, '
                      'wearing her olive green tank top, black trousers and flat dark shoes, messy bun. '
                      'The two real adults stand facing EACH OTHER, noses towards the centre of the picture: '
                      'man in RIGHT PROFILE looking at the woman, woman in LEFT PROFILE looking at the man. '
                      'Both mouths closed, arms resting naturally at their sides, empty hands. '
                      'Match each mannequin full-body height, head centre and head size exactly. '
                      'Keep each pair of shoes planted on the floor exactly where that mannequin feet are. '
                      'Keep both complete human bodies including shoes visible, with empty floor below them. '
                      'Natural real human heads, skin, necks, shoulders, arms and hands; replace every mannequin surface. '
                      'Image 2 and 3 provide identities, not camera composition. One continuous photographic frame.')
            graph = workflows.qwen2511_image(s, prompt, 80210001, *size, 1, ref_images=inputs,
                                             prefix='locations/wide_two_person')
            write(out / 'workflow.json', graph)
            state.update(active_stage='qwen', client_id=c.client_id)
            write(state_path, state)
            result = c.run(graph)
            c.download(result['images'][0], str(raw))
            state['stages']['qwen'] = {'prompt_ids': c.run_log, 'sha256': digest(raw), 'seconds': result['seconds']}
            state.pop('active_stage', None)
            write(state_path, state)
    measured = detect.analyze(str(raw), refs)
    faces = detect.faces(cv2.imread(str(raw)))
    scored = measured['faces']
    if len(faces) != 2 or len(scored) != 2:
        raise RuntimeError('Exactly two identifiable visible source faces required')
    # Use detector boxes to associate its returned SFace records with the raw landmarks.
    ordered = []
    for face in faces:
        ordered.append(min(scored, key=lambda row: np.linalg.norm(np.array(row['box']) - face[:4])))
    cast = list(actors)
    assignment = max(itertools.permutations(cast), key=lambda ids: sum(
        ordered[i]['sims'].get(cid, -1) for i, cid in enumerate(ids)))
    if any(ordered[i]['sims'].get(cid, -1) < .3 for i, cid in enumerate(assignment)):
        write(out / 'source_identity.json', measured)
        raise RuntimeError('Both wide-shot identities must independently pass .3')
    face_guides = []
    for face, cid in zip(faces, assignment):
        mask = np.zeros(cv2.imread(str(raw)).shape[:2], np.uint8)
        cv2.ellipse(mask, tuple(np.rint(face[:2] + face[2:4] / 2).astype(int)),
                    tuple(np.maximum(2, np.rint(face[2:4] * .35)).astype(int)), 0, 0, 360, 255, -1)
        dest = out / f'source_face_{cid}.png'
        cv2.imwrite(str(dest), mask)
        face_guides.append(dest)
    subprocess.run([str(Path.home() / 'venvs/ai/bin/python'), str(ROOT / 'tools/locations/segment_actor.py'),
                    '--input', str(raw), '--out', str(out / 'source_masks'), '--cast-guides', *map(str, face_guides)], check=True)
    mask = cv2.imread(str(out / 'source_masks/people.png'), cv2.IMREAD_GRAYSCALE)
    _, components = cv2.connectedComponents((mask > 0).astype(np.uint8))
    spec = json.loads((ROOT / 'studio_data/locations/blue_training_room/v002/build_spec.json').read_text())
    pose = json.loads((folder / 'camera_track.json').read_text())[0]
    image = cv2.imread(str(raw))
    layer = np.zeros((size[1], size[0], 3), np.uint8)
    combined = np.zeros((size[1], size[0]), np.uint8)
    reports, chosen = [], set()
    for face, cid, face_guide in zip(faces, assignment, face_guides):
        guide = cv2.imread(str(face_guide), cv2.IMREAD_GRAYSCALE) > 0
        labels = components[guide & (components > 0)]
        if not len(labels):
            raise RuntimeError('Missing actor component under its identified face')
        component = int(np.bincount(labels).argmax())
        if component in chosen:
            raise RuntimeError('Overlapping actor bodies require a separate layered source; do not split one mask arbitrarily')
        chosen.add(component)
        alpha, _ = refine_actor_edges(image, (components == component).astype(np.uint8) * 255)
        y, x = np.nonzero(alpha > 127)
        if y.max() >= image.shape[0] - 4:
            raise RuntimeError('Source shoes cropped; cannot infer full-body contact from a missing sole')
        foot = np.array([np.median(x[y >= y.max() - 2]), y.max()], dtype=float)
        eye = (face[4:6] + face[6:8]) / 2
        mark = spec['marks'][shot['marks'][cid]]
        target_eye, _ = face_target(mark, pose, size, shot['camera']['sensor_height_mm'])
        local = np.linalg.inv(np.array(pose['matrix_world'])) @ np.array([*mark['position'], 1.])
        focal, cx, cy = camera_intrinsics(pose, size, shot['camera']['sensor_height_mm'])
        target_foot = np.array([cx + focal * local[0] / -local[2], cy - focal * local[1] / -local[2]])
        transform = two_anchor_transform(eye, foot, target_eye, target_foot)
        moved = cv2.warpAffine(image, transform, size, flags=cv2.INTER_CUBIC)
        moved_alpha = cv2.warpAffine(alpha, transform, size, flags=cv2.INTER_LINEAR)
        support = moved_alpha > 0
        if np.any((combined > 0) & support):
            raise RuntimeError('Retargeted actor layers overlap; depth-aware layer ordering required')
        layer[support] = moved[support]
        combined = np.maximum(combined, moved_alpha)
        cv2.imwrite(str(out / f'mask_{cid}.png'), moved_alpha)
        reports.append({'actor': cid, 'source_eye': eye.tolist(), 'source_sole': foot.tolist(),
                        'target_eye': target_eye.tolist(), 'target_sole': target_foot.tolist(),
                        'transform': transform.tolist(), 'source_likeness': ordered[list(assignment).index(cid)]['sims'][cid]})
    cv2.imwrite(str(out / 'actor_layer.png'), layer)
    cv2.imwrite(str(out / 'actor_mask.png'), combined)
    before = cv2.imread(str(shadow / 'without_standins.png'), cv2.IMREAD_UNCHANGED).astype(np.float32)
    after = cv2.imread(str(shadow / 'shadow_only.png'), cv2.IMREAD_UNCHANGED).astype(np.float32)
    floor = cv2.imread(str(folder / 'mattes/floor/0001.png'), cv2.IMREAD_GRAYSCALE) > 0
    ratio = np.clip(after.mean(axis=2) / np.maximum(before.mean(axis=2), 1), .3, 1)
    ratio = cv2.medianBlur(ratio, 3)
    ratio[(~floor) | (ratio > .975)] = 1
    factor = np.rint(ratio * 65535).astype(np.uint16)
    cv2.imwrite(str(out / 'contact_factor.png'), factor)
    composite_stats = composite(folder / 'first.png', out / 'actor_layer.png', out / 'actor_mask.png',
                                out / 'first_composite.png', contact_shadow=out / 'contact_factor.png')
    final_identity = detect.analyze(str(out / 'first_composite.png'), refs)
    final_faces = final_identity['faces']
    identity_passed = len(final_faces) == 2 and any(all(
        final_faces[i]['sims'].get(cid, -1) >= .3 for i, cid in enumerate(order))
        for order in itertools.permutations(cast))
    checks = [{'q': 'Are exactly two real adults visible, one man and one woman?', 'expect': True},
              {'q': 'Are both complete bodies including shoes visible, standing naturally with shoes touching the floor?', 'expect': True},
              {'q': 'Are the man on the left and woman on the right looking at each other rather than at the camera?', 'expect': True},
              {'q': 'Is the man wearing a plaid shirt and the woman an olive green tank top, with natural human skin and empty relaxed hands?', 'expect': True}]
    with gpu_slot():
        prepare_gpu()
        answer = beatfilm.check_many(s, [(str(out / 'first_composite.png'), checks)], details=True)[0]
    state.update(complete=True, shot_folder=str(folder), image_size=shot['image'], placement=reports,
                 final_identity=final_identity, identity_passed=identity_passed, composite=composite_stats,
                 checks=checks, vision=answer, vision_score=beatfilm.score(checks, answer['answers']),
                 approved=False, remaining='Independent placement/contact measurement and sampled visual review before native two-speaker InfiniteTalk')
    write(state_path, state)
    write(ROOT / 'docs/locations/wide-keyframe-proof.json', state)
    print('Wide two-person keyframe generated and checked; inspect its actual pixels before video', flush=True)


if __name__ == '__main__':
    main()
