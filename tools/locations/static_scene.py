"""Check whether native-frame holding can preserve a rendered scene.

The shot renderer creates its own checked camera; animation on library cameras
has no effect. Geometry, light data, materials, worlds and compositor animation do.
"""


def _animated(block):
    animation = getattr(block, 'animation_data', None)
    return bool(animation and (animation.action or animation.drivers or animation.nla_tracks))


def require_static_scene(scene, data):
    """Fail closed for animation/simulation that could change the held render."""
    blocks = [scene, getattr(scene, 'world', None), getattr(scene, 'node_tree', None)]
    for obj in scene.objects:
        if obj.type == 'CAMERA':
            continue  # Replaced by the evaluated native shot track, checked separately.
        blocks.extend([obj, getattr(obj, 'data', None)])
        if getattr(obj, 'rigid_body', None) or getattr(obj, 'particle_systems', None):
            raise ValueError('Static hold cannot freeze simulated scenery')
        for modifier in getattr(obj, 'modifiers', []):
            if modifier.type in {'CLOTH', 'FLUID', 'SOFT_BODY', 'DYNAMIC_PAINT', 'OCEAN', 'NODES'}:
                raise ValueError('Static hold cannot freeze time-dependent modifiers')
        keys = getattr(getattr(obj, 'data', None), 'shape_keys', None)
        if keys: blocks.append(keys)
    blocks.extend(data.materials)
    blocks.extend(data.node_groups)
    for block in list(blocks):
        if block is not None and getattr(block, 'node_tree', None) is not None:
            blocks.append(block.node_tree)
    if any(_animated(block) for block in blocks if block is not None):
        raise ValueError('Static hold cannot freeze animated scenery, lights or materials')
    for image in data.images:
        if image.source in {'MOVIE', 'SEQUENCE'}:
            raise ValueError('Static hold cannot freeze time-dependent image textures')
