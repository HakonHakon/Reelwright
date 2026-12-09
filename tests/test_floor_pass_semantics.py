from types import SimpleNamespace as NS
from tools.locations.pass_semantics import floor_indices


def test_all_room_floors_share_floor_mask_without_changing_furniture_or_lights():
    names=['struct.floor','study.floor','hall.floor','study.chair','floor.light']
    objects=[NS(type='LIGHT' if n=='floor.light' else 'MESH',name=n,pass_index=17) for n in names]
    assert floor_indices(objects)==names[:3]
    assert [o.pass_index for o in objects]==[1,1,1,17,17]
