"""Review the actual wide proof's muxed audio after its existing durable worker terminates."""
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]


def main():
    while True:
        state = subprocess.check_output(['systemctl', '--user', 'show', 'reelwright-location-wide-dialogue.service',
                                         '-p', 'ActiveState'], text=True).strip()
        if state not in ('ActiveState=active', 'ActiveState=activating', 'ActiveState=deactivating'):
            break
        time.sleep(15)
    proof = ROOT / 'studio_data/locations/_shots/demo/e4/S010_LOCKED/wide_dialogue01'
    if not (proof / 'locked_dialogue.mp4').exists():
        raise RuntimeError('Wide proof has no muxed video; inspect its exact failure, do not duplicate generation')
    subprocess.run([str(Path.home() / 'venvs/ai/bin/python'), str(ROOT / 'tools/locations/review_dialogue_audio.py'),
                    '--proof', str(proof), '--report-out', str(ROOT / 'docs/locations/wide-dialogue-audio-review.json')], check=True)


if __name__ == '__main__':
    main()
