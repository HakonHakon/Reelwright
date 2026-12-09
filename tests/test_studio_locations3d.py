"""Film integration contracts; model inference is never used by these tests."""
import copy
import json
import os
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from studio import beatfilm, jobs, locations3d as loc, settings, store
from tools.locations.versions import tree_files


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'DATA_ROOT', str(tmp_path))
    folder = tmp_path / 'locations/room/v001'
    folder.mkdir(parents=True)
    spec = {'id': 'room', 'marks': {'mark.left': {'position': [-.5, 0, 0], 'eye_height_m': 1.65, 'actor': 'a'},
                                  'mark.right': {'position': [.5, 0, 0], 'eye_height_m': 1.6, 'actor': 'b'}},
            'objects': [], 'cameras': [], 'landmarks': [], 'light_presets': ['day', 'night'],
            'playable_bounds': {'min': [-4, -4, 0], 'max': [4, 4, 3]}}
    (folder / 'build_spec.json').write_text(json.dumps(spec))
    (folder / 'set.blend').write_bytes(b'isolated unit fixture, no real Blender file')
    (folder / 'approval.json').write_text(json.dumps({'approved_at': 'fixture', 'location_id': 'room',
                                                     'version': 'v001', 'files': tree_files(folder)}))
    (folder.parent / 'location.json').write_text(json.dumps({'id': 'room', 'name': 'Room',
                    'versions': {'v001': {'blend': 'v001/set.blend', 'approved': True},
                                 'v002': {'blend': 'v002/set.blend', 'approved': True}}}))
    return folder


def scene():
    return beatfilm.normalize({'scenes': [{'id': 'SC1', 'cast': [{'id': 'a'}, {'id': 'b'}],
                  'plate': {'selected': 'old.png', 'candidates': [{'file': 'old.png'}]},
                  'beats': [{'id': 'B1', 'present': ['a', 'b'], 'duration': 3, 'cut': True,
                             'keyframe': {'selected': 'person.png', 'approved': True, 'status': 'passed',
                                          'candidates': [{'file': 'person.png'}]},
                             'clip': {'file': 'take.mp4', 'locked': True}}]}]})['scenes'][0]


def test_library_requires_real_approval_and_detects_changed_geometry(library):
    assert [v['version'] for v in loc.location_versions('room')] == ['v001']
    assert loc.list_locations()[0]['name'] == 'Room'
    (library / 'set.blend').write_bytes(b'changed after approval')
    assert loc.list_locations() == []
    with pytest.raises(ValueError, match='changed'):
        loc.load_version('room', 'v001')
    for identifier in ['../room', '_shots', 'room/other', '/tmp']:
        with pytest.raises(ValueError):
            loc.location_versions(identifier)


def test_location_change_keeps_media_history_and_take_locks(library):
    sc = scene()
    loc.bind_scene(sc, 'room', 'v001')
    assert sc['set3d']['marks'] == {'a': 'mark.left', 'b': 'mark.right'}
    b = sc['beats'][0]
    assert b['keyframe']['selected'] is None
    assert b['keyframe']['earlier'] == [{'file': 'person.png'}]
    assert b['clip']['file'] == 'take.mp4' and b['clip']['locked'] and b['clip']['stale']
    loc.bind_scene(sc, None)
    assert sc['plate']['selected'] == 'old.png'
    assert 'set3d' not in sc


def test_camera_native_cadence_and_invalid_camera_are_not_silent_fallbacks(library):
    sc = scene()
    loc.bind_scene(sc, 'room', 'v001')
    b = sc['beats'][0]
    assert loc.solve_camera(sc, b, engine='ltx', seconds=2.1)[0]['range']['last'] == 57
    assert loc.solve_camera(sc, b, engine='wan_fun_control')[0]['range']['last'] == 49
    assert loc.solve_camera(sc, b, engine='infinitetalk')[0]['range']['last'] == 75
    with pytest.raises(ValueError, match='does not belong'):
        loc.set_beat_camera(sc, b, {'name': 'invented.camera'})
    assert 'camera' not in b
    with pytest.raises(ValueError, match='locked camera'):
        loc.set_beat_camera(sc, b, {'preset': 'push_in'}, engine='infinitetalk')
    with pytest.raises(ValueError, match='distinct'):
        loc.bind_scene(sc, 'room', 'v001', marks={'a': 'mark.left', 'b': 'mark.left'})


def test_bound_scene_does_not_use_scene_plate_when_beat_camera_is_missing(library):
    sc = scene()
    loc.bind_scene(sc, 'room', 'v001')
    with pytest.raises(ValueError, match='Render this beat'):
        loc.plate_for(sc, sc['beats'][0])
    assert loc.plate_for({}, {}) is None


class Job:
    def __init__(self):
        self.log = []
        self.progress = None
    def say(self, value):
        self.log.append(value)
    def check(self):
        pass


@pytest.fixture
def render_project(library, monkeypatch):
    sid = store.create_series('3D integration fixture')['id']
    eid = store.create_episode(sid, 'One scene')['id']
    sc = scene()
    sc['beats'][0]['clip'] = {}
    loc.bind_scene(sc, 'room', 'v001')
    store.update_episode(sid, eid, lambda ep: ep.update(film={'scenes': [sc]}))
    monkeypatch.setattr(loc, '_gate', lambda: None)
    monkeypatch.setattr(beatfilm, 'sizes', lambda aspect: {'video': (64, 112), 'image': (64, 112)})
    monkeypatch.setattr(loc, 'validate_manifest', lambda folder: {'passed': True})
    monkeypatch.setattr(loc, '_contact_factors', lambda job, folder: None)
    calls = []
    def render(job, saved, shot):
        calls.append(shot)
        for name in ['first.png', 'last.png', 'preview.mp4']:
            (shot.parent / name).write_bytes(b'worker fixture')
        (shot.parent / 'manifest.json').write_text('{}')
    monkeypatch.setattr(loc, '_run_blender', render)
    return sid, eid, calls


