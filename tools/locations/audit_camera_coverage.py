"""Audit every camera-kit/move combination against actual saved Blender geometry.

No rendering, models or writes to the saved set. This verifies native poses, subject
projection, axis side and ray clearance; foreground compositing remains a separate gate.
"""
import argparse
import json
from pathlib import Path
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector
from mathutils.bvhtree import BVHTree

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.locations.build_location import camera
from tools.locations.camera_solver import solve, timing, PRESETS, axis_side
from tools.locations.prop_states import geometry_for_state
from tools.locations.versions import digest


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--out',type=Path,required=True)
    args=ap.parse_args(sys.argv[sys.argv.index('--')+1:])
    source=Path(bpy.data.filepath);before=digest(source)
    spec=json.loads((source.parent/'build_spec.json').read_text());scene=bpy.context.scene
    scene.render.resolution_x,scene.render.resolution_y=432,768
    scene.render.resolution_percentage=100
    bpy.context.view_layer.update()
    deps=bpy.context.evaluated_depsgraph_get()
    geometry=[(o,BVHTree.FromObject(o,deps)) for o in scene.objects
              if o.type=='MESH' and o.get('solid') and not o.hide_render
              and not any(c.name=='STANDINS' for c in o.users_collection)]
    probe=camera('audit.probe',[0,0,1],[0,1,1]);scene.camera=probe
    rows=[]
    for kit in spec['cameras']:
        for move in PRESETS:
            request={**kit['grammar'],'preset':move}
            try:
                solved=solve(geometry_for_state(spec),request,timing('wan',3),{'width':432,'height':768})
            except ValueError as exc:
                rows.append({'camera':kit['name'],'move':move,'accepted':False,'frames':0,
                             'passed':True,'reason':str(exc)})
                continue
            probe.data.sensor_fit=solved['sensor_fit'];probe.data.sensor_height=solved['sensor_height_mm']
            probe.data.shift_x,probe.data.shift_y=solved.get('shift',[0,0])
            failures=[];projections=[]
            a,b=(spec['marks'][n]['position'] for n in solved['axis'])
            for frame in solved['frames']:
                pos=Vector(frame['position']);probe.location=pos
                probe.rotation_euler=(Vector(frame['target'])-pos).to_track_quat('-Z','Y').to_euler()
                probe.data.lens=frame['lens_mm'];bpy.context.view_layer.update()
                side=axis_side(pos,a,b)
                if side>=-.01:failures.append({'frame':frame['frame'],'error':'axis'})
                for subject in solved['subject']:
                    if subject in spec['marks']:
                        m=spec['marks'][subject];eye=Vector(m['position'])+Vector((0,0,m['eye_height_m']))
                        ignored=None
                    else:
                        m=spec['targets'][subject];eye=Vector(m['position']);ignored=m.get('object')
                    p=world_to_camera_view(scene,probe,eye)
                    projections.append([p.x,p.y,p.z])
                    if p.z<=0 or not 0<=p.x<=1 or not 0<=p.y<=1:
                        failures.append({'frame':frame['frame'],'error':'subject outside camera','subject':subject})
                    for obj,tree in geometry:
                        if obj.name==ignored:continue
                        inv=obj.matrix_world.inverted();start=inv@pos;end=inv@eye;delta=end-start
                        if delta.length<1e-8:continue
                        hit=tree.ray_cast(start,delta.normalized(),delta.length-.002)
                        if hit[0] is not None:
                            failures.append({'frame':frame['frame'],'error':'actual mesh blocks face/target',
                                             'object':obj.name,'subject':subject})
                # Independent point clearance against actual evaluated object bounds.
                for obj,_ in geometry:
                    local=obj.matrix_world.inverted()@pos
                    bounds=list(zip(*obj.bound_box))
                    if all(min(bounds[i])-.10<=local[i]<=max(bounds[i])+.10 for i in range(3)):
                        failures.append({'frame':frame['frame'],'error':'actual bounds clearance','object':obj.name})
            rows.append({'camera':kit['name'],'move':move,'frames':len(solved['frames']),
                         'accepted':True,'passed':not failures,'failures':failures,
                         'subject_projection_bounds':{'min':[min(p[i] for p in projections) for i in range(3)],
                                                      'max':[max(p[i] for p in projections) for i in range(3)]}})
    result={'location':spec['id'],'version':source.parent.name,'source_blend_sha256':before,
            'source_unchanged':digest(source)==before,'passed':all(r['passed'] for r in rows),
            'combinations':len(rows),'native_frames_evaluated':sum(r['frames'] for r in rows),
            'method':'Actual Blender projections and evaluated-mesh BVH raycasts for each native pose; no rendering or inference',
            'not_covered':['foreground actor/prop layering','generated actor likeness and performance','path margins between native frames'],
            'results':rows}
    args.out.write_text(json.dumps(result,indent=2)+'\n')
    if not result['passed']:raise RuntimeError('Camera coverage failures; inspect report')


if __name__=='__main__':main()
