"""Named, immutable set variants; solver collision boxes and Blender use the same transforms."""
import copy
import math


def changes(spec, name='default'):
    states = {'default': {}, **spec.get('prop_states', {})}
    if name not in states:
        raise ValueError('Choose a saved prop state for this location version')
    result, used = [], set()
    objects = {obj['name']: obj for obj in spec['objects']}
    for group, values in states[name].items():
        members = spec.get('prop_groups', {}).get(group)
        if not members or any(member not in objects for member in members):
            raise ValueError('Prop state refers to an incomplete saved prop group')
        if used.intersection(members):
            raise ValueError('A prop component cannot be transformed twice in one state')
        used.update(members)
        if set(values) - {'translation', 'rotation_z_deg', 'pivot', 'visible'}:
            raise ValueError('Unsupported saved prop transform')
        translation = list(values.get('translation', [0, 0, 0]))
        pivot = list(values.get('pivot', [0, 0, 0]))
        angle = float(values.get('rotation_z_deg', 0))
        if len(translation) != 3 or len(pivot) != 3 or any(not math.isfinite(float(v)) for v in translation + pivot) or not math.isfinite(angle):
            raise ValueError('Prop transforms require finite metre coordinates and rotation')
        visible = values.get('visible', True)
        if not isinstance(visible, bool):
            raise ValueError('Prop visibility must be true or false')
        result.append({'group': group, 'members': list(members), 'translation': translation,
                       'pivot': pivot, 'rotation_z_deg': angle, 'visible': visible})
    return result


def geometry_for_state(spec, name='default'):
    """Return conservative world-axis collision boxes, without modifying the saved build specification."""
    result = copy.deepcopy(spec)
    assignments = {member: transform for transform in changes(spec, name) for member in transform['members']}
    objects = []
    for obj in result['objects']:
        transform = assignments.get(obj['name'], {'translation': [0, 0, 0], 'pivot': [0, 0, 0],
                                                 'rotation_z_deg': 0, 'visible': obj.get('visible', True)})
        if not transform['visible']:
            continue
        angle = math.radians(transform['rotation_z_deg'])
        c, s = math.cos(angle), math.sin(angle)
        x, y, z = [obj['center'][i] - transform['pivot'][i] for i in range(3)]
        obj['center'] = [c*x - s*y + transform['pivot'][0] + transform['translation'][0],
                         s*x + c*y + transform['pivot'][1] + transform['translation'][1],
                         z + transform['pivot'][2] + transform['translation'][2]]
        total = angle + math.radians(obj.get('rotation_z_deg', 0))
        x, y, z = obj['size']
        obj['size'] = [abs(math.cos(total))*x + abs(math.sin(total))*y,
                       abs(math.sin(total))*x + abs(math.cos(total))*y, z]
        objects.append(obj)
    result['objects'] = objects
    return result


def apply_in_blender(spec, name='default'):
    import bpy
    from mathutils import Matrix, Vector
    report = []
    for transform in changes(spec, name):
        group = bpy.data.objects.get(transform['group'])
        if not group or set(c.name for c in group.children) != set(transform['members']):
            raise ValueError('Loaded prop group differs from its saved complete group')
        pivot = Vector(transform['pivot'])
        delta = (Matrix.Translation(pivot + Vector(transform['translation'])) @
                 Matrix.Rotation(math.radians(transform['rotation_z_deg']), 4, 'Z') @ Matrix.Translation(-pivot))
        group.matrix_world = delta @ group.matrix_world
        for child in group.children:
            child.hide_render = not transform['visible']
        bpy.context.view_layer.update()
        report.append({'group': transform['group'], 'matrix_world': [list(row) for row in group.matrix_world],
                       'members': {child.name: list(child.matrix_world.translation) for child in group.children},
                       'visible': transform['visible']})
    return report
