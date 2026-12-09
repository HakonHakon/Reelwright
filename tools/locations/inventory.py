"""Record installed capabilities without mistaking node availability for a successful model run."""
from __future__ import annotations

import argparse
import datetime as dt
import json
from pathlib import Path
import re
import shutil
import subprocess
import urllib.request

ROOT = Path(__file__).resolve().parents[2]


def get(base, endpoint):
    with urllib.request.urlopen(base.rstrip('/') + endpoint, timeout=120) as response:
        return json.load(response)


def options(spec):
    if not isinstance(spec, (list, tuple)) or not spec:
        return []
    if isinstance(spec[0], list):
        return spec[0]
    if spec[0] == 'COMBO' and len(spec) > 1 and isinstance(spec[1], dict):
        return spec[1].get('options', [])
    return []


def inventory(base, comfy_root):
    result = {'schema_version': 1, 'recorded_at': dt.datetime.now(dt.timezone.utc).isoformat(),
              'base_url': base, 'errors': [], 'runtime_verified': False,
              'verification_note': 'Installed/reachable is not runtime-tested or a VRAM fit guarantee.'}
    try:
        result['system'] = get(base, '/system_stats')
        result['queue'] = get(base, '/queue')
        nodes = get(base, '/object_info')
    except Exception as exc:
        result['errors'].append(str(exc))
        nodes = {}
    result['node_count'] = len(nodes)
    result['nodes'] = sorted(nodes)
    models = {}
    for name, info in nodes.items():
        for section in ('required', 'optional'):
            for field, spec in (info.get('input', {}).get(section) or {}).items():
                values = [str(v) for v in options(spec) if isinstance(v, str)
                          and re.search(r'\.(safetensors|gguf|pt|pth|bin|ckpt)$', v, re.I)]
                if values:
                    models[f'{name}.{field}'] = sorted(values)
    result['model_options'] = models
    files = []
    model_root = comfy_root / 'models'
    if model_root.is_dir():
        for p in sorted(model_root.rglob('*')):
            if p.is_file() and p.suffix.lower() in ('.safetensors', '.gguf', '.pt', '.pth', '.bin', '.ckpt'):
                files.append({'path': str(p.relative_to(comfy_root)), 'bytes': p.stat().st_size})
    result['model_files'] = files
    result['custom_nodes'] = sorted(p.name for p in (comfy_root / 'custom_nodes').glob('*')
                                    if p.is_dir() and p.name != '__pycache__')
    patterns = {
        'wan_flf': (r'WanFirstLastFrame', r'wan2[._]2.*i2v'),
        'wan_fun_control': (r'Wan.*(FunControl|ControlToVideo)', r'wan.*(fun.*control|control.*fun)'),
        'wan_fun_camera': (r'Wan.*(FunCamera|Camera)', r'wan.*(fun.*camera|camera.*fun)'),
        'uni3c': (r'uni3c', r'uni3c'),
        'ltx': (r'LTX', r'ltx.*2[._]3'),
        'ltx_control': (r'LTX.*(Control|ICLoRA)', r'ltx.*(depth|canny|pose|control|ic.?lora)'),
        'depth': (r'(DepthAnything|Depth.*Preprocessor|VideoDepth)', r'depth.*anything|vda|videodepth'),
        'image_control': (r'ControlNet', r'(z.?image|flux|qwen).*(control|depth|canny)'),
        'infinitetalk': (r'InfiniteTalk', r'infinitetalk'),
        'panorama': (r'panorama|equirect', r'panorama|equirect'),
        'segmentation': (r'SAM2|BiRefNet|RMBG|SegmentAnything', r'sam2|birefnet|rmbg'),
    }
    choices = sorted({v for values in models.values() for v in values})
    capabilities = {}
    for key, (node_pattern, weight_pattern) in patterns.items():
        found_nodes = [n for n in nodes if re.search(node_pattern, n, re.I)]
        weights = [v for v in choices if re.search(weight_pattern, v, re.I)]
        disk = [f['path'] for f in files if re.search(weight_pattern, f['path'], re.I)]
        capabilities[key] = {'nodes': found_nodes, 'selectable_weights': weights, 'disk_weights': disk,
                             'status': 'candidate' if found_nodes and (weights or disk) else 'incomplete_or_missing',
                             'runtime_test': 'not_run', 'vram_fit': 'unverified'}
    result['capabilities'] = capabilities
    blender = shutil.which('blender')
    if not blender and (Path.home() / '.local/bin/blender').exists():
        blender = str(Path.home() / '.local/bin/blender')
    result['blender'] = {'path': blender, 'runtime_test': 'not_run'}
    if blender:
        p = subprocess.run([blender, '-b', '--version'], capture_output=True, text=True, timeout=30)
        result['blender'].update(version=p.stdout.splitlines()[:2], returncode=p.returncode)
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--host', default='http://127.0.0.1:8188')
    ap.add_argument('--comfy-root', type=Path, default=Path.home() / 'ComfyUI')
    ap.add_argument('--out', type=Path, default=ROOT / 'docs/locations/inventory.json')
    args = ap.parse_args()
    report = inventory(args.host, args.comfy_root)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps({'report': str(args.out), 'node_count': report['node_count'],
                      'capabilities': {k: {'status': v['status'], 'weights': v['selectable_weights']}
                                       for k, v in report['capabilities'].items()}, 'errors': report['errors']}, indent=2))
    return 1 if report['errors'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
