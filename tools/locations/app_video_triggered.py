"""Verify the diagnosed missing-video-trigger fix using existing passed keyframe and native camera passes."""
import json
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import requests
from studio import beatfilm, jobs, media, store


def main():
    out = ROOT / '.runtime/locations/app-video-triggered-state.json'
    if out.exists():
        raise RuntimeError('Trigger-fix verification exists; inspect its exact job before recovery')
    prior = json.loads((ROOT / '.runtime/locations/app-video-aligned-state.json').read_text())
    if prior['status'] != 'failed' or not prior['stages']['keyframe']['checks']['passed']:
        raise RuntimeError('This continuation requires a passed keyframe and failed video preparation')
    cx_ids = prior['sid'], prior['eid']
    original_workflow = Path(store.ep_dir(*cx_ids)) / 'film/SC1/B1_aligned_smoke_model.workflow.json'
    wf = json.loads(original_workflow.read_text())
    trigger = store.get_character(cx_ids[0], 'maryam')['video_lora']['trigger']
    if trigger in wf['8']['inputs']['text']:
        raise RuntimeError('The failed take already contains the required trigger; this diagnosis does not apply')
    queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI busy; leave existing inference alone')
    state = {'sid': cx_ids[0], 'eid': cx_ids[1], 'status': 'native_depth_video', 'stages': {},
             'diagnosis': 'Production path loaded the character video LoRA without its required trigger. '
                          'Actual failed native frame19 contains ghost/double exposure and tiny second figures. '
                          'Fix conditioning, suppress naming absent identities, reuse passed actor/depth; no new Qwen/Blender.'}
    def save():
        temp = out.with_suffix('.tmp')
        temp.write_text(json.dumps(state, indent=2) + '\n')
        temp.replace(out)
    save()
    job = jobs.Job('film', 'Verify 3D video identity trigger conditioning', lambda: None, {})
    job.log_path = str(out.with_suffix('.job.log'))
    try:
        cx = beatfilm._Ctx(job, *cx_ids)
        sc, _, b = beatfilm.find_beat(cx.film, 'B1')
        first = b['keyframe']['selected']
        if b['keyframe']['status'] != 'passed':
            raise RuntimeError('Existing checked keyframe changed')
        dest = Path(cx.dir) / 'SC1/B1_triggered_smoke.mp4'
        got = beatfilm._render_beat_clip(cx, 'wan_fun_control', sc, b, None,
            {'seconds': 3, 'mode': 'hold', 'to': None}, first, None, str(dest), 1, 0, 0, 0)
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
