"""Prepare a modular house spec for the shared saved-generator location builder.

The approved reading-room build spec is reused read-only. Geometry, camera tracks,
plan and asset paths are frozen by build_location.py in the new house version.
"""
import argparse
import copy
import json
import math
from pathlib import Path

from tools.locations import room_kit
from tools.locations.camera_kit import create_kit
from tools.locations.versions import assert_unapproved, verify

ROOT = Path(__file__).resolve().parents[2]


def prepare(root=ROOT, version='v002'):
    locations = root / 'studio_data/locations'
    source = locations / 'warm_reading_room/v003'
    if not verify(source)['passed']:
        raise ValueError('Approved reading room changed')
    reading = json.loads((source / 'build_spec.json').read_text())
    out = locations / 'house' / version
    assert_unapproved(out)
    if out.exists():
        raise ValueError('House draft exists; inspect it or choose a new version')
    spec = copy.deepcopy(reading)
    spec.update(id='house', name='Reading room, hall and study', origin='ORIGIN_house_floor',
                versions={version: {'blend': f'{version}/house_{version}.blend', 'approved': False}},
                source_status='Approved reading room reused; hall and study are invented geometry',
                playable_bounds={'min': [-2.2, -4.7, 0], 'max': [9.1, 3.1, 2.85]},
                cameras=[], walkthroughs=[], prop_states={}, landmarks=[], kit_sources={},
                evidence={'visible': ['Reading room from approved warm_reading_room/v003'],
                          'inferred': [], 'invented': ['Hall, study, connecting door frames and study furniture']})
    for mat in spec.get('material_textures', {}).values():
        for key in ('diffuse', 'normal', 'roughness'):
            if mat.get(key):
                mat[key] = str((source / mat[key]).resolve())
    if spec.get('source_image'):
        spec['source_image'] = str((source / spec['source_image']).resolve())
    spec['objects'] = [o for o in spec['objects'] if not o['name'].startswith('hall.')]
    # Keep standard collection membership for render passes and add separate room collections.
    for o in spec['objects']:
        o['room'] = 'ROOM_READING'
    objects = spec['objects']

    def box(name, center, size, mat='cream', room='ROOM_HALL', solid=True):
        objects.append({'name': name, 'center': center, 'size': size, 'material': mat,
                        'collection': 'SET_STRUCTURE', 'room': room, 'solid': solid})

    # Connected floor starts at the reading-room wall's outer face, x=2.2.
    for room, x0, x1, y0, y1 in [('hall', 2.2, 5.2, .35, 1.35), ('study', 5.2, 9., -1.5, 3.)]:
        coll = 'ROOM_' + room.upper(); x, y = (x0+x1)/2, (y0+y1)/2
        box(room+'.floor', [x,y,-.08], [x1-x0,y1-y0,.16], 'floorwood',coll)
        box(room+'.ceiling', [x,y,2.93], [x1-x0,y1-y0,.16], room=coll)
        for name, yy in [('south',y0-.1),('north',y1+.1)]:
            box(room+'.wall.'+name,[x,yy,1.425],[x1-x0,.2,2.85],room=coll)
    # Door A at the EXISTING wall centre (2.1), with matching 0.8 m opening.
    # Reading-side jambs are already present; add hall-side jambs and a header trim.
    for yy in (.45,1.25):
        box(f'hall.doorA.jamb.{yy}',[2.23,yy,1.05],[.06,.045,2.1],'darkwood')
    box('hall.doorA.header',[2.23,.85,2.12],[.06,.89,.06],'darkwood')
    # Full-thickness study door wall, header, and trim on both faces.
    for name, y0, y1 in [('lower',-1.5,.45),('upper',1.25,3.)]:
        box('study.doorB.wall.'+name,[5.2,(y0+y1)/2,1.425],[.2,y1-y0,2.85],room='ROOM_STUDY')
    box('study.doorB.header',[5.2,.85,2.475],[.2,.8,.75],room='ROOM_STUDY')
    for x in (5.07,5.33):
        for yy in (.45,1.25):
            box(f'study.doorB.jamb.{x}.{yy}',[x,yy,1.05],[.06,.045,2.1],'darkwood','ROOM_STUDY')
        box(f'study.doorB.trim.{x}',[x,.85,2.12],[.06,.89,.06],'darkwood','ROOM_STUDY')
    # Real window opening in the far wall, with a luminous exterior beyond it.
    for name, y0,y1 in [('lower',-1.5,.3),('upper',1.7,3.)]:
        box('study.far.'+name,[9.1,(y0+y1)/2,1.425],[.2,y1-y0,2.85],room='ROOM_STUDY')
    for name,z0,z1 in [('sill',0,.9),('header',2.3,2.85)]:
        box('study.far.'+name,[9.1,1.,(z0+z1)/2],[.2,1.4,z1-z0],room='ROOM_STUDY')
    box('study.window.pane',[9.18,1.,1.6],[.02,1.4,1.4],'window','ROOM_STUDY',False)
    for yy in (.3,1.,1.7):
        box(f'study.window.frame.v{yy}',[8.98,yy,1.6],[.06,.05,1.5],'frame','ROOM_STUDY')
    for zz in (.9,2.3):
        box(f'study.window.frame.h{zz}',[8.98,1.,zz],[.06,1.5,.05],'frame','ROOM_STUDY')
    # Move furniture outside the doorway corridor; preserve each kit part's rotation.
    spec['prop_groups'] = {k:v for k,v in spec.get('prop_groups',{}).items()
                           if all(any(o['name']==n for o in objects) for n in v)}
    for asset,prefix,origin,rot in [('side_table','study.table',[7.7,1.9,0],0),
                                   ('armchair','study.chair',[7.,1.8,0],90),
                                   ('bookcase','study.bookcase',[7.2,-1.2,0],90)]:
        parts=room_kit.instantiate(room_kit.definitions()[asset],prefix,origin,rotation_z_deg=rot)
        for o in parts:o['room']='ROOM_STUDY'
        objects.extend(parts);spec['prop_groups'][prefix]=[o['name'] for o in parts]
    spec['targets']['study.table']={'position':[7.7,1.9,.63],'object':'study.table.top'}
    # Named room lights remain in SET_LIGHTS so the production day/night adapter works.
    for light in spec['lights']:light['room']='ROOM_READING'
    for name,pos,target,power,size,room in [
        ('light.hall',[3.7,.85,2.4],[3.7,.85,0],120,1,'ROOM_HALL'),
        ('light.study.window',[8.6,1.,2.2],[7.,1.,.8],500,1.5,'ROOM_STUDY'),
        ('light.study.fill',[6.5,.5,2.5],[7.5,1.,1.],150,2.5,'ROOM_STUDY')]:
        spec['lights'].append(dict(name=name,position=pos,target=target,energy=power,size=size,room=room))
    for mark in spec['marks'].values():
        mark['room'] = 'ROOM_READING'
    spec['marks'].update({
        'mark.study.hakon': {'actor':'hakon','room':'ROOM_STUDY','position':[6.6,.65,0],
                              'eye_height_m':1.65,'facing_deg':90},
        'mark.study.maryam': {'actor':'maryam','room':'ROOM_STUDY','position':[7.7,.8,0],
                               'eye_height_m':1.57,'facing_deg':270}})
    spec['cameras']=create_kit(spec,'house.reading')
    for cam in spec['cameras']:cam['room']='ROOM_READING'
    study = copy.deepcopy(spec)
    study['marks'] = {k:v for k,v in spec['marks'].items() if v['room']=='ROOM_STUDY'}
    study['targets'] = {'study.table':spec['targets']['study.table']}
    study_cameras = create_kit(study,'house.study',master_lens_mm=14,insert_lens_mm=120)
    for cam in study_cameras:cam['room']='ROOM_STUDY'
    spec['cameras'].extend(study_cameras)
    spec['room_light_presets'] = {
        room.lower().removeprefix('room_')+'_night':
            {other:('night' if other==room else 'day') for other in ('ROOM_READING','ROOM_HALL','ROOM_STUDY')}
        for room in ('ROOM_READING','ROOM_HALL','ROOM_STUDY')}
    spec['light_presets'] = ['day','night',*spec['room_light_presets']]

    # Constant-speed path with a fixed noncoincident eye-level look direction at the end.
    path=[[0,-1.5,1.5],[1.2,.85,1.5],[3.7,.85,1.5],[6.5,.85,1.5],[7.5,.85,1.5]]
    lengths=[math.dist(a,b) for a,b in zip(path,path[1:])];total=sum(lengths);frames=[]
    for i in range(180):
        distance=i/179*total;k=0
        while k<len(lengths)-1 and distance>lengths[k]:distance-=lengths[k];k+=1
        t=distance/lengths[k];a,b=path[k:k+2]
        pos=[a[j]+(b[j]-a[j])*t for j in range(3)]
        direction=[(b[j]-a[j])/lengths[k] for j in range(3)]
        frames.append({'frame':i+1,'position':pos,'target':[pos[j]+direction[j] for j in range(3)],'lens_mm':20})
    spec['walkthroughs']=[{'name':'cam.house.WALKTHROUGH','sensor_fit':'HORIZONTAL',
                           'sensor_height_mm':24,'sensor_width_mm':36,'fps':30,'frames':frames}]
    spec['house_plan']={'schema_version':1,'id':'house','version':version,
        'rooms':[{'id':name,'collection':'ROOM_'+name.upper(),'bounds':{'min':low,'max':high}}
                 for name,low,high in [('reading',[-2.2,-4.7,0],[2.2,3.1,2.85]),
                                       ('hall',[2.2,.35,0],[5.2,1.35,2.85]),
                                       ('study',[5.2,-1.5,0],[9.,3.,2.85])]],
        'doors':[{'id':name,'between':rooms,'position':[x,.85,0],'width':.8,'height':2.1,
                  'wall_thickness':.2,'both_sides_modelled':True}
                 for name,rooms,x in [('doorA',['reading','hall'],2.1),('doorB',['hall','study'],5.2)]],
        'connections':[['reading','hall','doorA'],['hall','study','doorB']],
        'walkthrough':{'camera':'cam.house.WALKTHROUGH','frames':180,'fps':30,'passes_through':['doorA','doorB']},
        'per_room_lights':{room:[l['name'] for l in spec['lights'] if l['room']==room]
                           for room in ('ROOM_READING','ROOM_HALL','ROOM_STUDY')},
        'light_presets':['day','night']}
    folder=locations/'house';folder.mkdir(exist_ok=True)
    existing=json.loads((folder/'location.json').read_text()) if (folder/'location.json').exists() else {}
    spec['versions']={**existing.get('versions',{}),**spec['versions']}
    spec['review_notes']={**existing.get('review_notes',{}),version:'Multi-room draft with reading/study marks and cameras; visual/lighting review pending.'}
    (folder/'location.json').write_text(json.dumps(spec,indent=2)+'\n')
    out.mkdir()
    (out/'plan.json').write_text(json.dumps(spec['house_plan'],indent=2)+'\n')
    return folder/'location.json'


def main():
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--version',default='v002');args=ap.parse_args()
    print(prepare(version=args.version))


if __name__=='__main__':main()
