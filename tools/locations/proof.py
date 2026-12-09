"""Resumable external proof: real Qwen actor keyframes/checks, native Wan FLF, then locked composite.

Does not mutate any episode or app code. Logs and persisted stage results are the evidence of what actually ran.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, detect, settings, store
from tools.locations.metrics import composite, validate_manifest
from tools.locations.evaluate_proof import camera_intrinsics


def write(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2) + '\n')
    temp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--series', default='bench_walk')
    ap.add_argument('--actor', default='maryam')
    ap.add_argument('--seg-python', default=str(Path.home() / 'venvs/ai/bin/python'))
    ap.add_argument('--stop-after', choices=['keyframes', 'wan', 'composite'], default='composite')
    ap.add_argument('--attempt', default='proof')
    ap.add_argument('--blocking-as-base', action='store_true')
    ap.add_argument('--profile-reference', action='store_true')
    ap.add_argument('--seed', type=int, default=80206020)
    args = ap.parse_args()
    folder = args.shot.resolve()
    shot = json.loads((folder / 'shot.json').read_text())
    validation = validate_manifest(folder)
    if not validation['passed']:
        raise RuntimeError(f'Plate validation failed: {validation["errors"]}')
    if not args.attempt.replace('_', '').isalnum():
        ap.error('attempt must contain letters, digits or underscores')
    out = folder / args.attempt
    out.mkdir(exist_ok=True)
    state_path = out / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'stages': {}, 'errors': []}
    s = settings.load()
    s['film'] = {**(s.get('film') or {}), 'image_engine': 'local', 'checker': 'ollama:qwen3.6:27b'}
    s['wan']['interpolate'] = 1
    actor = store.get_character(args.series, args.actor)
    refs = [store.abs_media(p) for p in actor['refs']]
    reference = next((p for p in refs if 'full_body' in p), refs[0])
    state['actor'] = {'id': args.actor, 'series': args.series, 'reference': store.rel(reference)}
    write(state_path, state)
    try:
        for label, number in [('first', shot['range']['first']), ('last', shot['range']['last'])]:
            key = f'{label}_keyframe'
            if key in state['stages']:
                if not (out / state['stages'][key]['raw']).is_file():
                    raise RuntimeError('Persisted stage output is missing')
                continue
            print('Generating', key, flush=True)
            prompt = (f'Edit image 1, the empty room. Add exactly one person: {actor["name"]}, whose identity, hair and '
                      f'clothes must match image 2. {actor.get("appearance", "")} '
                      'Image 3 is a blocking reference: replace only the orange mannequin with the real person, '
                      'using its exact head position, body position and scale. The orange mannequin is not a real person. '
                      'She stands still, calm and attentive, looking slightly to screen left at someone outside the frame; '
                      'eyes do not look into the camera. Medium shot, from head through natural waist, shoulders visible. '
                      'Keep the exact camera, window, doorway, walls, lighting and floor from image 1. '
                      'Photorealistic woman in the existing room, natural skin, no orange mannequin left, no other people, no text.')
            images = [str(folder / f'{label}.png'), reference, str(folder / 'blocking' / f'{number:04d}.png')]
            if args.blocking_as_base:
                portrait = next((p for p in refs if 'portrait' in p), refs[0])
                images = [str(folder / 'blocking' / f'{number:04d}.png'), reference, portrait]
                prompt = (f'Edit image 1. Replace the ENTIRE orange mannequin, head AND torso, with {actor["name"]} '
                          'from images 2 and 3. Image 2 shows her real clothes and body; image 3 shows her face. '
                          'Preserve the mannequin head centre and head size exactly: do not enlarge the head or zoom in. '
                          'Preserve the full torso outline, shoulder height, body scale, camera position and framing of image 1. '
                          'She wears the olive green tank top from image 2, no orange clothes or mannequin parts remain. '
                          'Natural human skin and anatomy, human neck and shoulders joining the head to the body. '
                          'Her head turns slightly to her right, eyes looking at someone to screen left outside the frame, '
                          'not at the camera. Calm expression. Keep the window, walls, floor and light unchanged. '
                          'Exactly one woman, no text, no zoom, no close-up, medium shot matching image 1.')
            if args.profile_reference:
                profile = next((p for p in refs if 'profile_left' in p), None)
                if not profile:
                    raise ValueError('A real left-profile reference is required for this repair')
                images = [str(folder / f'{label}.png'), profile]
                track = json.loads((folder / 'camera_track.json').read_text())
                evaluated = next(frame for frame in track if frame['frame'] == number)
                frozen = Path(settings.DATA_ROOT) / 'locations' / shot['location']['id'] / shot['location']['version'] / 'build_spec.json'
                mark = json.loads(frozen.read_text())['marks'][shot['marks'][args.actor]]
                eye = np.array([*mark['position'], 1.], dtype=float)
                eye[2] += mark['eye_height_m']
                local = np.linalg.inv(np.array(evaluated['matrix_world'])) @ eye
                focal, center_x, center_y = camera_intrinsics(evaluated, (shot['image']['width'], shot['image']['height']),
                                                           shot['camera']['sensor_height_mm'])
                head_x = center_x + focal * local[0] / -local[2]
                eye_y = center_y - focal * local[1] / -local[2]
                crown_y = eye_y - .20 * focal / -local[2]
                head_height = .35 * focal / -local[2]
                prompt = ('Edit image 1: add the woman from image 2 standing in this room in LEFT PROFILE, '
                          'with the exact side-facing head angle, eye direction, identity, hairstyle and olive green tank top '
                          'shown in image 2. Her nose points to the LEFT EDGE of the picture. Only her left-profile view '
                          'is visible. She looks horizontally to screen left, not toward the camera. '
                          f'Medium shot, head through waist: the top of her hair is {100*crown_y/shot["image"]["height"]:.0f} percent down from the top of the '
                          f'frame, her head centre is at {100*head_x/shot["image"]["width"]:.0f} percent across and her eyes are {100*eye_y/shot["image"]["height"]:.0f} percent down. The full head occupies '
                          f'about {100*head_height/shot["image"]["height"]:.0f} percent of the frame height. Her shoulders and torso continue below to her waist at '
                          'the lower frame edge. She is a normal-sized real woman, no enlarged portrait head. '
                          'Keep the exact room, camera and window of image 1. Natural photographic skin and anatomy, '
                          'calm listening expression, exactly one woman, no text. Do not make a frontal portrait.')
            files = beatfilm.gen_edit(s, prompt, images, args.seed,
                                      (shot['image']['width'], shot['image']['height']), 1, str(out), label)
            state['stages'][key] = {'raw': Path(files[0]).name, 'seed': args.seed, 'prompt': prompt, 'inputs': images}
            write(state_path, state)
        for label, number in [('first', shot['range']['first']), ('last', shot['range']['last'])]:
            key = f'{label}_composite'
            if key in state['stages']:
                continue
            raw = out / state['stages'][f'{label}_keyframe']['raw']
            mask_dir = out / f'{label}_mask'
            subprocess.run([args.seg_python, str(ROOT / 'tools/locations/segment_actor.py'), '--input', str(raw),
                            '--out', str(mask_dir), '--blocking-mask',
                            str(folder / f'mattes/actor.{args.actor}' / f'{number:04d}.png')], check=True)
            dest = out / f'{label}_composite.png'
            report = composite(folder / f'{label}.png', raw, mask_dir / raw.name, dest,
                               [p / f'{number:04d}.png' for p in (folder / 'mattes').glob('occ.*')])
            state['stages'][key] = {'file': dest.name, **report}
            write(state_path, state)
        if 'keyframe_checks' not in state['stages']:
            beatfilm.free_gpu(s)
            detect.ensure_models()
            checked = []
            checks = [{'q': 'Is exactly one real woman visible, with no other person or mannequin?', 'expect': True},
                      {'q': 'Is this a medium shot showing her face, shoulders and upper body, with her face inside the frame?', 'expect': True},
                      {'q': 'Is her visible torso clothed in an olive green tank top, with no orange mannequin or orange clothing left?', 'expect': True},
                      {'q': 'Do her eyes look directly into the camera lens?', 'expect': False}]
            for label in ['first', 'last']:
                path = str(out / f'{label}_composite.png')
                analysis = detect.analyze(path, {args.actor: refs})
                sims = [f.get('sims', {}).get(args.actor, -1) for f in analysis.get('faces', [])]
                similarity = max(sims, default=-1)
                checked.append({'frame': label, 'likeness': similarity, 'likeness_passed': similarity >= beatfilm.LIKENESS_CLOSE})
            answers = beatfilm.check_many(s, [(str(out / f'{label}_composite.png'), checks) for label in ['first', 'last']], details=True)
            for row, answer in zip(checked, answers):
                row.update(answer)
                row['passed'] = row['likeness_passed'] and beatfilm.score(checks, answer['answers'])['passed']
            state['stages']['keyframe_checks'] = {'frames': checked, 'passed': all(row['passed'] for row in checked)}
            write(state_path, state)
        if not state['stages']['keyframe_checks']['passed']:
            raise RuntimeError('Keyframe checks failed. Inspect evidence and repair before generating video; checks are not bypassed.')
        if args.stop_after == 'keyframes':
            return
        if 'wan_flf' not in state['stages']:
            print('Rendering real native-frame Wan FLF proof', flush=True)
            lora = actor.get('video_lora')
            loras = [lora] if lora and lora.get('name') else []
            trigger = lora.get('trigger', '') if lora else ''
            dest = out / 'wan_flf.mp4'
            beatfilm.render_clip(s, f'{trigger} A woman stands calmly in the blue room, breathing naturally, looking '
                                  'slightly left at a person outside the frame. The camera makes a slow physical dolly '
                                  'forward toward her, fixed focal length. No camera cut. No talking. No text.',
                                 str(out / 'first_composite.png'), str(out / 'last_composite.png'),
                                 shot['range']['motion_seconds'], (shot['image']['width'], shot['image']['height']),
                                 args.seed, str(dest), loras=loras)
            state['stages']['wan_flf'] = {'file': dest.name, 'seed': args.seed, 'fps': 16, 'frames': shot['range']['last'],
                                         'identity_loras': loras}
            write(state_path, state)
        if args.stop_after == 'wan':
            return
        if 'locked_composite' not in state['stages']:
            import cv2
            frames = out / 'wan_frames'
            frames.mkdir(exist_ok=True)
            subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-i', str(out / 'wan_flf.mp4'), '-vsync', '0',
                            str(frames / '%04d.png')], check=True)
            actual = sorted(frames.glob('*.png'))
            count = shot['range']['last'] - shot['range']['first'] + 1
            if len(actual) != count:
                raise RuntimeError(f'Native frame mismatch: {len(actual)} != {count}; do not silently resample')
            masks = out / 'video_masks'
            subprocess.run([args.seg_python, str(ROOT / 'tools/locations/segment_actor.py'), '--input', str(frames),
                            '--out', str(masks)], check=True)
            reports = []
            for path in actual:
                dest = out / 'locked_composite' / path.name
                reports.append(composite(folder / 'rgb_clean' / path.name, path, masks / path.name, dest,
                                         [p / path.name for p in (folder / 'mattes').glob('occ.*')]))
            subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-framerate', '16', '-i', str(out / 'locked_composite/%04d.png'),
                            '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(out / 'locked_composite.mp4')], check=True)
            state['stages']['locked_composite'] = {'frames': len(reports), 'outside_mask_equal': all(r['outside_mask_equal'] for r in reports),
                                                 'file': 'locked_composite.mp4', 'verification': 'lossless PNG sequence before encoding'}
            write(state_path, state)
        print('Wan + locked composite run complete; quantitative/visual bake-off and other model routes remain.', flush=True)
    except Exception as exc:
        state['errors'].append({'type': type(exc).__name__, 'message': str(exc)})
        write(state_path, state)
        raise


if __name__ == '__main__':
    main()
