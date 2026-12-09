"""CPU-render the real native-pass renderer on a small foreground/rear-prop scene.

Uses only blocking proxies, no character/model generation. Additional object-index
witness passes independently identify which prop must cover the actor composite.
"""
import argparse
import json
from pathlib import Path
import sys

import bpy
from mathutils import Vector

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.locations import build_location, passes
from tools.locations.versions import digest


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--out',type=Path,required=True);ap.add_argument('--mode',choices=['static','moving','two_actor'],default='static')
    args=ap.parse_args(sys.argv[sys.argv.index('--')+1:]);out=args.out.resolve()
    if (out/'manifest.json').exists():raise ValueError('Proof exists; keep its evidence')
    out.mkdir(parents=True,exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for name in build_location.COLLECTIONS:build_location.collection(name)
    def box(name,pos,size,color,index,coll='SET_STRUCTURE'):
        bpy.ops.mesh.primitive_cube_add(size=1,location=pos);o=bpy.context.object;o.name=name;o.dimensions=size
        bpy.ops.object.transform_apply(location=False,rotation=False,scale=True)
        o.data.materials.append(build_location.material(name+'.material',color));o.pass_index=index
        build_location.move(o,coll);return o
    box('struct.floor',[0,0,-.1],[8,8,.2],(.6,.5,.3),1)
    box('struct.back',[0,2.5,1.5],[8,.2,3],(.4,.5,.6),2)
    box('struct.left',[-3,0,1.5],[.2,8,3],(.4,.5,.6),3)
    box('struct.right',[3,0,1.5],[.2,8,3],(.4,.5,.6),4)
    # The columns overlap different parts of the actor in screen space. Neither is named occ.*.
    box('prop.front',[-.12,-.6,.55],[.20,.25,1.1],(.05,.12,.65),20)
    box('prop.rear',[.12,.65,.55],[.20,.25,1.1],(.03,.6,.5),21)
    box('standin.actor.body',[0,0,.85],[.65,.25,1.7],(.7,.1,.03),100,'STANDINS')
    mark=bpy.data.objects.new('mark.actor',None);mark['actor']='actor';mark['eye_height_m']=1.5
    build_location.collection('ACTOR_MARKS').objects.link(mark)
    # Renderer requires its standard head lookup; a head proxy shares the actor index.
    box('standin.actor.head',[0,0,1.6],[.25,.25,.25],(.7,.1,.03),100,'STANDINS')
    if args.mode == 'two_actor':
        box('standin.foreground.body',[.50,-.8,.85],[.40,.25,1.7],(.15,.5,.1),101,'STANDINS')
        box('standin.foreground.head',[.50,-.8,1.65],[.25,.25,.25],(.15,.5,.1),101,'STANDINS')
        mark2=bpy.data.objects.new('mark.foreground',None);mark2.location=(.50,-.8,0)
        mark2['actor']='foreground';mark2['eye_height_m']=1.65
        build_location.collection('ACTOR_MARKS').objects.link(mark2)
    build_location.collection('STANDINS').hide_render=True
    light=bpy.data.lights.new('light.day','AREA');lamp=bpy.data.objects.new('light.day',light)
    build_location.collection('SET_LIGHTS').objects.link(lamp);lamp.location=(0,-2,3);light.energy=300;light.size=3
    lamp.rotation_euler=(Vector((0,0,1))-lamp.location).to_track_quat('-Z','Y').to_euler()
    lamp['day_energy']=300;lamp['night_energy']=30
    original_configure=build_location.configure
    def configure(scene):
        original_configure(scene);scene.cycles.device='CPU';scene.render.threads_mode='FIXED';scene.render.threads=4
    build_location.configure=configure
    configure(bpy.context.scene)
    scene=bpy.context.scene;scene['location_id']='occlusion_probe';scene['location_version']='v001'
    source=out/'source';source.mkdir(exist_ok=True)
    (source/'build_spec.json').write_text(json.dumps({'id':'occlusion_probe','landmarks':[]})+'\n')
    bpy.ops.wm.save_as_mainfile(filepath=str(source/'occlusion_probe_v001.blend'))
    before=digest(bpy.data.filepath)
    count = 49 if args.mode == 'moving' else 5
    frames=[{'frame':i,'time':(i-1)/16,'position':[(-.15+.3*(i-1)/(count-1)) if args.mode=='moving' else 0,-3,1.4],
             'target':[0,0,.85],'lens_mm':26} for i in range(1,count+1)]
    shot={'shot_id':'OCCLUSION_PROBE','location':{'id':'occlusion_probe','version':'v001'},
          'camera':{'name':'cam.proof','preset':'truck_right' if args.mode=='moving' else 'locked','sensor_fit':'VERTICAL','sensor_height_mm':24,
                    'lens_mm':26,'shift':[0,0],'subject':['mark.actor'],'frames':frames},
          'light':'day','range':{'first':1,'last':count,'fps':16,'model':'wan'},
          'image':{'width':128,'height':224},'marks':{'actor':'mark.actor'},
          'depth':{'near_m':.1,'far_m':15,'polarity':'near_white','calibrated':False},
          'occlusion':{'method':'blocking_depth_v1'}}
    if args.mode == 'two_actor':shot['marks']['foreground']='mark.foreground'
    (out/'shot.json').write_text(json.dumps(shot,indent=2)+'\n')
    original_passes=passes.configure
    def witnessed(folder,depth,actors):
        nodes=original_passes(folder,depth,actors);tree=scene.node_tree
        render=next(n for n in tree.nodes if n.bl_idname=='CompositorNodeRLayers')
        for label,index in [('front',20),('rear',21)]:
            mask=tree.nodes.new('CompositorNodeIDMask');mask.index=index;mask.use_antialiasing=False
            tree.links.new(render.outputs['IndexOB'],mask.inputs[0])
            node=tree.nodes.new('CompositorNodeOutputFile');path=folder/('witness_'+label);path.mkdir(exist_ok=True)
            node.base_path=str(path);node.file_slots[0].path='';node.format.file_format='PNG'
            node.format.color_mode='BW';node.format.color_depth='8';node.save_as_render=False
            tree.links.new(mask.outputs[0],node.inputs[0]);nodes['witness_'+label]=node
        return nodes
    passes.configure=witnessed
    from tools.locations import render_shot
    # The production renderer records the actual device used, including this explicit CPU proof.
    sys.argv=['render_shot.py','--','--shot',str(out/'shot.json'),'--samples','4']
    if args.mode != 'moving':sys.argv.append('--static-hold')
    render_shot.main()
    if before!=digest(source/'occlusion_probe_v001.blend'):raise ValueError('Probe modified saved source')


if __name__=='__main__':main()
