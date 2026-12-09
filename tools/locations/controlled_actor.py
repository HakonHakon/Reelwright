"""Generate physically guided endpoint actors, then apply the existing Qwen identity correction.

This is an unapproved composition experiment; it does not bypass likeness or staging gates.
"""
import argparse
import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np
import OpenEXR
import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, settings, store, workflows
from tools.locations.blender_job import run_blender, gpu_slot
from tools.locations.controlled_image import workflow
from tools.locations.proof import write
from tools.locations.versions import assert_unapproved, digest
from tools.locations.metrics import validate_manifest


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    args = ap.parse_args()
    folder = args.shot.resolve()
    if not validate_manifest(folder)['passed']:
        raise RuntimeError('Source shot validation failed')
    shot = json.loads((folder / 'shot.json').read_text())
    out = folder / 'controlled_actor01'
    assert_unapproved(out)
    out.mkdir(exist_ok=True)
    guides = out / 'guides'
    if not (guides / 'guides.json').exists():
        version = ROOT / 'studio_data/locations' / shot['location']['id'] / shot['location']['version']
        run_blender(['-b', str(version / f'{shot["location"]["id"]}_{shot["location"]["version"]}.blend'),
                     '--python-exit-code', '1', '-P', str(ROOT / 'tools/locations/render_actor_guides.py'),
                     '--', '--shot', str(folder / 'shot.json'), '--out', str(guides)])
    state_path = out / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'stages': {}}
    if state.get('active_stage'):
        raise RuntimeError('Inspect existing Comfy history before recovering active stage')
    actor = store.get_character('bench_walk', 'maryam')
    reference = next(store.abs_media(p) for p in actor['refs'] if 'profile_left' in p)
    spec = json.loads((guides / 'guides.json').read_text())
    depths = []
    for frame in spec['frames']:
        with OpenEXR.File(str(guides / 'depth_raw' / f'{frame:04d}.exr')) as file:
            z = next(iter(file.channels().values())).pixels.copy()
            depths.append(z[:, :, 0] if z.ndim == 3 else z)
    finite = np.concatenate([z[np.isfinite(z) & (z > .05) & (z < 1000)] for z in depths])
    near, far = np.percentile(finite, [1, 99])
    s = settings.load()
    prompt = (f'Photorealistic cinematic film still. {actor["trigger"]}, {actor["appearance"]} '
              'wearing a plain dark charcoal long-sleeved crewneck top and dark trousers. '
              'Standing at the EXACT depth-guide silhouette location and size, left side of the frame. '
              'Strict left profile, nose points toward the left edge, serious listening expression, arms relaxed. '
              'An empty muted blue training room with window and wall clock, pale wood floor, soft daylight. '
              'One real woman only. Replace the mannequin with this woman. No orange mannequin, no other people.')
    with gpu_slot():
        queue = requests.get('http://127.0.0.1:8188/queue', timeout=10).json()
        if queue.get('queue_running') or queue.get('queue_pending'):
            raise RuntimeError('Existing Comfy work retained; retry only after it completes')
        for index, (frame, z) in enumerate(zip(spec['frames'], depths)):
            label = ['first', 'last'][index]
            depth = np.clip((1 / np.clip(z, near, far) - 1 / far) / (1 / near - 1 / far), 0, 1)
            depth_path = out / f'{label}_depth.png'
            edge_path = out / f'{label}_edges.png'
            cv2.imwrite(str(depth_path), np.rint(depth * 65535).astype(np.uint16))
            blocking = cv2.imread(str(guides / f'{frame:04d}.png'))
            cv2.imwrite(str(edge_path), cv2.Canny(cv2.cvtColor(blocking, cv2.COLOR_BGR2GRAY), 70, 150))
            for stage in ['controlled', 'identity']:
                key = f'{label}_{stage}'
                target = out / f'{key}.png'
                if key in state['stages']:
                    if digest(target) != state['stages'][key]['sha256']:
                        raise RuntimeError('Completed output changed')
                    continue
                c = beatfilm._comfy(s)
                size = (shot['image']['width'], shot['image']['height'])
                if stage == 'controlled':
                    d = c.upload(str(depth_path), f'actor_{label}_depth.png')
                    e = c.upload(str(edge_path), f'actor_{label}_edges.png')
                    graph = workflow(s, prompt, 80208001 + index, size, d, e, denoise=1,
                                     loras=[actor['image_lora']], depth_strength=.8, edge_strength=.45)
                else:
                    base = c.upload(str(out / f'{label}_controlled.png'), f'actor_{label}_base.png')
                    ref = c.upload(reference, f'actor_{label}_profile.png')
                    graph = workflows.qwen_correct_face(s, base, [ref], actor, *size,
                                                        80208011 + index, prefix='locations/guided_identity')
                write(out / f'{key}_workflow.json', graph)
                state.update(active_stage=key, client_id=c.client_id)
                write(state_path, state)
                result = c.run(graph)
                c.download(result['images'][0], str(target))
                state['stages'][key] = {'sha256': digest(target), 'prompt_ids': c.run_log}
                state.pop('active_stage', None)
                write(state_path, state)
                print('Completed unapproved actor experiment', key, flush=True)
    write(out / 'result.json', {'approved': False, 'state': state, 'depth_near_far_m': [float(near), float(far)],
                               'remaining': 'Inspect actual staging, pose, likeness and masks before any video submission'})


if __name__ == '__main__':
    main()
