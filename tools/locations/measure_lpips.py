"""Measure actual masked LPIPS on native comparison samples, using isolated LPIPS and CPU AlexNet."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
TARGET = ROOT / '.runtime/locations/lpips'


def digest(path):
    with Path(path).open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def main():
    report_path = ROOT / 'docs/locations/S020-lpips.json'
    if report_path.exists():
        raise RuntimeError('Completed LPIPS report retained')
    if not (TARGET / 'lpips').exists():
        subprocess.run([sys.executable, '-m', 'pip', 'install', '--no-deps', '--target', str(TARGET), 'lpips==0.1.4'], check=True)
    sys.path.insert(0, str(TARGET))
    import cv2
    import lpips
    import numpy as np
    import torch
    torch.set_num_threads(2)
    model = lpips.LPIPS(net='alex', spatial=True, version='0.1').eval().cpu()
    shot = ROOT / 'studio_data/locations/_shots/demo/e3/S020'
    poses = [1, 13, 25, 37, 49]
    report = {'package': 'lpips0.1.4', 'network': 'alex', 'version': '0.1', 'device': 'CPU',
              'method': 'Union generated/proxy actor masks, dilate11px, replace excluded candidate pixels with clean RGB. '
                        'RGB[-1,1], spatial LPIPS map averaged outside union. This measures background only.',
              'weights': {'linear': digest(TARGET / 'lpips/weights/v0.1/alex.pth'),
                          'alexnet': digest(Path(torch.hub.get_dir()) / 'checkpoints/alexnet-owt-7be5be79.pth')},
              'takes': {}}
    def load(path):
        image = cv2.imread(str(path), cv2.IMREAD_UNCHANGED)
        if image is None:
            raise ValueError(f'Missing comparison image: {path}')
        return (image // 257).astype(np.uint8) if image.dtype == np.uint16 else image
    def tensor(image):
        return torch.from_numpy(cv2.cvtColor(image, cv2.COLOR_BGR2RGB).astype(np.float32) / 127.5 - 1).permute(2, 0, 1).unsqueeze(0)
    for name, attempt, arm in [('flf', 'proof_compare_retarget', 'wan_flf'),
                               ('clean_depth', 'proof_compare_retarget', 'wan_fun_control'),
                               ('standin_depth', 'proof_compare_standins', 'wan_fun_control')]:
        folder = shot / attempt / arm
        rows = []
        for number in poses:
            filename = f'{number:04d}.png'
            clean_path = shot / 'rgb_clean' / filename
            clean = load(clean_path)
            mask_path = folder / 'masks' / filename
            mask = cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE)
            if mask is None:
                raise ValueError('Missing actual video segmentation')
            for proxy in (shot / 'mattes').glob(f'actor.*/{filename}'):
                mask = cv2.bitwise_or(mask, cv2.imread(str(proxy), cv2.IMREAD_GRAYSCALE))
            excluded = cv2.dilate((mask > 0).astype(np.uint8), np.ones((11, 11), np.uint8)) > 0
            scores = {}
            for kind, subfolder in [('raw', 'frames'), ('composite', 'composite')]:
                candidate_path = folder / subfolder / filename
                candidate = load(candidate_path)
                candidate[excluded] = clean[excluded]
                with torch.inference_mode():
                    spatial = model(tensor(clean), tensor(candidate))[0, 0].numpy()
                scores[kind] = float(spatial[~excluded].mean())
                scores[kind + '_sha256'] = digest(candidate_path)
            rows.append({'frame': number, 'background_fraction': float((~excluded).mean()),
                         'reference_sha256': digest(clean_path), 'mask_sha256': digest(mask_path), **scores})
            print(name, number, 'raw LPIPS', scores['raw'], 'composite LPIPS', scores['composite'], flush=True)
        report['takes'][name] = {'samples': rows, 'mean_raw_lpips': float(np.mean([r['raw'] for r in rows])),
                                 'mean_composite_lpips': float(np.mean([r['composite'] for r in rows]))}
    report_path.write_text(json.dumps(report, indent=2) + '\n')


if __name__ == '__main__':
    main()