def test_job_publishes_verified_cache_and_duration_change_keeps_same_view_approval(render_project):
    sid, eid, calls = render_project
    loc.render_plates(Job(), sid, eid)
    sc = store.get_episode(sid, eid)['film']['scenes'][0]
    assert loc.plate_for(sc, sc['beats'][0], image={'width': 64, 'height': 112})
    loc.render_plates(Job(), sid, eid)
    assert len(calls) == 1
    def change(ep):
        b = ep['film']['scenes'][0]['beats'][0]
        b['keyframe'].update(selected='approved_person.png', approved=True, status='passed')
        b['clip'] = {'file': 'previous_duration.mp4'}
        b['duration'] = 5
    store.update_episode(sid, eid, change)
    loc.render_plates(Job(), sid, eid)
    assert len(calls) == 2
    b = store.get_episode(sid, eid)['film']['scenes'][0]['beats'][0]
    assert b['keyframe']['approved'] and b['keyframe']['selected'] == 'approved_person.png'
    assert b['clip']['stale']
    loc.render_plates(Job(), sid, eid, seconds_by_beat={'B1': 7})
    sc = store.get_episode(sid, eid)['film']['scenes'][0]
    assert sc['beats'][0]['plate3d']['range']['last'] == 169
    # A longer spoken line changes the video range, while its first keyframe is still valid.
    assert loc.plate_for(sc, sc['beats'][0], image={'width': 64, 'height': 112})


def test_in_flight_camera_edit_prevents_stale_render_selection(render_project, monkeypatch):
    sid, eid, calls = render_project
    original = loc._run_blender
    def edit_during_render(job, saved, shot):
        original(job, saved, shot)
        store.update_episode(sid, eid, lambda ep: ep['film']['scenes'][0]['beats'][0].update(camera={'preset': 'push_in'}))
    monkeypatch.setattr(loc, '_run_blender', edit_during_render)
    with pytest.raises(ValueError, match='changed during rendering'):
        loc.render_plates(Job(), sid, eid)
    assert 'plate3d' not in store.get_episode(sid, eid)['film']['scenes'][0]['beats'][0]
    assert calls[0].is_file()  # Completed work retained, not selected over a newer choice.


def test_cancellation_terminates_only_the_own_blender_process_group(tmp_path, monkeypatch):
    shot = tmp_path / 'shot.json'
    shot.write_text(json.dumps({'camera': {'preset': 'locked'}}))
    process = SimpleNamespace(pid=98765, wait=lambda timeout: 0, poll=lambda: 0)
    monkeypatch.setattr(loc.subprocess, 'Popen', lambda *a, **kw: process)
    killed = []
    monkeypatch.setattr(loc.os, 'killpg', lambda pid, sig: killed.append((pid, sig)))
    job = Job()
    def cancel():
        raise jobs.Cancelled()
    job.check = cancel
    with pytest.raises(jobs.Cancelled):
        loc._run_blender(job, {'blend': tmp_path / 'set.blend'}, shot)
    assert killed == [(98765, loc.signal.SIGTERM)]


def test_keyframe_input_is_own_camera_even_when_previous_cast_is_unchanged(render_project):
    sid, eid, _ = render_project
    loc.render_plates(Job(), sid, eid)
    sc = store.get_episode(sid, eid)['film']['scenes'][0]
    current = copy.deepcopy(sc['beats'][0])
    previous = copy.deepcopy(current)
    previous['id'] = 'PREVIOUS'
    previous['keyframe']['selected'] = 'previous.png'
    current['cut'] = False
    sc['beats'] = [previous, current]
    cx = SimpleNamespace(s={'film': {'video_engine': 'ltx'}}, size={'video': (64, 112)},
                         abs=store.abs_media, ref_photos=lambda cid, n: [f'/refs/{cid}.png'])
    inputs = beatfilm._beat_inputs(cx, sc, 1)
    assert inputs[0] == store.abs_media(current['plate3d']['first'])
    assert inputs[1:] == ['/refs/a.png', '/refs/b.png']
    assert 'previous.png' not in inputs[0]


def test_generated_room_repaint_is_removed_before_keyframe_publication(render_project, monkeypatch, tmp_path):
    import cv2
    import numpy as np
    sid, eid, _ = render_project
    loc.render_plates(Job(), sid, eid)
    sc = store.get_episode(sid, eid)['film']['scenes'][0]
    beat = sc['beats'][0]
    plate = beat['plate3d']
    folder = Path(store.abs_media(plate['shot'])).parent
    plate['image'] = {'width': 128, 'height': 224}
    # This synthetic repaint test has no physical body/sole geometry; those contracts have separate tests.
    shot = json.loads((folder / 'shot.json').read_text())
    shot.pop('contact_shadows', None)
    (folder / 'shot.json').write_text(json.dumps(shot))
    (folder / 'camera_track.json').write_text(json.dumps([{'matrix_world': np.eye(4).tolist()}]))
    base = np.full((224, 128, 3), (80, 40, 20), np.uint16) * 257
    cv2.imwrite(str(folder / 'first.png'), base)
    alpha = np.zeros((224, 128), np.uint8)
    alpha[20:200, 15:45] = 255
    alpha[20:200, 80:110] = 255
    for cid in ['a', 'b']:
        dest = folder / 'mattes' / f'actor.{cid}'
        dest.mkdir(parents=True)
        cv2.imwrite(str(dest / '0001.png'), alpha)
    generated = np.full((224, 128, 3), 240, np.uint8)  # Deliberate whole-room repaint.
    generated[alpha > 0] = (20, 40, 150)
    raw = tmp_path / 'repaint.png'
    cv2.imwrite(str(raw), generated)
    def segmentation(job, command, log):
        out = Path(command[command.index('--out') + 1])
        out.mkdir()
        cv2.imwrite(str(out / 'actor.png'), alpha)
    monkeypatch.setattr(loc, '_run_process', segmentation)
    from studio import detect
    monkeypatch.setattr(detect, 'analyze', lambda *args: {'faces': []})
    output, evidence = loc.paste_keyframe(Job(), sc, beat, raw, actor_refs={'a': [], 'b': []})
    assert not evidence['placement']['aligned']  # Hidden/back-facing faces do not invent alignment or block the legacy policy.
    final = cv2.imread(output, cv2.IMREAD_UNCHANGED)
    mask = cv2.imread(store.abs_media(evidence['actor_mask']), 0)
    assert final.dtype == np.uint16
    assert np.array_equal(final[mask == 0], base[mask == 0])
    assert not np.array_equal(final[mask == 255], base[mask == 255])
    assert evidence['outside_mask_equal'] and raw.is_file()


