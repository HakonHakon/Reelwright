"""Apply saved global or room-specific day/night rigs in memory, never saving the source."""
import json
from pathlib import Path


def modes(spec, name):
    if name in ('day','night'):
        return {'*':name}
    mapping=spec.get('room_light_presets',{}).get(name)
    rooms={light.get('room') for light in spec.get('lights',[]) if light.get('room')}
    if not isinstance(mapping,dict) or not mapping or set(mapping)-rooms or any(v not in ('day','night') for v in mapping.values()):
        raise ValueError('Unknown or invalid room light preset')
    return {'*':'day',**mapping}


def apply_preset(name):
    import bpy
    from tools.locations.build_location import collection
    path=Path(bpy.data.filepath).parent/'build_spec.json'
    spec=json.loads(path.read_text()) if path.is_file() else {}
    selected=modes(spec,name)
    scene=bpy.context.scene
    for obj in collection('SET_LIGHTS').objects:
        mode=selected.get(obj.get('room'),selected['*'])
        obj.data.energy=obj[mode+'_energy']
        if mode+'_color' in obj:obj.data.color=obj[mode+'_color']
    if '_day_world_strength' not in scene:
        scene['_day_world_strength']=scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value
    all_night=selected['*']=='night' and all(v=='night' for v in selected.values())
    scene.world.node_tree.nodes['Background'].inputs['Strength'].default_value=.03 if all_night else scene['_day_world_strength']
    # Shared window emitters need independent material instances in mixed room states.
    private={}
    material_modes={}
    for obj in bpy.data.objects:
        if obj.type!='MESH':continue
        room=obj.get('room')
        for slot in obj.material_slots:
            material=slot.material
            if not material or not material.name.startswith('window'):continue
            mode=selected.get(room,selected['*'])
            if len(selected)>1 and room:
                key=(material.name,room)
                if key not in private:
                    private[key]=material.copy();private[key].name=material.name+'.'+room
                material=private[key];slot.material=material
            material_modes[material.name]=(material,mode)
    # Also support old sets whose window material is not currently visible in an object slot.
    if not material_modes and bpy.data.materials.get('window'):
        material_modes['window']=(bpy.data.materials['window'],selected['*'])
    for material,mode in material_modes.values():
        if not material.use_nodes:continue
        shader=material.node_tree.nodes.get('Principled BSDF')
        if not shader:continue
        for key,socket in [('day_base','Base Color'),('day_emission','Emission Color')]:
            if key not in material:material[key]=tuple(shader.inputs[socket].default_value)
        if 'day_strength' not in material:material['day_strength']=shader.inputs['Emission Strength'].default_value
        shader.inputs['Base Color'].default_value=material['day_base'] if mode=='day' else (.02,.03,.07,1)
        shader.inputs['Emission Color'].default_value=material['day_emission'] if mode=='day' else (.02,.03,.07,1)
        shader.inputs['Emission Strength'].default_value=material['day_strength'] if mode=='day' else .03
