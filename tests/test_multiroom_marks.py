"""The same actor can occupy different saved rooms without inheriting the wrong blocking/axis."""
from types import SimpleNamespace as NS

import pytest

from studio.locations3d import assigned_axis
from tools.locations.blocking_geometry import activate


def spec():
    return {'marks':{'reading.a':{'actor':'a','room':'reading'},'reading.b':{'actor':'b','room':'reading'},
                     'study.a':{'actor':'a','room':'study'},'study.b':{'actor':'b','room':'study'}}}


def test_axis_follows_assigned_room_and_does_not_flip_with_cast_order():
    assert assigned_axis(spec(),{'b':'study.b','a':'study.a'})==['study.a','study.b']
    assert assigned_axis(spec(),{'a':'study.a','b':'study.b'})==['study.a','study.b']
    assert assigned_axis(spec(),{'a':'study.a'})==['study.a','study.b']
    assert assigned_axis(spec(),{'a':'reading.a'})==['reading.a','reading.b']


def test_selected_mark_activates_its_own_proxy_and_hides_other_room():
    objects={'reading.a':{'actor':'a','standin_prefix':'standin.reading.a'},
             'study.a':{'actor':'a','standin_prefix':'standin.study.a'}}
    proxies=[NS(name=f'standin.{room}.a.{part}',pass_index=index,hide_render=False)
             for room,index in [('reading',100),('study',102)] for part in ['head','body']]
    objects.update({p.name:p for p in proxies})
    assert activate({'a':'study.a'},objects,proxies)=={'a':102}
    assert all(p.hide_render == p.name.startswith('standin.reading.') for p in proxies)
    assert activate({'a':'reading.a'},objects,proxies)=={'a':100}
    assert all(p.hide_render == p.name.startswith('standin.study.') for p in proxies)


def test_existing_approved_actor_prefix_remains_supported():
    head=NS(name='standin.a.head',pass_index=100,hide_render=True)
    assert activate({'cast':'old.mark'},{'old.mark':{'actor':'a'},head.name:head},[head])=={'cast':100}
    assert not head.hide_render


def test_missing_or_shared_mark_proxy_fails_instead_of_silent_wrong_room():
    with pytest.raises(ValueError,match='no blocking'):
        activate({'a':'study.a'},{'study.a':{'actor':'a','standin_prefix':'missing'}},[])
    shared={'a':{'actor':'a'},'b':{'actor':'a'},'standin.a.head':NS(pass_index=100)}
    with pytest.raises(ValueError,match='share'):
        activate({'first':'a','second':'b'},shared,[])


def test_scene_binding_and_lighting_edit_preserve_assigned_room_axis(monkeypatch):
    from studio import locations3d
    saved=spec();saved.update(objects=[],light_presets=['day','night'])
    monkeypatch.setattr(locations3d,'load_version',lambda *a:{'spec':saved,'name':'House'})
    scene={'cast':[{'id':'b'},{'id':'a'}],'beats':[],'plate':{}}
    locations3d.bind_scene(scene,'house','v003',marks={'a':'study.a','b':'study.b'})
    assert scene['set3d']['axis']==['study.a','study.b']
    locations3d.bind_scene(scene,'house','v003',light='night')
    assert scene['set3d']['axis']==['study.a','study.b']
    assert scene['set3d']['marks']=={'a':'study.a','b':'study.b'}


def test_proxy_index_cannot_collide_with_furniture():
    head=NS(name='standin.a.head',pass_index=100,hide_render=True)
    body=NS(name='standin.a.body',pass_index=100,hide_render=True)
    chair=NS(name='study.chair.arm',pass_index=100)
    objects={'mark.a':{'actor':'a'},head.name:head,body.name:body,chair.name:chair}
    index=activate({'a':'mark.a'},objects,[head,body])['a']
    assert index>=10000 and body.pass_index==head.pass_index==index
    assert chair.pass_index==100
