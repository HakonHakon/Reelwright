"""Fair native-frame Wan FLF / Fun Control comparison with cleaned identical source keyframes."""
from __future__ import annotations

import argparse
import copy
import hashlib
import json
from pathlib import Path
import sys

import cv2
import requests

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, detect, settings, store, workflows
from tools.locations.masks import isolate_actor
from tools.locations.metrics import composite, validate_manifest


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2) + '\n')
    temp.replace(path)


def control_workflow(s, first, controls, prompt, seed, size, frames, loras):
    if frames < 5 or (frames - 1) % 4 or len(controls) != frames:
        raise ValueError('One depth frame per native Wan frame (4n+1) is required')
    cfg = copy.deepcopy(s)
    cfg['wan'].update(width=size[0], height=size[1], interpolate=1,
                      high='wan2.2_fun_control_high_noise_14B_fp8_scaled.safetensors',
                      low='wan2.2_fun_control_low_noise_14B_fp8_scaled.safetensors')
    wf = workflows.wan_i2v(cfg, prompt, first, frames, seed, character_loras=loras, prefix='locations/fun_control_depth')
    previous = None
    for i, name in enumerate(controls):
        node = f'depth_{i:04d}'
        wf[node] = {'class_type': 'LoadImage', 'inputs': {'image': name}}
        if previous is None:
            previous = node
        else:
            batch = f'depth_batch_{i:04d}'
            wf[batch] = {'class_type': 'ImageBatch', 'inputs': {'image1': [previous, 0], 'image2': [node, 0]}}
            previous = batch
    wf['12'] = {'class_type': 'Wan22FunControlToVideo', 'inputs': {
        'positive': ['8', 0], 'negative': ['9', 0], 'vae': ['10', 0], 'ref_image': ['11', 0],
        'control_video': [previous, 0], 'width': size[0], 'height': size[1], 'length': frames, 'batch_size': 1}}
    return wf


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--source', default='proof_repair03')
    ap.add_argument('--out', default='proof_compare01')
    ap.add_argument('--seed', type=int, default=80206022)
    ap.add_argument('--calibration', type=Path)
    ap.add_argument('--control-only', action='store_true')
    args = ap.parse_args()
    folder = args.shot.resolve()
    shot = json.loads((folder / 'shot.json').read_text())
    if not validate_manifest(folder)['passed']:
        raise RuntimeError('Shot validation failed')
    download = json.loads((ROOT / 'docs/locations/fun-control-download.json').read_text())
    calibration_path = args.calibration or folder / 'depth_calibration/calibration.json'
    calibration = json.loads(calibration_path.read_text())
    if not calibration['passed'] or calibration['source_manifest_sha256'] != hashlib.sha256((folder / 'manifest.json').read_bytes()).hexdigest():
        raise RuntimeError('Missing or stale depth calibration')
    queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI is busy; do not submit a duplicate or competing job')
    source, dest = folder / args.source, folder / args.out
    dest.mkdir(exist_ok=True)
    state_path = dest / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'source': args.source, 'stages': {}}
    if state.get('active_stage'):
        raise RuntimeError('A prior stage may still be queued: inspect ComfyUI history and the exact existing job before recovery')
    s = settings.load()
    s['wan']['interpolate'] = 1
    s['wan']['width'], s['wan']['height'] = shot['image']['width'], shot['image']['height']
    actor = store.get_character('bench_walk', 'maryam')
    refs = [store.abs_media(p) for p in actor['refs']]
    detect.ensure_models()
    keyframes = dest / 'keyframes'
    keyframes.mkdir(exist_ok=True)
    source_state = json.loads((source / 'state.json').read_text())
    if not source_state['stages'].get('keyframe_checks', {}).get('passed'):
        raise RuntimeError('Source keyframes have not passed the existing checks')
    for label in ['first', 'last']:
        raw = source / source_state['stages'][f'{label}_keyframe']['raw']
        mask_path = source / f'{label}_mask.png'
        if not mask_path.exists():
            mask_path = source / f'{label}_mask' / raw.name
        mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
        if mask is None:
            raise RuntimeError('Source actor mask is missing')
        clean_mask, report = isolate_actor(mask)
        clean_mask = cv2.bitwise_and(mask, clean_mask)  # Preserve inside-only feathered alpha when supplied.
        path = keyframes / f'{label}_mask.png'
        cv2.imwrite(str(path), clean_mask)
        result = composite(folder / f'{label}.png', raw, path, keyframes / f'{label}.png')
        analysis = detect.analyze(str(keyframes / f'{label}.png'), {'maryam': refs})
        sims = [f.get('sims', {}).get('maryam', -1) for f in analysis.get('faces', [])]
        if len(sims) != 1 or max(sims, default=-1) < beatfilm.LIKENESS_CLOSE:
            raise RuntimeError('Cleaned keyframe fails the existing identity/face count check')
        state['stages'][label + '_keyframe'] = {**result, **report, 'likeness': max(sims),
                                               'sha256': hashlib.sha256((keyframes / f'{label}.png').read_bytes()).hexdigest()}
    seed = args.seed
    prompt = ('m4ry4m A woman stands calmly in the blue room, breathing naturally, looking slightly left at a person '
              'outside the frame. The camera makes a slow physical dolly forward toward her, fixed focal length. '
              'No camera cut. No talking. No text.')
    state.update(seed=seed, prompt=prompt, calibration=calibration, control_model_download=download)
    save(state_path, state)
    loras = [actor['video_lora']]
    frames = shot['range']['last'] - shot['range']['first'] + 1
    size = (shot['image']['width'], shot['image']['height'])
    for stage in (['wan_fun_control'] if args.control_only else ['wan_flf', 'wan_fun_control']):
        if stage in state['stages']:
            continue
        c = beatfilm._comfy(s)
        first = c.upload(str(keyframes / 'first.png'), f'locations_{args.out}_first.png')
        if stage == 'wan_flf':
            wf = workflows.wan_i2v(s, prompt, first, frames, seed, character_loras=loras, prefix='locations/compare_flf')
            last = c.upload(str(keyframes / 'last.png'), f'locations_{args.out}_last.png')
            wf['13'] = {'class_type': 'LoadImage', 'inputs': {'image': last}}
            wf['12']['class_type'] = 'WanFirstLastFrameToVideo'
            wf['12']['inputs']['end_image'] = ['13', 0]
        else:
            names = []
            for item in calibration['frames']:
                path = calibration_path.parent / 'control' / item['file']
                if hashlib.sha256(path.read_bytes()).hexdigest() != item['sha256']:
                    raise RuntimeError('Calibrated depth hash mismatch')
                names.append(c.upload(str(path), f'locations_depth_{item["file"]}'))
            if len(names) != frames:
                raise RuntimeError('Control frame count mismatch')
            wf = control_workflow(s, first, names, prompt, seed, size, frames, loras)
        (dest / f'{stage}_workflow.json').write_text(json.dumps(wf, indent=2) + '\n')
        problems = c.validate(wf)
        if problems:
            raise RuntimeError(problems)
        state['active_stage'] = stage
        state['client_id'] = c.client_id
        save(state_path, state)
        print('Rendering', stage, 'with native timing and identical cleaned inputs', flush=True)
        result = c.run(wf)
        path = dest / f'{stage}.mp4'
        c.download(result['videos'][0], str(path))
        state['stages'][stage] = {'file': path.name, 'prompt_ids': c.run_log, 'elapsed_seconds': result['seconds'],
                                  'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}
        state.pop('active_stage', None)
        save(state_path, state)
    print('Fair FLF/Fun Control render comparison complete; segmentation, metrics and visual review still required.', flush=True)


if __name__ == '__main__':
    main()
