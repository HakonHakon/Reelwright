"""Probe locked-shot eligibility on an actual Blender set, without rendering or saving it."""
import argparse
import json
from pathlib import Path
import sys

import bpy

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT))
from tools.locations.static_scene import require_static_scene
from tools.locations.versions import digest


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--out',type=Path,required=True)
    args=ap.parse_args(sys.argv[sys.argv.index('--')+1:])
    source=Path(bpy.data.filepath);before=digest(source)
    require_static_scene(bpy.context.scene,bpy.data)
    cameras=[o.name for o in bpy.context.scene.objects if o.type=='CAMERA' and o.animation_data]
    if not cameras:raise ValueError('Probe requires an animated library camera')
    light=next(o for o in bpy.context.scene.objects if o.type=='LIGHT')
    light.data.keyframe_insert('energy',frame=1)
    rejected=False
    try:require_static_scene(bpy.context.scene,bpy.data)
    except ValueError:rejected=True
    if not rejected:raise ValueError('Animated light was incorrectly accepted')
    result={'passed':True,'source':str(source),'source_sha256':before,
            'source_unchanged':digest(source)==before,'unused_camera_animation_accepted':cameras,
            'animated_light_rejected':light.name,'method':'Fresh Blender load; actual animation data; no render or file save'}
    args.out.write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':main()
