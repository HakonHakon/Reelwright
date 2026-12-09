"""Repair the observed InfiniteTalk startup transient with the reviewed source during the silent preroll.

No model rerun or temporal resampling: preserve all75 native frame slots and the original audio timing.
"""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import wave

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from studio import settings
from tools.locations.versions import digest
from tools.locations.proof import write


def main():
    folder = ROOT / 'studio_data/locations/_shots/demo/e4/S010_LOCKED'
    keyframe = folder / 'wide_proof02'
    original = folder / 'wide_dialogue01'
    out = folder / 'wide_dialogue01_start_hold'
    if (out / 'result.json').exists():
        raise RuntimeError('Completed startup repair retained')
    state = json.loads((original / 'state.json').read_text())
    if not (state.get('complete') and state['all_identity_passed'] and state['all_contacts_passed']):
        raise RuntimeError('Original proof has not passed its complete identity/contact checks')
    with wave.open(str(original / 'voice.wav')) as wav:
        if wav.getframerate() != 48000 or wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError('Unexpected preroll PCM format')
        if np.any(np.frombuffer(wav.readframes(9600), dtype=np.int16)):
            raise ValueError('Cannot hold the first0.2s if the approved voice input is already speaking')
    out.mkdir(exist_ok=True)
    images = out / 'composite'
    images.mkdir(exist_ok=True)
    factor = cv2.imread(str(keyframe / 'contact_factor.png'), cv2.IMREAD_UNCHANGED)
    checks = []
    for frame in range(1, 76):
        name = f'{frame:04d}.png'
        source = keyframe / 'first_composite.png' if frame <= 5 else original / 'composite' / name
        mask_path = keyframe / 'actor_mask.png' if frame <= 5 else original / 'masks' / name
        shutil.copy2(source, images / name)
        image = cv2.imread(str(images / name), cv2.IMREAD_UNCHANGED)
        plate = cv2.imread(str(folder / 'rgb_clean' / name), cv2.IMREAD_UNCHANGED)
        allowed = (cv2.imread(str(mask_path), cv2.IMREAD_GRAYSCALE) > 0) | (factor < 65535)
        equal = bool(np.array_equal(image[~allowed], plate[~allowed]))
        if not equal:
            raise RuntimeError(f'Startup revision changed protected background at frame{frame}')
        checks.append({'frame': frame, 'source': str(source), 'source_sha256': digest(source),
                       'outside_actor_contact_union_equal': equal})
    shutil.copy2(original / 'voice.wav', out / 'voice.wav')
    ffmpeg = settings.load()['ffmpeg']
    subprocess.run([ffmpeg, '-y', '-v', 'error', '-framerate', '25', '-i', str(images / '%04d.png'),
                    '-i', str(out / 'voice.wav'), '-c:v', 'libx264', '-crf', '18', '-pix_fmt', 'yuv420p',
                    '-c:a', 'aac', '-t', '3', str(out / 'locked_dialogue.mp4')], check=True)
    for path, dest in [(original / 'locked_dialogue.mp4', out / 'original_audio.aac'),
                       (out / 'locked_dialogue.mp4', out / 'repaired_audio.aac')]:
        subprocess.run([ffmpeg, '-y', '-v', 'error', '-i', str(path), '-vn', '-c:a', 'copy', str(dest)], check=True)
    audio_equal = digest(out / 'original_audio.aac') == digest(out / 'repaired_audio.aac')
    if not audio_equal:
        raise RuntimeError('Repaired video audio payload differs; recheck actual audio before approval')
    cap = cv2.VideoCapture(str(out / 'locked_dialogue.mp4'))
    probe = {'frames': int(cap.get(cv2.CAP_PROP_FRAME_COUNT)), 'fps': cap.get(cv2.CAP_PROP_FPS),
             'width': int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), 'height': int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}
    cap.release()
    if probe != state['native_probe']:
        raise RuntimeError('Startup repair changed native timing/size')
    write(out / 'result.json', {'approved': False, 'original_proof': str(original), 'native_probe': probe,
          'replacement_frames': [1, 2, 3, 4, 5], 'reason': 'Observed oversaturated/open-mouth startup before voice; reviewed source held during verified200ms PCM silence',
          'new_model_generation': False, 'temporal_resampling': False, 'audio_payload_unchanged': audio_equal,
          'audio_payload_sha256': digest(out / 'repaired_audio.aac'), 'frames': checks,
          'identity_contact_evidence': 'Source keyframe QA for frames1–5; identical original verified image hashes for frames6–75',
          'remaining': 'Review actual revised transition and final sample before external gate'})
    print('Native startup composite repaired; original model/audio evidence preserved', flush=True)


if __name__ == '__main__':
    main()
