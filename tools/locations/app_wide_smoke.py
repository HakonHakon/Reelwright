"""Real production locked two-person dialogue, using the reviewed source and unchanged existing voice."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
import requests
from studio import beatfilm, jobs, locations3d, media, store


def main():
    path = ROOT / '.runtime/locations/app-wide-state.json'
    if path.exists():
        raise RuntimeError('Wide integration state exists; inspect its exact job before recovery')
    queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI busy; do not compete with an existing job')
    state = {'status': 'starting', 'stages': {}}
    def save():
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(state, indent=2) + '\n')
        temp.replace(path)
    save()
    job = jobs.Job('film', 'Production locked dialogue and floor-contact integration', lambda: None, {})
    job.log_path = str(path.with_suffix('.job.log'))
    try:
        bible = store.bible('bench_walk')
        sid = store.create_series('3D wide dialogue integration demo')['id']
        eid = store.create_episode(sid, 'Locked dialogue with floor contacts')['id']
        state.update(sid=sid, eid=eid)
        save()
        store.save_style(sid, {**bible['style'], 'film_video': 'infinitetalk', 'film_3d_resolution': 'detail', 'aspect': '9:16'})
        for c in bible['characters'].values():
            store.save_character(sid, copy.deepcopy(c))
        voice = Path(store.ep_dir(sid, eid)) / 'film/voices/maryam_existing.wav'
        voice.parent.mkdir(parents=True)
        # The proven source includes trailing silence. Keep all speech samples; shorten only its silent tail.
        source = ROOT / 'studio_data/locations/_shots/demo/e4/S010_LOCKED/wide_dialogue01/voice.wav'
        subprocess.run(['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-t', '1.7', '-c:a', 'pcm_s16le', str(voice)], check=True)
        film = beatfilm.normalize({'scenes': [{'id': 'SC1', 'cast': [{'id': 'hakon'}, {'id': 'maryam'}],
            'positions': [{'id': 'hakon', 'side': 'left'}, {'id': 'maryam', 'side': 'right'}],
            'beats': [{'id': 'B1', 'cut': True, 'end_reference': 'hold', 'duration': 3,
                'engine': 'infinitetalk', 'present': ['hakon', 'maryam'], 'framing': 'wide',
                'text': 'Maryam asks Hakon whether he has the tickets. They face each other, standing on their marks.',
                'motion': 'Maryam speaks calmly to Hakon. Hakon listens with his mouth closed. Both remain standing, '
                          'feet planted, facing each other. Locked camera. No cut.',
                'facts': [{'who': 'hakon', 'looks_at': 'maryam', 'facing': 'right', 'feeling': 'calm', 'where': ''},
                          {'who': 'maryam', 'looks_at': 'hakon', 'facing': 'left', 'feeling': 'calm', 'where': ''}],
                'dialogue': [{'speaker': 'maryam', 'line': 'You got the tickets?', 'audio': store.rel(str(voice)), 'start': 0}]}]}]})
        sc = film['scenes'][0]
        locations3d.bind_scene(sc, 'blue_training_room', 'v002')
        locations3d.set_beat_camera(sc, sc['beats'][0], {'name': 'cam.training.MASTER', 'preset': 'locked'},
                                   engine='infinitetalk', image={'width': 576, 'height': 1024})
        store.update_episode(sid, eid, lambda ep: ep.update(film=film))
        state['status'] = 'native_contact_plates'
        save()
        locations3d.render_plates(job, sid, eid)
        cx = beatfilm._Ctx(job, sid, eid)
        cx.s.setdefault('film', {})['checker'] = 'ollama:qwen3.6:27b'
        sc, _, b = beatfilm.find_beat(cx.film, 'B1')
        source = ROOT / 'studio_data/locations/_shots/demo/e4/S010_LOCKED/wide_proof02/people.png'
        first, pixels = locations3d.paste_keyframe(job, sc, b, str(source), actor_refs={cid: cx.ref_photos(cid, 4) for cid in b['present']})
        checks = beatfilm.all_checks(b, cx.names, sc)
        checked = beatfilm.score(checks, beatfilm.check_many(cx.s, [(first, checks)])[0])
        likeness = beatfilm.likeness(cx, first, b['present'])
        state['stages']['keyframe'] = {'file': store.rel(first), 'pixels': pixels, 'likeness': likeness, 'checks': checked}
        save()
        if not checked['passed'] or any(likeness.get(cid, -1) < beatfilm.LIKENESS_MIN for cid in b['present']):
            raise RuntimeError('Aligned wide keyframe fails unchanged app checks; no video submitted')
        b['keyframe'].update(selected=store.rel(first), status='passed', approved=False,
                             candidates=[{'file': store.rel(first), 'passed': True, 'checks': checked, 'composite3d': pixels}])
        cx.save()
        beatfilm.unload_vision(cx.s)
        state['status'] = 'native_locked_dialogue'
        save()
        dest = Path(cx.dir) / 'SC1/B1_locked_dialogue.mp4'
        got = beatfilm._render_beat_clip(cx, 'infinitetalk', sc, b, None,
            {'seconds': 3, 'mode': 'hold', 'to': None}, b['keyframe']['selected'], None, str(dest), 1, 0, 0, 0)
        state['stages']['video'] = {**got, 'file': store.rel(str(dest)), 'probe': media.probe(cx.s['ffprobe'], str(dest))}
        state['stages']['sampled_faces'] = beatfilm._clip_faces(cx, str(dest), b, None)
        state['status'] = 'generated_needs_visual_audio_and_contact_review'
        b['clip'] = {'file': store.rel(str(dest)), 'selected': store.rel(str(dest)), 'engine': 'infinitetalk',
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
