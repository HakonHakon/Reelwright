"""Generate one camera look with a real photo reference, fixed depth/edge control and an immutable-input ledger.

This produces an unapproved candidate. Geometry/moving-camera render review is still required before publication.
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time

import cv2
import numpy as np
import OpenEXR
import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, settings, workflows
from tools.locations.controlled_image import workflow as controlled_workflow
from tools.locations.metrics import validate_manifest
from tools.locations.versions import digest
from tools.locations.layout_check import structural_layout


def save(path, value):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(value, indent=2) + '\n')
    temp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--wait-unit')
    ap.add_argument('--seed', type=int, default=80207001)
    ap.add_argument('--variant', choices=['full_reference', 'material_swatches'], default='full_reference')
    args = ap.parse_args()
    if args.wait_unit:
        while True:
            status = subprocess.check_output(['systemctl', '--user', 'show', args.wait_unit, '-p', 'ActiveState', '-p', 'MainPID'], text=True)
            state = dict(line.split('=', 1) for line in status.splitlines() if '=' in line)
            if state.get('ActiveState') not in ('active', 'activating', 'deactivating'):
                break  # Independent room look work may continue after a terminal actor-proof quality failure.
            print('Waiting for existing proof PID', state.get('MainPID'), flush=True)
            time.sleep(15)
    folder = args.shot.resolve()
    if not validate_manifest(folder)['passed']:
        raise RuntimeError('Native shot validation failed')
    shot = json.loads((folder / 'shot.json').read_text())
    source_manifest = json.loads((folder / 'manifest.json').read_text())
    frozen_folder = ROOT / 'studio_data/locations' / shot['location']['id'] / shot['location']['version']
    spec = json.loads((frozen_folder / 'build_spec.json').read_text())
    source = frozen_folder / spec['source_image']
    track = json.loads((folder / 'camera_track.json').read_text())[0]
    download = json.loads((ROOT / 'docs/locations/restyle-control-download.json').read_text())
    controls = {'denoise': .55, 'depth_strength': .6, 'edge_strength': .7} if args.variant == 'material_swatches' else {
        'denoise': .45, 'depth_strength': .55, 'edge_strength': .3}
    key_input = {'location': shot['location'], 'camera': track, 'image': shot['image'], 'light': shot['light'],
                 'variant': args.variant, 'controls': controls,
                 'reference_sha256': digest(source), 'seed': args.seed, 'patch_sha256': download['sha256']}
    key = hashlib.sha256(json.dumps(key_input, sort_keys=True).encode()).hexdigest()[:20]
    out = ROOT / 'studio_data/locations/_looks' / shot['location']['id'] / shot['location']['version'] / key
    out.mkdir(parents=True, exist_ok=True)
    state_path = out / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'stages': {}, 'inputs': key_input}
    if (out / 'look.json').exists():
        print('Existing look candidate retained:', out, flush=True)
        return
    if state.get('active_stage'):
        raise RuntimeError('Possible existing queued look stage: inspect exact process/Comfy history before recovery')
    queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI is busy; existing work left alone')
    s = settings.load()
    size = (shot['image']['width'], shot['image']['height'])
    plate = cv2.imread(str(folder / 'first.png'), cv2.IMREAD_UNCHANGED)
    plate8 = (plate // 257).astype(np.uint8) if plate.dtype == np.uint16 else plate
    reference_image = source
    if args.variant == 'material_swatches':
        photo = cv2.imread(str(source), cv2.IMREAD_COLOR)
        h, w = photo.shape[:2]
        material_reference = np.zeros((512, 512, 3), np.uint8)
        material_reference[:256, :256] = cv2.resize(photo[int(.25*h):int(.55*h), int(.02*w):int(.22*w)], (256, 256))
        material_reference[:256, 256:] = cv2.resize(photo[int(.02*h):int(.10*h), int(.38*w):int(.64*w)], (256, 256))
        material_reference[256:] = cv2.resize(photo[int(.72*h):int(.98*h), int(.38*w):int(.86*w)], (512, 256))
        reference_image = out / 'material_reference.png'
        cv2.imwrite(str(reference_image), material_reference)
    edges = cv2.Canny(cv2.cvtColor(plate8, cv2.COLOR_BGR2GRAY), 70, 150)
    cv2.imwrite(str(out / 'edges.png'), edges)
    raw_path = folder / 'depth_raw' / f'{shot["range"]["first"]:04d}.exr'
    with OpenEXR.File(str(raw_path)) as file:
        z = next(iter(file.channels().values())).pixels.copy()
        if z.ndim == 3:
            z = z[:, :, 0]
    valid = np.isfinite(z) & (z > .05) & (z < 1000)
    near, far = np.percentile(z[valid], [1, 99])
    control = np.clip((1 / np.clip(z, near, far) - 1 / far) / (1 / near - 1 / far), 0, 1)
    cv2.imwrite(str(out / 'depth.png'), np.rint(control * 65535).astype(np.uint16))
    shutil.copy2(raw_path, out / 'reference_depth.exr')
    prompt = ('Restyle image 1 as a realistic architectural film photograph, using image 2 only for material, colour '
              'and lighting character. Preserve the exact camera and every architectural edge, window mullion, doorway, '
              'bench and wall clock from image 1. Muted blue painted plaster, pale worn wood, natural soft daylight, '
              'subtle real surface wear and photographic detail. The room is empty: no people, mannequins, faces, '
              'figures, person shadows or reflections, no new furniture, no text. One continuous full-frame photo.')
    if args.variant == 'material_swatches':
        prompt += (' Image 2 contains ONLY plaster/ceiling/wood material samples, not a room layout. '
                   'Never copy their arrangement or create a grid; preserve the oblique camera and cropped window of image 1.')
    if 'reference_paint' not in state['stages']:
        c = beatfilm._comfy(s)
        inputs = [c.upload(str(path), f'look_{key}_{name}.png') for path, name in [(folder / 'first.png', 'plate'), (reference_image, 'reference')]]
        graph = workflows.qwen2511_image(s, prompt, args.seed, *size, batch=1, ref_images=inputs, prefix='locations/restyle_reference')
        save(out / 'reference_workflow.json', graph)
        state.update(active_stage='reference_paint', client_id=c.client_id)
        save(state_path, state)
        result = c.run(graph)
        c.download(result['images'][0], str(out / 'reference_paint.png'))
        state['stages']['reference_paint'] = {'prompt_ids': c.run_log, 'sha256': digest(out / 'reference_paint.png')}
        state.pop('active_stage', None)
        save(state_path, state)
    if 'controlled_paint' not in state['stages']:
        c = beatfilm._comfy(s)
        depth = c.upload(str(out / 'depth.png'), f'look_{key}_depth.png')
        edge = c.upload(str(out / 'edges.png'), f'look_{key}_edges.png')
        initial = c.upload(str(out / 'reference_paint.png'), f'look_{key}_draft.png')
        draft_layout = structural_layout(folder, out / 'reference_paint.png')
        state['draft_layout'] = draft_layout
        if args.variant == 'material_swatches' and not draft_layout['passed']:
            # Keep target geometry as initialization, borrowing only the draft's global material palette.
            draft = cv2.imread(str(out / 'reference_paint.png'), cv2.IMREAD_COLOR)
            a = cv2.cvtColor(plate8, cv2.COLOR_BGR2LAB).astype(np.float32)
            b = cv2.cvtColor(draft, cv2.COLOR_BGR2LAB).astype(np.float32)
            for channel in range(3):
                a[:, :, channel] = ((a[:, :, channel] - a[:, :, channel].mean()) /
                                      max(float(a[:, :, channel].std()), 1) * b[:, :, channel].std() + b[:, :, channel].mean())
            palette = cv2.cvtColor(np.clip(a, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)
            cv2.imwrite(str(out / 'geometry_palette_init.png'), palette)
            initial = c.upload(str(out / 'geometry_palette_init.png'), f'look_{key}_geometry_init.png')
            state['initialization'] = 'target geometry with reference-derived global LAB palette; reframed draft not used as geometry'
        graph = controlled_workflow(s, prompt.replace('image 1', 'the input composition').replace('image 2', 'the approved source'),
                                   args.seed, size, depth, edge, initial_image=initial, **controls)
        save(out / 'control_workflow.json', graph)
        state.update(active_stage='controlled_paint', client_id=c.client_id)
        save(state_path, state)
        result = c.run(graph)
        c.download(result['images'][0], str(out / 'painted.png'))
        state['stages']['controlled_paint'] = {'prompt_ids': c.run_log, 'sha256': digest(out / 'painted.png')}
        state.pop('active_stage', None)
        save(state_path, state)
    look = {'schema_version': 1, 'kind': 'camera_surface_look', 'approved': False, 'key': key,
            'location': shot['location'], 'light': shot['light'], 'image': shot['image'],
            'reference_camera': track, 'sensor_height_mm': shot['camera']['sensor_height_mm'],
            'painted_image': 'painted.png', 'reference_depth': 'reference_depth.exr',
            'source_blend_sha256': source_manifest['blend_sha256'], 'source_manifest_sha256': digest(folder / 'manifest.json'),
            'depth_visibility_tolerance_m': .035, 'prompt': prompt, 'seed': args.seed, 'input_reference_sha256': digest(source),
            'controls': {'depth': 'fixed inverse-Z mapping', 'edge': 'Canny', 'near_m': float(near), 'far_m': float(far),
                         'patch': download, **controls}, 'variant': args.variant,
            'layout_check': structural_layout(folder, out / 'painted.png'),
            'stages': state['stages'], 'files': []}
    for path in sorted(out.iterdir()):
        if path.is_file():
            look['files'].append({'path': path.name, 'sha256': digest(path)})
    save(out / 'look.json', look)
    save(ROOT / 'docs/locations/restyle-candidate.json', {'look': str(out / 'look.json'), 'key': key, 'approved': False,
                                                        'next': 'Render depth-tested surface projection through camera move; review layout/look before approving'})
    print('Real depth+edge-guided look generated; geometry/motion review still required:', out, flush=True)


if __name__ == '__main__':
    main()
