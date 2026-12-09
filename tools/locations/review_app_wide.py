"""Audit the completed real app take, using all native frames and reconstructed exact audio input."""
import itertools
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import cv2
import numpy as np
import requests
from studio import beatfilm, detect, jobs, store
from tools.locations.proof_wide_dialogue import contact_measurements
from tools.locations.retarget_actor import sole_targets
from tools.locations.versions import digest
from tools.locations.blender_job import gpu_slot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state', type=Path, default=ROOT / '.runtime/locations/app-wide-state.json')
    parser.add_argument('--report', type=Path, default=ROOT / 'docs/locations/app-wide-review.json')
    parser.add_argument('--audio-report', type=Path, default=ROOT / 'docs/locations/app-wide-audio.json')
    args = parser.parse_args()
    path = args.report.resolve()
    if path.exists():
        raise RuntimeError('Review exists; inspect its evidence rather than duplicating inference')
    source = json.loads(args.state.read_text())
    if source['status'] != 'generated_needs_visual_audio_and_contact_review':
        raise RuntimeError('The app take is not complete')
    video = source['stages']['video']
    meta = video['composite3d']
    frames = Path(store.abs_media(meta['lossless_frames']))
    masks = frames.parent / 'masks'
    folder = Path(store.abs_media(meta['source_manifest'])).parent
    shot = json.loads((folder / 'shot.json').read_text())
    spec = json.loads((ROOT / 'studio_data/locations/blue_training_room/v002/build_spec.json').read_text())
    track = json.loads((folder / 'camera_track.json').read_text())
    cast = list(shot['marks'])
    marks = {cid: spec['marks'][shot['marks'][cid]] for cid in cast}
    refs = {cid: [store.abs_media(p) for p in store.get_character(source['sid'], cid)['refs']] for cid in cast}
    rows = []
    for index, pose in enumerate(track):
        name = f'{pose["frame"]:04d}.png'
        final = cv2.imread(str(frames / name), cv2.IMREAD_UNCHANGED)
        base = cv2.imread(str(folder / 'rgb_clean' / name), cv2.IMREAD_UNCHANGED)
        alpha = cv2.imread(str(masks / name), cv2.IMREAD_GRAYSCALE)
        factor = cv2.imread(str(folder / 'contact_shadow' / name), cv2.IMREAD_UNCHANGED)
        if any(item is None for item in (final, base, alpha, factor)):
            raise RuntimeError('A native review input is missing')
        allowed = (alpha > 0) | (factor < 65535)
        equal = bool(np.array_equal(final[~allowed], base[~allowed]))
        guides = {cid: cv2.imread(str(folder / 'mattes' / f'actor.{cid}' / name), cv2.IMREAD_GRAYSCALE) for cid in cast}
        targets = sole_targets(marks, pose, (shot['image']['width'], shot['image']['height']), shot['camera']['sensor_height_mm'])
        contacts = contact_measurements(alpha, guides, targets)
        faces = detect.analyze(str(frames / name), refs)['faces']
        sims = {}
        if len(faces) == len(cast):
            assignment = max(itertools.permutations(cast), key=lambda ids: sum(faces[i]['sims'].get(cid, -1) for i, cid in enumerate(ids)))
            sims = {cid: faces[i]['sims'].get(cid, -1) for i, cid in enumerate(assignment)}
        rows.append({'frame': pose['frame'], 'sha256': digest(frames / name), 'outside_union_equal': equal,
                     'contacts': contacts, 'likeness': sims, 'identity_passed': len(sims) == len(cast) and min(sims.values()) >= .3})
        print('Reviewed native frame', index + 1, '/', len(track), flush=True)
    report = {'source_state': str(args.state), 'video': video['file'],
              'video_sha256': digest(store.abs_media(video['file'])), 'frames': rows,
              'all_identity_passed': all(r['identity_passed'] for r in rows),
              'all_contacts_passed': all(c['passed'] for r in rows for c in r['contacts']),
              'all_protected_pixels_equal': all(r['outside_union_equal'] for r in rows),
              'native_probe': video['probe'], 'direct_listening': 'not_performed', 'status': 'audio_and_vision_pending'}
    path.write_text(json.dumps(report, indent=2) + '\n')
    # Reconstruct the app's exact16k mono mix, then make the48k reference expected by the established reviewer.
    cx = beatfilm._Ctx(jobs.Job('film', 'Review app audio', lambda: None, {}), source['sid'], source['eid'])
    sc, _, beat = beatfilm.find_beat(cx.film, 'B1')
    work = ROOT / '.runtime/locations' / (path.stem + '-audio')
    work.mkdir(exist_ok=True)
    shutil.copy2(store.abs_media(video['file']), work / 'locked_dialogue.mp4')
    beatfilm._talk_audio(cx, beatfilm.on_screen_lines(beat), str(work / 'input16k.wav'), 3)
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(work / 'input16k.wav'), '-ar', '48000',
                    '-ac', '1', str(work / 'voice.wav')], check=True)
    subprocess.run([str(Path.home() / 'venvs/ai/bin/python'), str(ROOT / 'tools/locations/review_dialogue_audio.py'),
                    '--proof', str(work), '--report-out', str(args.audio_report.resolve())], check=True)
    audio = json.loads(args.audio_report.read_text())
    report['audio'] = audio
    report['status'] = 'vision_pending'
    path.write_text(json.dumps(report, indent=2) + '\n')
    with gpu_slot():
        queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
        if queue.get('queue_running') or queue.get('queue_pending'):
            print('Comfy busy; audio/frame review saved, vision deferred', flush=True)
            return
        beatfilm.free_gpu(cx.s)
        cx.s.setdefault('film', {})['checker'] = 'ollama:qwen3.6:27b'
        checks = beatfilm.all_checks(beat, cx.names, sc)
        checks += [{'q': 'Are both people solid, opaque and complete, without double exposure, duplicates or blended ghosts?', 'expect': True},
                   {'q': 'Is the man listening with his mouth closed?', 'expect': True}]
        samples = [1, 19, 38, 57, 75]
        try:
            answers = beatfilm.check_many(cx.s, [(str(frames / f'{i:04d}.png'), checks) for i in samples])
        finally:
            beatfilm.unload_vision(cx.s)
    report['sampled_vision'] = [{'frame': i, **beatfilm.score(checks, a)} for i, a in zip(samples, answers)]
    report['status'] = 'measured_needs_actual_visual_review'
    report['objective_checks_passed'] = bool(report['all_identity_passed'] and report['all_contacts_passed'] and
        report['all_protected_pixels_equal'] and audio['audio_text_and_mux_checks_passed'] and
        all(row['passed'] for row in report['sampled_vision']))
    path.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