def test_aligned_cast_preserves_refined_alpha_over_black_padding(render_project, monkeypatch, tmp_path):
    import cv2
    import numpy as np
    from studio import detect
    from tools.locations import masks, retarget_actor

    sid, eid, _ = render_project
    loc.render_plates(Job(), sid, eid)
    sc = store.get_episode(sid, eid)['film']['scenes'][0]
    beat = sc['beats'][0]
    folder = Path(store.abs_media(beat['plate3d']['shot'])).parent
    beat['plate3d']['image'] = {'width': 128, 'height': 224}
    shot = json.loads((folder / 'shot.json').read_text())
    shot.pop('contact_shadows', None)
    (folder / 'shot.json').write_text(json.dumps(shot))
    (folder / 'camera_track.json').write_text(json.dumps([{'matrix_world': np.eye(4).tolist()}]))
    base = np.full((224, 128, 3), 180, np.uint16) * 257
    cv2.imwrite(str(folder / 'first.png'), base)
    alpha = np.zeros((224, 128), np.uint8)
    alpha[20:200, 15:45] = 255
    alpha[20:200, 80:110] = 255
    alpha[20:200, 14] = 85  # The transformed soft edge must survive too.
    for cid in ['a', 'b']:
        dest = folder / 'mattes' / f'actor.{cid}'
        dest.mkdir(parents=True)
        cv2.imwrite(str(dest / '0001.png'), alpha)
    layer = np.zeros((224, 128, 3), np.uint8)
    layer[alpha > 0] = (20, 40, 150)
    raw = tmp_path / 'cast.png'
    cv2.imwrite(str(raw), layer)

    def segmentation(job, command, log):
        out = Path(command[command.index('--out') + 1])
        out.mkdir()
        cv2.imwrite(str(out / 'actor.png'), alpha)

    monkeypatch.setattr(loc, '_run_process', segmentation)
    monkeypatch.setattr(detect, 'analyze', lambda *args: {'faces': [{}, {}]})
    monkeypatch.setattr(retarget_actor, 'align_cast', lambda *a, **kw:
                        (layer, alpha, {'aligned': True, 'actors': [{'actor': 'a'}, {'actor': 'b'}]}))
    def reject_second_refinement(*args):
        pytest.fail('Already-refined cast alpha must not be refit against black padding')
    monkeypatch.setattr(masks, 'refine_actor_edges', reject_second_refinement)

    output, evidence = loc.paste_keyframe(Job(), sc, beat, raw, actor_refs={'a': [], 'b': []})
    final = cv2.imread(output, cv2.IMREAD_UNCHANGED)
    saved_alpha = cv2.imread(store.abs_media(evidence['actor_mask']), 0)
    assert np.array_equal(saved_alpha, alpha)
    assert np.array_equal(final[alpha == 0], base[alpha == 0])
    assert np.array_equal(final[alpha == 255], layer[alpha == 255].astype(np.uint16) * 257)
    assert evidence['refinement']['refined_before_alignment']


@pytest.mark.parametrize('is3d', [False, True])
def test_drawing_checks_the_composite_and_keeps_the_2d_path(render_project, monkeypatch, tmp_path, is3d):
    from PIL import Image
    sid, eid, _ = render_project
    loc.render_plates(Job(), sid, eid)
    for cid in ['a', 'b']:
        store.save_character(sid, {'id': cid, 'name': cid, 'refs': [], 'appearance': ''}, bump=False)
    cx = beatfilm._Ctx(Job(), sid, eid)
    sc = cx.film['scenes'][0]
    if not is3d:
        sc.pop('set3d')
    raw, pasted = tmp_path / 'generated.png', tmp_path / 'pasted.png'
    Image.new('RGB', (64, 112), 'red').save(raw)
    Image.new('RGB', (64, 112), 'blue').save(pasted)
    monkeypatch.setattr(beatfilm, '_pose_map', lambda *args: None)
    monkeypatch.setattr(beatfilm, '_film_edit', lambda *args: [str(raw)])
    monkeypatch.setattr(beatfilm, '_apply_likeness', lambda cx, scored, *args: scored)
    calls = []
    def paste(*args, **kwargs):
        calls.append('paste')
        return str(pasted), {'outside_mask_equal': True}
    monkeypatch.setattr(loc, 'paste_keyframe', paste)
    def check(cx, items):
        calls.append(items[0][0])
        return [{'answers': [], 'checker': 'fixture', 'checker_label': 'fixture'}]
    monkeypatch.setattr(beatfilm, '_check_images', check)
    kf = sc['beats'][0]['keyframe']
    assert beatfilm._draw_rounds(cx, sc, 0, kf, [])
    assert calls == (['paste', str(pasted)] if is3d else [str(raw)])
    assert ('composite3d' in kf['candidates'][0]) == is3d


def test_http_location_camera_and_background_queue_use_existing_film_job(render_project, monkeypatch):
    from fastapi.testclient import TestClient
    from studio import app as web
    sid, eid, _ = render_project
    client = TestClient(web.app)
    assert client.get('/api/locations3d').json()['locations'][0]['id'] == 'room'
    base = f'/api/s/{sid}/e/{eid}'
    response = client.post(base + '/film/scene/SC1/location3d', json={'location_id': 'room', 'version': 'v001'})
    assert response.status_code == 200
    assert store.bible(sid)['locations']['room']['set3d']['version'] == 'v001'
    assert client.post(base + '/film/beat/B1/camera3d', json={'camera': {'name': 'invented'}}).status_code == 400
    assert client.post(base + '/film/beat/B1/camera3d', json={'camera': {'preset': 'locked'}}).status_code == 200
    assert client.get(base + '/film/beat/B1/camera3d').json()['shot']['range']['fps'] == 24
    submitted = []
    monkeypatch.setattr(web, '_submit', lambda kind, title, fn, **kw: submitted.append((kind, fn, kw)) or {'id': 'fixture'})
    response = client.post(base + '/film/3d/render', json={'scene_id': 'SC1', 'beat_ids': ['B1']})
    assert response.status_code == 200 and response.json()['id'] == 'fixture'
    assert submitted[0] == ('film', loc.render_plates, {'sid': sid, 'eid': eid, 'scene_id': 'SC1', 'beat_ids': ['B1']})


