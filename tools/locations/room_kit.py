"""Versioned project-generated primitive props, reused by room builds without external mesh dependencies."""
import copy
import hashlib
import json
import math
from pathlib import Path


def definitions():
    def box(name, center, size, material='wood', bevel=.008):
        return {'name': name, 'center': center, 'size': size, 'material': material, 'bevel_m': bevel}
    bookcase = [box('back', [-.16, 0, .51], [.035, 1.8, 1.02])]
    bookcase += [box(f'side.{side}', [0, side*.9, .51], [.35, .045, 1.02]) for side in (-1, 1)]
    bookcase += [box(f'shelf.{level}', [0, 0, level], [.35, 1.8, .04]) for level in (.04, .52, 1.02)]
    bookcase += [box(f'divider.{pos}', [0, pos, .52], [.35, .04, .96]) for pos in (-.3, .3)]
    chair = [box('seat', [0, 0, .43], [.68, .65, .18], 'upholstery', .065),
             box('back', [0, .27, .78], [.7, .20, .62], 'upholstery', .075)]
    chair += [box(f'arm.{side}', [side*.36, 0, .61], [.14, .7, .35], 'upholstery', .065) for side in (-1, 1)]
    chair += [box(f'leg.{x}.{y}', [x, y, .14], [.055, .055, .28], 'darkwood') for x in (-.27, .27) for y in (-.24, .24)]
    table = [box('top', [0, 0, .6], [.52, .52, .06])]
    table += [box(f'leg.{x}.{y}', [x, y, .29], [.055, .055, .58]) for x in (-.2, .2) for y in (-.2, .2)]
    door = [box('leaf', [0, 0, 1.05], [.065, .8, 2.1], 'darkwood'),
            box('handle', [-.065, -.27, 1.02], [.1, .12, .035], 'metal')]
    return {name: {'schema_version': 1, 'id': name, 'version': 'v001',
                    'source': 'Project-generated simple geometry; no third-party mesh', 'objects': items}
            for name, items in [('bookcase', bookcase), ('armchair', chair), ('side_table', table), ('door', door)]}


def save_kit(root):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    result = {}
    for name, asset in definitions().items():
        path = root / (name + '_v001.json')
        data = json.dumps(asset, indent=2) + '\n'
        if path.exists() and path.read_text() != data:
            raise ValueError('Reusable prop changed; create a new kit version instead of overwriting it')
        if not path.exists():
            path.write_text(data)
        result[name] = {'path': str(path), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
    return result


def instantiate(asset, prefix, origin, *, rotation_z_deg=0, scale=(1, 1, 1), visible=True):
    result = []
    angle = math.radians(rotation_z_deg)
    c, s = math.cos(angle), math.sin(angle)
    for source in asset['objects']:
        obj = copy.deepcopy(source)
        x, y, z = [source['center'][i]*scale[i] for i in range(3)]
        obj.update(name=prefix + '.' + source['name'], center=[origin[0]+c*x-s*y, origin[1]+s*x+c*y, origin[2]+z],
                   size=[source['size'][i]*scale[i] for i in range(3)], collection='SET_PROPS',
                   rotation_z_deg=rotation_z_deg, visible=visible)
        result.append(obj)
    return result
