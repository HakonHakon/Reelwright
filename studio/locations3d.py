"""Versioned 3D sets in the existing Film workflow. Rendering runs inside the Studio GPU job queue."""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import uuid

from . import settings as settings_mod, store
from tools.locations.camera_solver import PRESETS, solve, timing
from tools.locations.metrics import validate_manifest
from tools.locations.versions import digest, verify
from tools.locations.prop_states import changes as state_changes, geometry_for_state

ROOT = Path(__file__).resolve().parents[1]
GATE = ROOT / 'docs/locations/external-proof-gate.json'


def _component(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,99}', value):
        raise ValueError('Invalid location or shot identifier')
    return value


def library_root():
    return Path(settings_mod.DATA_ROOT).resolve() / 'locations'


def video_size(style):
    from . import beatfilm
    aspect = style.get('aspect') or '9:16'
    if style.get('film_3d_resolution', 'standard') == 'standard':
        return beatfilm.sizes(aspect)['video']
    if style.get('film_3d_resolution') != 'detail':
        raise ValueError('Choose standard or detailed3D camera resolution')
    sizes = settings_mod.sizes_for_aspect(aspect, {'video': {'width': 1024, 'height': 576},
                                                 'image': {'width': 1344, 'height': 768}})['video']
    return sizes['width'], sizes['height']


def load_version(location_id, version, *, full_verify=False):
    _component(location_id)
    if not isinstance(version, str) or not re.fullmatch(r'v[0-9]{3,}', version):
        raise ValueError('Choose a saved location version')
    root = library_root()
    folder = (root / location_id / version).resolve()
    if not folder.is_relative_to(root / location_id) or folder != root / location_id / version:
        raise ValueError('Location versions cannot leave the library')
    metadata = json.loads((root / location_id / 'location.json').read_text())
    entry = metadata.get('versions', {}).get(version) or {}
    blend = (root / location_id / entry.get('blend', '')).resolve()
    if not blend.is_relative_to(folder) or not blend.is_file():
        raise ValueError('Location version has no saved set')
    approval = json.loads((folder / 'approval.json').read_text())
    if approval.get('location_id') != location_id or approval.get('version') != version:
        raise ValueError('Approval belongs to a different location version')
    records = {item['path']: item['sha256'] for item in approval.get('files', [])}
    # Fast request-time geometry/spec check. Complete tree verification occurs in the background job.
    for file in [blend, folder / 'build_spec.json']:
        name = str(file.relative_to(folder))
        if records.get(name) != digest(file):
            raise ValueError('Approved location geometry or camera specification changed')
    if full_verify and not verify(folder)['passed']:
        raise ValueError('Approved location artifacts changed; use a new version')
    spec = json.loads((folder / 'build_spec.json').read_text())
    if spec.get('id') != location_id or metadata.get('id') != location_id:
        raise ValueError('Location identity disagrees with its saved set')
    return {'id': location_id, 'version': version, 'name': metadata.get('name') or location_id,
            'folder': folder, 'blend': blend, 'spec': spec, 'approval': approval}


def location_versions(location_id):
    _component(location_id)
    path = library_root() / location_id / 'location.json'
    metadata = json.loads(path.read_text())
    result = []
    for version in sorted(metadata.get('versions', {}), reverse=True):
        try:
            saved = load_version(location_id, version)
        except (OSError, ValueError, KeyError):
            continue  # Drafts, incomplete and changed versions are not production choices.
        spec = saved['spec']
        result.append({'version': version, 'approved': True, 'lights': spec.get('light_presets', []),
                       'states': list(dict.fromkeys(['default', *spec.get('prop_states', {})])),
                       'marks': copy.deepcopy(spec.get('marks', {})),
                       'looks': list_looks(saved),
                       'cameras': [{'name': c['name'], 'role': c.get('role', ''),
                                    'size': c.get('size'), 'grammar': c['grammar']} for c in spec.get('cameras', [])]})
    return result


def load_look(saved, key, shot=None, *, full_verify=False):
    if not isinstance(key, str) or not re.fullmatch(r'[0-9a-f]{20,64}', key):
        raise ValueError('Choose an approved camera look')
    root = library_root() / '_looks' / saved['id'] / saved['version']
    folder = (root / key).resolve()
    if folder != root / key:
        raise ValueError('Camera looks cannot leave the library')
    approval = json.loads((folder / 'approval.json').read_text())
    look = json.loads((folder / 'look.json').read_text())
    records = {item['path']: item['sha256'] for item in approval.get('files', [])}
    if (approval.get('kind') != 'camera_look' or approval.get('look_key') != key or
            not look.get('approved') or look.get('key') != key or
            records.get('look.json') != digest(folder / 'look.json') or
            look.get('location') != {'id': saved['id'], 'version': saved['version']} or
            look.get('source_blend_sha256') != digest(saved['blend'])):
        raise ValueError('Camera look is unapproved, changed or belongs to different geometry')
    if full_verify and not verify(folder)['passed']:
        raise ValueError('Approved camera look artifacts changed')
    if shot is not None:
        if shot.get('prop_state', 'default') != look.get('prop_state', 'default'):
            raise ValueError('Camera look is approved for a different prop state')
        if look['light'] != shot['light'] or look['image'] != shot['image']:
            raise ValueError('Camera look is approved for a different light or image size')
        # Bind the immutable look to the actual independently reviewed camera evidence.
        source = Path(approval['evidence']['shot_folder']).resolve()
        if not source.is_relative_to(library_root() / '_shots'):
            raise ValueError('Camera look evidence must belong to the local shot library')
        manifest = source / 'manifest.json'
        if digest(manifest) != look['source_manifest_sha256']:
            raise ValueError('Reviewed camera evidence changed')
        files = {item['path']: item['sha256'] for item in json.loads(manifest.read_text())['files']}
        if (digest(source / 'shot.json') != files.get('shot.json') or
                digest(source / 'camera_track.json') != look['approved_camera_track_sha256']):
            raise ValueError('Reviewed camera path changed')
        approved = json.loads((source / 'shot.json').read_text())
        a, b = approved['camera'], shot['camera']
        if approved['range'] != shot['range'] or any(a.get(k) != b.get(k) for k in
                ('lens_mm', 'sensor_fit', 'sensor_height_mm', 'shift')):
            raise ValueError('Camera look needs its approved native frame range and lens')
        if len(a['frames']) != len(b['frames']) or any(
                abs(x - y) > 1e-8 for left, right in zip(a['frames'], b['frames'])
                for field in ('position', 'target') for x, y in zip(left[field], right[field])):
            raise ValueError('This camera move has no approved look; keep original materials or approve a new look')
    return {'folder': folder, 'metadata': look, 'sha256': digest(folder / 'look.json')}


