"""Actual CPU COLMAP pose/structure test on the generated room walkthrough, isolated package target."""
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.runtime/locations/pycolmap'))
sys.path.insert(0, str(ROOT))
import pycolmap
from tools.locations.proof import write


def main():
    route = ROOT / 'studio_data/locations/blue_training_room/routes/generated_walkthrough'
    result_path = route / 'sfm_result.json'
    if result_path.exists():
        raise RuntimeError('Reconstruction result exists; inspect it before any repeat')
    feasibility = json.loads((route / 'input_consistency.json').read_text())
    if not feasibility['input_feasibility_passed']:
        raise RuntimeError('Input rejected before reconstruction')
    out = route / 'colmap'
    out.mkdir(exist_ok=True)
    database = out / 'database.db'
    if database.exists():
        raise RuntimeError('Existing COLMAP database retained; inspect stage before recovery')
    names = [f'{i:04d}.png' for i in range(1, 50, 4)]
    reader = pycolmap.ImageReaderOptions()
    reader.camera_model = 'PINHOLE'
    spec = json.loads((ROOT / 'studio_data/locations/blue_training_room/v002/build_spec.json').read_text())
    ref = spec['reference_camera']
    focal = 768 * ref['lens_mm'] / ref['sensor_width_mm']
    reader.camera_params = f'{focal},{focal},384,216'
    extraction = pycolmap.FeatureExtractionOptions()
    extraction.num_threads = 4
    extraction.sift.max_num_features = 3000
    matching = pycolmap.FeatureMatchingOptions()
    matching.num_threads = 4
    options = pycolmap.IncrementalPipelineOptions()
    options.num_threads = 4
    options.random_seed = 80209001
    options.max_runtime_seconds = 120
    options.ba_refine_focal_length = False
    options.ba_refine_extra_params = False
    start = time.monotonic()
    write(out / 'config.json', {'pycolmap': pycolmap.__version__, 'frames': names, 'device': 'CPU',
          'camera_params': reader.camera_params, 'intrinsic_source': 'assumed camera fit to original source, fixed focal',
          'mapper': 'default geometry thresholds, 120s maximum mapping runtime',
          'source_sha256': feasibility['source_sha256']})
    pycolmap.extract_features(database, route / 'frames', names, pycolmap.CameraMode.SINGLE,
                               reader_options=reader, extraction_options=extraction, device=pycolmap.Device.cpu)
    pycolmap.match_exhaustive(database, matching_options=matching, device=pycolmap.Device.cpu)
    models = pycolmap.incremental_mapping(database, route / 'frames', out / 'models', options=options)
    entries = []
    for key, model in models.items():
        model.export_PLY(out / f'model_{key}.ply')
        entries.append({'id': key, 'registered_images': model.num_reg_images(), 'points3D': model.num_points3D(),
                        'mean_reprojection_error_px': model.compute_mean_reprojection_error()})
    report = {'route': '6C actual generated-video multi-view SfM', 'pycolmap': pycolmap.__version__,
              'device': 'CPU', 'input_images': len(names), 'elapsed_seconds': time.monotonic() - start,
              'models': entries, 'source_sha256': feasibility['source_sha256'],
              'full_room_accepted': False, 'dense_reconstruction': 'not_run',
              'next': 'Inspect actual models and images before dense reconstruction; sparse structure alone is not a room'
                      if entries else 'No usable sparse model; current generated input failed reconstruction'}
    write(result_path, report)
    write(ROOT / 'docs/locations/walkthrough-sfm.json', report)
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    main()