def test_readiness_covers_only_existing_approved_light_presets(library):
    from studio import elements
    location = {'id': 'room', 'name': 'Room', 'set3d': {'location_id': 'room', 'version': 'v001',
                 'light_by_time': {'day': 'day', 'night': 'night', 'dusk': 'missing'}}}
    used = {'times': {'day', 'night'}, 'shots': ['one']}
    assert elements._location_row(location, used)['ready']
    used['times'].add('dusk')
    result = elements._location_row(location, used)
    assert not result['ready'] and any('dusk' in issue for issue in result['issues'])
    (library / 'build_spec.json').write_text('{}')
    assert not elements._location_row(location, {'times': {'day'}, 'shots': []})['ready']


def test_director_uses_same_camera_validation_and_job_path(render_project):
    from studio import film_director as director
    sid, eid, _ = render_project
    assert '3D' in director.check(sid, eid, 'set_scene_location3d', 'SC1', '',
                                  json.dumps({'location_id': 'room', 'version': 'v001'}))
    with pytest.raises(director.Invalid, match='axis side'):
        director.check(sid, eid, 'set_beat_camera', 'B1', '', json.dumps({'side': 'left_of_axis'}))
    with pytest.raises(director.Invalid, match='JSON object'):
        director.check(sid, eid, 'set_beat_camera', 'B1', '', '[]')
    director.apply(sid, eid, 'set_beat_camera', 'B1', '', json.dumps({'preset': 'push_in'}))
    assert store.get_episode(sid, eid)['film']['scenes'][0]['beats'][0]['camera']['preset'] == 'push_in'
    queued = []
    director.apply(sid, eid, 'render_plates', 'SC1', '', '',
                   submit_film=lambda step, **kw: queued.append((step, kw)) or {'id': 'render'})
    assert queued == [('plates3d', {'scene_id': 'SC1'})]


@pytest.mark.skipif(os.environ.get('RUN_LOCATION_BLENDER') != '1', reason='Opt in with RUN_LOCATION_BLENDER=1; needs installed Blender/OPTIX')
def test_real_headless_tiny_set_with_cast_aliases_native_passes_and_map(library, monkeypatch):
    spec = json.loads((library / 'build_spec.json').read_text())
    spec['origin'] = 'ORIGIN_room_center'
    spec['reference_camera'] = {'matrix_world': [[1, 0, 0, 0], [0, 0, -1, -3], [0, 1, 0, 1.6], [0, 0, 0, 1]],
                                'lens_mm': 18, 'sensor_fit': 'VERTICAL', 'sensor_height_mm': 24, 'sensor_width_mm': 36}
    spec['objects'] = [
        {'name': 'prop.test.seat', 'center': [3, 2, .4], 'size': [.5, .5, .15], 'material': 'wood', 'collection': 'SET_PROPS'},
        {'name': 'struct.floor', 'center': [0, 0, -.05], 'size': [8, 8, .1], 'material': 'wood', 'collection': 'SET_STRUCTURE'},
        {'name': 'struct.ceiling', 'center': [0, 0, 3.05], 'size': [8, 8, .1], 'material': 'plaster', 'collection': 'SET_STRUCTURE'},
        *[{'name': f'struct.wall.{i}', 'center': center, 'size': size, 'material': 'blue', 'collection': 'SET_STRUCTURE'}
          for i, (center, size) in enumerate([([0, 4, 1.5], [8, .1, 3]), ([0, -4, 1.5], [8, .1, 3]),
                                            ([-4, 0, 1.5], [.1, 8, 3]), ([4, 0, 1.5], [.1, 8, 3])])]]
    spec['prop_groups'] = {'prop.test': ['prop.test.seat']}
    spec['prop_states'] = {'default': {}, 'seat_moved': {'prop.test': {'translation': [-.4, 0, 0]}}}
    (library / 'build_spec.json').write_text(json.dumps(spec))
    (library / 'set.blend').unlink()
    (library / 'approval.json').unlink()
    script = library / 'fixture_build.py'
    script.write_text('import bpy,json,sys\n'
        f'sys.path.insert(0,{str(loc.ROOT)!r})\n'
        'from tools.locations.build_location import build\n'
        f'spec=json.load(open({str(library / "build_spec.json")!r}))\n'
        f'build(spec)\nbpy.context.scene["location_id"]="room"\nbpy.context.scene["location_version"]="v001"\n'
        f'bpy.ops.wm.save_as_mainfile(filepath={str(library / "set.blend")!r})\n')
    subprocess.run([str(Path.home() / '.local/bin/blender'), '-b', '--python-exit-code', '1', '-P', str(script)],
                   check=True, stdout=subprocess.DEVNULL, stderr=subprocess.STDOUT)
    (library / 'approval.json').write_text(json.dumps({'approved_at': 'fixture', 'location_id': 'room',
                                                     'version': 'v001', 'files': tree_files(library)}))
    sid = store.create_series('Tiny headless fixture')['id']
    eid = store.create_episode(sid, 'Native camera')['id']
    sc = scene()
    sc['cast'] = [{'id': 'new_left'}, {'id': 'new_right'}]
    sc['beats'][0].update(present=['new_left', 'new_right'], duration=1, engine='wan', clip={})
    loc.bind_scene(sc, 'room', 'v001', prop_state='seat_moved')
    store.update_episode(sid, eid, lambda ep: ep.update(film={'scenes': [sc]}))
    monkeypatch.setattr(loc, '_gate', lambda: None)
    monkeypatch.setattr(beatfilm, 'sizes', lambda aspect: {'video': (64, 112), 'image': (64, 112)})
    result = loc.render_plates(Job(), sid, eid)
    assert result['rendered_or_verified'] == 1
    b = store.get_episode(sid, eid)['film']['scenes'][0]['beats'][0]
    out = Path(store.abs_media(b['plate3d']['manifest'])).parent
    manifest = json.loads((out / 'manifest.json').read_text())
    assert manifest['render']['unique_rendered_frames'] == 1
    assert manifest['range']['last'] == 17 and manifest['range']['fps'] == 16
    assert set(manifest['actors']) == {'new_left', 'new_right'}
    assert manifest['prop_state'] == 'seat_moved'
    assert manifest['prop_state_evidence'][0]['members']['prop.test.seat'] == pytest.approx([2.6, 2, .4])
    assert loc.validate_manifest(out)['passed']
    assert (out / 'map.png').is_file()