def list_looks(saved):
    root = library_root() / '_looks' / saved['id'] / saved['version']
    result = []
    for path in sorted(root.glob('*/look.json')):
        try:
            look = load_look(saved, path.parent.name)['metadata']
            result.append({'key': look['key'], 'label': 'Natural materials · approved camera',
                           'light': look['light'], 'image': look['image']})
        except (OSError, ValueError, KeyError):
            continue
    return result


def list_locations():
    root = library_root()
    result = []
    if not root.exists():
        return result
    for path in sorted(root.glob('*/location.json')):
        if path.parent.name.startswith('_'):
            continue
        try:
            versions = location_versions(path.parent.name)
            metadata = json.loads(path.read_text())
            if versions:
                result.append({'id': path.parent.name, 'name': metadata.get('name') or path.parent.name,
                               'versions': versions})
        except (OSError, ValueError, KeyError):
            continue
    return result


def _invalidate(beat):
    kf = beat.setdefault('keyframe', {})
    kf['earlier'] = [*(kf.get('earlier') or []), *(kf.get('candidates') or [])]
    kf.update(candidates=[], selected=None, approved=False, status='stale')
    beat.pop('plate3d', None)
    if beat.get('clip'):
        beat['clip']['stale'] = True  # Existing takes/locks/history are retained until a replacement is chosen.


def assigned_axis(spec, assignments):
    """Use selected marks in saved order, keeping the same side when cast order changes."""
    selected = [name for name in spec['marks'] if name in assignments.values()]
    if len(selected) >= 2:
        return selected[:2]
    if len(selected) == 1:
        first = selected[0]
        mark = spec['marks'][first]
        candidates = [name for name, other in spec['marks'].items()
                      if name != first and other.get('actor') != mark.get('actor')]
        candidates.sort(key=lambda name: spec['marks'][name].get('room') != mark.get('room'))
        if candidates:
            pair = {first, candidates[0]}
            return [name for name in spec['marks'] if name in pair]
    fallback = list(spec['marks'])[:2]
    if len(fallback) != 2:
        raise ValueError('Two saved marks are required for a scene axis')
    return fallback


def bind_scene(scene, location_id, version=None, *, light=None, marks=None, prop_state=None):
    """Apply a manual/Director location choice without deleting any generated media or take history."""
    if not location_id:
        old = scene.get('set3d') or {}
        previous = old.get('previous_plate')
        scene.pop('set3d', None)
        if previous is not None:
            scene['plate'] = previous
        if 'previous_location' in old:
            scene['location'] = old['previous_location']
        if old.get('previous_location_id') is not None:
            scene['location_id'] = old['previous_location_id']
        else:
            scene.pop('location_id', None)
        for beat in scene.get('beats', []):
            beat.pop('camera', None)
            _invalidate(beat)
        return scene
    saved = load_version(location_id, version)
    spec = saved['spec']
    old_binding = scene.get('set3d') or {}
    same_version = old_binding.get('location_id') == location_id and old_binding.get('version') == version
    if light is None:
        light = old_binding.get('light', 'day') if same_version else 'day'
    if prop_state is None:
        prop_state = old_binding.get('prop_state', 'default') if same_version else 'default'
    state_changes(spec, prop_state)
    if light not in spec.get('light_presets', []):
        raise ValueError('This version has no approved lighting preset for that time')
    cast = [row['id'] for row in scene.get('cast', [])]
    supplied = dict(marks if marks is not None else (old_binding.get('marks') or {}) if same_version else {})
    used = set()
    for cid in cast:
        if cid not in supplied:
            reserved = {mark for other, mark in supplied.items() if other != cid}
            choices = [key for key, value in spec['marks'].items()
                       if value.get('actor') == cid and key not in used and key not in reserved]
            choices += [key for key in spec['marks'] if key not in used and key not in reserved and key not in choices]
            if not choices:
                raise ValueError('Choose a distinct saved mark for each scene character')
            supplied[cid] = choices[0]
        if supplied[cid] not in spec['marks'] or supplied[cid] in used:
            raise ValueError('Choose a distinct saved mark for each scene character')
        used.add(supplied[cid])
    if set(supplied) != set(cast):
        raise ValueError('Mark assignments must match the scene cast')
    axis = assigned_axis(spec, supplied)
    old = scene.get('set3d') or {}
    if old.get('prop_state', 'default') == prop_state and all(old.get(key) == value for key, value in {'location_id': location_id, 'version': version,
           'light': light, 'marks': supplied, 'axis': axis}.items()):
        return scene
    scene['set3d'] = {'location_id': location_id, 'version': version, 'light': light,
                      'prop_state': prop_state,
                      'marks': supplied, 'axis': axis,
                      'previous_location': old.get('previous_location', scene.get('location', '')),
                      'previous_location_id': old.get('previous_location_id', scene.get('location_id')),
                      'previous_plate': copy.deepcopy(old.get('previous_plate', scene.get('plate', {})))}
    scene['location_id'] = location_id
    scene['location'] = saved['name']
    scene['plate'] = {'candidates': [], 'earlier': copy.deepcopy((scene.get('plate') or {}).get('candidates', [])), 'selected': None}
    for beat in scene.get('beats', []):
        beat.pop('camera', None)
        _invalidate(beat)
    return scene


