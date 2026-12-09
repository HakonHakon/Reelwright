"""Repair mask edges on the same completed native take; never rerun generation or overwrite prior evidence."""
import json
from pathlib import Path
import shutil
import subprocess
import sys

import cv2

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import detect, store
from tools.locations.masks import refine_actor_edges
from tools.locations.metrics import composite
from tools.locations.evaluate_proof import evaluate
from tools.locations.proof import write


def main():
    folder = ROOT / 'studio_data/locations/_shots/demo/e3/S020'
    source = folder / 'proof_retarget'
    out = folder / 'proof_retarget_refined'
    if (out / 'result.json').exists():
        raise RuntimeError('Existing completed refinement retained')
    state = json.loads((source / 'state.json').read_text())
    if not state['stages'].get('locked_composite'):
        raise RuntimeError('Original proof has not completed')
    out.mkdir(exist_ok=True)
    for name in ['wan_frames', 'wan_flf.mp4']:
        link = out / name
        if not link.exists():
            link.symlink_to(source / name, target_is_directory=(source / name).is_dir())
    (out / 'video_masks').mkdir(exist_ok=True)
    reports = []
    actor = store.get_character('bench_walk', 'maryam')
    refs = [store.abs_media(p) for p in actor['refs']]
    identities = []
    for raw in sorted((source / 'wan_frames').glob('*.png')):
        image = cv2.imread(str(raw))
        coarse = cv2.imread(str(source / 'video_masks' / raw.name), cv2.IMREAD_GRAYSCALE)
        alpha, refinement = refine_actor_edges(image, coarse)
        mask = out / 'video_masks' / raw.name
        cv2.imwrite(str(mask), alpha)
        dest = out / 'locked_composite' / raw.name
        stats = composite(folder / 'rgb_clean' / raw.name, raw, mask, dest,
                          [p / raw.name for p in (folder / 'mattes').glob('occ.*')])
        faces = detect.analyze(str(dest), {'maryam': refs}).get('faces', [])
        likeness = max((f.get('sims', {}).get('maryam', -1) for f in faces), default=-1)
        identities.append({'frame': int(raw.stem), 'likeness': likeness, 'passed': likeness >= .42})
        reports.append({'frame': raw.name, **refinement, **stats})
        print('Refined original video frame', raw.name, 'identity', likeness, flush=True)
    for label in ['first', 'last']:
        raw = source / f'{label}_retargeted.png'
        coarse = cv2.imread(str(source / f'{label}_retargeted_mask.png'), cv2.IMREAD_GRAYSCALE)
        alpha, _ = refine_actor_edges(cv2.imread(str(raw)), coarse)
        mask = out / f'{label}_mask.png'
        cv2.imwrite(str(mask), alpha)
        shutil.copy2(raw, out / raw.name)
        stats = composite(folder / f'{label}.png', raw, mask, out / f'{label}_composite.png')
        state['stages'][f'{label}_composite'] = {'file': f'{label}_composite.png', **stats}
    shutil.copy2(source / 'placement.json', out / 'placement.json')
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-framerate', '16', '-i', str(out / 'locked_composite/%04d.png'),
                    '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p', str(out / 'locked_composite.mp4')], check=True)
    state['matte_revision'] = {'source': str(source), 'new_generation': False,
                             'note': 'Original Wan inputs unchanged; repaired composite mattes and keyframe exports only'}
    write(out / 'state.json', state)
    result = {'approved': False, 'frames': len(reports), 'outside_mask_equal': all(r['outside_mask_equal'] for r in reports),
              'identity_all_frames_passed': all(r['passed'] for r in identities),
              'identities': identities, 'matte_frames': reports, 'new_generation': False}
    write(out / 'result.json', result)
    write(ROOT / 'docs/locations/retarget-refined-camera-proof.json', evaluate(folder, out.name))
    print('Completed separate matte revision; review actual video before any acceptance', flush=True)


if __name__ == '__main__':
    main()
