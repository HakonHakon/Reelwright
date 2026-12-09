"""Real locked-camera InfiniteTalk proof using an existing voiced line and a held, unchanged 3D plate."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, detect, settings, store, workflows
from tools.locations.metrics import background_metrics, composite, validate_manifest
from tools.locations.run_shots import wait_for_unit


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def save(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(path)


def prepare_static(source, target):
    original = json.loads((source / 'shot.json').read_text())
    manifest = json.loads((source / 'manifest.json').read_text())
    track = json.loads((source / 'camera_track.json').read_text())[0]
    shot = copy.deepcopy(original)
    shot['shot_id'] = 'D010_LOCKED'
    shot['range'] = {'model': 'infinitetalk', 'first': 1, 'last': 75, 'fps': 25,
                     'motion_seconds': 74 / 25, 'encoded_seconds': 3.}
    shot['camera'].update(name='cam.D010_LOCKED', preset='locked')
    first = shot['camera']['frames'][0]
    shot['camera']['frames'] = [{**first, 'frame': frame, 'time': (frame - 1) / 25} for frame in range(1, 76)]
    target.mkdir(parents=True, exist_ok=True)
    save(target / 'shot.json', shot)
    tracks = [{**track, 'frame': frame, 'time': (frame - 1) / 25} for frame in range(1, 76)]
    save(target / 'camera_track.json', tracks)
    sequences = ['rgb_clean', 'depth_raw', 'depth_model', 'normals', 'blocking']
    sequences += [str(path.relative_to(source)) for path in (source / 'mattes').iterdir() if path.is_dir()]
    for sequence in sequences:
        folder = target / sequence
        folder.mkdir(parents=True, exist_ok=True)
        ext = '.exr' if sequence == 'depth_raw' else '.png'
        for frame in range(1, 76):
            shutil.copy2(source / sequence / ('0001' + ext), folder / (f'{frame:04d}' + ext))
    for label in ['first', 'last']:
        shutil.copy2(source / 'first.png', target / f'{label}.png')
    manifest.update(shot_id=shot['shot_id'], range=shot['range'], image=shot['image'], files=[],
                    render={**manifest['render'], 'mode': 'static_frame_hold', 'unique_rendered_frames': 1},
                    source_render={'manifest_sha256': digest(source / 'manifest.json'), 'source_frame': 1,
                                   'reason': 'Static scene and exact first camera pose held at native 25 fps; no moving plate resampling'})
    for path in sorted(target.rglob('*')):
        if path.is_file() and path.name != 'manifest.json':
            manifest['files'].append({'path': str(path.relative_to(target)), 'bytes': path.stat().st_size, 'sha256': digest(path)})
    save(target / 'manifest.json', manifest)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--source-shot', type=Path, required=True)
    ap.add_argument('--wait-unit')
    args = ap.parse_args()
    if args.wait_unit:
        wait_for_unit(args.wait_unit)
    source = args.source_shot.resolve()
    target = source.parent / 'D010_LOCKED'
    if not validate_manifest(source)['passed']:
        raise RuntimeError('Source plate validation failed')
    if not (target / 'manifest.json').exists():
        prepare_static(source, target)
    if not validate_manifest(target)['passed']:
        raise RuntimeError('Locked native-rate plate validation failed')
    s = settings.load()
    s['video'].update(width=432, height=768)
    s['infinitetalk']['pixels'] = 432 * 768
    run = target / 'proof'
    run.mkdir(exist_ok=True)
    state_path = run / 'run.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if state.get('active_stage'):
        raise RuntimeError('Potential existing InfiniteTalk submission: inspect its exact queue/history before recovery')
    if state.get('complete'):
        print('Existing dialogue proof complete; review its artifacts', flush=True)
        return
    first = source / 'proof_compare01/keyframes/first.png'
    audio_source = Path(store.abs_media('series/bench_dialogue/episodes/the_envelope/dialogue/f5648e4f705d05e9.wav'))
    audio = run / 'voice.wav'
    subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-i', str(audio_source), '-af', 'adelay=200|200,apad',
                    '-t', '3', '-ar', '48000', '-ac', '1', str(audio)], check=True)
    state.update(line='You got the tickets?', source_audio=str(audio_source), source_audio_sha256=digest(audio_source),
                 first_keyframe_sha256=digest(first), native_fps=25, frames=75, camera='locked',
                 limitation='Medium single of Maryam; the requested wider two-person dialogue/contact proof remains separate.')
    if 'video' not in state:
        c = beatfilm._comfy(s)
        workflow = workflows.infinitetalk(s, c.upload(str(first), 'locations_locked_maryam.png'),
                    c.upload(str(audio), 'locations_locked_voice.wav'),
                    'One woman in an olive green tank top asks a short question. Her head stays in left profile, '
                    'looking toward the person outside the left edge. Natural mouth articulation follows the voice. '
                    'Locked camera, unchanged room, no zoom, no pan, no cut, no other person, no captions or text.',
                    75, 80206030, prefix='locations/locked_dialogue')
        save(run / 'workflow.json', workflow)
        problems = c.validate(workflow)
        if problems:
            raise RuntimeError(problems)
        state.update(active_stage='infinitetalk', client_id=c.client_id)
        save(state_path, state)
        print('Running native InfiniteTalk with the existing recorded dialogue line', flush=True)
        result = c.run(workflow)
        c.download(result['videos'][0], str(run / 'native_silent.mp4'))
        state.update(video='native_silent.mp4', prompt_ids=c.run_log, elapsed_seconds=result['seconds'])
        state.pop('active_stage', None)
        save(state_path, state)
    frames = run / 'frames'
    frames.mkdir(exist_ok=True)
    subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-i', str(run / 'native_silent.mp4'), '-vsync', '0', str(frames / '%04d.png')], check=True)
    if len(list(frames.glob('*.png'))) != 75:
        raise RuntimeError('InfiniteTalk frame count is not the requested native 75')
    masks = run / 'masks'
    subprocess.run([str(Path.home() / 'venvs/ai/bin/python'), str(ROOT / 'tools/locations/segment_actor.py'),
                    '--input', str(frames), '--out', str(masks)], check=True)
    refs = [store.abs_media(p) for p in store.get_character('bench_walk', 'maryam')['refs']]
    detect.ensure_models()
    identity, equality, samples = [], [], []
    plate = cv2.imread(str(target / 'first.png'), cv2.IMREAD_UNCHANGED)
    reference8 = (plate // 257).astype('uint8')
    for path in sorted(frames.glob('*.png')):
        out = run / 'composite' / path.name
        equality.append(composite(target / 'rgb_clean' / path.name, path, masks / path.name, out))
        faces = detect.analyze(str(out), {'maryam': refs}).get('faces', [])
        sims = [f.get('sims', {}).get('maryam', -1) for f in faces]
        identity.append({'frame': int(path.stem), 'similarity': max(sims, default=-1), 'faces': len(faces),
                         'passed': len(sims) == 1 and max(sims, default=-1) >= .42})
        if int(path.stem) in [1, 19, 38, 56, 75]:
            mask = cv2.imread(str(masks / path.name), cv2.IMREAD_GRAYSCALE)
            samples.append({'frame': int(path.stem), **background_metrics(reference8, cv2.imread(str(path)), mask)})
    subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-framerate', '25', '-i', str(run / 'composite/%04d.png'),
                    '-i', str(audio), '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                    '-t', '3', str(run / 'locked_dialogue.mp4')], check=True)
    state.update(complete=True, identity=identity, all_identity_passed=all(row['passed'] for row in identity),
                 exact_background_all_frames=all(row['outside_mask_equal'] for row in equality), native_background_samples=samples,
                 video_with_voice='locked_dialogue.mp4', audiovisual_review='pending', wider_dialogue_proof='pending')
    save(state_path, state)
    save(ROOT / 'docs/locations/locked-dialogue-proof.json', state)
    print('Real dialogue proof generated; audiovisual review is still required', flush=True)


if __name__ == '__main__':
    main()