def _native_engine(engine):
    if engine in ('wan', 'wan_fun_control'):
        return 'wan'
    if engine in ('ltx', 'infinitetalk'):
        return engine
    raise ValueError('3D plates need a local native-timed video engine: LTX, Wan or InfiniteTalk')


def solve_camera(scene, beat, *, engine='ltx', seconds=None, image=None):
    binding = scene.get('set3d')
    if not binding:
        raise ValueError('Choose a 3D location for this scene first')
    saved = load_version(binding['location_id'], binding['version'])
    spec = saved['spec']
    image = image or {'width': 432, 'height': 768}
    model = _native_engine(engine)
    duration = float(seconds or beat.get('duration') or 3)
    if model == 'wan':
        duration = max(1., min(5., duration))  # Same17..81native-frame limits as existing render_clip.
    elif model == 'ltx':
        from .film_video import MAX_SECONDS
        duration = max(1., min(MAX_SECONDS, duration))
    frame_range = timing(model, duration)
    request = copy.deepcopy(beat.get('camera') or {})
    if not isinstance(request, dict):
        raise ValueError('Choose a camera from this location')
    look_key = request.pop('look_key', '')
    camera_name = request.pop('name', '')
    if camera_name:
        selected = next((c for c in spec.get('cameras', []) if c['name'] == camera_name), None)
        if selected is None:
            raise ValueError('This camera does not belong to the selected location version')
        request = {**selected['grammar'], **request, 'name': camera_name}
    else:
        request.setdefault('size', beat.get('framing') or 'wide')
        if len(beat.get('present') or []) > 1 and request['size'] in ('wide', 'WS'):
            request.setdefault('lens_mm', 18)
    request['axis'] = binding['axis']
    request.setdefault('side', 'right_of_axis')
    request.setdefault('preset', 'locked')
    if request['preset'] not in PRESETS:
        raise ValueError('Choose a supported camera move')
    if frame_range['model'] == 'infinitetalk' and request['preset'] != 'locked':
        raise ValueError('InfiniteTalk needs a locked camera; choose another engine for camera moves')
    present = beat.get('present') or []
    if any(cid not in binding['marks'] for cid in present):
        raise ValueError('Assign a saved mark to every character in this beat')
    request.setdefault('subject', [binding['marks'][cid] for cid in present] or binding['axis'][:1])
    available = {binding['marks'][cid] for cid in present}
    if present and any(name in spec['marks'] and name not in available for name in request['subject']):
        raise ValueError('This camera frames a character who is not present in the beat')
    continuation = None
    index = next((i for i, item in enumerate(scene.get('beats', [])) if item['id'] == beat['id']), 0)
    if index and not beat.get('cut'):
        previous = scene['beats'][index - 1]
        cached = previous.get('plate3d') or {}
        prior_seconds = cached.get('render_seconds') if cached.get('beat_seconds') == float(previous.get('duration') or 3) else None
        prior, _ = solve_camera(scene, previous, engine=previous.get('engine') or cached.get('engine') or engine,
                                seconds=prior_seconds, image=image)
        inherited = prior['camera']
        request.update(_start_pose=inherited['frames'][-1], lens_mm=inherited['lens_mm'],
                       sensor_height_mm=inherited['sensor_height_mm'], shift=inherited.get('shift', [0, 0]))
        continuation = previous['id']
    prop_state = binding.get('prop_state', 'default')
    camera = solve(geometry_for_state(spec, prop_state), request, frame_range, image)
    shot = {'shot_id': beat['id'], 'location': {'id': binding['location_id'], 'version': binding['version']},
            'camera': camera, 'light': binding['light'], 'range': frame_range, 'image': image,
            'marks': {cid: binding['marks'][cid] for cid in present},
            'axis': binding['axis'], 'axis_side': request['side'], 'evaluated_camera': 'camera_track.json',
            'depth': {'near_m': .1, 'far_m': 15., 'polarity': 'near_white', 'calibrated': False}}
    if present:
        shot['occlusion'] = {'method': 'blocking_depth_v1'}
    if continuation:
        shot['continuation_from'] = continuation
    if prop_state != 'default':
        shot['prop_state'] = prop_state
    if present and camera['size'] in ('WS', 'FS', 'wide', 'full'):
        shot['contact_shadows'] = True
    if look_key:
        look = load_look(saved, look_key, shot)
        shot['look'] = {'key': look_key, 'sha256': look['sha256'],
                        'approved_camera_track_sha256': look['metadata']['approved_camera_track_sha256']}
    signature = hashlib.sha256(json.dumps({'shot': shot, 'blend_sha256': digest(saved['blend'])}, sort_keys=True).encode()).hexdigest()
    return shot, signature


def set_beat_camera(scene, beat, camera, **options):
    if not scene.get('set3d'):
        raise ValueError('Choose a 3D location for this scene first')
    if not isinstance(camera, dict) or set(camera) - {'name', 'preset', 'size', 'subject', 'side', 'lens_mm',
            'height', 'azimuth_deg', 'framing_height_m', 'distance_m', 'shift', 'allow_axis_cross', 'look_key'}:
        raise ValueError('Choose camera grammar fields, not absolute camera positions')
    previous = {key: copy.deepcopy(beat[key]) for key in ('camera', 'present', 'framing', 'cut') if key in beat}
    beat['camera'] = copy.deepcopy(camera)
    try:
        if camera.get('name'):
            binding = scene.get('set3d') or {}
            spec = load_version(binding['location_id'], binding['version'])['spec']
            selected = next((c for c in spec.get('cameras', []) if c['name'] == camera['name']), None)
            if selected:
                by_mark = {mark: cid for cid, mark in binding['marks'].items()}
                framed = list(selected['grammar']['subject'])
                if selected.get('role') == 'ots':
                    framed.append(selected['grammar']['foreground_mark'])
                if any(mark in spec['marks'] and mark not in by_mark for mark in framed):
                    raise ValueError('Choose a camera for the scene cast or assign its saved actor mark')
                beat['present'] = list(dict.fromkeys(by_mark[mark] for mark in framed if mark in by_mark))
                beat['framing'] = {'WS': 'wide', 'FS': 'full', 'MS': 'medium',
                                   'MCU': 'medium close-up', 'CU': 'close-up'}.get(selected['size'], beat.get('framing'))
                if camera.get('name') != (previous.get('camera') or {}).get('name'):
                    beat['cut'] = True  # A different camera setup is an explicit new shot.
        solve_camera(scene, beat, **options)
    except Exception:
        for key in ('camera', 'present', 'framing', 'cut'):
            if key in previous:
                beat[key] = previous[key]
            else:
                beat.pop(key, None)
        raise
    if any(beat.get(key) != previous.get(key) for key in ('camera', 'present', 'framing', 'cut')):
        _invalidate(beat)


