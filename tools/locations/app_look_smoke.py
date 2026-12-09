"""Render the frozen approved camera look through the production backend, without actor inference."""
import json
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, jobs, locations3d, store


def main():
    path = ROOT / '.runtime/locations/app-look-state.json'
    if path.exists():
        raise RuntimeError('Production look verification exists; inspect its exact worker before recovery')
    state = {'status': 'starting', 'stages': {}}
    def save():
        temp = path.with_suffix('.tmp')
        temp.write_text(json.dumps(state, indent=2) + '\n')
        temp.replace(path)
    save()
    try:
        sid = '3d_location_integration_demo'
        eid = store.create_episode(sid, 'Approved room surface look')['id']
        film = beatfilm.normalize({'scenes': [{'id': 'SC1', 'cast': [{'id': 'hakon'}, {'id': 'maryam'}],
            'beats': [{'id': 'B1', 'duration': 3, 'present': ['maryam'], 'framing': 'medium',
                       'engine': 'wan', 'cut': True, 'end_reference': 'hold'}]}]})
        sc = film['scenes'][0]
        locations3d.bind_scene(sc, 'blue_training_room', 'v002')
        locations3d.set_beat_camera(sc, sc['beats'][0], {'size': 'MS', 'framing_height_m': 1.5, 'preset': 'push_in',
            'lens_mm': 24, 'distance_m': .25, 'shift': [.12, 0], 'look_key': '6871115861bcae8490da'}, engine='wan')
        store.update_episode(sid, eid, lambda ep: ep.update(film=film))
        state.update(sid=sid, eid=eid, status='rendering_approved_look')
        save()
        job = jobs.Job('film', 'Production approved camera look verification', lambda: None, {})
        job.log_path = str(path.with_suffix('.job.log'))
        locations3d.render_plates(job, sid, eid)
        state['stages']['plate'] = store.get_episode(sid, eid)['film']['scenes'][0]['beats'][0]['plate3d']
        state['status'] = 'rendered_needs_actual_visual_review'
        save()
    except BaseException as exc:
        state.update(status='failed', error=str(exc), traceback=traceback.format_exc())
        save()
        raise


if __name__ == '__main__':
    main()
