"""Check a saved house's portable rebuild and render its walkthrough for subsequent visual review."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import traceback

from tools.locations.blender_job import ROOT, run_blender
from tools.locations.versions import digest


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--version',default='v002');args=ap.parse_args()
    version=ROOT/'studio_data/locations/house'/args.version
    work=ROOT/'.runtime/locations'/('house_'+args.version+'_portable')
    if work.exists():raise RuntimeError('Check exists; inspect exact job before recovery')
    work.mkdir();state={'version':args.version,'status':'source'}
    def save(): (work/'state.json').write_text(json.dumps(state,indent=2)+'\n')
    save()
    def geometry_only(arguments):
        # Fingerprinting/building never renders or allocates the OptiX renderer.
        subprocess.run([str(Path.home()/'.local/bin/blender'), *arguments],check=True)
    try:
        source=version/('house_'+args.version+'.blend');source_hash=digest(source)
        script=ROOT/'tools/locations/house_fingerprint.py'
        def fp(blend,label):
            out=work/(label+'.json')
            geometry_only(['-b',str(blend),'--python-exit-code','1','-P',str(script),'--','--out',str(out)])
            return json.loads(out.read_text())
        fingerprints={'source':fp(source,'source')}
        state['status']='portable';save()
        portable=work/'portable';portable.mkdir();shutil.copy2(source,portable/source.name)
        shutil.copy2(version/'build_spec.json',portable/'build_spec.json')
        fingerprints['portable']=fp(portable/source.name,'portable')
        state['status']='rebuild';save()
        rebuilt=work/'rebuilt'
        geometry_only(['-b','--python-exit-code','1','-P',str(version/'build.py'),'--','--spec',
                     str(version/'build_spec.json'),'--version',args.version,'--out',str(rebuilt),'--no-previews'])
        fingerprints['rebuilt']=fp(rebuilt/source.name,'rebuilt')
        passed=(not any(f['unpacked_images'] for f in fingerprints.values()) and
                len({f['scene_sha256'] for f in fingerprints.values()})==1 and
                len({f['walkthrough_sha256'] for f in fingerprints.values()})==1 and
                all(f['room_lights']==fingerprints['source']['room_lights'] for f in fingerprints.values()))
        result={'passed':passed,'location_id':'house','version':args.version,'fingerprints':fingerprints,
                'source_unchanged':digest(source)==source_hash,
                'method':'Fresh loads of saved source, blend-only assets (JSON track sidecar only), and saved-generator rebuild; geometry plus every evaluated native camera pose and room-light presets.'}
        (work/'result.json').write_text(json.dumps(result,indent=2)+'\n')
        (ROOT/'docs/locations/house-reproducibility.json').write_text(json.dumps(result,indent=2)+'\n')
        if not passed or not result['source_unchanged']:raise RuntimeError('House reproduction differs')
        state['status']='rendering_walkthrough';save()
        run_blender(['-b',str(source),'--python-exit-code','1','-P',str(ROOT/'tools/locations/validate_house.py')])
        state['status']='rendered_needs_visual_review';save()
    except BaseException as exc:
        state.update(status='failed',error=str(exc),traceback=traceback.format_exc());save();raise


if __name__=='__main__':main()
