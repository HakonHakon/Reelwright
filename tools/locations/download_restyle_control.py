"""Fetch the official small Z-Image image-control patch with pinned revision and SHA256 verification."""
import hashlib
import json
from pathlib import Path
import shutil

import requests

ROOT = Path(__file__).resolve().parents[2]
REPO = 'alibaba-pai/Z-Image-Turbo-Fun-Controlnet-Union-2.1'
NAME = 'Z-Image-Turbo-Fun-Controlnet-Union-2.1-lite-2602-8steps.safetensors'


def main():
    response = requests.get(f'https://huggingface.co/api/models/{REPO}?blobs=true', timeout=60)
    response.raise_for_status()
    meta = response.json()
    if meta.get('cardData', {}).get('license') != 'apache-2.0':
        raise RuntimeError('Upstream model licence changed; inspect before downloading')
    item = next(f for f in meta['siblings'] if f['rfilename'] == NAME)
    expected = item['lfs']['sha256']
    folder = Path.home() / 'ComfyUI/models/model_patches'
    folder.mkdir(exist_ok=True)
    dest = folder / NAME
    if not dest.exists():
        if shutil.disk_usage(folder).free < item['size'] + 5 * 1024 ** 3:
            raise RuntimeError('Insufficient disk headroom')
        partial = folder / (NAME + '.part')
        offset = partial.stat().st_size if partial.exists() else 0
        if offset != item['size']:
            url = f'https://huggingface.co/{REPO}/resolve/{meta["sha"]}/{NAME}'
            print('Downloading', NAME, 'bytes', item['size'], 'resume', offset, flush=True)
            with requests.get(url, headers={'Range': f'bytes={offset}-'} if offset else {}, stream=True, timeout=(30, 180)) as response:
                response.raise_for_status()
                with partial.open('ab' if offset and response.status_code == 206 else 'wb') as file:
                    for chunk in response.iter_content(8 * 1024 ** 2):
                        file.write(chunk)
        with partial.open('rb') as file:
            actual = hashlib.file_digest(file, 'sha256').hexdigest()
        if partial.stat().st_size != item['size'] or actual != expected:
            raise RuntimeError('Downloaded patch is incomplete or failed SHA256 verification')
        partial.replace(dest)
    with dest.open('rb') as file:
        if hashlib.file_digest(file, 'sha256').hexdigest() != expected:
            raise RuntimeError('Existing model patch does not match upstream; left untouched')
    report = {'repo': REPO, 'revision': meta['sha'], 'file': NAME, 'bytes': item['size'], 'sha256': expected,
              'license': 'apache-2.0', 'runtime_test': 'not_run'}
    (ROOT / 'docs/locations/restyle-control-download.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Verified image-control patch; runtime proof still required', flush=True)


if __name__ == '__main__':
    main()
