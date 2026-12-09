"""One diagnosed framing correction for the integration smoke; fresh local actor generation, no relaxed checks."""
import copy
import json
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import requests
from studio import beatfilm, jobs, locations3d, media, store


def main():
    previous = ROOT / '.runtime/locations/app-video-smoke-state.json'
    output = ROOT / '.runtime/locations/app-video-ms-state.json'
    if output.exists():
        raise RuntimeError('Correction state exists; inspect its exact job before doing anything')
    state = json.loads(previous.read_text())
    if state['status'] != 'failed' or not all('crop' in q for q in state['stages']['keyframe']['checks']['failed']):
        raise RuntimeError('The recorded failure does not match this framing diagnosis')
    queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI busy; leave the existing job running')
    state = {'sid': state['sid'], 'eid': state['eid'], 'status': 'correcting_framing', 'stages': {},
             'diagnosis': 'Smoke reused a thigh-cropped1.5m proof frame but requested waist-cropped medium. '
                          'Use the standard1.15m medium camera and generate an actor at that framing; retain all checks.'}
    def save():
        temp = output.with_suffix('.tmp')
        temp.write_text(json.dumps(state, indent=2) + '\n')
        temp.replace(output)
    save()
    job = jobs.Job('film', '3D integration medium framing correction', lambda: None, {})
    job.log_path = str(output.with_suffix('.job.log'))
    try:
        cx = beatfilm._Ctx(job, state['sid'], state['eid'])
        sc, _, b = beatfilm.find_beat(cx.film, 'B1')
        locations3d.set_beat_camera(sc, b, {'preset': 'push_in', 'size': 'MS', 'lens_mm': 24,
                                          'distance_m': .18, 'shift': [.12, 0]}, engine='wan_fun_control')
        b.update(image_model='qwen_2511', start_from='set')
        b['frame_prompt'] = ('Add only Maryam from her reference image, olive sleeveless top and dark trousers, '
            'standing calmly in left profile and listening to Hakon off-screen left. '
            'Top edge just above her bun, bottom edge at her natural waist. Keep the room camera fixed.')
        cx.save()
        locations3d.render_plates(job, cx.sid, cx.eid)
        cx = beatfilm._Ctx(job, cx.sid, cx.eid)
        cx.s.setdefault('film', {}).update(checker='ollama:qwen3.6:27b', candidates=1, rounds=1, staging=False)
        cx.image_source = 'qwen_2511'
        sc, _, b = beatfilm.find_beat(cx.film, 'B1')
        state['stages']['plates'] = b['plate3d']
        state['status'] = 'generating_checked_actor'
        save()
        if not beatfilm._draw_rounds(cx, sc, 0, b['keyframe'], beatfilm.all_checks(b, cx.names, sc)):
            state['stages']['keyframe'] = copy.deepcopy(b['keyframe'])
            raise RuntimeError('Fresh actor failed unchanged app checks; no video submitted')
        state['stages']['keyframe'] = copy.deepcopy(b['keyframe'])
        state['status'] = 'native_depth_video'
        save()
        beatfilm.unload_vision(cx.s)
        dest = Path(cx.dir) / 'SC1/B1_medium_smoke.mp4'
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