def test_native_video_composite_preserves_audio_pixels_and_rejects_resampling(tmp_path, monkeypatch):
    import cv2
    import numpy as np
    from tools.locations import masks as mask_tools
    monkeypatch.setattr(settings, 'DATA_ROOT', str(tmp_path))
    folder = tmp_path / 'shot'
    (folder / 'rgb_clean').mkdir(parents=True)
    (folder / 'mattes/occ.window').mkdir(parents=True)
    native = {'first': 1, 'last': 5, 'fps': 16}
    (folder / 'shot.json').write_text(json.dumps({'range': native, 'image': {'width': 32, 'height': 48}}))
    (folder / 'manifest.json').write_text('{}')
    monkeypatch.setattr(loc, 'validate_manifest', lambda folder: {'passed': True})
    for i in range(1, 6):
        clean = np.full((48, 32, 3), 1000 + 7000 * i, dtype=np.uint16)
        cv2.imwrite(str(folder / f'rgb_clean/{i:04d}.png'), clean)
        occ = np.zeros((48, 32), dtype=np.uint8)
        occ[20:24, 14:18] = 255
        cv2.imwrite(str(folder / f'mattes/occ.window/{i:04d}.png'), occ)
    raw = tmp_path / 'raw.mp4'
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-f', 'lavfi', '-i', 'color=red:s=32x48:r=16:d=0.3125',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=48000:duration=0.3125',
                    '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(raw)], check=True)
    beat = {'present': ['a'], 'plate3d': {'shot': store.rel(str(folder / 'shot.json')),
                                        'manifest': store.rel(str(folder / 'manifest.json')), 'signature': 'fixture'}}
    original_run = loc._run_process
    def process(job, command, log):
        if 'segment_actor.py' not in ' '.join(command):
            return original_run(job, command, log)
        assert command[command.index('--guide-root') + 1] == str(folder / 'mattes')
        out = Path(command[command.index('--out') + 1])
        for i in range(1, 6):
            alpha = np.zeros((48, 32), dtype=np.uint8)
            alpha[10:40, 8:24] = 255
            cv2.imwrite(str(out / f'{i:04d}.png'), alpha)
    monkeypatch.setattr(loc, '_run_process', process)
    monkeypatch.setattr(mask_tools, 'refine_actor_edges', lambda image, mask: (mask, {}))
    config = {'ffmpeg': 'ffmpeg', 'ffprobe': 'ffprobe'}
    destination, report = loc.paste_video(Job(), beat, str(raw), config)
    assert report['frames'] == 5 and report['fps'] == 16 and not report['resampled']
    assert report['audio_stream_copy'] and report['lossless_outside_mask_equal_all_frames']
    for i in range(1, 6):
        composed = cv2.imread(str(Path(destination).parent / f'composite/{i:04d}.png'), cv2.IMREAD_UNCHANGED)
        clean = cv2.imread(str(folder / f'rgb_clean/{i:04d}.png'), cv2.IMREAD_UNCHANGED)
        assert composed.dtype == np.uint16
        assert np.array_equal(composed[:, :8], clean[:, :8])
        assert np.array_equal(composed[20:24, 14:18], clean[20:24, 14:18])
        assert not np.array_equal(composed[10:20, 8:24], clean[10:20, 8:24])
    def audio_payload(path):
        return subprocess.check_output(['ffmpeg', '-v', 'error', '-i', str(path), '-map', '0:a:0',
                                         '-c:a', 'copy', '-f', 'adts', '-'])
    assert audio_payload(raw) == audio_payload(destination)
    shot = json.loads((folder / 'shot.json').read_text())
    shot['range']['fps'] = 25
    (folder / 'shot.json').write_text(json.dumps(shot))
    with pytest.raises(ValueError, match='Native video rate'):
        loc.paste_video(Job(), beat, str(raw), config)
    shot['range'].update(fps=16, last=9)
    (folder / 'shot.json').write_text(json.dumps(shot))
    with pytest.raises(ValueError, match='No resampling'):
        loc.paste_video(Job(), beat, str(raw), config)


def test_production_video_prepares_voice_range_and_composites_before_return(tmp_path, monkeypatch):
    from studio import film_video, media
    calls = []
    job = Job()
    cx = SimpleNamespace(job=job, s={'ffmpeg': 'ffmpeg', 'ffprobe': 'ffprobe'}, names={}, style={},
                         size={'video': (64, 112)}, seed=1, abs=lambda value: value)
    sc, beat = {'set3d': {'version': 'v001'}}, {'id': 'B1', 'present': ['a']}
    monkeypatch.setattr(beatfilm, '_beat_voice', lambda cx, beat: 'spoken.wav')
    monkeypatch.setattr(beatfilm, 'duration_of', lambda path: 4.2)
    monkeypatch.setattr(film_video, 'prompt_for', lambda *args, **kwargs: 'prompt')
    monkeypatch.setattr(beatfilm, 'gaze_text', lambda *args: '')
    monkeypatch.setattr(loc, 'prepare_video', lambda *args: calls.append(('plates', args[4])))
    def render(*args, **kwargs):
        assert kwargs['job'] is job and kwargs['voice'] == 'spoken.wav'
        assert args[4] == 4.7
        Path(args[6]).write_bytes(b'raw model output')
        calls.append(('model', args[6]))
    monkeypatch.setattr(film_video, 'render_clip', render)
    monkeypatch.setattr(media, 'size_video', lambda *args: None)
    def paste(job, b, path, config):
        assert Path(path).read_bytes() == b'raw model output'
        output = tmp_path / 'pasted.mp4'
        output.write_bytes(b'exact room composite')
        calls.append(('paste', path))
        return str(output), {'frames': 113, 'fps': 24, 'source': path}
    monkeypatch.setattr(loc, 'paste_video', paste)
    destination = tmp_path / 'take.mp4'
    result = beatfilm._render_beat_clip(cx, 'ltx', sc, beat, None, {'seconds': 3},
                                       'keyframe.png', None, str(destination), 1, 0, 0, 0)
    assert [row[0] for row in calls] == ['plates', 'model', 'paste']
    assert destination.read_bytes() == b'exact room composite'
    assert Path(result['composite3d']['source']).read_bytes() == b'raw model output'
    assert result['seconds'] == 113 / 24 and cx.video3d['B1'] == result['composite3d']


