"""Download the small CC0 Poly Haven floor material through its public API, with checksum evidence."""
import hashlib
import json
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
ASSET = 'wood_floor_deck'


def main():
    response = requests.get(f'https://api.polyhaven.com/files/{ASSET}', timeout=30)
    response.raise_for_status()
    metadata = response.json()
    folder = ROOT / 'studio_data/locations/_kit/polyhaven' / ASSET
    folder.mkdir(parents=True, exist_ok=True)
    files = {}
    for role, key in [('diffuse', 'Diffuse'), ('normal', 'nor_gl'), ('roughness', 'Rough')]:
        item = metadata[key]['1k']['jpg']
        name = item['url'].rsplit('/', 1)[1]
        path = folder / name
        if not path.exists():
            response = requests.get(item['url'], timeout=120)
            response.raise_for_status()
            path.write_bytes(response.content)
        content = path.read_bytes()
        if hashlib.md5(content).hexdigest() != item['md5']:
            raise RuntimeError(f'Asset checksum failed: {name}')
        files[role] = {'path': name, 'sha256': hashlib.sha256(content).hexdigest(), 'url': item['url']}
    report = {'asset': ASSET, 'license': 'CC0-1.0', 'license_url': 'https://polyhaven.com/license',
              'api_url': f'https://api.polyhaven.com/files/{ASSET}', 'files': files}
    (folder / 'asset.json').write_text(json.dumps(report, indent=2) + '\n')
    print('Verified CC0 floor material:', folder)


if __name__ == '__main__':
    main()
