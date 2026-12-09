"""House preparation must reuse frozen inputs and preserve walk-through doorway clearance."""
import json
import math

import pytest

from tools.locations import prepare_house
from tools.locations.versions import tree_files


@pytest.fixture
def approved_reading(tmp_path, monkeypatch):
    folder=tmp_path/'studio_data/locations/warm_reading_room/v003';folder.mkdir(parents=True)
    spec={'id':'warm_reading_room','objects':[], 'lights':[], 'targets':{}, 'marks':{}, 'cameras':[]}
    (folder/'build_spec.json').write_text(json.dumps(spec))
    (folder/'approval.json').write_text(json.dumps({'approved_at':'fixture','files':tree_files(folder)}))
    # Camera kit solving is independently covered; these tests cover spec reuse and walkthroughs.
    monkeypatch.setattr(prepare_house,'create_kit',lambda *a, **kw: [])
    # Mutable root metadata must never be used as the approved geometry source.
    (folder.parent/'location.json').write_text('{"objects": [{"name": "unapproved.fake"}]}')
    return tmp_path,folder


def test_house_uses_frozen_source_and_walks_both_door_openings(approved_reading):
    root,source=approved_reading
    before={f.name:f.read_bytes() for f in source.iterdir()}
    path=prepare_house.prepare(root,'v002');spec=json.loads(path.read_text())
    assert not any(o['name']=='unapproved.fake' for o in spec['objects'])
    assert {f.name:f.read_bytes() for f in source.iterdir()}==before
    track=spec['walkthroughs'][0]['frames']
    assert all(math.dist(f['position'],f['target'])>.9 for f in track)
    assert all(abs(f['position'][2]-f['target'][2])<1e-8 for f in track)
    assert all(math.dist(a['position'],b['position'])<.06 for a,b in zip(track,track[1:]))
    for door in spec['house_plan']['doors']:
        x,y,_=door['position']
        near=min(track,key=lambda f:abs(f['position'][0]-x))
        assert abs(near['position'][1]-y)<door['width']/2-.1
    chair=[o for o in spec['objects'] if o['name'].startswith('study.chair.')]
    assert chair and all(o['rotation_z_deg']==90 for o in chair)
    assert all(o['room']=='ROOM_STUDY' for o in chair)
    # The bright pane lies in a real opening, not behind a full solid wall.
    window=[9.1,1.,1.6]
    from tools.locations.camera_solver import segment_box
    assert not any(segment_box(window,window,o) for o in spec['objects']
                   if o['name'].startswith('study.far.'))


def test_house_refuses_changed_approved_source(approved_reading):
    root,source=approved_reading
    (source/'build_spec.json').write_text('{}')
    with pytest.raises(ValueError,match='changed'):
        prepare_house.prepare(root)


def test_gpu_wait_preserves_other_services_until_headroom_is_available(monkeypatch):
    from tools.locations import blender_job as job
    clock=[0.];stats=[0];requests=[]
    monkeypatch.setattr(job.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(job.time,'sleep',lambda seconds:clock.__setitem__(0,clock[0]+seconds))
    class Reply:
        def __init__(self,data):self.data=data
        def json(self):return self.data
        def raise_for_status(self):pass
    def get(url,**kwargs):
        if url.endswith('/queue'):return Reply({'queue_running':[],'queue_pending':[]})
        stats[0]+=1
        return Reply({'devices':[{'vram_free':(2 if stats[0]<=60 else 8)*1024**3}]})
    def post(url,**kwargs):
        requests.append(url);return Reply({})
    monkeypatch.setattr(job.requests,'get',get);monkeypatch.setattr(job.requests,'post',post)
    job.prepare_gpu(timeout=100)
    assert stats[0]==61 and clock[0]>=45
    assert requests and all(u.endswith('/free') for u in requests)
