"""Room reviews are visible without approving drafts or duplicating external renders."""
import json
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from studio import app as web, jobs, location_reviews as review, settings


@pytest.fixture
def reviews(tmp_path, monkeypatch):
    data=tmp_path/'data';base=data/'locations';folder=base/'house/v002';folder.mkdir(parents=True)
    (folder/'plan.json').write_text('{}')
    (base/'house/location.json').write_text(json.dumps({'name':'House'}))
    previews=folder/'previews/validation';previews.mkdir(parents=True)
    (previews/'room_study.png').write_bytes(b'preview fixture')
    runtime=tmp_path/'.runtime/locations';runtime.mkdir(parents=True)
    log=runtime/'review.log';log.write_text('Building room\nGPU headroom is still occupied outside ComfyUI; waiting\n')
    record={'id':'house-check','title':'House review','unit':'reelwright-location-house-check.service',
            'invocation_id':'correct','location_id':'house','version':'v002','log_file':str(log),'created':1}
    registry=base/'_review_jobs';registry.mkdir();(registry/'house-check.json').write_text(json.dumps(record))
    monkeypatch.setattr(settings,'DATA_ROOT',str(data));monkeypatch.setattr(review,'ROOT',tmp_path)
    monkeypatch.setattr(review.subprocess,'run',lambda *a,**kw:NS(stdout='ActiveState=active\nMainPID=123\nInvocationID=correct\nExecMainStatus=0\n'))
    return folder,record


def test_draft_results_logs_and_worker_are_visible_in_existing_activity(reviews,monkeypatch):
    monkeypatch.setattr(web.requests,'get',lambda *a,**kw: (_ for _ in ()).throw(web.requests.RequestException()))
    client=TestClient(web.app);data=client.get('/api/locations3d/reviews').json()
    room=data['rooms'][0]
    assert room['version']=='v002' and not room['approved']
    assert room['previews'][0]['file'].endswith('room_study.png')
    job=data['jobs'][0]
    assert job['external'] and job['status']=='running' and job['phase']=='Waiting for GPU space'
    activity=client.get('/api/jobs').json()
    assert activity[0]['id']=='house-check' and activity[0]['review_url']=='#/location-renders'
    response=client.get('/api/locations3d/reviews/jobs/house-check/log')
    assert response.status_code==200 and 'GPU headroom' in response.text
    # No production approval is granted just to make draft renders visible.
    from studio import locations3d
    assert locations3d.list_locations()==[]


def test_existing_live_worker_prevents_duplicate_app_render(reviews,monkeypatch):
    submitted=[];monkeypatch.setattr(web,'_submit',lambda *a,**k:submitted.append(k))
    response=TestClient(web.app).post('/api/locations3d/reviews/house/v002/render')
    assert response.status_code==409 and 'already' in response.json()['detail'] and not submitted


def test_new_reviews_use_normal_app_queue_after_worker_finishes(reviews,monkeypatch):
    folder,record=reviews
    state=Path(record['log_file']).with_suffix('.json');state.write_text(json.dumps({'status':'rendered_needs_visual_review'}))
    record['state_file']=str(state)
    (review.root()/'_review_jobs/house-check.json').write_text(json.dumps(record))
    monkeypatch.setattr(review.subprocess,'run',lambda *a,**kw:NS(stdout='ActiveState=inactive\nMainPID=0\nInvocationID=\nExecMainStatus=0\n'))
    submitted=[]
    def submit(kind,title,fn,**params):
        submitted.append((kind,fn,params));return {'id':'queued-review','status':'queued'}
    monkeypatch.setattr(web,'_submit',submit)
    response=TestClient(web.app).post('/api/locations3d/reviews/house/v002/render')
    assert response.status_code==200 and submitted==[('location_review',review.render_review,{'location_id':'house','version':'v002'})]


def test_missing_or_replaced_worker_is_not_reported_as_running(reviews,monkeypatch):
    _,record=reviews
    monkeypatch.setattr(review.subprocess,'run',lambda *a,**kw:NS(stdout='ActiveState=active\nMainPID=123\nInvocationID=replacement\n'))
    row=review.public_job(record)
    assert row['status']=='interrupted' and 'replaced' in row['error']
    monkeypatch.setattr(review.subprocess,'run',lambda *a,**kw:NS(stdout='ActiveState=inactive\nMainPID=0\nInvocationID=\n'))
    assert review.public_job(record)['status']=='interrupted'


def test_logs_and_preview_links_cannot_escape_workspace(reviews,tmp_path):
    _,record=reviews
    secret=tmp_path/'private.txt';secret.write_text('private')
    record['log_file']=str(secret)
    assert review.log_path(record) is None
    assert review._media(secret) is None
    with pytest.raises(ValueError):review.get_record('../private')


def test_queued_review_writes_outside_immutable_version(reviews,monkeypatch):
    folder,_=reviews
    (folder/'build_spec.json').write_text('{"id":"house"}')
    (folder/'house_v002.blend').write_bytes(b'fixture')
    source={p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()}
    called=[]
    def run(job,command,log):
        called.append(command)
        out=Path(command[-1]);(out/'report.json').write_text('{"source_unchanged":true}')
    monkeypatch.setattr(review.locations3d,'_run_process',run)
    job=jobs.Job('location_review','Review',None,{})
    review.render_review(job,'house','v002')
    assert '--out' in called[0]
    assert Path(called[0][-1]).is_relative_to(review.root()/'_reviews')
    assert {p.name:p.read_bytes() for p in folder.iterdir() if p.is_file()}==source
    assert review.get_record(job.id)['native']


def test_cpu_review_uses_direct_cpu_worker_not_gpu_waiter(reviews,monkeypatch):
    folder,_=reviews
    (folder/'build_spec.json').write_text('{"id":"house"}')
    (folder/'house_v002.blend').write_bytes(b'fixture')
    called=[]
    def run(job,command,log):
        called.append(command)
        out=Path(command[command.index('--out')+1]);(out/'report.json').write_text('{"source_unchanged":true,"render_device":"CPU"}')
    monkeypatch.setattr(review.locations3d,'_run_process',run)
    job=jobs.Job('location_review','CPU house review',None,{})
    review.render_review(job,'house','v002',device='cpu')
    assert called[0][-2:]==['--device','cpu']
    assert not any('blender_job.py' in arg for arg in called[0])
    assert 'CPU' in job.phase


def test_verification_uses_app_queue_and_rejects_duplicate_running_review(reviews,monkeypatch):
    client=TestClient(web.app)
    assert client.post('/api/locations3d/reviews/house/v002/verify').status_code==409
    monkeypatch.setattr(review,'validate_request',lambda *a:reviews[0])
    submitted=[]
    def submit(kind,title,fn,**params):
        submitted.append((kind,fn,params));return {'id':'verify-job','status':'queued'}
    monkeypatch.setattr(web,'_submit',submit)
    assert client.post('/api/locations3d/reviews/house/v002/verify').status_code==200
    assert submitted==[('location_review',review.verify_house_review,{'location_id':'house','version':'v002'})]
