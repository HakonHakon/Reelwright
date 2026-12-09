"""Resume only after diagnosed extra-person failure, reusing an isolated reviewed actor with geometric alignment."""
import json
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import requests
from studio import beatfilm, jobs, locations3d, media, store


def main():
    path = ROOT / '.runtime/locations/app-video-aligned-state.json'
    if path.exists():
        raise RuntimeError('Aligned recovery state exists; inspect it instead of duplicating work')
    prior = json.loads((ROOT / '.runtime/locations/app-video-ms-state.json').read_text())
    if prior['status'] != 'failed' or 'extra cast components' not in prior.get('error', ''):
        raise RuntimeError('Recovery requires the diagnosed extra-person segmentation rejection')
    queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI busy; leave existing inference alone')
    state = {'sid': prior['sid'], 'eid': prior['eid'], 'status': 'aligning_reviewed_actor', 'stages': {},
             'diagnosis': 'New Qwen picture invented a second foreground person. Reuse the previously reviewed '
                          'isolated profile, align it to the current3D mark/crop, retain segmentation and all app checks.'}
    def save():
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(state, indent=2) + '\n')
        temp.replace(path)
    save()
    job = jobs.Job('film', '3D actor alignment and production native video', lambda: None, {})
    job.log_path = str(path.with_suffix('.job.log'))
    try:
        cx = beatfilm._Ctx(job, state['sid'], state['eid'])
        cx.s.setdefault('film', {})['checker'] = 'ollama:qwen3.6:27b'
        sc, _, b = beatfilm.find_beat(cx.film, 'B1')
        source = ROOT / 'studio_data/locations/_shots/demo/e3/S020/proof_compare_retarget/keyframes/first.png'
        first, pixels = locations3d.paste_keyframe(job, sc, b, str(source))
        checks = beatfilm.all_checks(b, cx.names, sc)
        checked = beatfilm.score(checks, beatfilm.check_many(cx.s, [(first, checks)])[0])
        likeness = beatfilm.likeness(cx, first, b['present'])
        state['stages']['keyframe'] = {'file': store.rel(first), 'pixels': pixels, 'likeness': likeness, 'checks': checked}
        save()
        if not checked['passed'] or any(likeness.get(cid, -1) < beatfilm.LIKENESS_CLOSE for cid in b['present']):
            raise RuntimeError('Aligned actor fails actual unchanged app checks; no video submitted')
        b['keyframe'].update(selected=store.rel(first), status='passed', approved=False,
                             candidates=[{'file': store.rel(first), 'passed': True, 'checks': checked, 'composite3d': pixels}])
        cx.save()
        beatfilm.unload_vision(cx.s)
        state['status'] = 'native_depth_video'
        save()
        dest = Path(cx.dir) / 'SC1/B1_aligned_smoke.mp4'
        got = beatfilm._render_beat_clip(cx, 'wan_fun_control', sc, b, None,
            {'seconds': 3, 'mode': 'hold', 'to': None}, b['keyframe']['selected'], None, str(dest), 1, 0, 0, 0)
        state['stages']['video'] = {**got, 'file': store.rel(str(dest)), 'probe': media.probe(cx.s['ffprobe'], str(dest))}
        state['stages']['sampled_faces'] = beatfilm._clip_faces(cx, str(dest), b, None)
        state['status'] = 'generated_needs_visual_and_acting_review'
        b['clip'] = {'file': store.rel(str(dest)), 'selected': store.rel(str(dest)), 'engine': 'wan_fun_control',
                     'seconds': got['seconds'], 'mode': 'hold', 'to': None, 'status': 'check',
                     'composite3d': got['composite3d'], 'checks': [], 'history': []}
        cx.save()
        save()
    except BaseException as exc:
        state.update(status='failed', error=str(exc), traceback=traceback.format_exc(), job_log=job.log)
        save()
        raise


if __name__ == '__main__':
    main()
