"""Prepare an isolated Film/Director multi-room test; never starts model inference."""
import copy
import json
from pathlib import Path

from studio import beatfilm,film_director,store

ROOT=Path(__file__).resolve().parents[2]


def main():
    state_path=ROOT/'.runtime/locations/house-film-demo.json'
    if state_path.exists():raise ValueError('Demo state exists; recover that exact project instead of making a duplicate')
    state={'phase':'creating_isolated_project'}
    def save():state_path.write_text(json.dumps(state,indent=2)+'\n')
    save()
    sid=store.create_series('3D multi-room Film verification',production_type='movie')['id'];state['sid']=sid;save()
    store.save_style(sid,{'aspect':'9:16','film_video':'wan','film_3d_device':'cpu','film_3d_resolution':'standard'})
    source=store.bible('3d_wide_dialogue_integration_demo')
    for cid in ('hakon','maryam'):
        store.save_character(sid,copy.deepcopy(source['characters'][cid]))
    eid=store.create_episode(sid,'Reading room to study')['id'];state['eid']=eid;save()
    film=beatfilm.normalize({'brief':'Two-room camera/plate continuity verification. Background rendering only.',
        'director_control':False,'scenes':[{'id':scene_id,'title':title,'cast':[{'id':'hakon'},{'id':'maryam'}],
            'beats':[{'id':bid,'text':title+' camera test','duration':3,'engine':'wan','cut':True}]}
            for scene_id,title,bid in [('SC1','Reading room','B1'),('SC2','Study at night','B2')]]})
    store.update_episode(sid,eid,lambda ep:ep.update(film=film))
    actions=[]
    for scene_id,room,light,bid in [('SC1','reading','day','B1'),('SC2','study','study_night','B2')]:
        marks=({'hakon':'mark.hakon.stand','maryam':'mark.maryam.stand'} if room=='reading'
               else {'hakon':'mark.study.hakon','maryam':'mark.study.maryam'})
        value=json.dumps({'location_id':'house','version':'v003','light':light,'marks':marks})
        summary=film_director.check(sid,eid,'set_scene_location3d',scene_id,'',value)
        film_director.apply(sid,eid,'set_scene_location3d',scene_id,'',value)
        camera=json.dumps({'name':f'cam.house.{room}.MASTER','preset':'locked'})
        film_director.check(sid,eid,'set_beat_camera',bid,'',camera)
        film_director.apply(sid,eid,'set_beat_camera',bid,'',camera)
        actions.append({'scene':scene_id,'camera':json.loads(camera),'light':light,'summary':summary})
    ep=store.get_episode(sid,eid)
    state.update(phase='prepared_needs_app_render',director_actions=actions,
                 film_context=film_director.context(ep,sid),url=f'http://127.0.0.1:8020/#/s/{sid}/e/{eid}/film/cast')
    save();print(json.dumps({'sid':sid,'eid':eid,'url':state['url']}))


if __name__=='__main__':main()
