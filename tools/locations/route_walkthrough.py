"""Try the plan's locally generated multi-view input and measure rigid-scene consistency.

This is a feasibility filter before reconstruction, never evidence for unseen room surfaces.
"""
import json
from pathlib import Path
import subprocess
import sys
import time

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, settings, workflows
from tools.locations.blender_job import gpu_slot
from tools.locations.proof import write
from tools.locations.versions import digest


def rigid_pair(a, b):
    sift = cv2.SIFT_create(nfeatures=3000)
    ka, da = sift.detectAndCompute(cv2.cvtColor(a, cv2.COLOR_BGR2GRAY), None)
    kb, db = sift.detectAndCompute(cv2.cvtColor(b, cv2.COLOR_BGR2GRAY), None)
    if da is None or db is None:
        return {'passed': False, 'matches': 0}
    matches = [pair[0] for pair in cv2.BFMatcher().knnMatch(da, db, k=2)
               if len(pair) == 2 and pair[0].distance < .7 * pair[1].distance]
    if len(matches) < 16:
        return {'passed': False, 'matches': len(matches)}
    pa = np.float32([ka[m.queryIdx].pt for m in matches])
    pb = np.float32([kb[m.trainIdx].pt for m in matches])
    f, mask = cv2.findFundamentalMat(pa, pb, cv2.USAC_MAGSAC, 1., .999, 10000)
    if f is None or mask is None or f.shape != (3, 3):
        return {'passed': False, 'matches': len(matches), 'reason': 'No robust fundamental matrix'}
    good = mask.ravel().astype(bool)
    h, hm = cv2.findHomography(pa, pb, cv2.RANSAC, 1.)
    planar = float(hm.mean()) if hm is not None else 0.
    ratio = float(good.mean())
    # An almost pure homography supplies no demonstrated depth baseline, even if correspondences fit well.
    parallax = float(np.median(np.linalg.norm(pa[good] - pb[good], axis=1))) if good.any() else 0.
    return {'passed': bool(ratio >= .8 and good.sum() >= 50 and planar < .9 and parallax >= 3),
            'matches': len(matches), 'rigid_inliers': int(good.sum()), 'rigid_inlier_fraction': ratio,
            'homography_inlier_fraction': planar, 'median_displacement_px': parallax,
            'fundamental': f.tolist(),
            'note': 'Pair feasibility only; no metric scale, complete-room geometry or reconstruction acceptance'}


def main():
    dependency = 'reelwright-location-controlled-actor-repair.service'
    while True:
        state = subprocess.check_output(['systemctl', '--user', 'show', dependency, '-p', 'ActiveState'], text=True).strip()
        if state not in ('ActiveState=active', 'ActiveState=activating', 'ActiveState=deactivating'):
            break
        time.sleep(15)
    out = ROOT / 'studio_data/locations/blue_training_room/routes/generated_walkthrough'
    out.mkdir(parents=True, exist_ok=True)
    source = ROOT / 'studio_data/locations/blue_training_room/source/candidate_00.png'
    if not source.exists():
        # Resolve from the actual saved build input instead of assuming the generator's file naming convention.
        version = ROOT / 'studio_data/locations/blue_training_room/v002'
        spec = json.loads((version / 'build_spec.json').read_text())
        source = version / spec['source_image']
    state_path = out / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {}
    if state.get('active_stage'):
        raise RuntimeError('Inspect actual existing queue/history before recovery')
    if not state.get('generation'):
        with gpu_slot():
            s = settings.load()
            s['wan'] = {**s['wan'], 'width': 768, 'height': 432, 'interpolate': 1}
            c = beatfilm._comfy(s)
            uploaded = c.upload(str(source), 'location_route_walkthrough_source.png')
            graph = workflows.wan_i2v(s, 'A slow architectural camera dolly and gentle orbit to the right through '
                'this empty blue room. Continuous physical camera motion, stable solid walls, window, doorway and '
                'wood floor, revealing the same room from a new angle. Static furniture and lighting. Unoccupied room.',
                uploaded, 49, 80209001, prefix='locations/route_walkthrough', interp_model=None)
            write(out / 'workflow.json', graph)
            state.update(active_stage='generation', client_id=c.client_id, source_sha256=digest(source))
            write(state_path, state)
            result = c.run(graph)
            c.download(result['videos'][0], str(out / 'walkthrough.mp4'))
            state['generation'] = {'prompt_ids': c.run_log, 'sha256': digest(out / 'walkthrough.mp4')}
            state.pop('active_stage', None)
            write(state_path, state)
    frames_dir = out / 'frames'
    frames_dir.mkdir(exist_ok=True)
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(out / 'walkthrough.mp4'), '-fps_mode', 'passthrough',
                    str(frames_dir / '%04d.png')], check=True)
    paths = sorted(frames_dir.glob('*.png'))
    if len(paths) != 49:
        raise RuntimeError(f'Wrong native frame count {len(paths)}')
    sample = [0, 12, 24, 36, 48]
    images = [cv2.imread(str(paths[i])) for i in sample]
    results = [dict(frames=[sample[0] + 1, sample[i] + 1], **rigid_pair(images[0], images[i])) for i in range(1, 5)]
    report = {'route': '6C generated walkthrough input', 'source_sha256': digest(source),
              'native_frames': len(paths), 'pairs': results,
              'input_feasibility_passed': all(r['passed'] for r in results),
              'thresholds': {'minimum_rigid_fraction': .8, 'minimum_inliers': 50,
                             'maximum_homography_fraction': .9, 'minimum_displacement_px': 3},
              'reconstruction': 'not_run; inspect pair results and images before downstream reconstruction',
              'full_room_accepted': False}
    write(out / 'input_consistency.json', report)
    write(ROOT / 'docs/locations/generated-walkthrough-input.json', report)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    main()
