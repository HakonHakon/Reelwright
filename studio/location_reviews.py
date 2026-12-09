"""Room preview/review results and observable render jobs in the existing Studio."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess
import sys
import time
import threading

from . import locations3d, settings, store

ROOT = Path(__file__).resolve().parents[1]
SUBMIT_LOCK = threading.Lock()


def root():
    return Path(settings.DATA_ROOT).resolve() / 'locations'


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return default


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,99}', value):
        raise ValueError('Invalid room or review identifier')
    return value


def _version(location_id, version):
    _id(location_id)
    if not isinstance(version, str) or not re.fullmatch(r'v[0-9]{3,}', version):
        raise ValueError('Invalid room version')
    folder = (root() / location_id / version).resolve()
    if folder != root() / location_id / version or not folder.is_dir():
        raise ValueError('Room version not found')
    return folder


def _media(path):
    path = Path(path).resolve()
    base = Path(settings.DATA_ROOT).resolve()
    if path.is_relative_to(base) and path.is_file():
        return str(path.relative_to(base))
    return None


def log_path(record):
    path = Path(record.get('log_file') or '').resolve()
    allowed = [ROOT / '.runtime/locations', root() / '_reviews']
    if not any(path.is_relative_to(base.resolve()) for base in allowed) or not path.is_file():
        return None
    return path


def log_tail(record):
    path = log_path(record)
    if path is None:
        return []
    with path.open('rb') as stream:
        stream.seek(max(0, path.stat().st_size - 24000))
        return stream.read().decode('utf-8', errors='replace').splitlines()[-100:]


def records():
    return [r for p in sorted((root() / '_review_jobs').glob('*.json'))
            if isinstance(r := read_json(p), dict) and r.get('id') == p.stem]


def get_record(job_id):
    _id(job_id)
    record = read_json(root() / '_review_jobs' / (job_id + '.json'))
    if not isinstance(record, dict) or record.get('id') != job_id:
        raise ValueError('Review job not found')
    return record


def public_job(record):
    lines = log_tail(record)
    state = read_json(record.get('state_file', ''), {}) or {}
    report = read_json(record.get('report_file', ''), {}) or {}
    status, error = 'interrupted', ''
    if record.get('native'):
        from . import jobs
        job = next((j for j in jobs.QUEUE.list() if j['id'] == record['id']), None)
        if job:
            status, error = job['status'], job.get('error', '')
    else:
        unit = record.get('unit', '')
        if not re.fullmatch(r'reelwright-location-[A-Za-z0-9_-]+\.service', unit):
            return None
        try:
            result = subprocess.run(['systemctl', '--user', 'show', unit, '-p', 'ActiveState',
                                     '-p', 'MainPID', '-p', 'ExecMainStatus', '-p', 'InvocationID'],
                                    capture_output=True, text=True, timeout=2)
            props = dict(line.split('=', 1) for line in result.stdout.splitlines() if '=' in line)
            identity = props.get('InvocationID')
            if identity and identity != record.get('invocation_id'):
                error = 'The saved worker was replaced; inspect its log before continuing.'
            elif props.get('ActiveState') in ('active', 'activating') and int(props.get('MainPID') or 0):
                status = 'running'
            elif props.get('ActiveState') == 'failed' or state.get('status') == 'failed':
                status, error = 'error', state.get('error') or 'Room review worker failed; see log.'
            elif state.get('status') == 'rendered_needs_visual_review' or (record.get('completed') and report.get('source_unchanged')):
                status = 'done'
        except (OSError, ValueError, subprocess.TimeoutExpired):
            error = 'Worker status is temporarily unavailable; no render was restarted.'
    phase = 'Review ready' if status == 'done' else 'Rendering room previews'
    if record.get('native') and status in ('queued', 'running') and job and job.get('phase'):
        phase = job['phase']
    if status == 'running' and lines and ('GPU headroom' in lines[-1] or 'Waiting for existing' in lines[-1]):
        phase = 'Waiting for GPU space'
    return {'id': record['id'], 'kind': 'location_review', 'title': record.get('title', '3D room review'),
            'status': status, 'error': error, 'log': lines, 'progress': [0, 0],
            'phase': phase if status in ('done', 'running') else '', 'phase_progress': None,
            'external': not record.get('native'), 'created': record.get('created', 0),
            'review_url': '#/location-renders',
            'params': {'location_id': record.get('location_id'), 'version': record.get('version')}}


def review_jobs(*, external_only=False):
    rows = [job for r in records() if (not external_only or not r.get('native'))
            and (job := public_job(r))]
    return sorted(rows, key=lambda j: (j['status'] in ('running', 'queued'), j['created']), reverse=True)


def overview():
    rooms = []
    for location in sorted(root().glob('[!_]*')):
        if not location.is_dir():
            continue
        meta = read_json(location / 'location.json', {}) or {}
        for folder in sorted(location.glob('v[0-9]*'), reverse=True):
            if not re.fullmatch(r'v[0-9]{3,}', folder.name) or folder.resolve() != folder:
                continue
            previews = []
            candidates = [*folder.glob('previews/validation/*'), *folder.glob('previews/review/*'),
                          *folder.glob('previews/*')]
            # New app-queued reviews live outside immutable location versions.
            candidates += list((root() / '_reviews' / location.name / folder.name).glob('*/*'))
            for file in sorted(candidates):
                if file.suffix.lower() not in ('.png', '.jpg', '.mp4'):
                    continue
                if path := _media(file):
                    previews.append({'file': path, 'kind': 'video' if file.suffix.lower() == '.mp4' else 'image',
                                     'label': file.stem.replace('_', ' ')})
            approved = False
            try:
                locations3d.load_version(location.name, folder.name)
                approved = True
            except (OSError, ValueError, KeyError):
                pass
            rooms.append({'location_id': location.name, 'name': meta.get('name') or location.name,
                          'version': folder.name, 'approved': approved, 'previews': previews,
                          'can_render': location.name == 'house' and (folder / 'plan.json').is_file(),
                          'can_verify': location.name == 'house' and (folder / 'build_report.json').is_file(),
                          'review': meta.get('review_notes', {}).get(folder.name, '')})
    featured = []
    report = read_json(ROOT / 'docs/locations/app-wide-final.json', {}) or {}
    if report.get('file') and (path := _media(Path(settings.DATA_ROOT) / report['file'])):
        featured.append({'title': 'Locked dialogue with floor contacts', 'file': path,
                         'href': '#/s/3d_wide_dialogue_integration_demo/e/locked_dialogue_with_floor_contacts/film/takes'})
    return {'rooms': rooms, 'jobs': review_jobs(), 'featured': featured}


def render_occlusion_probe(job, mode="static"):
    """Run a small, explicit CPU proof through the same Activity queue as other renders."""
    from . import media
    from tools.locations.metrics import composite, validate_manifest
    from tools.locations.versions import digest
    import cv2
    import numpy as np
    if mode not in ('static','moving','two_actor'):
        raise ValueError('Unsupported foreground proof mode')
    location_id, version = 'occlusion_probe', 'v001'
    folder = root() / location_id / version
    folder.mkdir(parents=True, exist_ok=True)
    (folder.parent / 'location.json').write_text(json.dumps({'id': location_id,
        'name': 'Foreground layering proof (blocking proxies)',
        'review_notes': {'v001': 'Technical blocking-proxy proof, not a production location or a likeness test.'}}) + '\n')
    out = root() / '_reviews' / location_id / version / job.id
    out.mkdir(parents=True, exist_ok=False)
    record = {'id': job.id, 'native': True, 'title': job.title, 'location_id': location_id,
              'version': version, 'created': time.time(), 'log_file': str(out / 'blender.log')}
    registry = root() / '_review_jobs'; registry.mkdir(exist_ok=True)
    (registry / (job.id + '.json')).write_text(json.dumps(record, indent=2) + '\n')
    job.activity('Checking foreground layering with CPU blocking proxies')
    locations3d._run_process(job, [str(Path.home()/'.local/bin/blender'), '-b', '-t', '4',
        '--python-exit-code', '1', '-P', str(ROOT/'tools/locations/probe_occlusion.py'),
        '--', '--out', str(out), '--mode', mode], out/'blender.log')
    check = validate_manifest(out)
    if not check['passed']:
        raise ValueError('Foreground proof pass validation failed: '+str(check['errors']))
    import OpenEXR
    def metric_depth(folder, name):
        with OpenEXR.File(str(out/folder/(name+'.exr'))) as exr:
            depth = next(iter(exr.channels().values())).pixels
            return depth[:,:,0].copy() if depth.ndim == 3 else depth.copy()
    shot = read_json(out/'shot.json')
    frames = []
    composites = out/'proof_frames';composites.mkdir()
    for number in range(shot['range']['first'],shot['range']['last']+1):
        job.check();name=f'{number:04d}'
        depth=metric_depth('actor_depth_raw',name);clean=metric_depth('depth_raw',name)
        alpha=((depth>0)&(depth<1e8)).astype(np.uint8)*255
        actor=np.full((*alpha.shape,3),(20,30,240),np.uint8)
        actor_file=out/'actor_layer.png';alpha_file=out/'actor_alpha.png'
        cv2.imwrite(str(actor_file),actor);cv2.imwrite(str(alpha_file),alpha)
        base_file=out/'rgb_clean'/(name+'.png');base=cv2.imread(str(base_file),cv2.IMREAD_UNCHANGED)
        destination=composites/(name+'.png')
        evidence=composite(base_file,actor_file,alpha_file,destination,locations3d.occluder_paths(out,name+'.png'))
        image=cv2.imread(str(destination),cv2.IMREAD_UNCHANGED)
        foreground=cv2.imread(str(out/'witness_front'/(name+'.png')),cv2.IMREAD_GRAYSCALE)>127
        rear=cv2.imread(str(out/'witness_rear'/(name+'.png')),cv2.IMREAD_GRAYSCALE)>127
        a=(alpha>0)&foreground&(clean+.005<depth)
        b=(alpha>0)&rear&~foreground&(clean>depth+.005)
        front_ok=bool(a.any() and np.array_equal(image[a],base[a]))
        rear_ok=bool(b.any() and np.all(image[b] == np.array([20,30,240],np.uint16)*257))
        frames.append({'frame':number,'front_prop_restored_pixels':int(a.sum()),
                       'front_prop_restored_exactly':front_ok,'rear_prop_overlap_pixels':int(b.sum()),
                       'rear_prop_stays_behind_actor':rear_ok,'composite':evidence,
                       'passed':front_ok and rear_ok and evidence['outside_mask_equal']})
    import shutil
    shutil.copy2(composites/'0001.png',out/'foreground_composite.png')
    if mode == 'moving':
        locations3d._run_process(job,[settings.load()['ffmpeg'],'-y','-v','error','-framerate','16',
            '-i',str(composites/'%04d.png'),'-c:v','libx264','-pix_fmt','yuv420p',str(out/'foreground_composite.mp4')],out/'encode.log')
    report={'passed':all(f['passed'] for f in frames),'kind':'actual_cpu_blender_foreground_proof',
            'job_id':job.id,'mode':mode,'frames':frames,'native_frame_count':len(frames),
            'manifest':check,'image':_media(out/'foreground_composite.png'),
            'source_manifest_sha256':digest(out/'manifest.json'),
            'scope':'Real production native renderer and depth-ordered blocking proxies; no model, anatomy or likeness claim.'}
    (out/'proof.json').write_text(json.dumps(report,indent=2)+'\n')
    (ROOT/f'docs/locations/foreground-proof-{mode}.json').write_text(json.dumps(report,indent=2)+'\n')
    if not report['passed']:raise ValueError('Foreground/rear prop layering proof failed; inspect per-frame report')
    job.say(f'Foreground and rear-prop layering checked across {len(frames)} native frames. Results are in 3D room renders.')


def validate_request(location_id, version):
    folder = _version(location_id, version)
    if location_id != 'house' or not (folder / 'plan.json').is_file():
        raise ValueError('This room has no saved walkthrough review yet')
    if any(j['status'] in ('running', 'queued') and j['params'] == {'location_id': location_id, 'version': version}
           for j in review_jobs()):
        raise ValueError('This room already has a review render in progress; open Activity')
    from . import jobs
    if any(j['kind'] == 'location_review' and j['status'] in ('running', 'queued')
           and j.get('params', {}).get('location_id') == location_id
           and j.get('params', {}).get('version') == version for j in jobs.QUEUE.list()):
        raise ValueError('This room already has a review render in progress; open Activity')
    return folder


def render_review(job, location_id, version, device="gpu"):
    folder = _version(location_id, version)
    spec = read_json(folder / 'build_spec.json', {})
    blend = folder / f'{location_id}_{version}.blend'
    if location_id != 'house':
        raise ValueError('This room has no saved house generator')
    out = root() / '_reviews' / location_id / version / job.id
    out.mkdir(parents=True, exist_ok=False)
    record = {'id': job.id, 'native': True, 'title': job.title, 'location_id': location_id,
              'version': version, 'created': time.time(), 'log_file': str(out / 'blender.log')}
    registry = root() / '_review_jobs'; registry.mkdir(exist_ok=True)
    (registry / (job.id + '.json')).write_text(json.dumps(record, indent=2) + '\n')
    if device not in ('gpu', 'cpu'):
        raise ValueError('Choose CPU or GPU rendering')
    if not blend.is_file() or not spec:
        job.activity('Building saved multi-room geometry')
        request = read_json(folder.parent/'location.json', {})
        if request.get('id') != location_id or version not in request.get('versions', {}):
            raise ValueError('Saved house build request is missing')
        locations3d._run_process(job,[str(Path.home()/'.local/bin/blender'),'-b','-t','4',
            '--python-exit-code','1','-P',str(ROOT/'tools/locations/build_location.py'),
            '--','--spec',str(folder.parent/'location.json'),'--version',version,'--no-previews'],out/'blender.log')
        import shutil
        shutil.copy2(out/'blender.log',out/'build.log')
        if not blend.is_file() or not (folder/'build_spec.json').is_file():
            raise ValueError('House build did not publish its saved geometry')
    job.activity('Rendering walkthrough and room previews on '+device.upper())
    command = [sys.executable, str(ROOT / 'tools/locations/blender_job.py'), '--', '-b', str(blend),
               '--python-exit-code', '1', '-P', str(ROOT / 'tools/locations/validate_house.py'),
               '--', '--out', str(out)]
    if device == 'cpu':
        command = [str(Path.home()/'.local/bin/blender'), '-b', str(blend), '-t', '4',
                   '--python-exit-code', '1', '-P', str(ROOT/'tools/locations/validate_house.py'),
                   '--', '--out', str(out), '--device', 'cpu']
    locations3d._run_process(job, command, out / 'blender.log')
    report = read_json(out / 'report.json')
    if not report or not report.get('source_unchanged'):
        raise ValueError('Room review did not finish its checks')
    job.say('Room previews ready: open 3D room renders to watch the walkthrough and inspect stills.')


def verify_house_review(job, location_id, version):
    """Fresh strong fingerprints, saved-generator rebuild, camera audit and native room masks."""
    import shutil
    from tools.locations.metrics import validate_manifest
    from tools.locations.versions import digest
    folder=_version(location_id,version);blend=folder/f'{location_id}_{version}.blend'
    if location_id!='house' or not blend.is_file():raise ValueError('Saved house is required')
    out=root()/'_reviews'/location_id/version/job.id;out.mkdir(parents=True,exist_ok=False)
    registry=root()/'_review_jobs';registry.mkdir(exist_ok=True)
    record={'id':job.id,'native':True,'title':job.title,'location_id':location_id,'version':version,
            'created':time.time(),'log_file':str(out/'blender.log')}
    (registry/(job.id+'.json')).write_text(json.dumps(record,indent=2)+'\n')
    before=digest(blend)
    blender=str(Path.home()/'.local/bin/blender')
    def run(arguments,label):
        locations3d._run_process(job,[blender,'-t','4',*arguments],out/'blender.log')
        shutil.copy2(out/'blender.log',out/(label+'.log'))
    def fingerprint(path,label):
        report=out/(label+'.json')
        run(['-b',str(path),'--python-exit-code','1','-P',str(ROOT/'tools/locations/house_fingerprint.py'),
             '--','--out',str(report)],label)
        return read_json(report)
    job.activity('Verifying packed source and portable copy')
    fingerprints={'source':fingerprint(blend,'source')}
    portable=out/'portable';portable.mkdir();shutil.copy2(blend,portable/blend.name)
    shutil.copy2(folder/'build_spec.json',portable/'build_spec.json')
    fingerprints['portable']=fingerprint(portable/blend.name,'portable')
    job.activity('Rebuilding from the saved generator')
    rebuilt=out/'rebuilt'
    run(['-b','--python-exit-code','1','-P',str(folder/'build.py'),'--','--spec',str(folder/'build_spec.json'),
         '--version',version,'--out',str(rebuilt),'--no-previews'],'rebuild')
    fingerprints['rebuilt']=fingerprint(rebuilt/blend.name,'rebuilt')
    passed=(all(f.get('fingerprint_schema')==3 and not f['unpacked_images'] for f in fingerprints.values())
            and len({f['scene_sha256'] for f in fingerprints.values()})==1
            and len({f['walkthrough_sha256'] for f in fingerprints.values()})==1
            and all(f['room_lights']==fingerprints['source']['room_lights'] for f in fingerprints.values()))
    result={'passed':passed,'location_id':location_id,'version':version,'job_id':job.id,'fingerprints':fingerprints,
            'source_unchanged':digest(blend)==before,'scope':'Schema3 source/copy/saved-generator rebuild (canonical oriented faces);  evaluated camera paths and room rigs.'}
    (out/'reproducibility.json').write_text(json.dumps(result,indent=2)+'\n')
    (ROOT/f'docs/locations/house-{version}-reproducibility.json').write_text(json.dumps(result,indent=2)+'\n')
    if not passed or not result['source_unchanged']:raise ValueError('Strong house reproduction disagrees; inspect retained fingerprints')
    job.activity('Checking all camera moves against saved geometry')
    run(['-b',str(blend),'--python-exit-code','1','-P',str(ROOT/'tools/locations/audit_camera_coverage.py'),
         '--','--out',str(out/'camera-coverage.json')],'camera-audit')
    job.activity('Rendering selected-room native blocking and depth masks on CPU')
    native=out/'native'
    run(['-b',str(blend),'--python-exit-code','1','-P',str(ROOT/'tools/locations/verify_native_marks.py'),
         '--','--out',str(native)],'native-masks')
    validations={}
    for room in ('room_reading','room_study'):
        validation=validate_manifest(native/room);validations[room]=validation
        if not validation['passed']:raise ValueError('Native room passes failed: '+str(validation['errors']))
        for src,dest in [('blocking/0001.png',room+'_blocking.png'),('first.png',room+'_clean.png'),
                         ('preview.mp4',room+'_native_preview.mp4')]:
            shutil.copy2(native/room/src,out/dest)
    report={'passed':True,'location_id':location_id,'version':version,'job_id':job.id,
            'reproduction':result,'native':read_json(native/'native-marks.json'),'validation':validations,
            'camera':read_json(out/'camera-coverage.json'),'source_unchanged':digest(blend)==before}
    (out/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
    (ROOT/f'docs/locations/house-{version}-verification.json').write_text(json.dumps(report,indent=2)+'\n')
    job.say('Portable rebuild, all-camera geometry audit and selected-room native masks verified; previews are in 3D room renders.')


def approve_house_review(job, location_id, version):
    """Publish a reviewed set only when fresh visual, portable and actual geometry gates agree."""
    import shutil
    from tools.locations.versions import assert_unapproved,approve,digest,verify
    folder=_version(location_id,version);assert_unapproved(folder)
    if location_id!='house':raise ValueError('This approval workflow is for the reviewed modular house')
    blend=folder/f'{location_id}_{version}.blend';source_hash=digest(blend)
    visual=read_json(ROOT/f'docs/locations/house-{version}-approval-visual.json')
    proof=read_json(ROOT/f'docs/locations/house-{version}-verification.json')
    if (not visual or not proof or not visual.get('passed') or not proof.get('passed')
            or visual.get('source_blend_sha256')!=source_hash
            or proof['native']['source_blend_sha256']!=source_hash
            or not proof.get('source_unchanged') or not proof['reproduction']['passed']):
        raise ValueError('Fresh reviewed visual/native/portable evidence is missing or for another source')
    for artifact in visual['artifacts']:
        path=Path(artifact['path']).resolve()
        if not path.is_relative_to(root()/'_reviews'/location_id/version) or digest(path)!=artifact['sha256']:
            raise ValueError('Reviewed visual artifact changed')
    out=root()/'_reviews'/location_id/version/job.id;out.mkdir(parents=True,exist_ok=False)
    registry=root()/'_review_jobs';registry.mkdir(exist_ok=True)
    record={'id':job.id,'native':True,'title':job.title,'location_id':location_id,'version':version,
            'created':time.time(),'log_file':str(out/'blender.log')}
    (registry/(job.id+'.json')).write_text(json.dumps(record,indent=2)+'\n')
    job.activity('Checking reference, prop editability and reverse view on CPU')
    readiness=read_json(ROOT/f'docs/locations/house-{version}-readiness.json') if visual.get('reverse_review') else None
    if not readiness or readiness.get('source_blend_sha256')!=source_hash:
        locations3d._run_process(job,[str(Path.home()/'.local/bin/blender'),'-b',str(blend),'-t','4',
            '--python-exit-code','1','-P',str(ROOT/'tools/locations/check_house_readiness.py'),
            '--','--out',str(out/'readiness.json')],out/'blender.log')
        readiness=read_json(out/'readiness.json')
    if not readiness or not readiness.get('passed') or readiness['source_blend_sha256']!=source_hash:
        raise ValueError('House geometry readiness failed')
    (ROOT/f'docs/locations/house-{version}-readiness.json').write_text(json.dumps(readiness,indent=2)+'\n')
    if not visual.get('reverse_review'):
        job.say('Reference/prop checks finished; reverse preview is ready in 3D room renders. Set remains unapproved pending actual visual review.')
        return
    if digest(readiness['reverse']['file'])!=readiness['reverse']['sha256']:
        raise ValueError('Readiness reverse preview changed')
    if not (out/'blender.log').exists():
        (out/'blender.log').write_text('Reused checked source-bound readiness evidence; freezing reviewed version.\n')
    # Copy reviewed evidence into the still-unapproved tree, then freeze it once.
    evidence_folder=folder/'production_review';evidence_folder.mkdir(exist_ok=False)
    artifacts=[]
    for name,data in [('visual.json',visual),('verification.json',proof),('readiness.json',readiness)]:
        path=evidence_folder/name;path.write_text(json.dumps(data,indent=2)+'\n')
        artifacts.append({'path':str(path.relative_to(folder)),'sha256':digest(path)})
    for index,item in enumerate(visual['artifacts']):
        src=Path(item['path']);path=evidence_folder/(f'{index:02d}_'+src.name);shutil.copy2(src,path)
        artifacts.append({'path':str(path.relative_to(folder)),'sha256':digest(path)})
    evidence={'location_id':location_id,'version':version,'reviewer':visual['reviewer'],
              'checks':{key:True for key in ('packed_assets','reference_match','reverse_angle','walkthrough','prop_edit','clean_reload')},
              'artifacts':artifacts,'scope':'Reviewed three-room geometry, independent room rigs, selected native proxy masks and schema3 reproduction. No generated performance claim.'}
    evidence_path=out/'approval-evidence.json';evidence_path.write_text(json.dumps(evidence,indent=2)+'\n')
    approval=approve(folder.parent/'location.json',version,evidence_path)
    check=verify(folder)
    if not check['passed']:raise ValueError('Approved house failed immediate tree verification')
    result={'passed':True,'location_id':location_id,'version':version,'job_id':job.id,
            'approved_at':approval['approved_at'],'tree':check,'readiness':readiness,
            'scope':evidence['scope']}
    (out/'approval-result.json').write_text(json.dumps(result,indent=2)+'\n')
    (ROOT/f'docs/locations/house-{version}-approval.json').write_text(json.dumps(result,indent=2)+'\n')
    job.say('Reviewed house approved and frozen. It is now available in Film location/version choices and Director tools.')
