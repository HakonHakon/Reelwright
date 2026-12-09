"""Render warm reading room v003 native camera plates through the production backend.

Proves the approved second location produces validated native plates in the real app path
(locations3d.render_plates), covering a wide master, a single MCU and an OTS (foreground occlusion).
No actor/image/video-model inference: geometry-native plates only. Isolated demo project.

The reading-room cameras are VERTICAL-fit for the project's portrait 9:16 format, so the demo
style aspect is set explicitly (the app default is 16:9). --tag keeps separate runs' evidence.
"""
import argparse
import json
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, jobs, locations3d, store


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--aspect', default='9:16')
    ap.add_argument('--tag', default='portrait')
    args = ap.parse_args()
    path = ROOT / f'.runtime/locations/reading-plate-{args.tag}-state.json'
    if path.exists():
        raise RuntimeError('Reading plate smoke exists; inspect its exact worker before recovery')
    state = {'status': 'starting', 'location_id': 'warm_reading_room', 'version': 'v003', 'aspect': args.aspect}

    def save():
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(state, indent=2) + '\n')
        temp.replace(path)

    save()
    try:
        series = store.create_series(f'3D reading room plate demo {args.tag}')
        sid = series['id']
        style = store.get_style(sid)
        style['aspect'] = args.aspect
        store.save_style(sid, style)
        eid = store.create_episode(sid, f'Reading room native plates {args.tag}')['id']
        cameras = [('B1', 'cam.reading.MASTER'), ('B2', 'cam.reading.hakon.MCU'), ('B3', 'cam.reading.maryam.OTS')]
        film = beatfilm.normalize({'scenes': [{'id': 'SC1', 'cast': [{'id': 'hakon'}, {'id': 'maryam'}],
            'beats': [{'id': bid, 'duration': 3, 'engine': 'wan', 'cut': True} for bid, _ in cameras]}]})
        sc = film['scenes'][0]
        locations3d.bind_scene(sc, 'warm_reading_room', 'v003')
        for beat, (bid, name) in zip(sc['beats'], cameras):
            locations3d.set_beat_camera(sc, beat, {'name': name}, engine='wan')
        store.update_episode(sid, eid, lambda ep: ep.update(film=film))
        state.update(sid=sid, eid=eid, status='rendering_native_plates',
                     cameras=[name for _, name in cameras])
        save()
        job = jobs.Job('film', f'Reading room native plate verification {args.tag}', lambda: None, {})
        job.log_path = str(path.with_suffix('.job.log'))
        locations3d.render_plates(job, sid, eid)
        beats = store.get_episode(sid, eid)['film']['scenes'][0]['beats']
        state['plates'] = {b['id']: b.get('plate3d') for b in beats}
        state['status'] = 'rendered_needs_actual_visual_review'
        save()
        print(f'Reading-room native plates rendered ({args.aspect}) through production path', flush=True)
    except BaseException as exc:
        state.update(status='failed', error=str(exc), traceback=traceback.format_exc())
        save()
        raise


if __name__ == '__main__':
    main()
