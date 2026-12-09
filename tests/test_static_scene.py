"""Native holds may ignore library cameras, but never animated rendered content."""
from types import SimpleNamespace as NS

import pytest

from tools.locations.static_scene import require_static_scene


def block(**values):
    return NS(animation_data=None, **values)


def fixture():
    scene=block(objects=[],world=block(),node_tree=block())
    data=NS(materials=[],node_groups=[],images=[])
    return scene,data


def animation():
    return NS(action=object(),drivers=[],nla_tracks=[])


def test_unrelated_walkthrough_camera_does_not_invalidate_locked_native_hold():
    scene,data=fixture()
    camera=block(type='CAMERA');camera.animation_data=animation()
    scene.objects=[camera]
    require_static_scene(scene,data)


@pytest.mark.parametrize('target',['object','light_data','material_nodes','world_nodes','nla'])
def test_rendered_animation_cannot_be_held(target):
    scene,data=fixture()
    obj=block(type='MESH',data=block());scene.objects=[obj]
    if target=='object':obj.animation_data=animation()
    if target=='light_data':
        obj.type='LIGHT';obj.data.animation_data=animation()
    if target=='material_nodes':
        material=block(node_tree=block());material.node_tree.animation_data=animation();data.materials=[material]
    if target=='world_nodes':
        scene.world.node_tree=block();scene.world.node_tree.animation_data=animation()
    if target=='nla':obj.animation_data=NS(action=None,drivers=[],nla_tracks=[object()])
    with pytest.raises(ValueError,match='animated'):require_static_scene(scene,data)


def test_simulation_and_video_textures_cannot_be_held():
    scene,data=fixture();obj=block(type='MESH',data=block(),modifiers=[NS(type='CLOTH')]);scene.objects=[obj]
    with pytest.raises(ValueError,match='modifiers'):require_static_scene(scene,data)
    obj.modifiers=[];data.images=[NS(source='SEQUENCE')]
    with pytest.raises(ValueError,match='image textures'):require_static_scene(scene,data)
