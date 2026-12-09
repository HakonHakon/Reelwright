"""Install the latest official Blender 4.5 LTS tarball with SHA256 verification, user-local only."""
import hashlib
from pathlib import Path
import re
import subprocess
import tarfile
import urllib.request


def main():
    base = 'https://download.blender.org/release/Blender4.5/'
    apps = Path.home() / 'apps/blender'
    apps.mkdir(parents=True, exist_ok=True)
    index = urllib.request.urlopen(base, timeout=60).read().decode()
    patch = max(map(int, re.findall(r'blender-4\.5\.(\d+)-linux-x64.tar.xz', index)))
    version = f'4.5.{patch}'
    name = f'blender-{version}-linux-x64.tar.xz'
    archive = apps / name
    checksums = urllib.request.urlopen(base + f'blender-{version}.sha256', timeout=60).read().decode()
    expected = next(line.split()[0] for line in checksums.splitlines() if name in line)
    if not archive.exists() or hashlib.file_digest(archive.open('rb'), 'sha256').hexdigest() != expected:
        print('Downloading', base + name, flush=True)
        urllib.request.urlretrieve(base + name, archive)
    actual = hashlib.file_digest(archive.open('rb'), 'sha256').hexdigest()
    if actual != expected:
        raise RuntimeError(f'SHA256 mismatch: {actual} != {expected}')
    target = apps / name.removesuffix('.tar.xz')
    if not (target / 'blender').exists():
        with tarfile.open(archive) as tar:
            tar.extractall(apps, filter='data')
    link = Path.home() / '.local/bin/blender'
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.exists() and not link.is_symlink():
        raise RuntimeError(f'Refusing to replace existing non-symlink {link}')
    link.unlink(missing_ok=True)
    link.symlink_to(target / 'blender')
    print('Verified SHA256', actual, flush=True)
    subprocess.run([str(link), '-b', '--version'], check=True)


if __name__ == '__main__':
    main()
