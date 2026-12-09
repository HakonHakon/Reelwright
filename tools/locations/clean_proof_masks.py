"""Repair disconnected segmentation fragments without rerunning any generative model or overwriting evidence."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.masks import isolate_actor
from tools.locations.metrics import composite
from studio import settings


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--attempt', default='proof_repair03')
    args = ap.parse_args()
    folder = args.shot.resolve()
    source = folder / args.attempt
    dest = folder / (args.attempt + '_clean')
    if dest.exists():
        raise RuntimeError('Cleanup revision exists; inspect it rather than overwriting evidence')
    dest.mkdir()
    records = []
    shot = json.loads((folder / 'shot.json').read_text())
    for path in sorted((source / 'video_masks').glob('*.png')):
        mask = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        cleaned, components = isolate_actor(mask)
        target_mask = dest / 'video_masks' / path.name
        target_mask.parent.mkdir(exist_ok=True)
        cv2.imwrite(str(target_mask), cleaned)
        result = composite(folder / 'rgb_clean' / path.name, source / 'wan_frames' / path.name, target_mask,
                           dest / 'locked_composite' / path.name,
                           [p / path.name for p in (folder / 'mattes').glob('occ.*')])
        records.append({'frame': path.name, 'components': components, **result})
    if len(records) != shot['range']['last'] - shot['range']['first'] + 1:
        raise RuntimeError('Frame count mismatch')
    # Preserve raw Wan frames and their actual state; only the revised masks/composites differ.
    (dest / 'wan_frames').symlink_to(source / 'wan_frames', target_is_directory=True)
    (dest / 'state.json').write_text((source / 'state.json').read_text())
    s = settings.load()
    subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-framerate', str(shot['range']['fps']),
                    '-start_number', str(shot['range']['first']), '-i', str(dest / 'locked_composite/%04d.png'),
                    '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(dest / 'locked_composite.mp4')], check=True)
    # This revision is a mask repair only; it must not claim its source keyframes were clean.
    manifest = {'source_attempt': args.attempt, 'operation': 'isolate intended actor component; unchanged Wan take',
                'source_keyframe_artifact': 'detached hand in first frame; source keyframes still require repair',
                'records': records, 'files': []}
    for path in sorted(dest.rglob('*')):
        if path.is_file() and not path.is_symlink():
            manifest['files'].append({'path': str(path.relative_to(dest)), 'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
    (dest / 'cleanup.json').write_text(json.dumps(manifest, indent=2) + '\n')
    print('Saved repaired masks/composite without a new generation:', dest)


if __name__ == '__main__':
    main()
