"""Test existing Qwen 2511 on depth-controlled bodies; retain every unapproved source/output."""
import json
from pathlib import Path
import sys
import time
import subprocess

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import beatfilm, settings, store, workflows
from tools.locations.blender_job import gpu_slot
from tools.locations.proof import write
from tools.locations.versions import digest


def main():
    # Explicit dependency: never share the GPU with the earlier proof worker or duplicate its prompts.
    while True:
        status = subprocess.check_output(['systemctl', '--user', 'show', 'reelwright-location-controlled-actor.service',
                                          '-p', 'ActiveState'], text=True).strip()
        if status not in ('ActiveState=active', 'ActiveState=activating', 'ActiveState=deactivating'):
            break
        time.sleep(15)
    folder = ROOT / 'studio_data/locations/_shots/demo/e3/S020'
    source = folder / 'controlled_actor01'
    out = folder / 'controlled_actor02'
    out.mkdir(exist_ok=True)
    state_path = out / 'state.json'
    state = json.loads(state_path.read_text()) if state_path.exists() else {'stages': {}}
    if state.get('active_stage'):
        raise RuntimeError('Inspect exact previous Comfy prompt before recovering')
    actor = store.get_character('bench_walk', 'maryam')
    profile = next(store.abs_media(p) for p in actor['refs'] if 'profile_left' in p)
    shot = json.loads((folder / 'shot.json').read_text())
    prompt = ('Edit image 1 in place. Image 1 specifies the exact camera, body scale and body position. '
              'The woman has her head turned fully to screen LEFT, in strict left profile, nose points left, '
              'only one eye visible, looking horizontally out the left edge at another actor. '
              'Match the facial identity, side-facing head angle, messy bun hairstyle, bare arms and olive green '
              'tank top of the real woman in image 2. Image 2 is an identity/wardrobe/head-angle reference only. '
              'Keep the woman in image 1 at exactly the same body position, head centre and head size. '
              'Keep image 1 full-frame camera and framing: her head remains small on the left, with the large empty '
              'right half of the room visible. Her body continues naturally down through the bottom edge. '
              'Complete her natural human neck, arms and hands using realistic skin; replace all orange surfaces '
              'with natural skin or the olive tank top. Bare head, bare ears, unobstructed face. '
              'Calm serious listening expression, closed mouth. Preserve the room and full image dimensions.')
    with gpu_slot():
        for index, label in enumerate(['first', 'last']):
            if label in state['stages']:
                continue
            c = beatfilm._comfy(settings.load())
            base = source / f'{label}_controlled.png'
            uploaded = [c.upload(str(path), f'actor02_{label}_{i}.png') for i, path in enumerate([base, Path(profile)])]
            graph = workflows.qwen2511_image(settings.load(), prompt, 80208031 + index,
                                             shot['image']['width'], shot['image']['height'], 1,
                                             ref_images=uploaded, prefix='locations/controlled_actor_repair')
            write(out / f'{label}_workflow.json', graph)
            state.update(active_stage=label, client_id=c.client_id)
            write(state_path, state)
            result = c.run(graph)
            dest = out / f'{label}.png'
            c.download(result['images'][0], str(dest))
            state['stages'][label] = {'source_sha256': digest(base), 'sha256': digest(dest), 'prompt_ids': c.run_log}
            state.pop('active_stage', None)
            write(state_path, state)
            print('Completed unapproved Qwen2511 repair', label, flush=True)
    write(out / 'result.json', {'approved': False, 'state': state,
                               'remaining': 'Actual framing, likeness, wardrobe, gaze, scale and contact review'})


if __name__ == '__main__':
    main()
