"""Native locked-wide two-person InfiniteTalk proof with cast masks, floor contacts and unchanged plate pixels."""
import itertools
import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, detect, settings, store, workflows
from tools.locations.blender_job import gpu_slot, prepare_gpu
from tools.locations.masks import refine_actor_edges
from tools.locations.metrics import composite, validate_manifest
from tools.locations.proof import write
from tools.locations.versions import digest


def contact_measurements(alpha, guides, targets, tolerance=12):
    _, components = cv2.connectedComponents((alpha > 127).astype(np.uint8))
    result = []
    chosen = set()
    for cid, guide in guides.items():
        values = components[(guide > 0) & (components > 0)]
        if not len(values):
            result.append({'actor': cid, 'passed': False, 'reason': 'No intended body silhouette'})
            continue
        selected = int(np.bincount(values).argmax())
        if selected in chosen:
            result.append({'actor': cid, 'passed': False, 'reason': 'Merged silhouettes cannot independently prove sole contacts'})
            continue
        chosen.add(selected)
        y, x = np.nonzero(components == selected)
        sole = np.array([np.median(x[y >= y.max() - 2]), y.max()])
        error = float(np.linalg.norm(sole - targets[cid]))
        result.append({'actor': cid, 'sole_pixel': sole.tolist(), 'expected_sole_pixel': targets[cid],
                       'error_px': error, 'tolerance_px': tolerance, 'passed': error <= tolerance})
    return result


