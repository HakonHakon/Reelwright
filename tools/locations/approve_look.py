"""Freeze a reviewed camera look after native motion and structural checks, separately from the app gate."""
import argparse
import datetime as dt
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tools.locations.versions import assert_unapproved, digest, tree_files, verify, version_lock


def approve(path, review_path):
    path, review_path = Path(path).resolve(), Path(review_path).resolve()
    folder = path.parent
    look = json.loads(path.read_text())
    review = json.loads(review_path.read_text())
    if review.get('look_key') != look['key'] or not review.get('reviewer'):
        raise ValueError('Review must identify this camera look and its reviewer')
    for key in ['sampled_visual_motion', 'actor_free', 'layout_retained', 'no_visible_projection_seams']:
        if review.get('checks', {}).get(key) is not True:
            raise ValueError(f'Missing look review: {key}')
    native = json.loads((folder / 'native_preview/report.json').read_text())
    layout = json.loads((folder / 'native_preview/layout_review.json').read_text())
    shot_folder = Path(review['shot_folder']).resolve()
    shot = json.loads((shot_folder / 'shot.json').read_text())
    frames = list(range(shot['range']['first'], shot['range']['last'] + 1))
    if (native['frames'] != frames or native['fps'] != shot['range']['fps'] or
            not native['source_blend_unchanged'] or not layout['all_layout_checks_passed'] or
            [r['frame'] for r in layout['frames']] != frames):
        raise ValueError('Complete native camera/layout evidence is required')
    if look['location'] != shot['location'] or look['image'] != shot['image'] or look['light'] != shot['light']:
        raise ValueError('Look review belongs to a different shot binding')
    version = ROOT / 'studio_data/locations' / look['location']['id'] / look['location']['version']
    blend = version / f'{look["location"]["id"]}_{look["location"]["version"]}.blend'
    if not verify(version)['passed'] or digest(blend) != look['source_blend_sha256']:
        raise ValueError('Frozen source geometry changed')
    for item in look['files']:
        asset = (folder / item['path']).resolve()
        if not asset.is_relative_to(folder) or digest(asset) != item['sha256']:
            raise ValueError('Look input changed')
    with version_lock(folder):
        assert_unapproved(folder)
        look['approved'] = True
        look['approved_camera_track_sha256'] = digest(shot_folder / 'camera_track.json')
        path.write_text(json.dumps(look, indent=2) + '\n')
        approval = {'schema_version': 1, 'kind': 'camera_look', 'look_key': look['key'],
                    'approved_at': dt.datetime.now(dt.timezone.utc).isoformat(), 'evidence': review,
                    'scope': 'This location version, light, image size and evaluated camera move only. App gate is separate.',
                    'files': tree_files(folder)}
        (folder / 'approval.json').write_text(json.dumps(approval, indent=2) + '\n')
    return verify(folder)


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--look', type=Path, required=True)
    ap.add_argument('--review', type=Path, required=True)
    args = ap.parse_args()
    print(json.dumps(approve(args.look, args.review), indent=2))
