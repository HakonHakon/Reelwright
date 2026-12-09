"""Scene camera library resolved from named actor marks, including paired over-shoulders and an insert."""
from .camera_solver import solve, timing
from .prop_states import geometry_for_state


def create_kit(spec, scene_id='demo', side='right_of_axis', image=None, master_lens_mm=18, insert_lens_mm=35):
    image = image or {'width': 432, 'height': 768}
    marks = list(spec['marks'])
    if len(marks) < 2:
        raise ValueError('Camera kit requires two actor marks for the scene axis')
    marks = marks[:2]
    requests = [{'name': f'cam.{scene_id}.MASTER', 'subject': marks, 'size': 'WS', 'lens_mm': master_lens_mm, 'role': 'master'}]
    for index, mark in enumerate(marks):
        actor = spec['marks'][mark]['actor']
        requests += [{'name': f'cam.{scene_id}.{actor}.MCU', 'subject': [mark], 'size': 'MCU', 'lens_mm': 35, 'role': 'single'},
                     {'name': f'cam.{scene_id}.{actor}.OTS', 'subject': [mark], 'size': 'MS', 'lens_mm': 35,
                      'azimuth_deg': 70 if index == 0 else -70, 'role': 'ots', 'foreground_mark': marks[1 - index]}]
    if spec.get('targets'):
        requests.append({'name': f'cam.{scene_id}.INSERT', 'subject': [next(iter(spec['targets']))],
                         'size': 'CU', 'lens_mm': insert_lens_mm, 'height': 'high', 'role': 'insert'})
    result = []
    for request in requests:
        request.update(axis=marks, side=side, preset='locked')
        try:
            camera = solve(geometry_for_state(spec), request, timing('wan', .25), image)
        except ValueError as exc:
            raise ValueError(f'{request["name"]}: {exc}') from exc
        camera['grammar'] = request
        camera['role'] = request['role']
        result.append(camera)
    return result