def main():
    folder = ROOT / 'studio_data/locations/_shots/demo/e4/S010_LOCKED'
    keyframe = folder / 'wide_proof02'
    review = json.loads((keyframe / 'keyframe_review.json').read_text())
    key_state = json.loads((keyframe / 'state.json').read_text())
    first = keyframe / 'first_composite.png'
    if not (key_state.get('identity_passed') and key_state['vision_score']['passed'] and
            review.get('approved_for_video') and review.get('keyframe_sha256') == digest(first)):
        raise RuntimeError('Reviewed wide keyframe has not passed identity/vision/pixel evidence')
    if not validate_manifest(folder)['passed']:
        raise RuntimeError('Native wide passes failed validation')
    shot = json.loads((folder / 'shot.json').read_text())
    if shot['range']['fps'] != 25 or shot['range']['last'] != 75 or shot['camera']['preset'] != 'locked':
        raise RuntimeError('Expected native75-frame25fps locked proof')
    run = folder / 'wide_dialogue01'
    run.mkdir(exist_ok=True)
    state_path = run / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'stages': {}}
    if state.get('active_stage'):
        raise RuntimeError('Inspect exact existing Comfy prompt before any recovery')
    if state.get('complete'):
        print('Existing wide dialogue retained for review', flush=True)
        return
    s = settings.load()
    s['video'].update(width=shot['image']['width'], height=shot['image']['height'])
    s['infinitetalk']['pixels'] = shot['image']['width'] * shot['image']['height']
    audio = run / 'voice.wav'
    silence = run / 'silence.wav'
    original_audio = Path(store.abs_media('series/bench_dialogue/episodes/the_envelope/dialogue/f5648e4f705d05e9.wav'))
    if not audio.exists():
        subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-i', str(original_audio), '-af', 'adelay=200|200,apad',
                        '-t', '3', '-ar', '48000', '-ac', '1', str(audio)], check=True)
        subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=mono',
                        '-t', '3', str(silence)], check=True)
    if 'infinitetalk' not in state['stages']:
        with gpu_slot():
            prepare_gpu()
            c = beatfilm._comfy(s)
            masks = tuple(c.upload(str(keyframe / f'mask_{cid}.png'), f'wide_{cid}_region.png')
                          for cid in ['maryam', 'hakon'])
            graph = workflows.infinitetalk(s, c.upload(str(first), 'locations_wide_dialogue.png'),
                c.upload(str(audio), 'locations_wide_voice.wav'),
                'Locked full-body two-person dialogue in a blue room. The woman on the RIGHT in an olive green '
                'tank top asks the man a short question, her mouth articulating naturally with the voice. '
                'She remains in LEFT PROFILE looking directly at the man on the LEFT. The bald man on the LEFT '
                'wears glasses and a plaid shirt, remains in RIGHT PROFILE looking at her, quietly listening, '
                'mouth closed. Both stand still on their marks, shoes planted, hands relaxed and empty. '
                'Stable camera and complete bodies with shoes visible. Natural small breathing, no stepping, '
                'no camera movement, no text.', 75, 80210021, prefix='locations/wide_dialogue',
                audio2=c.upload(str(silence), 'locations_wide_listener_silence.wav'), masks=masks)
            write(run / 'workflow.json', graph)
            problems = c.validate(graph)
            if problems:
                raise RuntimeError(problems)
            state.update(active_stage='infinitetalk', client_id=c.client_id)
            write(state_path, state)
            result = c.run(graph)
            c.download(result['videos'][0], str(run / 'native_silent.mp4'))
            state['stages']['infinitetalk'] = {'prompt_ids': c.run_log, 'seconds': result['seconds'],
                                             'sha256': digest(run / 'native_silent.mp4')}
            state.pop('active_stage', None)
            write(state_path, state)
    cap = cv2.VideoCapture(str(run / 'native_silent.mp4'))
    probe = {'fps': cap.get(cv2.CAP_PROP_FPS), 'frames': int(cap.get(cv2.CAP_PROP_FRAME_COUNT)),
             'width': int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), 'height': int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}
    cap.release()
    if probe != {'fps': 25., 'frames': 75, **shot['image']}:
        raise RuntimeError(f'Native timing/size mismatch: {probe}; no resampling allowed')
    frames = run / 'frames'
    frames.mkdir(exist_ok=True)
    subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-i', str(run / 'native_silent.mp4'), '-fps_mode', 'passthrough',
                    str(frames / '%04d.png')], check=True)
    if len(list(frames.glob('*.png'))) != 75:
        raise RuntimeError('Native output did not decode to75frames')
    coarse = run / 'coarse_masks'
    cids = ['hakon', 'maryam']
    subprocess.run([str(Path.home() / 'venvs/ai/bin/python'), str(ROOT / 'tools/locations/segment_actor.py'),
                    '--input', str(frames), '--out', str(coarse), '--cast-guides',
                    *[str(keyframe / f'mask_{cid}.png') for cid in cids]], check=True)
    guides = {cid: cv2.imread(str(keyframe / f'mask_{cid}.png'), cv2.IMREAD_GRAYSCALE) for cid in cids}
    targets = {row['actor']: row['target_sole'] for row in key_state['placement']}
    refs = {cid: [store.abs_media(p) for p in store.get_character('bench_walk', cid)['refs']] for cid in cids}
    identities, contacts, composites = [], [], []
    (run / 'masks').mkdir(exist_ok=True)
    for raw in sorted(frames.glob('*.png')):
        image = cv2.imread(str(raw))
        alpha, _ = refine_actor_edges(image, cv2.imread(str(coarse / raw.name), cv2.IMREAD_GRAYSCALE))
        mask = run / 'masks' / raw.name
        cv2.imwrite(str(mask), alpha)
        dest = run / 'composite' / raw.name
        composites.append(composite(folder / 'rgb_clean' / raw.name, raw, mask, dest,
                                    contact_shadow=keyframe / 'contact_factor.png'))
        measured = detect.analyze(str(dest), refs)
        faces = measured['faces']
        order = max(itertools.permutations(cids), key=lambda ids: sum(faces[i]['sims'].get(cid, -1)
                    for i, cid in enumerate(ids))) if len(faces) == 2 else None
        scores = {cid: faces[i]['sims'].get(cid, -1) for i, cid in enumerate(order)} if order else {}
        identities.append({'frame': int(raw.stem), 'faces': len(faces), 'likeness': scores,
                           'passed': bool(order and all(v >= .3 for v in scores.values()))})
        contacts.append({'frame': int(raw.stem), 'actors': contact_measurements(alpha, guides, targets)})
        print('Wide frame', raw.name, scores, flush=True)
    subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-framerate', '25', '-i', str(run / 'composite/%04d.png'),
                    '-i', str(audio), '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', '-c:a', 'aac',
                    '-t', '3', str(run / 'locked_dialogue.mp4')], check=True)
    checks = [{'q': 'Are exactly two adults visible and are both complete bodies including their shoes inside the frame?', 'expect': True},
              {'q': 'Are their shoes grounded on the floor in natural standing poses?', 'expect': True},
              {'q': 'Are the man on the left and woman on the right looking at each other rather than at the camera?', 'expect': True},
              {'q': 'Are the man in his plaid shirt and woman in her olive green tank top, with empty relaxed hands?', 'expect': True}]
    s['film'] = {**(s.get('film') or {}), 'checker': 'ollama:qwen3.6:27b'}
    samples = [1, 19, 38, 56, 75]
    with gpu_slot():
        prepare_gpu()
        answers = beatfilm.check_many(s, [(str(run / 'composite' / f'{n:04d}.png'), checks) for n in samples], details=True)
    vision = [{'frame': n, **answer, 'score': beatfilm.score(checks, answer['answers'])} for n, answer in zip(samples, answers)]
    state.update(complete=True, native_probe=probe, identity=identities, contacts=contacts,
                 all_identity_passed=all(row['passed'] for row in identities),
                 all_contacts_passed=all(row['passed'] for frame in contacts for row in frame['actors']),
                 exact_background_outside_actor_and_contact_union=all(row['outside_mask_equal'] for row in composites),
                 vision=vision, line='You got the tickets?', source_audio_sha256=digest(original_audio),
                 audio_assignment={'maryam': 'voice.wav', 'hakon': 'silence.wav'}, app_gate_passed=False,
                 remaining='Review actual video samples, audio mux/ASR, lips/temporal behaviour and final external gate')
    write(state_path, state)
    write(ROOT / 'docs/locations/wide-dialogue-proof.json', state)
    print('Actual wide dialogue complete; final visual/audio gate remains separate', flush=True)


if __name__ == '__main__':
    main()
