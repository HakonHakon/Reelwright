"""Use the production silent-start compositor on the retained completed take, without video regeneration."""
import copy
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, jobs, locations3d, media, store


def main():
    path = ROOT / '.runtime/locations/app-wide-start-state.json'
    if path.exists():
        raise RuntimeError('Startup repair exists; inspect its exact review before recovery')
    original = json.loads((ROOT / '.runtime/locations/app-wide-state.json').read_text())
    review = json.loads((ROOT / 'docs/locations/app-wide-review.json').read_text())
    if not review['objective_checks_passed']:
        raise RuntimeError('Existing native take has unresolved objective failures')
    source = original['stages']['video']['composite3d']['source']
    job = jobs.Job('film', 'Verified-silence startup repair and full review', lambda: None, {})
    job.log_path = str(path.with_suffix('.job.log'))
    cx = beatfilm._Ctx(job, original['sid'], original['eid'])
    sc, _, b = beatfilm.find_beat(cx.film, 'B1')
    work = ROOT / '.runtime/locations/app-wide-start-input.wav'
    beatfilm._talk_audio(cx, beatfilm.on_screen_lines(b), str(work), 3)
    slots = locations3d.silent_start_frames(work, 25)
    if not slots:
        raise RuntimeError('Actual input has no complete silent native slots eligible for repair')
    state = copy.deepcopy(original)
    state['status'] = 'repairing_verified_silent_start'
    state['repair_reason'] = (f'Directly reviewed native frame1 has over-saturated skin. Hold checked source only in '
        f'first{slots}native slots contained in literal PCM silence (maximum200ms); leave every later frame and audio untouched.')
    path.write_text(json.dumps(state, indent=2) + '\n')
    destination, meta = locations3d.paste_video(job, b, store.abs_media(source), cx.s,
        startup_hold={'image': cx.abs(b['keyframe']['selected']), 'audio': str(work)})
    state['stages']['video'] = {'file': store.rel(destination), 'composite3d': meta,
        'probe': media.probe(cx.s['ffprobe'], destination), 'seconds': 3, 'voice': True}
    state['stages'].pop('sampled_faces', None)
    state['status'] = 'generated_needs_visual_audio_and_contact_review'
    path.write_text(json.dumps(state, indent=2) + '\n')
    subprocess.run([sys.executable, str(ROOT / 'tools/locations/review_app_wide.py'), '--state', str(path),
                    '--report', str(ROOT / 'docs/locations/app-wide-start-review.json'),
                    '--audio-report', str(ROOT / 'docs/locations/app-wide-start-audio.json')], check=True)


if __name__ == '__main__':
    main()