def link_bible_location(sid, binding):
    """Keep the existing bible/readiness system aware of a scene's explicitly selected saved set."""
    saved = load_version(binding['location_id'], binding['version'])
    existing = store.bible(sid)['locations'].get(binding['location_id']) or {}
    location = {**existing, 'id': binding['location_id'], 'name': existing.get('name') or saved['name']}
    lights = saved['spec'].get('light_presets', [])
    location['set3d'] = {'location_id': binding['location_id'], 'version': binding['version'],
                         'light_by_time': {**{light: light for light in lights},
                            **{time: light for time, light in (existing.get('set3d', {}).get('light_by_time') or {}).items()
                               if light in lights}}}
    if existing.get('set3d') == location['set3d']:
        return existing
    store.save_location(sid, location)
    return location


def _run_blender(job, saved, shot_path):
    command = [sys.executable, str(ROOT / 'tools/locations/blender_job.py'), '--', '-b', str(saved['blend']),
               '--python-exit-code', '1', '-P', str(ROOT / 'tools/locations/render_shot.py'),
               '-P', str(ROOT / 'tools/locations/render_map.py'), '--',
               '--shot', str(shot_path), '--samples', '16']
    if getattr(job, 'render_device', 'gpu') == 'cpu':
        command = [str(Path.home()/'.local/bin/blender'), '-b', str(saved['blend']), '-t', '4',
                   '--python-exit-code', '1', '-P', str(ROOT/'tools/locations/render_shot.py'),
                   '-P', str(ROOT/'tools/locations/render_map.py'), '--', '--shot', str(shot_path),
                   '--samples', '16', '--device', 'cpu']
    if json.loads(shot_path.read_text())['camera']['preset'] == 'locked':
        command.append('--static-hold')
    log = shot_path.parent.parent / (shot_path.parent.name + '.blender.log')
    _run_process(job, command, log)


def _run_process(job, command, log):
    with Path(log).open('w') as output:
        process = subprocess.Popen(command, stdout=output, stderr=subprocess.STDOUT, start_new_session=True, cwd=ROOT)
        try:
            while True:
                job.check()
                try:
                    code = process.wait(timeout=.25)
                    break
                except subprocess.TimeoutExpired:
                    pass
        except BaseException:
            try:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=5)
            except (ProcessLookupError, subprocess.TimeoutExpired):
                if process.poll() is None:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
            raise
    if code:
        raise RuntimeError('3D worker failed: ' + Path(log).read_text()[-1800:])


def _gate():
    gate = json.loads(GATE.read_text())
    if not gate.get('passed') or not gate.get('checks') or not gate.get('evidence') or not all(gate['checks'].values()):
        raise ValueError('The external 3D proof has not passed')
    for item in gate.get('evidence', []):
        path = (GATE.parent / item['file']).resolve()
        if not path.is_relative_to(GATE.parent.resolve()) or digest(path) != item['sha256']:
            raise ValueError('External proof evidence changed; review it before production rendering')


def render_plates(job, sid, eid, scene_id=None, beat_ids=None, seconds_by_beat=None, engines_by_beat=None):
    """Existing jobs.Queue worker entry point. Publish only complete, validated and still-current results."""
    from . import beatfilm
    _gate()
    _component(sid), _component(eid)
    ep = store.get_episode(sid, eid)
    film = beatfilm.normalize(ep.get('film'))
    style = store.get_style(sid)
    job.render_device = style.get('film_3d_device', 'gpu')
    if job.render_device not in ('gpu', 'cpu'):
        raise ValueError('Choose CPU or GPU room rendering')
    size = video_size(style)
    image = dict(zip(('width', 'height'), size))
    default_engine = style.get('film_video') or beatfilm.DEFAULT_FILM_VIDEO
    todo = [(sc, b) for sc in film['scenes'] if sc.get('set3d') and (not scene_id or sc['id'] == scene_id)
            for b in sc['beats'] if not beat_ids or b['id'] in beat_ids]
    for index, (scene, beat) in enumerate(todo):
        job.check()
        # Earlier beats may have acquired an audio-extended camera range during this batch.
        current_film = beatfilm.normalize(store.get_episode(sid, eid).get('film'))
        scene, _, beat = beatfilm.find_beat(current_film, beat['id'])
        engine = (engines_by_beat or {}).get(beat['id']) or beat.get('engine') or default_engine
        seconds = (seconds_by_beat or {}).get(beat['id'])
        shot, signature = solve_camera(scene, beat, engine=engine, image=image, seconds=seconds)
        context_signature = _context_signature(shot)
        cached = beat.get('plate3d') or {}
        if cached.get('signature') == signature and Path(store.abs_media(cached.get('manifest', ''))).is_file():
            if validate_manifest(Path(store.abs_media(cached['manifest'])).parent)['passed']:
                job.say(f'{beat["id"]}: verified cached camera plates')
                continue
        saved = load_version(shot['location']['id'], shot['location']['version'], full_verify=True)
        if shot.get('look'):
            load_look(saved, shot['look']['key'], shot, full_verify=True)
        folder = library_root() / '_shots' / sid / eid / _component(scene['id']) / _component(beat['id']) / (signature[:16] + '-' + uuid.uuid4().hex[:8])
        folder.mkdir(parents=True)
        path = folder / 'shot.json'
        path.write_text(json.dumps(shot, indent=2) + '\n')
        job.say(f'{beat["id"]}: rendering {shot["range"]["last"]} camera frames at {shot["range"]["fps"]} fps on {job.render_device.upper()}')
        job.progress = [index, len(todo)]
        _run_blender(job, saved, path)
        if shot.get('contact_shadows'):
            _contact_factors(job, folder)
        validation = validate_manifest(folder)
        if not validation['passed']:
            raise ValueError('Rendered passes failed validation: ' + '; '.join(validation['errors']))
        job.check()
        plate = {'signature': signature, 'context_signature': context_signature,
                 'first': store.rel(str(folder / 'first.png')), 'last': store.rel(str(folder / 'last.png')),
                 'shot': store.rel(str(path)), 'manifest': store.rel(str(folder / 'manifest.json')),
                 'map': store.rel(str(folder / 'map.png')),
                 'preview': store.rel(str(folder / 'preview.mp4')), 'engine': engine, 'range': shot['range'], 'image': image}
        plate['render_seconds'] = seconds if seconds is not None else float(beat.get('duration') or 3)
        plate['beat_seconds'] = float(beat.get('duration') or 3)
        def publish(current):
            current_film = beatfilm.normalize(current.get('film'))
            current_scene, _, current_beat = beatfilm.find_beat(current_film, beat['id'])
            _, now = solve_camera(current_scene, current_beat, engine=(engines_by_beat or {}).get(beat['id']) or current_beat.get('engine') or default_engine,
                                  image=image, seconds=seconds)
            if now != signature:
                raise ValueError('Camera, cast or location changed during rendering; finished files retained, not selected')
            if current_beat.get('plate3d', {}).get('signature') != signature and current_beat.get('clip'):
                current_beat['clip']['stale'] = True
            if current_beat.get('plate3d', {}).get('context_signature') != context_signature:
                _invalidate(current_beat)
            current_beat['plate3d'] = plate
            if not current_scene.get('plate', {}).get('selected'):
                current_scene['plate'] = {'selected': plate['first'], 'candidates': [{'file': plate['first'], 'passed': True, 'source': '3d'}], 'earlier': []}
            current['film'] = current_film
        store.update_episode(sid, eid, publish)
        job.progress = [index + 1, len(todo)]
    return {'rendered_or_verified': len(todo)}


