"""Read-only actual Blender checks for inherited reference fit and complete prop-group editing."""
import argparse
import json
from pathlib import Path
import sys

import bpy
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Vector

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.locations.versions import digest,verify


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--out',type=Path,required=True)
    args=ap.parse_args(sys.argv[sys.argv.index('--')+1:]);source=Path(bpy.data.filepath);before=digest(source)
    reading=ROOT/'studio_data/locations/warm_reading_room/v003'
    if not verify(reading)['passed']:raise ValueError('Inherited approved reference changed')
    inherited=json.loads((reading/'build_spec.json').read_text())
    spec=json.loads((source.parent/'build_spec.json').read_text())
    if spec['reference_camera']!=inherited['reference_camera']:raise ValueError('House reference camera changed')
    scene=bpy.context.scene;scene.frame_set(1)
    scene.render.resolution_x,scene.render.resolution_y=inherited['reference_camera']['size']
    scene.render.resolution_percentage=100;cam=bpy.data.objects['REF_MATCH'];scene.camera=cam
    bpy.context.view_layer.update();landmarks=[]
    width,height=inherited['reference_camera']['size'];diagonal=(width*width+height*height)**.5
    for mark in inherited['landmarks']:
        p=world_to_camera_view(scene,cam,Vector(mark['world']))
        pixel=[p.x*width,(1-p.y)*height]
        error=sum((a-b)**2 for a,b in zip(pixel,mark['pixel']))**.5
        if p.z<=0 or error/diagonal>=.03:raise ValueError('Inherited reference fit failed')
        landmarks.append({'name':mark['name'],'pixel':pixel,'error_px':error})
    group=bpy.data.objects['study.chair'];members=spec['prop_groups']['study.chair']
    if set(c.name for c in group.children)!=set(members):raise ValueError('Incomplete chair group')
    original=group.location.copy();before_positions={c.name:c.matrix_world.translation.copy() for c in group.children}
    group.location.x+=.2;bpy.context.view_layer.update()
    errors={c.name:(c.matrix_world.translation-before_positions[c.name]-Vector((.2,0,0))).length for c in group.children}
    group.location=original;bpy.context.view_layer.update()
    if len(errors)!=8 or max(errors.values())>.00001:raise ValueError('Complete prop did not move as a unit')
    from tools.locations.build_location import configure,camera
    configure(scene);scene.cycles.device='CPU';scene.cycles.samples=4
    scene.render.threads_mode='FIXED';scene.render.threads=4
    scene.render.resolution_x,scene.render.resolution_y=384,216
    scene.camera=camera('cam.readiness.REVERSE',[7.4,.85,1.5],[1.3,.85,1.4],lens=20,sensor_fit='HORIZONTAL')
    reverse=args.out.parent/'reverse.png';scene.render.filepath=str(reverse)
    bpy.ops.render.render(write_still=True)
    if digest(source)!=before:raise ValueError('Readiness probe changed source')
    result={'passed':True,'source_blend_sha256':before,'source_unchanged':True,
            'reverse':{'file':str(reverse),'sha256':digest(reverse),'device':'CPU','visual_review_required':True},
            'reference':{'passed':True,'mean_error_px':sum(p['error_px'] for p in landmarks)/len(landmarks),
                         'landmarks':landmarks,'inherited_source_spec_sha256':digest(reading/'build_spec.json'),
                         'scope':'Actual saved house REF_MATCH projection of inherited reading-room landmarks; hall/study are invented.'},
            'prop_edit':{'passed':True,'group':'study.chair','members':members,'translation_m':[.2,0,0],
                         'maximum_child_translation_error_m':max(errors.values()),'source_saved':False}}
    args.out.write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':main()
