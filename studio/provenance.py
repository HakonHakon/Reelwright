"""A record of every ComfyUI run the studio makes, so a frame or take can be exported as the exact workflow.

Layout under <data root>/comfy_provenance/:
    blobs/<sha[:2]>/<sha><ext>   a copy of every file the studio uploaded to ComfyUI's input folder
                                 (upload names get overwritten by the next render, so the bytes are kept here)
    runs/<prompt_id>.json        the API graph as sent, which upload names it used (name -> sha), its outputs
    outputs.jsonl                one line per output the studio downloaded: sha256, where it went, which run

Nothing here may break a render: every public function swallows its own errors.
"""

import hashlib
import json
import os
import shutil
import threading
import time

from . import settings as _settings

_lock = threading.Lock()


def root() -> str:
    return os.path.join(_settings.DATA_ROOT, "comfy_provenance")


def sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def blob_path(sha: str, ext: str) -> str:
    return os.path.join(root(), "blobs", sha[:2], sha + ext.lower())


def find_blob(sha: str) -> str | None:
    folder = os.path.join(root(), "blobs", sha[:2])
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            if name.startswith(sha):
                return os.path.join(folder, name)
    return None


def snapshot_input(path: str, comfy_name: str) -> dict | None:
    """Keep the bytes of a file being uploaded to ComfyUI. Returns {sha, ext, source} or None on failure."""
    try:
        sha = sha256(path)
        ext = os.path.splitext(comfy_name)[1] or os.path.splitext(path)[1]
        dest = blob_path(sha, ext)
        if not os.path.exists(dest):
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            tmp = dest + ".part"
            shutil.copyfile(path, tmp)
            os.replace(tmp, dest)
        return {"sha": sha, "ext": ext, "source": _rel(path)}
    except OSError:
        return None


def _rel(path: str) -> str:
    try:
        r = os.path.relpath(os.path.abspath(path), _settings.DATA_ROOT)
        return path if r.startswith("..") else r.replace("\\", "/")
    except ValueError:
        return path


def referenced_uploads(graph: dict, uploads: dict) -> dict:
    """{upload name: snapshot} for every uploaded file a graph reads (LoadImage, LoadAudio, LoadVideo, masks...)."""
    used = {}
    for node in graph.values():
        for value in (node.get("inputs") or {}).values():
            if isinstance(value, str) and value in uploads and uploads[value]:
                used[value] = uploads[value]
    return used


def record_run(prompt_id: str, graph: dict, uploads: dict, outputs: list, seconds: float, host: str) -> None:
    try:
        rec = {"prompt_id": prompt_id, "host": host, "finished": time.strftime("%Y-%m-%dT%H:%M:%S"),
               "seconds": round(seconds, 1), "graph": graph, "inputs": referenced_uploads(graph, uploads),
               "outputs": [{k: o.get(k) for k in ("filename", "subfolder", "type")} for o in outputs]}
        path = os.path.join(root(), "runs", f"{prompt_id}.json")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".part", "w", encoding="utf-8") as f:
            json.dump(rec, f)
        os.replace(path + ".part", path)
    except (OSError, TypeError, ValueError):
        pass


def record_output(prompt_id: str, item: dict, dest: str) -> None:
    try:
        line = {"sha": sha256(dest), "path": _rel(dest), "run": prompt_id,
                "comfy": item.get("filename"), "t": time.strftime("%Y-%m-%dT%H:%M:%S")}
        with _lock:
            os.makedirs(root(), exist_ok=True)
            with open(os.path.join(root(), "outputs.jsonl"), "a", encoding="utf-8") as f:
                f.write(json.dumps(line) + "\n")
    except OSError:
        pass


def load_run(prompt_id: str) -> dict | None:
    try:
        with open(os.path.join(root(), "runs", f"{prompt_id}.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


class Index:
    """Lookups over outputs.jsonl: which run made a file, by content or by where the studio saved it."""

    def __init__(self):
        self.by_sha, self.by_path = {}, {}
        try:
            with open(os.path.join(root(), "outputs.jsonl"), encoding="utf-8") as f:
                for raw in f:
                    try:
                        line = json.loads(raw)
                    except ValueError:
                        continue
                    self.by_sha[line["sha"]] = line
                    self.by_path[line["path"]] = line
        except OSError:
            pass