def test_control_dispatch_uses_verified_native_depth_and_no_interpolation(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, 'DATA_ROOT', str(tmp_path))
    folder = tmp_path / 'shot'
    controls = folder / 'depth_calibration/control'
    controls.mkdir(parents=True)
    (folder / 'manifest.json').write_text('{}')
    shot = {'range': {'first': 1, 'last': 17, 'fps': 16, 'model': 'wan'}, 'image': {'width': 64, 'height': 112}}
    (folder / 'shot.json').write_text(json.dumps(shot))
    records = []
    for i in range(1, 18):
        path = controls / f'{i:04d}.png'
        path.write_bytes(b'calibrated fixture')
        records.append({'file': path.name, 'sha256': loc.digest(path)})
    calibration = {'passed': True, 'source_manifest_sha256': loc.digest(folder / 'manifest.json'), 'frames': records}
    (controls.parent / 'calibration.json').write_text(json.dumps(calibration))
    captured = []
    client = SimpleNamespace(upload=lambda path, name: name, download=lambda item, path: Path(path).write_bytes(b'video'))
    monkeypatch.setattr(beatfilm, '_comfy', lambda s: client)
    monkeypatch.setattr(loc, 'run_comfy', lambda job, c, wf: captured.append(wf) or {'videos': ['fixture']})
    cx = SimpleNamespace(job=Job(), chars={'a': {'video_lora': {'name': 'actor_high_noise.safetensors', 'trigger': 'actor_token'}}},
                         names={'a': 'Maryam', 'b': 'Hakon'}, s=settings.load(), size={'video': (64, 112)}, abs=lambda path: path)
    b = {'present': ['a'], 'plate3d': {'shot': store.rel(str(folder / 'shot.json'))}}
    loc.render_wan(cx, b, 'first.png', None, 1, str(tmp_path / 'take.mp4'), 12, 'Maryam listens to Hakon off-screen', control=True)
    wf = captured[0]
    assert wf['12']['class_type'] == 'Wan22FunControlToVideo'
    assert wf['12']['inputs']['length'] == 17
    assert len([node for node in wf if node.startswith('depth_') and not node.startswith('depth_batch')]) == 17
    assert not any('RIFE' in node['class_type'] for node in wf.values())
    assert wf['8']['inputs']['text'].startswith('actor_token ')
    assert 'Hakon' not in wf['8']['inputs']['text'] and 'Exactly 1 visible' in wf['8']['inputs']['text']
    (controls / '0002.png').write_bytes(b'changed')
    with pytest.raises(ValueError, match='control pixels changed'):
        loc.render_wan(cx, b, 'first.png', None, 1, str(tmp_path / 'bad.mp4'), 12, 'prompt', control=True)
    assert len(captured) == 1


def test_continuous_camera_inherits_previous_end_pose_without_resetting(library):
    sc = scene()
    loc.bind_scene(sc, 'room', 'v001')
    first = sc['beats'][0]
    first.update(camera={'preset': 'push_in'}, duration=2, cut=True)
    second = copy.deepcopy(first)
    second.update(id='B2', cut=False, camera={'preset': 'locked'})
    sc['beats'].append(second)
    a, _ = loc.solve_camera(sc, first, engine='wan')
    b, _ = loc.solve_camera(sc, second, engine='wan')
    for field in ('position', 'target', 'lens_mm'):
        assert a['camera']['frames'][-1][field] == b['camera']['frames'][0][field]
    assert b['continuation_from'] == 'B1'
    assert all(frame['position'] == b['camera']['frames'][0]['position'] for frame in b['camera']['frames'])
    second['cut'] = True
    cut, _ = loc.solve_camera(sc, second, engine='wan')
    assert cut['camera']['frames'][0]['position'] != b['camera']['frames'][0]['position']
    assert 'continuation_from' not in cut
    second.update(cut=False, camera={'preset': 'truck_right', 'distance_m': .2})
    moving, _ = loc.solve_camera(sc, second, engine='wan')
    assert moving['camera']['frames'][0]['position'] == b['camera']['frames'][0]['position']
    assert moving['camera']['frames'][-1]['position'] != b['camera']['frames'][0]['position']


def test_scoped_comfy_cancel_never_interrupts_a_foreign_prompt(monkeypatch):
    from studio import comfy
    calls = []
    job = jobs.Job('film', 'test cancellation', lambda: None, {})
    client = comfy.Comfy('127.0.0.1:8188')
    monkeypatch.setattr(client, 'validate', lambda wf: [])
    def post(url, **kwargs):
        calls.append(url)
        if url.endswith('/prompt'):
            job.cancel_flag = True
            return SimpleNamespace(status_code=200, json=lambda: {'prompt_id': 'this-job-only'})
        return SimpleNamespace(raise_for_status=lambda: None)
    monkeypatch.setattr(comfy.requests, 'post', post)
    with pytest.raises(jobs.Cancelled):
        loc.run_comfy(job, client, {})
    assert calls == [client.base + '/prompt', client.base + '/api/jobs/this-job-only/cancel']


