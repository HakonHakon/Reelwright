"""Clone a checked 3D dialogue take for real Director/title/cut export, without inference."""
import copy
import json
from pathlib import Path

from studio import beatfilm,film_cut,film_director,store
from tools.locations.versions import digest

ROOT=Path(__file__).resolve().parents[2]


def main():
    state_path=ROOT/'.runtime/locations/dialogue-cut-demo.json'
    if state_path.exists():raise ValueError('Recover existing cut demo instead of making another')
    state={'phase':'preparing'}
    def save():state_path.write_text(json.dumps(state,indent=2)+'\n')
    save()
    source_sid='3d_wide_dialogue_integration_demo';source_eid='locked_dialogue_with_floor_contacts'
    source=store.get_episode(source_sid,source_eid);bible=store.bible(source_sid)
    sid=store.create_series('3D dialogue cut verification',production_type='movie')['id'];state['sid']=sid;save()
    store.save_style(sid,copy.deepcopy(bible['style']))
    for character in bible['characters'].values():store.save_character(sid,copy.deepcopy(character))
    for location in bible['locations'].values():store.save_location(sid,copy.deepcopy(location))
    eid=store.create_episode(sid,'Reviewed dialogue export')['id'];state['eid']=eid;save()
    film=beatfilm.normalize(copy.deepcopy(source['film']))
    for key in ('cut','output','running','director_queue'):film.pop(key,None)
    film['music']={};film['director_control']=False
    store.update_episode(sid,eid,lambda ep:ep.update(film=film))
    takes=[{'beat':b['id'],'file':b['clip']['file'],'sha256':digest(store.abs_media(b['clip']['file']))}
           for _,_,b in beatfilm.beats(film)]
    title=json.dumps({'id':'proof_title','text':'3D dialogue proof','start':0,'duration':.7,
                      'x':.5,'y':.09,'size':.04,'color':'#ffffff','box':True})
    summary=film_director.check(sid,eid,'add_title','','',title)
    film_director.apply(sid,eid,'add_title','','',title)
    queued=[]
    film_director.check(sid,eid,'cut_film','','','')
    film_director.apply(sid,eid,'cut_film','','','',submit_film=lambda step,**params:queued.append((step,params)))
    assert queued==[('cut',{})]
    state.update(phase='prepared_needs_app_export',takes=takes,title_summary=summary,
                 director_cut_action=queued,url=f'http://127.0.0.1:8020/#/s/{sid}/e/{eid}/film/cut',
                 scope='Reuse checked real dialogue; no new character/video generation; final edit cadence may resample source slots.')
    save();print(json.dumps({'sid':sid,'eid':eid,'url':state['url']}))


if __name__=='__main__':main()
