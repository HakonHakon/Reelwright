"""Run the existing local vision checks on actual sampled moving-video frames, beyond face identity."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, settings
from tools.locations.blender_job import gpu_slot, prepare_gpu
from tools.locations.proof import write


def main():
    out = ROOT / 'docs/locations/temporal-performance-checks.json'
    if out.exists():
        raise RuntimeError('Existing temporal review retained; inspect its evidence')
    folder = ROOT / 'studio_data/locations/_shots/demo/e3/S020'
    checks = [
        {'q': 'Is exactly one real woman visible?', 'expect': True},
        {'q': 'Is her visible torso clothed in an olive green tank top?', 'expect': True},
        {'q': 'Is she looking towards a conversation partner off the LEFT edge rather than into the camera?', 'expect': True},
        {'q': 'Are her arms relaxed down, without holding a phone or other handheld object?', 'expect': True},
    ]
    takes = [('flf', 'proof_compare_retarget', 'wan_flf'),
             ('clean_depth', 'proof_compare_retarget', 'wan_fun_control'),
             ('standin_depth', 'proof_compare_standins', 'wan_fun_control')]
    samples = [1, 13, 25, 37, 49]
    items, metadata = [], []
    for name, attempt, arm in takes:
        for frame in samples:
            path = folder / attempt / arm / 'composite' / f'{frame:04d}.png'
            if not path.is_file():
                raise RuntimeError(f'Missing actual sampled frame: {path}')
            items.append((str(path), checks))
            metadata.append({'take': name, 'frame': frame, 'image': str(path)})
    s = settings.load()
    s['film'] = {**(s.get('film') or {}), 'checker': 'ollama:qwen3.6:27b'}
    with gpu_slot():
        prepare_gpu()
        answers = beatfilm.check_many(s, items, details=True)
    results = []
    for meta, answer in zip(metadata, answers):
        results.append({**meta, **answer, 'score': beatfilm.score(checks, answer['answers'])})
    write(out, {'checks': checks, 'samples': results, 'app_gate_passed': False,
                'method': 'Existing local vision checker on five actual composite frames per take; not a claim of full video playback',
                'remaining': 'Compare to direct sampled visual review; wider two-person dialogue/contact proof and temporal review still required'})
    print('Actual temporal vision checks complete; inspect per-take failures rather than relying on identity', flush=True)


if __name__ == '__main__':
    main()
