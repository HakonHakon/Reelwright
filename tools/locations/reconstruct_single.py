"""Actual MoGe-2 single-view reconstruction for the route scorecard, never a claim of unseen geometry."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import time

import cv2
import numpy as np
import requests
import torch

ROOT = Path(__file__).resolve().parents[2]


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--spec', type=Path, required=True)
    ap.add_argument('--repo', type=Path, default=ROOT / '.runtime/locations/MoGe')
    ap.add_argument('--model', default='Ruicheng/moge-2-vits-normal')
    args = ap.parse_args()
    spec = json.loads(args.spec.read_text())
    source = args.spec.parent / spec['source_image']
    dest = args.spec.parent / 'routes/moge_single'
    dest.mkdir(parents=True, exist_ok=True)
    if (dest / 'run.json').exists():
        raise RuntimeError('Completed reconstruction exists; inspect it instead of duplicating inference')
    # Do not contend with other ComfyUI jobs or unload their models.
    queue = requests.get('http://127.0.0.1:8188/queue', timeout=15).json()
    if queue.get('queue_running') or queue.get('queue_pending'):
        raise RuntimeError('ComfyUI is busy; retry this same job after the existing queue finishes')
    requests.post('http://127.0.0.1:8188/free', json={'unload_models': True, 'free_memory': True}, timeout=30).raise_for_status()
    metadata = requests.get(f'https://huggingface.co/api/models/{args.model}?blobs=true', timeout=30).json()
    if metadata.get('cardData', {}).get('license') != 'mit':
        raise RuntimeError('Expected MIT model-card licence; inspect upstream changes before proceeding')
    revision = metadata['sha']
    sys.path.insert(0, str(args.repo.resolve()))
    from moge.model.v2 import MoGeModel
    start = time.monotonic()
    print('Loading pinned official checkpoint', args.model, revision, flush=True)
    model = MoGeModel.from_pretrained(args.model, revision=revision).to('cuda').eval()
    image = cv2.cvtColor(cv2.imread(str(source)), cv2.COLOR_BGR2RGB)
    height, width = 432, 768
    image = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
    tensor = torch.from_numpy(image.astype(np.float32) / 255).permute(2, 0, 1).to('cuda')
    ref = spec['reference_camera']
    fov_x = math.degrees(2 * math.atan(ref['sensor_width_mm'] / (2 * ref['lens_mm'])))
    torch.cuda.reset_peak_memory_stats()
    with torch.inference_mode():
        output = model.infer(tensor, resolution_level=3, fov_x=fov_x)
    torch.cuda.synchronize()
    arrays = {key: value.detach().float().cpu().numpy() for key, value in output.items() if isinstance(value, torch.Tensor)}
    points, valid = arrays['points'], arrays['mask'] > .5
    if not np.isfinite(points[valid]).all() or valid.mean() < .5:
        raise RuntimeError('Invalid predicted geometry')
    # Pin the model's camera coordinates to the known reference camera. Absolute scale remains assumed.
    matrix = np.array(ref['matrix_world'])
    inv = np.linalg.inv(matrix)
    ratios = []
    for point in spec['landmarks']:
        x, y = point['pixel']
        px, py = min(width - 1, round(x * width / ref['size'][0])), min(height - 1, round(y * height / ref['size'][1]))
        z = points[py, px, 2]
        expected = -(inv @ np.array([*point['world'], 1.]))[2]
        if valid[py, px] and .1 < z < 100:
            ratios.append(expected / z)
    if not ratios:
        raise RuntimeError('No valid source landmarks to align the reconstruction scale')
    scale = float(np.median(ratios))
    world = (points * np.array([1, -1, -1]) * scale) @ matrix[:3, :3].T + matrix[:3, 3]
    arrays.update(world_points=world, image_rgb=image, scale_to_assumed_room=np.array(scale))
    np.savez_compressed(dest / 'geometry.npz', **arrays)
    # Grid mesh with depth-discontinuity rejection. No back side or hidden wall is invented.
    step = 4
    sampled, mask, colors = world[::step, ::step], valid[::step, ::step], image[::step, ::step]
    h, w = mask.shape
    verts, rgb, indices = [], [], np.full((h, w), -1, np.int32)
    for y in range(h):
        for x in range(w):
            if mask[y, x]:
                indices[y, x] = len(verts)
                verts.append(sampled[y, x].tolist())
                rgb.append(colors[y, x].tolist())
    faces = []
    for y in range(h - 1):
        for x in range(w - 1):
            for corners in [[(y, x), (y + 1, x), (y, x + 1)], [(y, x + 1), (y + 1, x), (y + 1, x + 1)]]:
                ids = [int(indices[a, b]) for a, b in corners]
                if min(ids) < 0:
                    continue
                vertex = np.array([verts[i] for i in ids])
                if max(np.linalg.norm(vertex[0] - vertex[1]), np.linalg.norm(vertex[1] - vertex[2]), np.linalg.norm(vertex[0] - vertex[2])) > .2:
                    continue
                faces.append(ids)
    with (dest / 'mesh.ply').open('w') as file:
        file.write(f'ply\nformat ascii 1.0\nelement vertex {len(verts)}\nproperty float x\nproperty float y\nproperty float z\n'
                   f'property uchar red\nproperty uchar green\nproperty uchar blue\nelement face {len(faces)}\nproperty list uchar int vertex_indices\nend_header\n')
        for v, color in zip(verts, rgb):
            file.write(' '.join(map(str, [*v, *color])) + '\n')
        for f in faces:
            file.write('3 ' + ' '.join(map(str, f)) + '\n')
    report = {'model': args.model, 'model_revision': revision, 'model_card_license': 'mit',
              'source_sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
              'code_revision': subprocess.check_output(['git', '-C', str(args.repo), 'rev-parse', 'HEAD'], text=True).strip(),
              'torch_version': torch.__version__, 'gpu': torch.cuda.get_device_name(),
              'peak_allocated_bytes': torch.cuda.max_memory_allocated(), 'elapsed_seconds': time.monotonic() - start,
              'valid_fraction': float(valid.mean()), 'scale_to_assumed_room': scale,
              'vertices': len(verts), 'faces': len(faces), 'created_at': dt.datetime.now(dt.timezone.utc).isoformat(),
              'limitation': 'Single observed view only. Unobserved reverse surfaces are absent; not a complete generated world.'}
    (dest / 'run.json').write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    main()
