"""Generate immutable room source candidates using Beat film's existing local empty-set code."""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from studio import beatfilm, prompts, settings

DEFAULT_ROOM = ('A small rectangular boxing training room, matte muted blue walls, pale worn wooden floor, '
                'one simple wooden bench against the left wall, a large rectangular window on the far wall, '
                'a single open doorway on the right wall showing a short corridor. '
                'No boxing ring, no ropes. Simple sparse furnishings. Two walls and their floor junctions '
                'clearly visible, straight verticals, 24 mm lens, deep focus, soft natural daylight.')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--id', default='blue_training_room')
    ap.add_argument('--name')
    ap.add_argument('--palette', default='muted blue, pale wood, warm daylight')
    ap.add_argument('--description', default=DEFAULT_ROOM)
    ap.add_argument('--count', type=int, default=8)
    ap.add_argument('--seed', type=int, default=80203000)
    ap.add_argument('--width', type=int, default=1536)
    ap.add_argument('--height', type=int, default=864)
    args = ap.parse_args()
    if not args.id or any(c not in 'abcdefghijklmnopqrstuvwxyz0123456789_' for c in args.id):
        ap.error('id must contain lowercase letters, digits or underscores')
    if not 1 <= args.count <= 12:
        ap.error('count must be 1..12')
    folder = Path(settings.DATA_ROOT) / 'locations' / args.id
    source = folder / 'source'
    source.mkdir(parents=True, exist_ok=True)
    (folder / 'notes').mkdir(exist_ok=True)
    s = settings.load()
    s['film'] = {**(s.get('film') or {}), 'image_engine': 'local'}
    prompt = prompts.location_plate_prompt({'name': args.name or 'Boxing training room', 'description': args.description,
                                           'palette': args.palette}, 'day',
                                          {'style': {'look': 'realistic architectural photograph'}, 'characters': []})
    spec = {'id': args.id, 'name': args.name or 'Blue training room', 'units': 'm', 'route': None,
            'versions': {}, 'light_presets': ['day', 'night'],
            'scale_source': 'assumed dimensions, to be annotated after source selection',
            'evidence': {'visible': [], 'inferred': [], 'invented': []},
            'source_status': 'candidates', 'source_prompt': prompt}
    location_path = folder / 'location.json'
    if not location_path.exists():
        location_path.write_text(json.dumps(spec, indent=2) + '\n')
    for index in range(args.count):
        stem = f'candidate_{index:02d}'
        record = source / f'{stem}.json'
        if record.exists():
            old = json.loads(record.read_text())
            if old['prompt'] != prompt or old['seed'] != args.seed + index:
                raise RuntimeError('Source records are immutable; use a new location id for a changed prompt/seed')
            if not (source / old['file']).is_file():
                raise RuntimeError(f'Missing recorded original: {old["file"]}')
            print('Already complete:', stem, flush=True)
            continue
        if list(source.glob(stem + '_*.png')):
            raise RuntimeError(f'Unrecorded source {stem} exists; inspect it before resuming')
        print(f'Generating {index + 1}/{args.count}, seed={args.seed + index}', flush=True)
        paths = beatfilm.gen_plate(s, prompt, args.seed + index, (args.width, args.height), 1, str(source), stem)
        path = Path(paths[0])
        data = {'file': path.name, 'seed': args.seed + index, 'prompt': prompt,
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'generated_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                'engine': 'local Z-Image via studio.beatfilm.gen_plate',
                'size': [args.width, args.height]}
        record.write_text(json.dumps(data, indent=2) + '\n')
        print('Saved', path, flush=True)
    from PIL import Image, ImageDraw
    sheet = Image.new('RGB', (1280, 216 * ((args.count + 3) // 4)), '#111111')
    draw = ImageDraw.Draw(sheet)
    for index in range(args.count):
        data = json.loads((source / f'candidate_{index:02d}.json').read_text())
        with Image.open(source / data['file']) as image:
            image.thumbnail((320, 180))
            x, y = (index % 4) * 320, (index // 4) * 216
            sheet.paste(image, (x, y))
            draw.text((x + 8, y + 184), f'Candidate {index:02d}', fill='white')
    sheet.save(folder / 'notes/candidates.jpg')
    (source / 'LICENSE.txt').write_text('Generated locally using the installed Z-Image model.\n'
                                      'Model licence governs use; no third-party source photograph or asset used.\n')
    print('Source batch complete; select and annotate a candidate before building.', flush=True)


if __name__ == '__main__':
    main()
