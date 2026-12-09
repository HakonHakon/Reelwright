"""Person segmentation with torchvision's official DeepLabV3 weights; CPU, isolated from ComfyUI VRAM."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tools.locations.masks import isolate_actor, isolate_cast

from PIL import Image, ImageFilter
import numpy as np
import torch
from torchvision.models.segmentation import DeepLabV3_ResNet50_Weights, deeplabv3_resnet50


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--input', type=Path, required=True)
    ap.add_argument('--out', type=Path, required=True)
    ap.add_argument('--blocking-mask', type=Path)
    ap.add_argument('--cast-guides', type=Path, nargs='+', help='Blocking silhouettes for all intended visible actors')
    ap.add_argument('--guide-root', type=Path, help='Per-frame matte root for a moving camera')
    ap.add_argument('--cast-ids', nargs='+', help='Actor IDs whose per-frame mattes must be retained')
    args = ap.parse_args()
    if bool(args.guide_root) != bool(args.cast_ids) or (args.guide_root and args.cast_guides):
        ap.error('Use either fixed cast guides or a guide root with cast IDs')
    torch.set_num_threads(4)
    weights = DeepLabV3_ResNet50_Weights.DEFAULT
    model = deeplabv3_resnet50(weights=weights).eval().cpu()
    files = sorted(args.input.glob('*.png')) if args.input.is_dir() else [args.input]
    args.out.mkdir(parents=True, exist_ok=True)
    transform = weights.transforms()
    report_path = args.out / 'segmentation.json'
    reports = json.loads(report_path.read_text()) if report_path.exists() else []
    for path in files:
        dest = args.out / path.name
        if dest.exists():
            continue
        image = Image.open(path).convert('RGB')
        with torch.inference_mode():
            prediction = model(transform(image).unsqueeze(0))['out'][0].argmax(0)
        mask = Image.fromarray((prediction.numpy() == 15).astype(np.uint8) * 255).resize(image.size, Image.Resampling.NEAREST)
        blocking = Image.open(args.blocking_mask).convert('L').resize(image.size) if args.blocking_mask else None
        guide_paths = ([args.guide_root / f'actor.{cid}' / path.name for cid in args.cast_ids]
                       if args.guide_root else args.cast_guides)
        if guide_paths:
            guides = [np.asarray(Image.open(guide).convert('L').resize(image.size)) for guide in guide_paths]
            cleaned, components = isolate_cast(np.asarray(mask), guides)
        else:
            cleaned, components = isolate_actor(np.asarray(mask), np.asarray(blocking) if blocking else None)
        mask = Image.fromarray(cleaned)
        fraction = float((np.asarray(mask) > 0).mean())
        if not .01 < fraction < .85:
            raise RuntimeError(f'Invalid person coverage {fraction:.3f} in {path}')
        if args.blocking_mask:
            blocked = np.asarray(blocking) > 0
            detected = np.asarray(mask) > 0
            overlap = float((blocked & detected).sum() / max(1, blocked.sum()))
            if overlap < .2:
                raise RuntimeError(f'Actor misses stand-in placement: overlap {overlap:.3f}')
        mask = mask.filter(ImageFilter.MaxFilter(7))
        mask.save(dest)
        reports.append({'file': path.name, 'coverage': fraction, 'model': weights.url, 'components': components})
        print('Segmented', path.name, fraction, flush=True)
    (args.out / 'segmentation.json').write_text(json.dumps(reports, indent=2) + '\n')


if __name__ == '__main__':
    main()
