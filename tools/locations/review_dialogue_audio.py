"""Local ASR and waveform checks for the actual muxed dialogue; no claim of direct listening."""
import hashlib
import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

import numpy as np
import requests
from scipy.signal import correlate, resample_poly
import soundfile as sf
import torch
from transformers import WhisperForConditionalGeneration, WhisperProcessor

ROOT = Path(__file__).resolve().parents[2]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--proof', type=Path, default=ROOT / 'studio_data/locations/_shots/demo/e1/D010_LOCKED/proof')
    parser.add_argument('--report-out', type=Path, default=ROOT / 'docs/locations/locked-dialogue-audio-review.json')
    args = parser.parse_args()
    proof = args.proof.resolve()
    report_path = args.report_out.resolve()
    if report_path.exists():
        raise RuntimeError('Review already exists; inspect it instead of rerunning ASR')
    torch.set_num_threads(4)
    model_id = 'openai/whisper-tiny.en'
    response = requests.get(f'https://huggingface.co/api/models/{model_id}', timeout=30)
    response.raise_for_status()
    meta = response.json()
    revision = meta['sha']
    print('Loading local CPU ASR', model_id, revision, flush=True)
    processor = WhisperProcessor.from_pretrained(model_id, revision=revision)
    model = WhisperForConditionalGeneration.from_pretrained(model_id, revision=revision).eval().cpu()
    video = proof / 'locked_dialogue.mp4'
    actual = proof / 'muxed_audio_review.wav'
    subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(video), '-vn', '-ar', '48000', '-ac', '1', str(actual)], check=True)
    expected, rate = sf.read(proof / 'voice.wav')
    audio, actual_rate = sf.read(actual)
    if rate != 48000 or actual_rate != rate:
        raise RuntimeError('Unexpected audio rate')
    limit = min(len(expected), len(audio))
    correlation = correlate(audio[:limit], expected[:limit], mode='full', method='fft')
    lag = int(np.argmax(correlation) - limit + 1)
    a = audio[max(0, lag):min(limit, limit + lag)]
    b = expected[max(0, -lag):min(limit, limit - lag)]
    waveform_correlation = float(np.corrcoef(a, b)[0, 1])
    sixteen = resample_poly(audio.astype(np.float32), 1, 3)
    inputs = processor(sixteen, sampling_rate=16000, return_tensors='pt')
    with torch.inference_mode():
        tokens = model.generate(inputs.input_features, max_new_tokens=64)
    text = processor.batch_decode(tokens, skip_special_tokens=True)[0].strip()
    words = re.findall(r'[a-z]+', text.lower())
    phrase_match = 'tickets' in words and 'you' in words and 'got' in words
    blocks = audio[:len(audio) // 960 * 960].reshape(-1, 960)
    energy = np.sqrt(np.mean(blocks * blocks, axis=1))
    voiced = np.where(energy > max(.005, energy.max() * .06))[0]
    report = {'model': model_id, 'model_revision': revision, 'transcript': text,
              'expected_line': 'You got the tickets?', 'phrase_matches': phrase_match,
              'waveform_correlation_with_expected_mux_input': waveform_correlation,
              'waveform_lag_ms': lag * 1000 / rate, 'clipped_fraction': float((np.abs(audio) >= .999).mean()),
              'voiced_interval_seconds': [float(voiced[0] * .02), float((voiced[-1] + 1) * .02)] if len(voiced) else None,
              'video_sha256': hashlib.sha256(video.read_bytes()).hexdigest(),
              'audio_text_and_mux_checks_passed': bool(phrase_match and waveform_correlation > .98 and abs(lag) < 480),
              'direct_listening': 'not_supported_by_this_agent_runtime; not_performed',
              'visual_sample_review': 'Separate sampled visual review required; ASR and waveform checks do not assess mouth motion.'}
    report_path.write_text(json.dumps(report, indent=2) + '\n')
    print(json.dumps(report, indent=2), flush=True)


if __name__ == '__main__':
    main()