def test_approved_camera_look_rejects_other_lights_paths_ranges_and_changed_pixels(library):
    sc = scene()
    loc.bind_scene(sc, 'room', 'v001')
    beat = sc['beats'][0]
    shot, _ = loc.solve_camera(sc, beat, engine='wan', image={'width': 64, 'height': 112})
    source = library.parents[1] / '_shots/review'
    source.mkdir(parents=True)
    (source / 'shot.json').write_text(json.dumps(shot))
    (source / 'camera_track.json').write_text('[]')
    (source / 'manifest.json').write_text(json.dumps({'files': tree_files(source)}))
    key = 'a' * 20
    folder = library.parents[1] / '_looks/room/v001' / key
    folder.mkdir(parents=True)
    look = {'approved': True, 'key': key, 'location': shot['location'], 'light': shot['light'], 'image': shot['image'],
            'source_blend_sha256': loc.digest(library / 'set.blend'),
            'source_manifest_sha256': loc.digest(source / 'manifest.json'),
            'approved_camera_track_sha256': loc.digest(source / 'camera_track.json')}
    (folder / 'look.json').write_text(json.dumps(look))
    (folder / 'painted.png').write_bytes(b'reviewed pixels')
    (folder / 'approval.json').write_text(json.dumps({'kind': 'camera_look', 'look_key': key, 'approved_at': 'fixture',
              'evidence': {'shot_folder': str(source)}, 'files': tree_files(folder)}))
    assert loc.location_versions('room')[0]['looks'][0]['key'] == key
    loc.set_beat_camera(sc, beat, {'look_key': key}, engine='wan', image=shot['image'])
    actual, _ = loc.solve_camera(sc, beat, engine='wan', image=shot['image'])
    assert actual['look']['sha256'] == loc.digest(folder / 'look.json')
    with pytest.raises(ValueError, match='no approved look'):
        loc.set_beat_camera(sc, beat, {'look_key': key, 'preset': 'push_in'}, engine='wan', image=shot['image'])
    assert beat['camera'] == {'look_key': key}  # Invalid choices roll back atomically.
    sc['set3d']['light'] = 'night'
    with pytest.raises(ValueError, match='different light'):
        loc.solve_camera(sc, beat, engine='wan', image=shot['image'])
    sc['set3d']['light'] = 'day'
    with pytest.raises(ValueError, match='frame range'):
        loc.solve_camera(sc, beat, engine='wan', image=shot['image'], seconds=2)
    (folder / 'painted.png').write_bytes(b'changed after approval')
    with pytest.raises(ValueError, match='artifacts changed'):
        loc.load_look(loc.load_version('room', 'v001'), key, actual, full_verify=True)


def test_actor_alignment_checks_independent_detection_and_retains_back_views(monkeypatch):
    import numpy as np
    from tools.locations import retarget_actor as actor
    source = np.array([0, 0, 10, 20, 5, 10, 9, 10, 0, 0, 0, 0, 0, 0, 1.], dtype=float)
    aligned = source.copy()
    aligned[3] = 24
    aligned[4:8] = [18, 25, 22, 25]
    detections = iter([[source], [aligned]])
    monkeypatch.setattr(actor.detect, 'faces', lambda image: next(detections))
    monkeypatch.setattr(actor, 'face_target', lambda *args: (np.array([20, 25]), 100))
    image = np.full((80, 80, 3), 100, np.uint8)
    mask = np.zeros((80, 80), np.uint8)
    mask[5:60, 5:30] = 255
    _, moved, report = actor.align_single(image, mask, {'face_height_m': .24}, {}, 24)
    assert report['aligned'] and report['eye_error_px'] == 0 and report['relative_scale_error'] == 0
    assert not np.array_equal(moved, mask)
    monkeypatch.setattr(actor.detect, 'faces', lambda image: [])
    kept, kept_mask, report = actor.align_single(image, mask, {}, {}, 24)
    assert not report['aligned'] and np.array_equal(kept, image) and np.array_equal(kept_mask, mask)
    monkeypatch.setattr(actor.detect, 'faces', lambda image: [source])
    with pytest.raises(ValueError, match='placement failed independent'):
        actor.align_single(image, mask, {'face_height_m': .24}, {}, 24)


def test_contact_shadow_factor_is_floor_confined_and_hashed(tmp_path):
    import cv2
    import numpy as np
    for name in ['rgb_clean', 'rgb_shadow', 'mattes/floor']:
        (tmp_path / name).mkdir(parents=True)
    base = np.full((40, 32, 3), 30000, np.uint16)
    shadowed = base // 2
    floor = np.zeros((40, 32), np.uint16)
    floor[20:] = 65535
    for folder, array in [('rgb_clean', base), ('rgb_shadow', shadowed), ('mattes/floor', floor)]:
        cv2.imwrite(str(tmp_path / folder / '0001.png'), array)
    manifest = {'range': {'first': 1, 'last': 1}, 'files': [], 'render': {}}
    (tmp_path / 'manifest.json').write_text(json.dumps(manifest))
    loc._contact_factors(Job(), tmp_path)
    factor = cv2.imread(str(tmp_path / 'contact_shadow/0001.png'), cv2.IMREAD_UNCHANGED)
    assert factor.dtype == np.uint16 and np.all(factor[:20] == 65535)
    assert np.all(np.abs(factor[20:].astype(float) - 32768) <= 1)
    saved = json.loads((tmp_path / 'manifest.json').read_text())
    assert saved['files'][0]['sha256'] == loc.digest(tmp_path / 'contact_shadow/0001.png')


def test_actor_preparation_failure_retains_diagnostic_without_selecting_raw_room(render_project, monkeypatch, tmp_path):
    from PIL import Image
    sid, eid, _ = render_project
    loc.render_plates(Job(), sid, eid)
    cx = beatfilm._Ctx(Job(), sid, eid)
    sc = cx.film['scenes'][0]
    raw = tmp_path / 'bad_actor.png'
    Image.new('RGB', (64, 112), 'red').save(raw)
    monkeypatch.setattr(beatfilm, '_pose_map', lambda *args: None)
    monkeypatch.setattr(beatfilm, '_film_edit', lambda *args: [str(raw)])
    monkeypatch.setattr(loc, 'paste_keyframe', lambda *args, **kwargs: (_ for _ in ()).throw(ValueError('Extra person rejected')))
    monkeypatch.setattr(beatfilm, '_check_images', lambda *args: pytest.fail('Uncomposited room must never pass into QA'))
    keyframe = sc['beats'][0]['keyframe']
    assert not beatfilm._draw_rounds(cx, sc, 0, keyframe, [])
    assert keyframe['selected'] is None and keyframe['status'] == 'failing'
    assert keyframe['candidates'][0]['preprocessing_failed']
    assert 'Extra person' in keyframe['candidates'][0]['failed'][0]


def test_detailed_camera_size_matches_preview_context_and_native_dialogue(render_project):
    from studio import app, workflows
    sid, eid, _ = render_project
    store.save_style(sid, {'aspect': '9:16', 'film_3d_resolution': 'detail'})
    cx = beatfilm._Ctx(Job(), sid, eid)
    assert cx.size['video'] == (576, 1024)
    assert workflows.infinitetalk_size(cx.s) == (576, 1024)
    assert app._camera3d_options(sid)['image'] == {'width': 576, 'height': 1024}
    with pytest.raises(ValueError, match='standard or detailed'):
        loc.video_size({'film_3d_resolution': 'unbounded'})


