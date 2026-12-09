"""Run actual COLMAP CUDA dense reconstruction of the independently generated walkthrough."""
import json
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.runtime/locations/pycolmap-cuda'))
sys.path.insert(0, str(ROOT))
import pycolmap
from tools.locations.blender_job import gpu_slot, prepare_gpu
from tools.locations.proof import write


def main():
    while True:
        state = subprocess.check_output(['systemctl', '--user', 'show', 'reelwright-location-restyle-native-render.service',
                                         '-p', 'ActiveState'], text=True).strip()
        if state not in ('ActiveState=active', 'ActiveState=activating', 'ActiveState=deactivating'):
            break
        time.sleep(15)
    route = ROOT / 'studio_data/locations/blue_training_room/routes/generated_walkthrough'
    out = route / 'dense'
    if (out / 'result.json').exists():
        raise RuntimeError('Dense reconstruction already has a result; retain evidence')
    out.mkdir(exist_ok=True)
    ledger = out / 'state.json'
    state = json.loads(ledger.read_text()) if ledger.exists() else {'stages': {}}
    if state.get('active_stage'):
        raise RuntimeError('Inspect actual dense worker before recovering a pending stage')
    if not pycolmap.has_cuda:
        raise RuntimeError('Isolated CUDA wheel did not load CUDA support')
    start = time.monotonic()
    if not state['stages'].get('undistort'):
        pycolmap.undistort_images(out, route / 'colmap/models/0', route / 'frames', num_threads=4)
        state['stages']['undistort'] = True
        write(ledger, state)
    options = pycolmap.PatchMatchOptions()
    options.max_image_size = 768
    options.num_threads = 4
    options.cache_size = 2
    options.gpu_index = '0'
    if not state['stages'].get('patch_match'):
        with gpu_slot():
            prepare_gpu()
            state['active_stage'] = 'patch_match'
            write(ledger, state)
            pycolmap.patch_match_stereo(out, options=options)
            state['stages']['patch_match'] = True
            state.pop('active_stage', None)
            write(ledger, state)
    if not state['stages'].get('fusion'):
        fusion = pycolmap.StereoFusionOptions()
        fusion.num_threads = 4
        pycolmap.stereo_fusion(out / 'fused.ply', out, options=fusion, output_type='ply')
        state['stages']['fusion'] = True
        write(ledger, state)
    if not state['stages'].get('mesh'):
        mesh = pycolmap.PoissonMeshingOptions()
        mesh.depth = 10
        mesh.num_threads = 4
        pycolmap.poisson_meshing(out / 'fused.ply', out / 'mesh.ply', options=mesh)
        state['stages']['mesh'] = True
        write(ledger, state)
    report = {'pycolmap': pycolmap.__version__, 'cuda': pycolmap.has_cuda,
              'current_invocation_elapsed_seconds': time.monotonic() - start, 'stages': state['stages'],
              'source': 'actual 13-view generated walkthrough COLMAP model, not the assembled room',
              'full_room_accepted': False,
              'remaining': 'Align assumed metric scale and first camera; render identical three views and score geometry/holes/editability',
              'limitations': 'AI views may drift. Poisson interpolates between observations; unseen surfaces remain unverified.'}
    # A successful mesher invocation can still emit an empty PLY after density trimming.
    with (out / 'mesh.ply').open('rb') as file:
        for _ in range(100):
            line = file.readline().decode('ascii').strip()
            if line.startswith('element vertex '):
                report['mesh_vertices'] = int(line.split()[-1])
            if line.startswith('element face '):
                report['mesh_faces'] = int(line.split()[-1])
            if line == 'end_header':
                break
    report['mesh_usable'] = bool(report.get('mesh_vertices') and report.get('mesh_faces'))
    if not report['mesh_usable']:
        report['remaining'] = 'Default Poisson density trim produced an empty mesh. Inspect support and a separately named diagnostic trim before any route acceptance.'
    write(out / 'result.json', report)
    write(ROOT / 'docs/locations/walkthrough-dense.json', report)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    main()
