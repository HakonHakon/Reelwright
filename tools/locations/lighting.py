"""Apply the saved day/night rig in memory; never save over the frozen source."""


def apply_preset(name):
    import bpy
    from tools.locations.build_location import collection
    if name not in ('day', 'night'):
        raise ValueError('Unknown light preset')
    scene = bpy.context.scene
    for obj in collection('SET_LIGHTS').objects:
        obj.data.energy = obj[name + '_energy']
        if name + '_color' in obj:
            obj.data.color = obj[name + '_color']
    if name == 'night':
        scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value = .03
        window = bpy.data.materials.get('window')
        if window and window.use_nodes:
            shader = window.node_tree.nodes.get('Principled BSDF')
            shader.inputs['Emission Strength'].default_value = .03
            shader.inputs['Base Color'].default_value = (.02, .03, .07, 1)
            shader.inputs['Emission Color'].default_value = (.02, .03, .07, 1)
