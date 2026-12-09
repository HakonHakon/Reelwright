"""Run a headless Blender job only after ComfyUI is idle and its cached models release GPU headroom."""
from contextlib import contextmanager
import argparse
import fcntl
from pathlib import Path
import subprocess
import sys
import time

import requests

ROOT = Path(__file__).resolve().parents[2]


@contextmanager
def gpu_slot():
    path = ROOT / '.runtime/locations/gpu.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a') as file:
        fcntl.flock(file, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(file, fcntl.LOCK_UN)


def prepare_gpu(base='http://127.0.0.1:8188', timeout=1800):
    start = time.monotonic()
    while time.monotonic() - start < timeout:
        try:
            queue = requests.get(base + '/queue', timeout=5).json()
        except requests.RequestException:
            print('ComfyUI unreachable; no cached-model release available', flush=True)
            return
        running = queue.get('queue_running') or []
        pending = queue.get('queue_pending') or []
        if running or pending:
            print('Waiting for existing ComfyUI prompt IDs:', [item[1] for item in running + pending], flush=True)
            time.sleep(15)
            continue
        response = requests.post(base + '/free', json={'unload_models': True, 'free_memory': True}, timeout=30)
        response.raise_for_status()
        # /free sets an asynchronous queue flag. Wait for actual free memory rather than assuming it is released.
        for _ in range(60):
            stats = requests.get(base + '/system_stats', timeout=5).json()
            devices = stats.get('devices') or []
            if not devices or max(d.get('vram_free', 0) for d in devices) >= 4 * 1024 ** 3:
                print('ComfyUI idle; verified GPU headroom before Blender', flush=True)
                return
            time.sleep(.5)
        print('GPU headroom is still occupied outside ComfyUI; waiting without interrupting other work', flush=True)
        time.sleep(min(15, max(0, timeout - (time.monotonic() - start))))
    raise RuntimeError('Timed out waiting for ComfyUI idle and GPU headroom; no job was interrupted or duplicated')


def run_blender(arguments):
    with gpu_slot():
        prepare_gpu()
        return subprocess.run([str(Path.home() / '.local/bin/blender'), *arguments], check=True,
                              env={**__import__('os').environ, 'PYTHONDONTWRITEBYTECODE': '1'})


if __name__ == '__main__':
    if '--' not in sys.argv:
        raise SystemExit('Usage: blender_job.py -- <Blender arguments>')
    separator = sys.argv.index('--')
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--wait-unit', action='append', default=[])
    args = parser.parse_args(sys.argv[1:separator])
    for unit in args.wait_unit:
        observed = False
        while True:
            raw = subprocess.check_output(['systemctl', '--user', 'show', unit, '-p', 'LoadState', '-p', 'ActiveState'], text=True)
            state = dict(line.split('=', 1) for line in raw.splitlines() if '=' in line)
            if state.get('LoadState') == 'not-found':
                if observed:
                    break  # systemd garbage-collects terminal transient units; GPU queue is still checked below.
                raise RuntimeError(f'Dependency unit missing before observation: {unit}')
            observed = True
            if state.get('ActiveState') not in ('active', 'activating', 'deactivating'):
                break  # Independent rendering can follow a terminal quality failure without approving it.
            print('Waiting for existing unit:', unit, flush=True)
            time.sleep(15)
    run_blender(sys.argv[separator + 1:])
