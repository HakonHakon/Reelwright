"""Download only the official two Wan Fun Control FP8 experts; pin revision and verify LFS SHA256."""
import hashlib
import json
from pathlib import Path
import shutil
import time

import requests

ROOT = Path(__file__).resolve().parents[2]
MODEL = 'Comfy-Org/Wan-2.2'
DEST = Path.home() / 'ComfyUI/models/diffusion_models'
NAMES = [f'wan2.2_fun_control_{level}_noise_14B_fp8_scaled.safetensors' for level in ['high', 'low']]


def main():
    meta = requests.get(f'https://huggingface.co/api/models/{MODEL}?blobs=true', timeout=60)
    meta.raise_for_status()
    meta = meta.json()
    revision = meta['sha']
    files = {f['rfilename']: f for f in meta['siblings']}
    total = sum(files['split_files/diffusion_models/' + name]['size'] for name in NAMES)
    if shutil.disk_usage(DEST).free < total + 10 * 1024 ** 3:
        raise RuntimeError('Not enough disk headroom for the two control experts')
    results = []
    for name in NAMES:
        entry = files['split_files/diffusion_models/' + name]
        expected = entry['lfs']['sha256']
        dest = DEST / name
        if dest.exists():
            with dest.open('rb') as file:
                actual = hashlib.file_digest(file, 'sha256').hexdigest()
            if actual != expected:
                raise RuntimeError(f'Existing model has unexpected bytes: {name}; do not overwrite it silently')
            print('Already verified:', name, flush=True)
        else:
            partial = dest.with_suffix(dest.suffix + '.part')
            offset = partial.stat().st_size if partial.exists() else 0
            url = f'https://huggingface.co/{MODEL}/resolve/{revision}/split_files/diffusion_models/{name}'
            print('Downloading', name, 'bytes', entry['size'], 'resume', offset, flush=True)
            with requests.get(url, headers={'Range': f'bytes={offset}-'} if offset else {}, stream=True, timeout=(30, 180)) as response:
                response.raise_for_status()
                resume = response.status_code == 206 and offset > 0
                with partial.open('ab' if resume else 'wb') as file:
                    for chunk in response.iter_content(8 * 1024 ** 2):
                        file.write(chunk)
            if partial.stat().st_size != entry['size']:
                raise RuntimeError('Incomplete model download; retain .part for a later resume')
            with partial.open('rb') as file:
                actual = hashlib.file_digest(file, 'sha256').hexdigest()
            if actual != expected:
                raise RuntimeError(f'Download SHA256 mismatch: {name}')
            partial.replace(dest)
            print('Verified', name, expected, flush=True)
        results.append({'file': str(dest), 'sha256': expected, 'bytes': entry['size']})
    report = {'repo': MODEL, 'revision': revision, 'downloaded': results,
              'model_card_license': meta.get('cardData', {}).get('license'), 'runtime_test': 'not_run'}
    (ROOT / 'docs/locations/fun-control-download.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Download complete; model runtime and depth calibration still required', flush=True)


if __name__ == '__main__':
    main()