def _contact_factors(job, folder):
    """Convert the real matched shadow render to floor-confined16-bit factors, then hash them."""
    import cv2
    import numpy as np
    manifest_path = folder / 'manifest.json'
    manifest = json.loads(manifest_path.read_text())
    out = folder / 'contact_shadow'
    out.mkdir()
    records = []
    for i in range(manifest['range']['first'], manifest['range']['last'] + 1):
        job.check()
        name = f'{i:04d}.png'
        before = cv2.imread(str(folder / 'rgb_clean' / name), cv2.IMREAD_UNCHANGED)
        after = cv2.imread(str(folder / 'rgb_shadow' / name), cv2.IMREAD_UNCHANGED)
        floor = cv2.imread(str(folder / 'mattes/floor' / name), cv2.IMREAD_GRAYSCALE)
        if before is None or after is None or floor is None or before.shape != after.shape or before.shape[:2] != floor.shape:
            raise ValueError('Matched contact shadow and floor passes are incomplete')
        ratio = np.clip(after.astype(np.float32).mean(axis=2) / np.maximum(before.astype(np.float32).mean(axis=2), 1), .3, 1)
        ratio = cv2.medianBlur(ratio, 3)
        ratio[(floor == 0) | (ratio > .975)] = 1
        factor = np.rint(ratio * 65535).astype(np.uint16)
        path = out / name
        if not cv2.imwrite(str(path), factor):
            raise RuntimeError('Could not save contact shadow factor')
        records.append({'path': str(path.relative_to(folder)), 'bytes': path.stat().st_size, 'sha256': digest(path)})
    manifest['files'].extend(records)
    manifest['render']['contact_shadows'] = 'Matched native stand-in shadow rays; floor-only factor,0.3minimum,2.5%noise cutoff'
    manifest_path.write_text(json.dumps(manifest, indent=2) + '\n')


def _context_signature(shot):
    context = {'location': shot['location'], 'light': shot['light'], 'image': shot['image'],
               'marks': shot['marks'], 'camera_first': shot['camera']['frames'][0],
               'lens': shot['camera']['lens_mm'], 'shift': shot['camera'].get('shift', [0, 0])}
    if shot.get('look'):
        context['look'] = shot['look']
    if shot.get('prop_state'):
        context['prop_state'] = shot['prop_state']
    if shot.get('contact_shadows'):
        context['contact_shadows'] = True
    return hashlib.sha256(json.dumps(context, sort_keys=True).encode()).hexdigest()


def plate_for(scene, beat, *, engine='ltx', image=None):
    if not scene.get('set3d'):
        return None
    shot, signature = solve_camera(scene, beat, engine=engine, image=image)
    plate = beat.get('plate3d') or {}
    same_view = plate.get('signature') == signature or plate.get('context_signature') == _context_signature(shot)
    if not same_view or not plate.get('first') or not Path(store.abs_media(plate['first'])).is_file():
        raise ValueError('Render this beat’s camera plates before drawing its keyframe')
    return plate['first']


