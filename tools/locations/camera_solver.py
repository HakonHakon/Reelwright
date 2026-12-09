"""Deterministic camera grammar in metres/Z-up, independent of Blender and the Studio."""
from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
import random

FRAMING_HEIGHT = {'WS': 3.4, 'FS': 2.0, 'MS': 1.15, 'MCU': .72, 'CU': .44,
                  'wide': 3.4, 'full': 2., 'medium': 1.15, 'medium close-up': .72, 'close-up': .44}
PRESETS = ('locked', 'push_in', 'pull_out', 'truck_left', 'truck_right', 'arc_15', 'arc_30',
           'pedestal_up', 'pedestal_down', 'pan', 'handheld_lite')


def add(a, b):
    return [x + y for x, y in zip(a, b)]


def sub(a, b):
    return [x - y for x, y in zip(a, b)]


def mul(a, scalar):
    return [x * scalar for x in a]


def unit(a):
    length = math.sqrt(sum(x * x for x in a))
    if length < 1e-8:
        raise ValueError('Coincident points do not define a direction')
    return mul(a, 1 / length)


def rotate_z(vector, angle):
    c, s = math.cos(angle), math.sin(angle)
    return [c * vector[0] - s * vector[1], s * vector[0] + c * vector[1], vector[2]]


def axis_side(point, first, last):
    return (last[0] - first[0]) * (point[1] - first[1]) - (last[1] - first[1]) * (point[0] - first[0])


def segment_box(start, end, box, padding=0.):
    """Slab intersection for a finite line segment and an axis-aligned solid."""
    low, high = 0., 1.
    for i in range(3):
        lo = box['center'][i] - box['size'][i] / 2 - padding
        hi = box['center'][i] + box['size'][i] / 2 + padding
        delta = end[i] - start[i]
        if abs(delta) < 1e-10:
            if not lo <= start[i] <= hi:
                return False
        else:
            a, b = (lo - start[i]) / delta, (hi - start[i]) / delta
            low, high = max(low, min(a, b)), min(high, max(a, b))
            if low > high:
                return False
    return True


def subject_in_frame(position, target, subject, lens, sensor, image, shift=(0, 0)):
    """Vertical-fit pinhole projection, matching Blender's shifted camera intrinsics."""
    forward = unit(sub(target, position))
    right = unit([forward[1], -forward[0], 0])
    up = [right[1]*forward[2] - right[2]*forward[1],
          right[2]*forward[0] - right[0]*forward[2],
          right[0]*forward[1] - right[1]*forward[0]]
    delta = sub(subject, position)
    depth = sum(x*y for x, y in zip(delta, forward))
    if depth <= .05:
        return False
    fx = image['height'] * lens / sensor
    x = image['width']/2 - shift[0]*image['height'] + fx*sum(a*b for a,b in zip(delta,right))/depth
    y = image['height']/2 + shift[1]*image['height'] - fx*sum(a*b for a,b in zip(delta,up))/depth
    return 0 <= x <= image['width'] and 0 <= y <= image['height']


def timing(model, seconds, fps=None):
    if model not in ('wan', 'ltx', 'infinitetalk'):
        raise ValueError('Unknown timing model')
    fps = fps or {'wan': 16, 'ltx': 24, 'infinitetalk': 25}[model]
    if not math.isfinite(seconds) or seconds <= 0 or seconds > 30:
        raise ValueError('Duration must be finite, positive and at most 30 s')
    if model == 'wan' and fps != 16:
        raise ValueError('This Wan workflow is calibrated for 16 fps')
    if not 1 <= fps <= 120:
        raise ValueError('Invalid frame rate')
    stride = {'wan': 4, 'ltx': 8, 'infinitetalk': 1}[model]
    if model == 'infinitetalk':
        count = max(1, math.ceil(seconds * fps))
    elif model == 'ltx':
        count = max(stride + 1, math.ceil(seconds * fps / stride) * stride + 1)
    else:
        count = max(stride + 1, round(seconds * fps / stride) * stride + 1)
    return {'first': 1, 'last': count, 'fps': fps, 'model': model,
            'motion_seconds': (count - 1) / fps, 'encoded_seconds': count / fps}