def test_cast_alignment_rejects_missing_identity_and_shared_actor_components(monkeypatch):
    import numpy as np
    from tools.locations import retarget_actor as actor
    faces = [np.array([10, 10, 20, 25, 15, 18, 25, 18, 0, 0, 0, 0, 0, 0, 1.]),
             np.array([50, 10, 20, 25, 55, 18, 65, 18, 0, 0, 0, 0, 0, 0, 1.])]
    monkeypatch.setattr(actor.detect, 'faces', lambda image: faces)
    image = np.zeros((100, 100, 3), np.uint8)
    joined = np.zeros((100, 100), np.uint8)
    joined[10:80, 10:75] = 255
    records = [{'box': face[:4], 'sims': {'a': .8 if i == 0 else .1, 'b': .1 if i == 0 else .8}}
               for i, face in enumerate(faces)]
    monkeypatch.setattr(actor, 'face_target', lambda *args: (np.array([20, 20]), 100))
    from tools.locations import masks
    monkeypatch.setattr(masks, 'refine_actor_edges', lambda image, mask: (mask, {}))
    with pytest.raises(ValueError, match='Touching actor bodies'):
        actor.align_cast(image, joined, {'a': {}, 'b': {}}, {}, 24, records)
    records[1]['sims']['b'] = .1
    with pytest.raises(ValueError, match='identity fails'):
        actor.align_cast(image, joined, {'a': {}, 'b': {}}, {}, 24, records)


def test_prop_state_geometry_rotates_about_hinge_and_never_mutates_source():
    from tools.locations.prop_states import geometry_for_state
    spec = {'objects': [{'name': 'door.leaf', 'center': [1, 0, 1], 'size': [1, .1, 2], 'solid': True}],
            'prop_groups': {'door': ['door.leaf']},
            'prop_states': {'open': {'door': {'pivot': [.5, 0, 0], 'rotation_z_deg': 90, 'translation': [0, 1, 0]}},
                            'removed': {'door': {'visible': False}}}}
    original = copy.deepcopy(spec)
    opened = geometry_for_state(spec, 'open')['objects'][0]
    assert opened['center'] == pytest.approx([.5, 1.5, 1])
    assert opened['size'] == pytest.approx([.1, 1, 2])
    assert geometry_for_state(spec, 'removed')['objects'] == []
    assert spec == original
    spec['objects'][0]['visible'] = False
    spec['prop_states']['closed'] = {'door': {'visible': True}}
    assert geometry_for_state(spec)['objects'] == []
    assert len(geometry_for_state(spec, 'closed')['objects']) == 1
    with pytest.raises(ValueError, match='saved prop state'):
        geometry_for_state(spec, 'unknown')
    spec['prop_groups']['door'].append('missing.handle')
    with pytest.raises(ValueError, match='incomplete saved prop group'):
        geometry_for_state(spec, 'open')


def test_state_and_light_changes_preserve_chosen_marks_and_invalidate_old_views(library):
    spec = json.loads((library / 'build_spec.json').read_text())
    spec['prop_states'] = {'default': {}, 'tidy': {}}
    (library / 'build_spec.json').write_text(json.dumps(spec))
    (library / 'approval.json').write_text(json.dumps({'approved_at': 'fixture', 'location_id': 'room',
                 'version': 'v001', 'files': tree_files(library)}))
    sc = scene()
    loc.bind_scene(sc, 'room', 'v001', marks={'a': 'mark.right', 'b': 'mark.left'}, light='night')
    before, signature = loc.solve_camera(sc, sc['beats'][0], engine='wan')
    sc['beats'][0]['keyframe'].update(selected='approved.png', approved=True)
    loc.bind_scene(sc, 'room', 'v001', prop_state='tidy')
    assert sc['set3d']['marks'] == {'a': 'mark.right', 'b': 'mark.left'}
    assert sc['set3d']['light'] == 'night' and not sc['beats'][0]['keyframe']['approved']
    after, next_signature = loc.solve_camera(sc, sc['beats'][0], engine='wan')
    assert after['prop_state'] == 'tidy' and signature != next_signature
    assert loc.location_versions('room')[0]['states'] == ['default', 'tidy']


def test_startup_hold_counts_only_whole_native_slots_of_exact_silence(tmp_path):
    import wave
    import numpy as np
    path = tmp_path / 'input.wav'
    def write(leading):
        data = np.ones(16000, dtype='<i2') * 900
        data[:leading] = 0
        with wave.open(str(path), 'wb') as stream:
            stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(16000)
            stream.writeframes(data.tobytes())
    write(3200)
    assert loc.silent_start_frames(path, 25) == 5
    write(2500)
    assert loc.silent_start_frames(path, 25) == 3
    write(0)
    assert loc.silent_start_frames(path, 25) == 0
    write(8000)
    assert loc.silent_start_frames(path, 25) == 5  # Never freeze a long silent lead-in.


def test_reusable_prop_kit_preserves_definitions_and_rejects_overwriting_a_version(tmp_path):
    from tools.locations.room_kit import definitions, instantiate, save_kit
    assets = definitions()
    original = copy.deepcopy(assets['door'])
    a = instantiate(assets['door'], 'roomA.door', [2, 1, 0], rotation_z_deg=90)
    b = instantiate(assets['door'], 'roomB.door', [-2, 3, 0], visible=False)
    assert not set(row['name'] for row in a).intersection(row['name'] for row in b)
    assert a[0]['center'] == pytest.approx([2, 1, 1.05])
    assert not b[0]['visible'] and assets['door'] == original
    records = save_kit(tmp_path)
    assert save_kit(tmp_path) == records
    (tmp_path / 'door_v001.json').write_text('changed')
    with pytest.raises(ValueError, match='new kit version'):
        save_kit(tmp_path)


def test_cpu_native_plate_worker_bypasses_gpu_waiter(tmp_path,monkeypatch):
    shot=tmp_path/'shot.json';shot.write_text('{"camera":{"preset":"locked"}}')
    commands=[];monkeypatch.setattr(loc,'_run_process',lambda job,command,log:commands.append(command))
    job=Job();job.render_device='cpu'
    loc._run_blender(job,{'blend':tmp_path/'set.blend'},shot)
    assert not any('blender_job.py' in arg for arg in commands[0])
    assert commands[0][-3:]==['--device','cpu','--static-hold']
