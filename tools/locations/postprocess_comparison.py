"""Decode, segment, composite and measure both real comparison takes without any new video generation."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import detect, settings, store
from tools.locations.metrics import background_metrics, composite
from tools.locations.evaluate_proof import adherence, landmarks, load8


def save(path, data):
    temp = path.with_suffix('.tmp')
    temp.write_text(json.dumps(data, indent=2) + '\n')
    temp.replace(path)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--shot', type=Path, required=True)
    ap.add_argument('--attempt', default='proof_compare01')
    ap.add_argument('--seg-python', default=str(Path.home() / 'venvs/ai/bin/python'))
    ap.add_argument('--report-out', type=Path, default=ROOT / 'docs/locations/S020-fair-comparison.json')
    ap.add_argument('--takes', nargs='+', choices=['wan_flf', 'wan_fun_control'], default=['wan_flf', 'wan_fun_control'])
    args = ap.parse_args()
    folder = args.shot.resolve()
    proof = folder / args.attempt
    shot = json.loads((folder / 'shot.json').read_text())
    state = json.loads((proof / 'state.json').read_text())
    report_path = proof / 'review_metrics.json'
    report = json.loads(report_path.read_text()) if report_path.exists() else {'takes': {}, 'source': args.attempt}
    s = settings.load()
    frames = shot['range']['last'] - shot['range']['first'] + 1
    samples = sorted({round(f * (frames - 1)) + shot['range']['first'] for f in [0, .25, .5, .75, 1]})
    track = json.loads((folder / 'camera_track.json').read_text())
    points = landmarks(folder, track, shot)
    refs = [store.abs_media(p) for p in store.get_character('bench_walk', 'maryam')['refs']]
    detect.ensure_models()
    for name in args.takes:
        if name in report['takes']:
            continue
        try:
            item = state['stages'][name]
            dest = proof / name
            dest.mkdir(exist_ok=True)
            raw = dest / 'frames'
            raw.mkdir(exist_ok=True)
            subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-i', str(proof / item['file']), '-vsync', '0',
                            '-start_number', str(shot['range']['first']), str(raw / '%04d.png')], check=True)
            actual = sorted(raw.glob('*.png'))
            if len(actual) != frames:
                raise ValueError(f'Native output frame count differs: {len(actual)} != {frames}')
            cap = cv2.VideoCapture(str(proof / item['file']))
            fps = cap.get(cv2.CAP_PROP_FPS)
            cap.release()
            if abs(fps - shot['range']['fps']) > .001:
                raise ValueError(f'Native rate differs: {fps} != {shot["range"]["fps"]}')
            masks = dest / 'masks'
            subprocess.run([args.seg_python, str(ROOT / 'tools/locations/segment_actor.py'), '--input', str(raw),
                            '--out', str(masks)], check=True)
            identity, pixels, rows = [], [], []
            for path in actual:
                frame = int(path.stem)
                output = dest / 'composite' / path.name
                pixels.append(composite(folder / 'rgb_clean' / path.name, path, masks / path.name, output,
                                         [p / path.name for p in (folder / 'mattes').glob('occ.*')]))
                faces = detect.analyze(str(output), {'maryam': refs}).get('faces', [])
                sims = [f.get('sims', {}).get('maryam', -1) for f in faces]
                identity.append({'frame': frame, 'faces': len(faces), 'similarity': max(sims, default=-1),
                                 'passed': len(faces) == 1 and max(sims, default=-1) >= .42})
                if frame not in samples:
                    continue
                clean, take, pasted = load8(folder / 'rgb_clean' / path.name), load8(path), load8(output)
                mask = cv2.imread(str(masks / path.name), cv2.IMREAD_GRAYSCALE)
                for actor in (folder / 'mattes').glob(f'actor.*/{path.name}'):
                    mask = cv2.bitwise_or(mask, cv2.imread(str(actor), cv2.IMREAD_GRAYSCALE))
                rows.append({'frame': frame, 'raw_background': background_metrics(clean, take, mask),
                             'composited_background': background_metrics(clean, pasted, mask),
                             'raw_camera': adherence(clean, take, mask, track[frame - shot['range']['first']], points,
                                                     shot['camera']['sensor_height_mm']),
                             'composited_camera': adherence(clean, pasted, mask, track[frame - shot['range']['first']], points,
                                                            shot['camera']['sensor_height_mm'])})
            subprocess.run([s['ffmpeg'], '-y', '-v', 'error', '-framerate', str(fps), '-start_number', str(shot['range']['first']),
                            '-i', str(dest / 'composite/%04d.png'), '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p',
                            str(dest / 'composite.mp4')], check=True)
            report['takes'][name] = {'status': 'measured', 'native_fps': fps, 'frames': frames, 'identity': identity,
                                      'all_identity_passed': all(r['passed'] for r in identity), 'samples': rows,
                                      'lossless_outside_mask_equal_all_frames': all(r['outside_mask_equal'] for r in pixels),
                                      'mean_masked_ssim_raw': float(np.mean([r['raw_background']['masked_ssim'] for r in rows])),
                                      'mean_masked_ssim_composite': float(np.mean([r['composited_background']['masked_ssim'] for r in rows]))}
        except Exception as exc:
            report['takes'][name] = {'status': 'failed_processing_or_quality', 'error': str(exc)}
        save(report_path, report)
        print(name, report['takes'][name]['status'], flush=True)
    report['app_gate'] = {'passed': False, 'reason': 'Review camera landmark coverage, actor placement, audiovisual quality and locked dialogue proof.'}
    save(report_path, report)
    save(args.report_out, report)


if __name__ == '__main__':
    main()