def solve(spec, request, frame_range, image):
    marks = spec['marks']
    subjects = request.get('subject') or list(marks)[:1]
    if not subjects:
        raise ValueError('At least one subject is required')
    objects_by_name = {o['name']: o for o in spec.get('objects', []) if o.get('name')}
    target_objects = set()
    eyes = []
    for name in subjects:
        if name in marks:
            eyes.append(add(marks[name]['position'], [0, 0, marks[name].get('eye_height_m', 1.6)]))
        elif name in spec.get('targets', {}):
            item = spec['targets'][name]
            eyes.append(list(item['position']))
            if item.get('object'):
                target_objects.add(item['object'])
        elif name in objects_by_name:
            eyes.append(list(objects_by_name[name]['center']))
            target_objects.add(name)
        else:
            raise ValueError(f'Unknown camera subject: {name}')
    eye = [sum(p[i] for p in eyes) / len(eyes) for i in range(3)]
    axis = request.get('axis') or list(marks)[:2]
    if len(axis) != 2:
        raise ValueError('Two actor marks are required for the scene axis')
    a, b = (marks[name]['position'] for name in axis)
    direction = unit([b[0] - a[0], b[1] - a[1], 0])
    side = request.get('side', 'right_of_axis')
    if side not in ('right_of_axis', 'left_of_axis'):
        raise ValueError('side must be right_of_axis or left_of_axis')
    sign = -1 if side == 'right_of_axis' else 1
    normal = [-direction[1] * sign, direction[0] * sign, 0]
    size = request.get('size', 'MS')
    framing = float(request.get('framing_height_m', FRAMING_HEIGHT[size]))
    if not math.isfinite(framing) or not .1 <= framing <= 10:
        raise ValueError('Invalid framing height')
    width, height_px = image['width'], image['height']
    if width <= 0 or height_px <= 0:
        raise ValueError('Image dimensions must be positive')
    shift = [float(x) for x in request.get('shift', [0, 0])]
    if len(shift) != 2 or any(not math.isfinite(x) or abs(x) > .25 for x in shift):
        raise ValueError('Sensor shift requires two finite values in [-0.25, 0.25]')
    # A two-shot must fit horizontally as well as vertically, especially for portrait output.
    across = [-normal[1], normal[0], 0]
    horizontal = [sum(p[i] * across[i] for i in range(3)) for p in eyes]
    if len(eyes) > 1:
        framing = max(framing, (max(horizontal) - min(horizontal) + .5) / (width / height_px))
    lens = float(request.get('lens_mm', 50))
    sensor = float(request.get('sensor_height_mm', 24))
    if not 8 <= lens <= 200 or not 5 <= sensor <= 70:
        raise ValueError('Lens/sensor outside supported limits')
    distance = framing * lens / sensor
    target = add(eye, [0, 0, -framing / 6 if all(name in marks for name in subjects) else 0])
    height = request.get('height', 'eye')
    if height not in ('eye', 'low', 'high'):
        raise ValueError('height must be eye, low or high')
    height_offset = {'eye': 0, 'low': -.4, 'high': .4}[height]
    preset = request.get('preset', 'locked')
    if preset not in PRESETS:
        raise ValueError(f'Unknown camera move: {preset}')
    if preset == 'locked' and request.get('distance_m', 0):
        raise ValueError('Locked camera cannot have a move distance')
    count = frame_range['last'] - frame_range['first'] + 1
    if count < 1 or count > 3601:
        raise ValueError('Invalid frame count')
    boxes = [o for o in spec.get('objects', []) if o.get('solid', True) and o.get('collection') != 'SET_BACKGROUND']
    bounds = spec.get('playable_bounds')
    rng = random.Random(int(request.get('seed', 8020)))
    noise = [[rng.uniform(-.006, .006) for _ in range(3)] for _ in range(count)]
    move = float(request.get('distance_m', .35))
    angle = float(request.get('azimuth_deg', 0))
    if not math.isfinite(move) or not math.isfinite(angle) or abs(move) > 5:
        raise ValueError('Invalid move parameters')
    errors = []
    for adjustment in [0] + [v for n in range(1, 10) for v in (n * 5, -n * 5)]:
        outward = rotate_z(normal, math.radians(angle + adjustment))
        start = add(eye, mul(outward, distance))
        start[2] += height_offset
        if request.get('_start_pose'):
            # Internal continuation supplied by the app, never accepted as public camera grammar.
            pose = request['_start_pose']
            start, target = list(pose['position']), list(pose['target'])
            if any(not math.isfinite(v) for v in start + target) or len(start) != 3 or len(target) != 3:
                raise ValueError('Invalid continuation pose')
        frames, failure = [], None
        for index in range(count):
            t = index / max(1, count - 1)
            ease = t * t * (3 - 2 * t)
            position, look = start[:], target[:]
            forward = unit(sub(target, start))
            right = unit([forward[1], -forward[0], 0])
            if preset in ('push_in', 'pull_out'):
                position = add(position, mul(forward, move * ease * (1 if preset == 'push_in' else -1)))
            elif preset in ('truck_left', 'truck_right'):
                offset = mul(right, move * ease * (1 if preset == 'truck_right' else -1))
                position = add(position, offset)
            elif preset.startswith('arc_'):
                position = add(eye, rotate_z(sub(start, eye), math.radians(int(preset.split('_')[1])) * ease))
            elif preset.startswith('pedestal_'):
                offset = [0, 0, move * ease * (1 if preset.endswith('up') else -1)]
                position = add(position, offset)
            elif preset == 'pan':
                look = add(position, rotate_z(sub(look, position), math.radians(request.get('angle_deg', 10)) * ease))
            elif preset == 'handheld_lite':
                position = add(position, noise[index])
            if any(not subject_in_frame(position, look, p, lens, sensor, image, shift) for p in eyes):
                failure = 'subject leaves requested frame; reduce move or choose a wider camera'
            if not request.get('allow_axis_cross') and sign * axis_side(position, a, b) <= .01:
                failure = 'axis crossing'
            if bounds and any(not bounds['min'][i] + .15 <= position[i] <= bounds['max'][i] - .15 for i in range(3)):
                failure = 'outside playable bounds'
            if any(segment_box(position, position, box, .12) for box in boxes):
                failure = 'camera clearance'
            if any(segment_box(position, p, box, .02) for p in eyes for box in boxes if box.get('name') not in target_objects):
                failure = 'blocked subject sightline'
            if frames and any(segment_box(frames[-1]['position'], position, box, .12) for box in boxes):
                failure = 'camera path collision'
            if failure:
                break
            frames.append({'frame': frame_range['first'] + index, 'time': index / frame_range['fps'],
                           'position': position, 'target': look, 'lens_mm': lens})
        if not failure:
            return {'name': request.get('name', 'cam.solved'), 'preset': preset, 'lens_mm': lens,
                    'sensor_fit': 'VERTICAL', 'sensor_height_mm': sensor, 'shift': shift,
                    'axis': axis, 'axis_side': side, 'allow_axis_cross': bool(request.get('allow_axis_cross')),
                    'subject': subjects, 'framing_height_m': framing, 'size': size,
                    'solved_arc_adjustment_deg': adjustment, 'frames': frames}
        errors.append(failure)
    raise ValueError('No valid camera on requested side: ' + ', '.join(sorted(set(errors))))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--spec', type=Path, required=True)
    ap.add_argument('--request', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--model', choices=['wan', 'ltx', 'infinitetalk'], default='wan')
    ap.add_argument('--seconds', type=float, default=3.)
    args = ap.parse_args()
    camera = solve(json.loads(args.spec.read_text()), json.loads(args.request.read_text()),
                   timing(args.model, args.seconds), {'width': 432, 'height': 768})
    args.out.write_text(json.dumps(camera, indent=2) + '\n')


if __name__ == '__main__':
    main()
