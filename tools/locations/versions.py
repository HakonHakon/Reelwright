"""Version approvals freeze a complete artifact tree, independently of mutable location metadata."""
from __future__ import annotations

from contextlib import contextmanager
import datetime as dt
import hashlib
import json
from pathlib import Path
import re


def digest(path):
    with Path(path).open('rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


def assert_unapproved(path):
    path = Path(path).resolve()
    for parent in [path, *path.parents]:
        if (parent / 'approval.json').is_file():
            raise ValueError(f'Approved version is immutable: {parent}')


@contextmanager
def version_lock(folder):
    import fcntl
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    # Lock outside the artifact tree: approval must not invalidate itself by creating a lock file.
    lock = folder.parent / ('.' + folder.name + '.lock')
    with lock.open('a') as file:
        fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            yield
        finally:
            fcntl.flock(file, fcntl.LOCK_UN)


def tree_files(folder):
    folder = Path(folder).resolve()
    result = []
    for path in sorted(folder.rglob('*')):
        if path.is_symlink():
            raise ValueError(f'Approved artifacts cannot depend on symlinks: {path}')
        if path.is_file() and path != folder / 'approval.json':
            result.append({'path': str(path.relative_to(folder)), 'bytes': path.stat().st_size, 'sha256': digest(path)})
    return result


def verify(folder):
    folder = Path(folder).resolve()
    approval = json.loads((folder / 'approval.json').read_text())
    actual = tree_files(folder)
    return {'passed': actual == approval['files'], 'approved_at': approval['approved_at'],
            'expected_files': len(approval['files']), 'actual_files': len(actual)}


def approve(location_path, version, evidence_path):
    location_path, evidence_path = Path(location_path).resolve(), Path(evidence_path).resolve()
    spec = json.loads(location_path.read_text())
    if not re.fullmatch(r'v[0-9]{3,}', version):
        raise ValueError('Invalid version')
    folder = (location_path.parent / spec['versions'][version]['blend']).parent.resolve()
    if not folder.is_relative_to(location_path.parent):
        raise ValueError('Version escapes location folder')
    evidence = json.loads(evidence_path.read_text())
    required = ('packed_assets', 'reference_match', 'reverse_angle', 'walkthrough', 'prop_edit', 'clean_reload')
    if evidence.get('location_id') != spec['id'] or evidence.get('version') != version:
        raise ValueError('Evidence is for a different version')
    if not all(evidence.get('checks', {}).get(key) is True for key in required):
        raise ValueError('Production-set approval checks are incomplete')
    if not evidence.get('reviewer') or not evidence.get('artifacts'):
        raise ValueError('Reviewed artifact evidence is required')
    for item in evidence['artifacts']:
        path = (folder / item['path']).resolve()
        if not path.is_relative_to(folder) or not path.is_file() or digest(path) != item['sha256']:
            raise ValueError('Approval evidence artifact is missing, unsafe or changed')
    with version_lock(folder):
        assert_unapproved(folder)
        approval = {'schema_version': 1, 'location_id': spec['id'], 'version': version,
                    'approved_at': dt.datetime.now(dt.timezone.utc).isoformat(),
                    'evidence': evidence, 'files': tree_files(folder)}
        (folder / 'approval.json').write_text(json.dumps(approval, indent=2) + '\n')
        spec['versions'][version].update(approved=True, approved_at=approval['approved_at'],
                                          approval_sha256=digest(folder / 'approval.json'))
        tmp = location_path.with_suffix('.tmp')
        tmp.write_text(json.dumps(spec, indent=2) + '\n')
        tmp.replace(location_path)
    return approval
