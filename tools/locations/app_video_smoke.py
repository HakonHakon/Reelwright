"""Exercise the real production 3D video dispatcher in a separate, visible demo project.

Run durably; the state file prevents accidental duplicate inference. Original proof artifacts are read-only.
This is a production-function integration check, not a claim that port8020 was deployed or visually reviewed.
"""
from __future__ import annotations

import argparse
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
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--state', type=Path, required=True)
    args = ap.parse_args()
    if args.state.exists():
        raise RuntimeError('Smoke state exists; inspect its exact process/prompt before recovery')
    queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
    live = requests.get('http://127.0.0.1:8020/api/jobs', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending') or any(j['status'] in ('running', 'queued') for j in live):
        raise RuntimeError('An existing production job is active; do not compete with it')
    state = {'status': 'starting', 'stages': {}, 'port8020_deployed': False}
    def save():
        args.state.parent.mkdir(parents=True, exist_ok=True)
        temp = args.state.with_suffix('.tmp')
        temp.write_text(json.dumps(state, indent=2) + '\n')
        temp.replace(args.state)
    save()
    job = jobs.Job('film', '3D production dispatcher integration smoke', lambda: None, {})
    job.log_path = str(args.state.with_suffix('.job.log'))
    try:
        source = ROOT / 'studio_data/locations/_shots/demo/e3/S020/proof_compare_retarget/keyframes/first.png'
        sid = store.create_series('3D location integration demo')['id']
        eid = store.create_episode(sid, 'Native depth production take')['id']
        state.update(sid=sid, eid=eid)
        save()
        bible = store.bible('bench_walk')
        store.save_style(sid, {**bible['style'], 'film_video': 'wan_fun_control', 'aspect': '9:16'})
        for char in bible['characters'].values():
            store.save_character(sid, copy.deepcopy(char))
        film = beatfilm.normalize({'scenes': [{'id': 'SC1', 'cast': [{'id': 'hakon'}, {'id': 'maryam'}],
            'beats': [{'id': 'B1', 'present': ['maryam'], 'framing': 'medium', 'duration': 3,
                'engine': 'wan_fun_control', 'end_reference': 'hold', 'cut': True,
                'text': 'Maryam stands calmly listening to Hakon off-screen to her left.',
                'motion': 'Maryam stands calmly, breathing naturally, looking slightly left at Hakon outside frame. '
                          'Slow physical dolly forward, fixed focal length. No talking, no cut.',
                'facts': [{'who': 'maryam', 'looks_at': 'hakon', 'feeling': 'calm', 'where': '', 'facing': 'left'}]}]}]})
        sc = film['scenes'][0]
        locations3d.bind_scene(sc, 'blue_training_room', 'v002')
        sc['beats'][0]['camera'] = {'preset': 'push_in', 'size': 'MS', 'lens_mm': 24,
                                   'framing_height_m': 1.5, 'shift': [.12, 0]}
        locations3d.link_bible_location(sid, sc['set3d'])
        store.update_episode(sid, eid, lambda ep: ep.update(film=film))
        state['status'] = 'rendering_camera'
        save()
        locations3d.render_plates(job, sid, eid)
        cx = beatfilm._Ctx(job, sid, eid)
        cx.s.setdefault('film', {})['checker'] = 'ollama:qwen3.6:27b'
        sc, _, b = beatfilm.find_beat(cx.film, 'B1')
        state['stages']['plates'] = b['plate3d']
        state['status'] = 'checking_reused_reviewed_actor'
        save()
        first, pixels = locations3d.paste_keyframe(job, sc, b, str(source))
        likeness = beatfilm.likeness(cx, first, b['present'])
        checks = beatfilm.all_checks(b, cx.names, sc)
        answers = beatfilm.check_many(cx.s, [(first, checks)])[0]
        checked = beatfilm.score(checks, answers)
        state['stages']['keyframe'] = {'file': store.rel(first), 'pixels': pixels, 'likeness': likeness, 'checks': checked}
        save()
        if not checked['passed'] or any(likeness.get(cid, -1) < beatfilm.LIKENESS_CLOSE for cid in b['present']):
            raise RuntimeError('Reused actor fails actual app checks; no video submitted')
        b['keyframe'].update(selected=store.rel(first), status='passed', approved=False,
                             candidates=[{'file': store.rel(first), 'passed': True, 'checks': checked}])
        cx.save()
        beatfilm.unload_vision(cx.s)
        state['status'] = 'native_depth_video'
        save()
        dest = Path(cx.dir) / 'SC1/B1_smoke.mp4'
        got = beatfilm._render_beat_clip(cx, 'wan_fun_control', sc, b, None,
            {'seconds': 3, 'mode': 'hold', 'to': None}, b['keyframe']['selected'], None, str(dest), 1, 0, 0, 0)
        state['stages']['video'] = {**got, 'file': store.rel(str(dest)), 'probe': media.probe(cx.s['ffprobe'], str(dest))}
        state['status'] = 'generated_needs_visual_and_acting_review'
        state['stages']['sampled_faces'] = beatfilm._clip_faces(cx, str(dest), b, None)
        b['clip'] = {'file': store.rel(str(dest)), 'selected': store.rel(str(dest)), 'engine': 'wan_fun_control',
                     'seconds': got['seconds'], 'mode': 'hold', 'to': None, 'status': 'check',
                     'composite3d': got['composite3d'], 'checks': [], 'history': []}
        cx.save()
        state['job_log'] = job.log
        save()
    except BaseException as exc:
        state.update(status='failed', error=str(exc), traceback=traceback.format_exc(), job_log=job.log)
        save()
        raise


if __name__ == '__main__':
    main()