def paste_keyframe(job, scene, beat, generated, *, actor_refs=None):
    """Only actor pixels survive an edit of a 3D camera plate; run before the existing image checks."""
    import cv2
    from tools.locations.masks import refine_actor_edges
    from tools.locations.metrics import composite
    plate = beat.get('plate3d') or {}
    if not plate.get('shot'):
        raise ValueError('Render the beat camera before adding its people')
    folder = Path(store.abs_media(plate['shot'])).parent
    raw = Path(generated)
    work = raw.parent / (raw.stem + '_3d_' + uuid.uuid4().hex[:8])
    work.mkdir()
    destination = work / 'keyframe.png'
    if not beat.get('present'):
        import shutil
        shutil.copy2(folder / 'first.png', destination)
        return str(destination), {'outside_mask_equal': True, 'actor_free': True, 'source_plate': plate['first']}
    image = cv2.imread(str(raw), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError('Generated actor image is missing')
    image = cv2.resize(image, (plate['image']['width'], plate['image']['height']), interpolation=cv2.INTER_LANCZOS4)
    resized = work / 'actor.png'
    cv2.imwrite(str(resized), image)
    guides = [folder / 'mattes' / f'actor.{cid}' / '0001.png' for cid in beat['present']]
    if any(not path.is_file() for path in guides):
        raise ValueError('The camera has no blocking silhouette for a visible character')
    python = os.environ.get('REELWRIGHT_SEGMENT_PYTHON', str(Path.home() / 'venvs/ai/bin/python'))
    command = [python, str(ROOT / 'tools/locations/segment_actor.py'), '--input', str(resized),
               '--out', str(work / 'masks'), '--cast-guides', *map(str, guides)]
    _run_process(job, command, work / 'segmentation.log')
    segmented = cv2.imread(str(work / 'masks/actor.png'), cv2.IMREAD_GRAYSCALE)
    placement = {'aligned': False, 'reason': 'Multi-actor planar alignment requires individual actor layers'}
    refined_cast = False
    if len(beat['present']) == 1 or actor_refs:
        from tools.locations.retarget_actor import align_single, align_cast
        shot = json.loads((folder / 'shot.json').read_text())
        saved = load_version(scene['set3d']['location_id'], scene['set3d']['version'])
        pose = json.loads((folder / 'camera_track.json').read_text())[0]
        marks = {cid: saved['spec']['marks'][shot['marks'][cid]] for cid in beat['present']}
        if actor_refs and (len(marks) > 1 or shot.get('contact_shadows')):
            from . import detect
            identities = detect.analyze(str(resized), actor_refs).get('faces') or []
            if len(identities) < len(marks):
                # A back/over-shoulder view need not expose every face. Preserve the existing likeness
                # policy and enforce visible-body guides/soles rather than inventing hidden landmarks.
                placement = {'aligned': False, 'reason': 'Not every actor face is visible/identifiable; retained guide-checked blocking'}
            else:
                image, segmented, placement = align_cast(image, segmented, marks, pose, shot['camera']['sensor_height_mm'],
                                                          identities, full_body=bool(shot.get('contact_shadows')))
                refined_cast = True
        else:
            image, segmented, placement = align_single(image, segmented, next(iter(marks.values())), pose, shot['camera']['sensor_height_mm'])
        cv2.imwrite(str(resized), image)
    if refined_cast:
        # align_cast already refines each actor on the original photograph before
        # transforming its alpha. Its returned RGB has black padding, not a room
        # background: running GrabCut again can promote that padding to opaque
        # foreground and create rectangular black pieces beside the actor.
        alpha = segmented
        refinement = {'method': 'Preserve per-actor refined alpha after cast alignment',
                      'refined_before_alignment': True}
    else:
        alpha, refinement = refine_actor_edges(image, segmented)
    shot = json.loads((folder / 'shot.json').read_text())
    if shot.get('contact_shadows'):
        from tools.locations.proof_wide_dialogue import contact_measurements
        from tools.locations.retarget_actor import sole_targets
        saved = load_version(scene['set3d']['location_id'], scene['set3d']['version'])
        marks = {cid: saved['spec']['marks'][shot['marks'][cid]] for cid in beat['present']}
        pose = json.loads((folder / 'camera_track.json').read_text())[0]
        targets = sole_targets(marks, pose, (image.shape[1], image.shape[0]), shot['camera']['sensor_height_mm'])
        contact = contact_measurements(alpha, dict(zip(beat['present'],
            [cv2.imread(str(path), cv2.IMREAD_GRAYSCALE) for path in guides])),
            targets)
        placement['contacts'] = contact
        if not all(row['passed'] for row in contact):
            raise ValueError('Aligned actors fail independent silhouette sole contacts')
    mask = work / 'actor_mask.png'
    cv2.imwrite(str(mask), alpha)
    result = composite(folder / 'first.png', resized, mask, destination,
                       occluder_paths(folder, '0001.png'),
                       contact_shadow=(folder / 'contact_shadow/0001.png') if (folder / 'contact_shadow').is_dir() else None)
    result.update(refinement=refinement, placement=placement, source_plate=plate['first'], source_generated=store.rel(str(raw)),
                  actor_mask=store.rel(str(mask)), camera_signature=plate['signature'])
    (work / 'composite.json').write_text(json.dumps(result, indent=2) + '\n')
    return str(destination), result


def occluder_paths(folder, frame):
    mattes = Path(folder) / 'mattes'
    result = [path / frame for path in mattes.glob('occ.*') if path.is_dir()]
    automatic = mattes / 'foreground_geometry' / frame
    if automatic.is_file():
        result.append(automatic)
    return result


def silent_start_frames(audio, fps, *, maximum_seconds=.2):
    """Only complete native slots contained in literal leading PCM silence may hold the input picture."""
    import wave
    import numpy as np
    with wave.open(str(audio), 'rb') as stream:
        if stream.getnchannels() != 1 or stream.getsampwidth() != 2:
            raise ValueError('Startup hold requires the app16-bit mono PCM input')
        rate = stream.getframerate()
        samples = np.frombuffer(stream.readframes(round(rate * maximum_seconds)), dtype='<i2')
    nonzero = np.flatnonzero(samples)
    leading = int(nonzero[0]) if nonzero.size else len(samples)
    return min(int(maximum_seconds * fps), int(leading * fps // rate))


def paste_video(job, beat, generated, settings, *, startup_hold=None):
    """Keep native frame slots and original audio, replacing only actors over validated camera plates.

    The original model output is retained. Return a separate verified take; callers publish it only
    after their existing likeness/acting checks. Lossless PNGs are the exact-pixel evidence, since
    the delivery H.264 stream is lossy.
    """
    import cv2
    import shutil
    from . import media
    from tools.locations.masks import refine_actor_edges
    from tools.locations.metrics import composite

    plate = beat.get('plate3d') or {}
    if not plate.get('shot'):
        raise ValueError('Render the beat camera before making its video')
    folder = Path(store.abs_media(plate['shot'])).parent
    validation = validate_manifest(folder)
    if not validation['passed']:
        raise ValueError('Camera passes changed or are incomplete')
    shot = json.loads((folder / 'shot.json').read_text())
    native = shot['range']
    count = native['last'] - native['first'] + 1
    size = shot['image']['width'], shot['image']['height']
    raw = Path(generated)
    info = media.probe(settings['ffprobe'], str(raw))
    if abs(info['fps'] - native['fps']) > .001:
        raise ValueError(f'Native video rate differs from camera plates: {info["fps"]} != {native["fps"]}')
    if (info['width'], info['height']) != size:
        raise ValueError('Native video canvas differs from camera plates; regenerate at the camera size')
    work = raw.parent / (raw.stem + '_3d_' + uuid.uuid4().hex[:8])
    frames, masks, outputs = work / 'frames', work / 'masks', work / 'composite'
    for path in (frames, masks, outputs):
        path.mkdir(parents=True)
    _run_process(job, [settings['ffmpeg'], '-y', '-v', 'error', '-i', str(raw), '-map', '0:v:0',
                      '-fps_mode', 'passthrough', '-start_number', str(native['first']),
                      str(frames / '%04d.png')], work / 'decode.log')
    actual = sorted(frames.glob('*.png'))
    expected = [f'{i:04d}.png' for i in range(native['first'], native['last'] + 1)]
    if [path.name for path in actual] != expected:
        raise ValueError(f'Native video has {len(actual)} frames; camera plates require {count}. No resampling applied')
    startup = None
    if startup_hold and shot['camera']['preset'] == 'locked':
        slots = min(count, silent_start_frames(startup_hold['audio'], native['fps']))
        if slots:
            for path in actual[:slots]:
                shutil.copy2(startup_hold['image'], path)
            startup = {'frames': [int(path.stem) for path in actual[:slots]], 'method': 'Hold checked input only in verified leading PCM silence',
                       'source': store.rel(str(startup_hold['image'])), 'source_sha256': digest(startup_hold['image']),
                       'audio_sha256': digest(startup_hold['audio']), 'maximum_seconds': .2,
                       'native_slots_unchanged': True, 'raw_model_retained': True}
    cast = beat.get('present') or []
    contact_geometry = None
    if cast and shot.get('contact_shadows'):
        saved = load_version(shot['location']['id'], shot['location']['version'])
        contact_geometry = {cid: saved['spec']['marks'][shot['marks'][cid]] for cid in cast}
        track = json.loads((folder / 'camera_track.json').read_text())
    if cast:
        # Guides follow the solved camera on every native frame, rather than a static first-frame box.
        python = os.environ.get('REELWRIGHT_SEGMENT_PYTHON', str(Path.home() / 'venvs/ai/bin/python'))
        _run_process(job, [python, str(ROOT / 'tools/locations/segment_actor.py'), '--input', str(frames),
                          '--out', str(masks), '--guide-root', str(folder / 'mattes'), '--cast-ids', *cast],
                     work / 'segmentation.log')
    pixels = []
    for path in actual:
        job.check()
        output = outputs / path.name
        if not cast:
            shutil.copy2(folder / 'rgb_clean' / path.name, output)
            pixels.append({'frame': int(path.stem), 'outside_mask_equal': True, 'actor_free': True})
            continue
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        alpha, refinement = refine_actor_edges(image, cv2.imread(str(masks / path.name), cv2.IMREAD_GRAYSCALE))
        cv2.imwrite(str(masks / path.name), alpha)
        contacts = []
        if contact_geometry:
            from tools.locations.retarget_actor import sole_targets
            from tools.locations.proof_wide_dialogue import contact_measurements
            frame_index = int(path.stem) - native['first']
            targets = sole_targets(contact_geometry, track[frame_index], size, shot['camera']['sensor_height_mm'])
            guides = {cid: cv2.imread(str(folder / 'mattes' / f'actor.{cid}' / path.name), cv2.IMREAD_GRAYSCALE) for cid in cast}
            contacts = contact_measurements(alpha, guides, targets)
            if not all(row['passed'] for row in contacts):
                raise ValueError(f'Frame{path.stem}: actor feet drift from their physical marks')
        result = composite(folder / 'rgb_clean' / path.name, path, masks / path.name, output,
                           occluder_paths(folder, path.name),
                           contact_shadow=(folder / 'contact_shadow' / path.name) if shot.get('contact_shadows') else None)
        pixels.append({'frame': int(path.stem), **result, 'refinement': refinement, 'contacts': contacts})
    destination = work / 'composite.mp4'
    _run_process(job, [settings['ffmpeg'], '-y', '-v', 'error', '-framerate', str(native['fps']),
                      '-start_number', str(native['first']), '-i', str(outputs / '%04d.png'),
                      '-i', str(raw), '-map', '0:v:0', '-map', '1:a?', '-c:v', 'libx264', '-crf', '18',
                      '-pix_fmt', 'yuv420p', '-c:a', 'copy', str(destination)], work / 'encode.log')
    encoded = media.probe(settings['ffprobe'], str(destination))
    if (abs(encoded['fps'] - native['fps']) > .001 or encoded['has_audio'] != info['has_audio']
            or (encoded['width'], encoded['height']) != size):
        raise ValueError('Composite encoding changed the native timing, canvas or audio presence')
    report = {'source': store.rel(str(raw)), 'source_sha256': digest(raw),
              'source_manifest': plate['manifest'], 'source_manifest_sha256': digest(folder / 'manifest.json'),
              'camera_signature': plate['signature'], 'fps': native['fps'], 'frames': count,
              'startup_hold': startup,
              'audio_stream_copy': bool(info['has_audio']), 'resampled': False,
              'lossless_outside_mask_equal_all_frames': all(p['outside_mask_equal'] for p in pixels),
              'lossless_frames': store.rel(str(outputs)), 'frame_checks': pixels,
              'all_contacts_passed': all(row['passed'] for frame in pixels for row in frame.get('contacts', [])) if contact_geometry else None,
              'file': store.rel(str(destination)), 'sha256': digest(destination)}
    (work / 'composite.json').write_text(json.dumps(report, indent=2) + '\n')
    return str(destination), report


def prepare_video(cx, scene, beat, engine, seconds, end=None):
    """Resolve the actual audio-aware native range without discarding an unchanged approved first view."""
    image = dict(zip(('width', 'height'), cx.size['video']))
    plate_for(scene, beat, engine=engine, image=image)
    cx.save()
    render_plates(cx.job, cx.sid, cx.eid, scene_id=scene['id'], beat_ids=[beat['id']],
                  seconds_by_beat={beat['id']: seconds}, engines_by_beat={beat['id']: engine})
    from . import beatfilm
    current = beatfilm.normalize(store.get_episode(cx.sid, cx.eid).get('film'))
    _, _, fresh = beatfilm.find_beat(current, beat['id'])
    if fresh['keyframe'].get('selected') != beat['keyframe'].get('selected'):
        raise ValueError('The camera first view changed; draw and check its new keyframe before video')
    beat['plate3d'] = copy.deepcopy(fresh['plate3d'])
    if end:
        # Never attach a different shot's picture to the end of this physical camera path.
        target_plate = end.get('plate3d') or {}
        if not target_plate.get('shot'):
            raise ValueError('Render the ending beat camera before making this continuous shot')
        a = json.loads(Path(store.abs_media(beat['plate3d']['shot'])).read_text())['camera']
        b = json.loads(Path(store.abs_media(target_plate['shot'])).read_text())['camera']
        same_pose = all(abs(x - y) < .001 for field in ('position', 'target')
                        for x, y in zip(a['frames'][-1][field], b['frames'][0][field]))
        if not same_pose or any(a.get(key) != b.get(key) for key in ('lens_mm', 'shift', 'sensor_height_mm')):
            raise ValueError('Continuous shot endpoints use different physical cameras; solve a matching ending camera or mark a cut')


def run_comfy(job, client, workflow):
    """Cancel only this submitted prompt on the installed scoped-cancellation API."""
    import requests
    job.check()
    def cancel_prompt(prompt_id):
        result = requests.post(f'{client.base}/api/jobs/{prompt_id}/cancel', timeout=15)
        result.raise_for_status()
        job.check()
    return client.run(workflow, log=job.say, cancel=lambda: job.cancel_flag, cancel_prompt=cancel_prompt)


def render_wan(cx, beat, first, last, seconds, dest, seed, prompt, *, control=False):
    """Use the installed Wan weights at16fps, with calibrated physical depth for Fun Control."""
    from . import beatfilm, workflows
    from tools.locations.calibrate_depth import calibrate
    from tools.locations.compare_video import control_workflow
    folder = Path(store.abs_media(beat['plate3d']['shot'])).parent
    shot = json.loads((folder / 'shot.json').read_text())
    frames = shot['range']['last'] - shot['range']['first'] + 1
    if shot['range']['model'] != 'wan':
        raise ValueError('Render native Wan camera passes before video')
    if control and last:
        raise ValueError('Fun Control uses a starting picture and the full camera depth track; choose first picture only')
    c = beatfilm._comfy(cx.s)
    cfg = copy.deepcopy(cx.s)
    cfg['wan'].update(interpolate=1, width=shot['image']['width'], height=shot['image']['height'])
    loras = [cx.chars[cid]['video_lora'] for cid in beat.get('present') or [] if cx.chars.get(cid, {}).get('video_lora')]
    triggers = [item['trigger'].strip() for item in loras if item.get('trigger', '').strip()]
    if triggers:
        prompt = ' '.join(dict.fromkeys(triggers)) + ' ' + prompt
    # Naming an absent scene partner made the actual single invent an extra actor. Keep gaze
    # direction in the beat, but describe off-screen targets without activating another identity.
    for cid, name in cx.names.items():
        if cid not in (beat.get('present') or []):
            prompt = re.sub(r'\b' + re.escape(name) + r'\b', 'someone outside the frame', prompt)
    visible = len(beat.get('present') or [])
    prompt += f' Exactly {visible} visible people for the entire shot. Everyone else stays outside frame. No dissolve or double exposure.'
    start = c.upload(cx.abs(first), Path(dest).stem + '_first.png')
    if control:
        calibration_file = folder / 'depth_calibration/calibration.json'
        calibration = (json.loads(calibration_file.read_text()) if calibration_file.exists()
                       else calibrate(folder, c, run=lambda wf: run_comfy(cx.job, c, wf)))
        if not calibration.get('passed') or calibration.get('source_manifest_sha256') != digest(folder / 'manifest.json'):
            raise ValueError('Depth calibration does not belong to these camera passes')
        controls = []
        expected = [f'{i:04d}.png' for i in range(shot['range']['first'], shot['range']['last'] + 1)]
        if [item['file'] for item in calibration['frames']] != expected:
            raise ValueError('Calibrated controls must match every native camera frame')
        for item in calibration['frames']:
            cx.job.check()
            path = calibration_file.parent / 'control' / item['file']
            if digest(path) != item['sha256']:
                raise ValueError('Calibrated control pixels changed')
            controls.append(c.upload(str(path), Path(dest).stem + '_depth_' + path.name))
        wf = control_workflow(cfg, start, controls, prompt, seed, cx.size['video'], frames, loras)
    else:
        wf = workflows.wan_i2v(cfg, prompt, start, frames, seed, character_loras=loras, prefix='film/locations3d')
        if last:
            wf['13'] = {'class_type': 'LoadImage', 'inputs': {'image': c.upload(cx.abs(last), Path(dest).stem + '_last.png')}}
            wf['12']['class_type'] = 'WanFirstLastFrameToVideo'
            wf['12']['inputs']['end_image'] = ['13', 0]
    result = run_comfy(cx.job, c, wf)
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    c.download(result['videos'][0], dest)
    Path(dest).with_suffix('.workflow.json').write_text(json.dumps(wf, indent=2) + '\n')
