"""CPU native-pass verification of selected reading/study proxy geometry from a saved house."""
import argparse
import json
from pathlib import Path
import sys

import bpy

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.locations import build_location
from tools.locations.camera_solver import solve,timing
from tools.locations.prop_states import geometry_for_state
from tools.locations.versions import digest


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--out',type=Path,required=True)
    args=ap.parse_args(sys.argv[sys.argv.index('--')+1:]);out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    source=Path(bpy.data.filepath);source_hash=digest(source)
    spec=json.loads((source.parent/'build_spec.json').read_text())
    original_configure=build_location.configure
    def configure(scene):
        original_configure(scene);scene.cycles.device='CPU';scene.render.threads_mode='FIXED';scene.render.threads=4
    build_location.configure=configure
    from tools.locations import render_shot
    rows=[]
    for room in ('ROOM_READING','ROOM_STUDY'):
        cam=next(c for c in spec['cameras'] if c.get('room')==room and c['role']=='master')
        marks={m['actor']:name for name,m in spec['marks'].items() if m.get('room')==room}
        if len(marks)!=2:raise ValueError('Two independent marks required per room')
        request=dict(cam['grammar']);request['axis']=list(marks.values())
        rng=timing('wan',.25);image={'width':128,'height':224}
        camera=solve(geometry_for_state(spec),request,rng,image)
        folder=out/room.lower();folder.mkdir(exist_ok=False)
        shot={'shot_id':room,'location':{'id':spec['id'],'version':source.parent.name},
              'camera':camera,'light':'day','range':rng,'image':image,'marks':marks,
              'depth':{'near_m':.1,'far_m':15,'polarity':'near_white','calibrated':False},
              'occlusion':{'method':'blocking_depth_v1'}}
        (folder/'shot.json').write_text(json.dumps(shot,indent=2)+'\n')
        sys.argv=['render_shot.py','--','--shot',str(folder/'shot.json'),'--samples','4','--static-hold']
        render_shot.main()
        manifest=json.loads((folder/'manifest.json').read_text())
        furniture={o.pass_index for o in bpy.data.objects if o.type=='MESH'
                   and o.name not in bpy.data.collections['STANDINS'].objects}
        indices=manifest['actors']
        if len(set(indices.values()))!=2 or any(index in furniture for index in indices.values()):
            raise ValueError('Native actor index collides with other actor/furniture')
        active=[o.name for o in bpy.data.collections['STANDINS'].objects if not o.hide_render]
        expected=[bpy.data.objects[mark]['standin_prefix'] for mark in marks.values()]
        if not active or any(not any(name.startswith(prefix+'.') for prefix in expected) for name in active):
            raise ValueError('Wrong-room blocking geometry active')
        rows.append({'room':room,'passed':True,'marks':marks,'actor_indices':indices,
                     'active_proxy_parts':len(active),'axis':camera['axis'],'folder':str(folder)})
    result={'passed':True,'source_unchanged':digest(source)==source_hash,'source_blend_sha256':source_hash,
            'checks':rows,'scope':'Actual CPU production native passes on both room mark pairs; no generated actor/likeness claim.'}
    (out/'native-marks.json').write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':main()
