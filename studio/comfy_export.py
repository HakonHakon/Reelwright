"""Export an episode's frames and takes as ComfyUI workflows that reproduce them.

For every exported frame or take the zip holds the API graph(s) that made it, with input names rewritten to
content-addressed files under comfyui/input/, a UI-format copy made by ComfyUI's own front end (drag it onto the
canvas), the studio's result for comparison, and a manifest that says how sure the graph is and which steps of the
studio happened outside ComfyUI.

Where a graph comes from, best first:
  recorded   provenance.py logged the run, its graph and the exact bytes of every upload (renders from now on)
  metadata   ComfyUI wrote the API graph into the PNG/MP4 the studio downloaded (older renders)
  history    ComfyUI's in-memory /history still holds a run with this item's seed (older renders, since the
             last ComfyUI restart)
For "metadata" and "history" the input files come from ComfyUI's input folder as it is now; the studio reuses
some upload names per shot, so those are marked unverified unless they match a file the studio still has.
"""

import datetime as _dt
import json
import os
import re
import struct
import subprocess
import tempfile
import zipfile

import requests

from . import comfy as comfy_mod, provenance, settings as settings_mod, store

MEDIA_EXT = (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".gif", ".wav", ".mp3", ".flac", ".ogg", ".m4a", ".opus",
             ".mp4", ".webm", ".mov", ".mkv")
MODEL_EXT = (".safetensors", ".ckpt", ".pt", ".pth", ".bin", ".gguf", ".onnx", ".sft")
FILE_RE = re.compile(r"^[^\n\r]{1,240}\.(%s)$" % "|".join(e[1:] for e in MEDIA_EXT), re.I)

HOSTED = {
    "openart": "OpenArt (hosted)", "openart_mcp": "OpenArt (hosted, via Claude)", "higgsfield": "Higgsfield (hosted)",
    "higgsfield_claude": "Higgsfield (hosted, via Claude)", "minimax": "MiniMax API (hosted)", "agnes": "Agnes AI (hosted)",
}

TAKE_NOTES = {
    "infinitetalk": [
        "The studio built the driving voice track before ComfyUI: it mixed the shot's voiced lines with ffmpeg, "
        "resampled to 16 kHz mono, and for two speakers split one track per speaker and drew face masks. "
        "Those exact files are included as inputs, so this does not affect reproduction.",
        "After ComfyUI, the studio muxed the shot's dialogue track onto the silent video with ffmpeg. "
        "ComfyUI's own output is picture only.",
    ],
    "ltx_lipsync": ["The studio cut the shot's voice track with ffmpeg before ComfyUI (included as an input)."],
    "wan_animate": ["The motion driver video was prepared by the studio (included as an input)."],
}


# ── reading graphs out of files ──────────────────────────────────────────

def png_prompt(path: str) -> dict | None:
    """The API graph ComfyUI's SaveImage writes into a PNG's "prompt" text chunk."""
    try:
        with open(path, "rb") as f:
            if f.read(8) != b"\x89PNG\r\n\x1a\n":
                return None
            while True:
                head = f.read(8)
                if len(head) < 8:
                    return None
                n, kind = struct.unpack(">I4s", head)
                data = f.read(n)
                f.read(4)
                if kind == b"tEXt" and data.startswith(b"prompt\x00"):
                    return json.loads(data[7:].decode("latin-1"))
                if kind == b"iTXt" and data.startswith(b"prompt\x00"):
                    return json.loads(data.split(b"\x00", 5)[-1].decode("utf-8"))
                if kind == b"IEND":
                    return None
    except (OSError, ValueError, struct.error):
        return None


def video_prompt(ffprobe: str, path: str) -> dict | None:
    """The API graph ComfyUI's SaveVideo writes into an MP4's "prompt" tag (lost if the studio re-muxed it)."""
    try:
        out = subprocess.run([ffprobe, "-v", "error", "-show_entries", "format_tags=prompt", "-of",
                              "default=nw=1:nk=1", path], capture_output=True, text=True, timeout=60).stdout.strip()
        return json.loads(out) if out else None
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def embedded_prompt(s: dict, path: str) -> dict | None:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".png":
        return png_prompt(path)
    if ext in (".mp4", ".webm", ".mov", ".mkv"):
        return video_prompt(s["ffprobe"], path)
    return None


def file_inputs(graph: dict) -> list[tuple[str, str, str]]:
    """(node id, input name, value) for every input that names a media file in ComfyUI's input folder."""
    out = []
    for nid, node in graph.items():
        for key, value in (node.get("inputs") or {}).items():
            if key != "filename_prefix" and isinstance(value, str) and FILE_RE.match(value.strip()):
                out.append((nid, key, value))
    return out


def model_files(graph: dict) -> list[tuple[str, str, str]]:
    """(class, input name, file) for every model, LoRA, VAE or encoder a graph loads."""
    out = []
    for node in graph.values():
        for key, value in (node.get("inputs") or {}).items():
            if isinstance(value, str) and value.lower().endswith(MODEL_EXT):
                out.append((node.get("class_type"), key, value))
    return out


def seeds(graph: dict) -> set:
    found = set()
    for node in graph.values():
        for key, value in (node.get("inputs") or {}).items():
            if "seed" in key and isinstance(value, int):
                found.add(value)
    return found


def prefixes(graph: dict) -> list[str]:
    return [n["inputs"]["filename_prefix"] for n in graph.values()
            if isinstance((n.get("inputs") or {}).get("filename_prefix"), str)]


# ── the export ───────────────────────────────────────────────────────────

class _Exporter:
    def __init__(self, s: dict, client, log):
        self.s, self.c, self.log = s, client, log
        self.index = provenance.Index()
        self.inputs = {}            # export name -> {"bytes"|"path", sha}
        self.history = None
        self.alive = client.alive()
        self.studio_files = {}      # sha -> studio file, to confirm inputs read back from ComfyUI's input folder

    def hash_studio_files(self, folders):
        for folder in folders:
            for dirpath, _dirs, names in os.walk(folder):
                for n in names:
                    if n.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".wav")):
                        p = os.path.join(dirpath, n)
                        try:
                            self.studio_files.setdefault(provenance.sha256(p), store.rel(p))
                        except OSError:
                            pass

    # ComfyUI helpers ─────────────────────────────────────────────────────
    def comfy_get(self, path: str, **params):
        r = requests.get(f"{self.c.base}{path}", params=params, timeout=120)
        r.raise_for_status()
        return r

    def comfy_history(self) -> dict:
        if self.history is None:
            try:
                self.history = self.comfy_get("/history", max_items=10000).json() if self.alive else {}
            except (requests.RequestException, ValueError):
                self.history = {}
        return self.history

    def from_history(self, shot_id: str, seed) -> dict | None:
        if not seed:
            return None
        for entry in self.comfy_history().values():
            graph = (entry.get("prompt") or [None, None, None])[2]
            if isinstance(graph, dict) and seed in seeds(graph) and any(shot_id in p for p in prefixes(graph)):
                return graph
        return None

    # inputs ──────────────────────────────────────────────────────────────
    def add_input_file(self, path: str, ext: str) -> tuple[str, str]:
        sha = provenance.sha256(path)
        name = f"rw_{sha[:16]}{ext.lower()}"
        self.inputs.setdefault(name, {"path": path, "sha": sha})
        return name, sha

    def add_input_bytes(self, data: bytes, ext: str) -> tuple[str, str]:
        import hashlib
        sha = hashlib.sha256(data).hexdigest()
        name = f"rw_{sha[:16]}{ext.lower()}"
        self.inputs.setdefault(name, {"bytes": data, "sha": sha})
        return name, sha

    def comfy_input(self, value: str) -> bytes | None:
        if not self.alive:
            return None
        sub, _, fn = value.rpartition("/")
        try:
            return self.comfy_get("/view", filename=fn, subfolder=sub, type="input").content
        except requests.RequestException:
            return None

    # one step ────────────────────────────────────────────────────────────
    def step(self, graph: dict, source: str, recorded_inputs: dict | None, known: dict, label: str,
             export_prefix: str) -> dict:
        """Rewrite a graph so it runs from the export: inputs renamed to the bundled files, outputs to an
        export folder. `known` maps sha -> a note for inputs that are another exported frame/take."""
        g = json.loads(json.dumps(graph))
        inputs, upstream_shas = [], []
        for nid, key, value in file_inputs(g):
            ext = os.path.splitext(value)[1]
            entry = {"node": nid, "class": g[nid].get("class_type"), "input": key, "original_name": value}
            snap = (recorded_inputs or {}).get(value)
            blob = provenance.find_blob(snap["sha"]) if snap else None
            if blob:
                name, sha = self.add_input_file(blob, ext)
                entry.update(file=name, sha256=sha, exact=True, studio_source=snap.get("source"))
            else:
                data = self.comfy_input(value)
                if data is None:
                    entry.update(file=None, exact=False,
                                 problem="not in ComfyUI's input folder any more and no recorded copy")
                    inputs.append(entry)
                    continue
                name, sha = self.add_input_bytes(data, ext)
                match = known.get(sha) or self.studio_files.get(sha)
                entry.update(file=name, sha256=sha, exact=bool(match),
                             note=f"identical to the studio's {match}" if match else
                             "copied from ComfyUI's input folder at export time; the studio may have uploaded a "
                             "newer file under the same name since this render")
            g[nid]["inputs"][key] = entry["file"]
            if sha in known:
                entry["is"] = known[sha]
            else:
                upstream_shas.append(sha)
            inputs.append(entry)
        for node in g.values():
            if isinstance((node.get("inputs") or {}).get("filename_prefix"), str):
                node["inputs"]["filename_prefix"] = export_prefix
        return {"label": label, "source": source, "graph": g, "inputs": inputs, "upstream": upstream_shas,
                "models": sorted({m[2] for m in model_files(g)}), "seeds": sorted(seeds(g))}

    def chain(self, path: str, rel: str, item: dict, shot_id: str, known: dict, prefix: str) -> tuple[list, list]:
        """Steps (oldest first) that made a media file, and notes on what the studio did outside ComfyUI."""
        notes, runs = [], []
        sha = provenance.sha256(path)
        hit = self.index.by_sha.get(sha)
        if hit:
            runs = [hit["run"]]
        else:
            by_path = self.index.by_path.get(rel)
            if by_path:
                runs = [by_path["run"]]
                notes.append("The studio changed this file after ComfyUI wrote it (see the steps below); "
                             "ComfyUI's own output will differ from result.* by those steps.")
            elif item.get("comfy_runs"):
                runs = list(item["comfy_runs"])
        steps = []
        if runs:
            seen = set()

            def walk(run_id, depth):
                if run_id in seen or depth > 8:
                    return
                seen.add(run_id)
                rec = provenance.load_run(run_id)
                if not rec:
                    notes.append(f"Run {run_id} was logged but its record is missing.")
                    return
                st = self.step(rec["graph"], "recorded", rec.get("inputs"), known, "", prefix)
                for up in st["upstream"]:
                    hit_up = self.index.by_sha.get(up)
                    if hit_up:
                        walk(hit_up["run"], depth + 1)
                st["prompt_id"] = run_id
                steps.append(st)

            for run_id in runs:
                walk(run_id, 0)
            return steps, notes
        graph = embedded_prompt(self.s, path)
        source = "metadata"
        if not graph:
            graph, source = self.from_history(shot_id, item.get("seed")), "history"
        if graph:
            steps.append(self.step(graph, source, None, known, "", prefix))
        return steps, notes


def _item_notes(kind: str, item: dict, s: dict) -> tuple[str | None, list]:
    """(why there is no ComfyUI graph, or None) and the studio-side steps for this frame or take."""
    src = str(item.get("source") or item.get("engine") or "")
    if kind == "frame":
        if src == "upload":
            return "You uploaded this frame; nothing generated it.", []
        if src == "chain":
            return ("The studio took this frame from the end of the previous shot's take with ffmpeg "
                    "(no ComfyUI run).", [])
        if src == "reuse":
            return "This frame reuses another shot's frame (no ComfyUI run).", []
        if src.startswith("openart") or src.startswith("cloud") or src in HOSTED:
            return f"Rendered by a hosted service ({src}); there is no ComfyUI graph for it.", []
        notes = []
        if src == "punch_in":
            notes.append("The studio cropped the source frame (punch-in) before ComfyUI refined it; the crop is "
                         "included as an input.")
        if src in ("qwen_refs", "qwen_identity"):
            notes.append("Multi-pass frame: the studio fed each pass's output into the next. Run the steps in "
                         "order; each step's input is the previous step's output (renamed in comfyui/input).")
        if src == "expression":
            notes.append("Expression edit of an earlier frame.")
        return None, notes
    engine = str(item.get("engine") or "")
    if engine in HOSTED or engine.startswith("openart") or engine.startswith("higgsfield"):
        return f"Rendered by {HOSTED.get(engine, engine)}; there is no ComfyUI graph for it.", []
    if engine == "upload" or item.get("source") == "upload":
        return "You uploaded this take; nothing generated it.", []
    notes = list(TAKE_NOTES.get(engine, []))
    if engine == "wan" and len(item.get("comfy_runs") or []) > 1:
        notes.append("Chained take: the studio rendered segments (each step below), re-rolled segments that lost "
                     "a face (likeness check), picked a hand-over frame near each segment's end as the next "
                     "segment's start image, and joined the kept segments with ffmpeg. Only the kept segments "
                     "appear in result.mp4.")
    if item.get("raw"):
        notes.append("A LatentSync lip-sync pass ran on the take after it rendered (separate ComfyUI step).")
    if item.get("source_take"):
        notes.append("Made from another take (face correction/expression); see source_take in the manifest.")
    return None, notes


def _environment(c, alive: bool) -> tuple[dict, dict]:
    """ComfyUI version, custom nodes and local patches; plus text files (patches) to add to the zip."""
    env, files = {"host": c.host}, {}
    if not alive:
        env["problem"] = "ComfyUI was not reachable at export time"
        return env, files
    try:
        stats = requests.get(f"{c.base}/system_stats", timeout=10).json()
        env["system"] = stats.get("system")
        env["devices"] = [{k: d.get(k) for k in ("name", "type", "vram_total")} for d in stats.get("devices", [])]
    except (requests.RequestException, ValueError):
        pass
    try:
        env["custom_nodes"] = requests.get(f"{c.base}/customnode/installed", timeout=10).json()
    except (requests.RequestException, ValueError):
        pass
    try:
        folders = requests.get(f"{c.base}/internal/folder_paths", timeout=10).json()
        env["model_folders"] = folders
        base = (folders.get("checkpoints") or [""])[0]
        root = os.path.dirname(os.path.dirname(base)) if base else ""
        if root and os.path.isdir(os.path.join(root, ".git")):
            git = lambda *a, cwd=root: subprocess.run(["git", *a], cwd=cwd, capture_output=True, text=True,
                                                      timeout=30).stdout
            env["comfyui_dir"] = root
            env["comfyui_commit"] = git("rev-parse", "HEAD").strip()
            diff = git("diff")
            if diff.strip():
                env["comfyui_local_patch"] = "environment/comfyui_core.patch"
                files["environment/comfyui_core.patch"] = diff
            nodes_dir = os.path.join(root, "custom_nodes")
            for name in sorted(os.listdir(nodes_dir)) if os.path.isdir(nodes_dir) else []:
                d = os.path.join(nodes_dir, name)
                if os.path.isdir(os.path.join(d, ".git")):
                    diff = git("diff", cwd=d)
                    if diff.strip():
                        files[f"environment/custom_node_{name}.patch"] = diff
    except (requests.RequestException, ValueError, OSError, subprocess.SubprocessError):
        pass
    return env, files


def _model_info(env: dict, models: set) -> dict:
    """Size of each model file, found through ComfyUI's model folders when ComfyUI runs on this machine."""
    out = {}
    folders = [p for paths in (env.get("model_folders") or {}).values() for p in paths]
    for m in sorted(models):
        info = {"found": False}
        for folder in folders:
            p = os.path.join(folder, m)
            if os.path.isfile(p):
                info = {"found": True, "path": p, "bytes": os.path.getsize(p)}
                break
        out[m] = info
    return out


def to_ui(client, graphs: dict, log=print) -> dict:
    """{key: UI workflow} made by ComfyUI's own front end (headless browser) from each API graph.
    Seeds are set to "fixed" so queueing it again keeps the same seed. Empty if no browser is available."""
    if not graphs:
        return {}
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        log("No Playwright here, so the export has API-format workflows only (ComfyUI loads those too).")
        return {}
    out = {}
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch()
            page = browser.new_page()
            page.goto(client.base + "/", wait_until="networkidle", timeout=120000)
            page.wait_for_function("window.app && window.app.graph", timeout=120000)
            for key, graph in graphs.items():
                try:
                    out[key] = page.evaluate("""async (api) => {
                        await window.app.loadApiJson(api, 'export.json');
                        for (const node of window.app.graph._nodes || window.app.graph.nodes) {
                            for (const w of node.widgets || []) {
                                if (w.name === 'control_after_generate' || w.name === 'control_before_generate') w.value = 'fixed';
                            }
                        }
                        return window.app.graph.serialize();
                    }""", graph)
                except Exception as exc:  # one odd graph must not lose the rest
                    log(f"UI conversion failed for {key}: {exc}")
            browser.close()
    except Exception as exc:
        log(f"UI conversion skipped: {exc}")
    return out


def export_episode(sid: str, eid: str, everything: bool = False, shot_ids=None, ui: bool = True,
                   dest: str | None = None, log=print) -> dict:
    s = settings_mod.load()
    e = store.get_episode(sid, eid)
    if not e:
        raise ValueError("episode not found")
    c = comfy_mod.Comfy(s["comfy_host"])
    ex = _Exporter(s, c, log)
    shots = sorted(e["shots"], key=lambda x: x.get("order", 0))
    if shot_ids:
        shots = [x for x in shots if x["id"] in set(shot_ids)]

    # Files the studio never rewrites: reference photos, frames, uploads, voiced lines. Not takes/, whose
    # per-shot voice tracks are overwritten by every render and so prove nothing about an older take.
    ex.hash_studio_files([os.path.join(store.series_dir(sid), "bible")]
                         + [os.path.join(store.ep_dir(sid, eid), d) for d in ("frames", "uploads", "dialogue")])
    # Every frame candidate's hash, so a take's start image is named as that frame instead of re-exported.
    known = {}
    for sh in e["shots"]:
        for i, cand in enumerate(sh.get("frame", {}).get("candidates") or []):
            try:
                known[provenance.sha256(store.abs_media(cand["file"]))] = f"frame {sh['id']} {os.path.basename(cand['file'])}"
            except (OSError, ValueError, KeyError):
                pass

    manifest = {"format": "reelwright-comfyui-export/1", "series": sid, "episode": eid,
                "title": e.get("title"), "exported": _dt.datetime.now().isoformat(timespec="seconds"),
                "scope": "every frame and take" if everything else "selected frame and take per shot "
                         "(the newest where none is selected)", "items": []}
    zip_files, api_graphs = {}, {}
    all_models = set()

    for sh in shots:
        groups = (("frame", sh.get("frame") or {}), ("take", sh.get("takes") or {}))
        for kind, holder in groups:
            items = holder.get("candidates" if kind == "frame" else "items") or []
            if not items:
                continue
            if everything:
                picked = list(enumerate(items))
            else:
                sel = holder.get("selected")
                idx = sel if isinstance(sel, int) and 0 <= sel < len(items) else len(items) - 1
                picked = [(idx, items[idx])]
            for i, item in picked:
                rel = item.get("file") or ""
                name = os.path.splitext(os.path.basename(rel))[0]
                folder = f"shots/{sh['id']}/{kind}_{name}"
                entry = {"shot": sh["id"], "kind": kind, "file": rel, "folder": folder,
                         "selected": holder.get("selected") == i, "engine": item.get("engine") or item.get("source"),
                         "seed": item.get("seed"), "batch_index": item.get("batch_index"), "steps": [],
                         "outside_comfyui": []}
                if kind == "take":
                    entry["first_frame"] = item.get("first_frame")
                    for k in ("source_take", "song_window", "raw"):
                        if item.get(k):
                            entry[k] = item[k]
                    if holder.get("selected") == i and (holder.get("trim_in") or holder.get("trim_out")):
                        entry["outside_comfyui"].append(
                            f"Trimmed in the cut: {holder.get('trim_in')}s in, {holder.get('trim_out')}s out.")
                path = store.abs_media(rel) if rel else ""
                if not path or not os.path.isfile(path):
                    entry["status"] = "missing"
                    entry["why"] = "the studio's file is gone"
                    manifest["items"].append(entry)
                    continue
                log(f"{sh['id']} {kind} {name}...")
                why, notes = _item_notes(kind, item, s)
                entry["outside_comfyui"] += notes
                zip_files[f"{folder}/result{os.path.splitext(rel)[1]}"] = {"path": path}
                if why:
                    entry["status"] = "no_comfyui_graph"
                    entry["why"] = why
                    manifest["items"].append(entry)
                    continue
                # A take's start image is the shot's frame: don't walk into the frame's own graph here.
                own_known = known if kind == "take" else {k: v for k, v in known.items()
                                                          if v != f"frame {sh['id']} {os.path.basename(rel)}"}
                steps, extra = ex.chain(path, rel, item, sh["id"], own_known, f"reelwright_export/{sh['id']}/{kind}_{name}")
                entry["outside_comfyui"] += extra
                if not steps:
                    entry["status"] = "no_comfyui_graph"
                    entry["why"] = ("No record of the ComfyUI run: it predates run logging, the file carries no "
                                    "graph (the studio re-encoded it), and ComfyUI's history no longer has it.")
                    manifest["items"].append(entry)
                    continue
                # A graph from file metadata or ComfyUI's history is what ComfyUI ran; what can be uncertain is
                # whether an input file still holds the same bytes.
                exact = all(all(x.get("exact") for x in st["inputs"]) for st in steps)
                entry["status"] = "exact" if exact else "best_effort"
                for n, st in enumerate(steps, 1):
                    base = f"{folder}/step{n:02d}"
                    zip_files[f"{base}_api.json"] = {"text": json.dumps(st["graph"], indent=1)}
                    api_graphs[base] = st["graph"]
                    all_models.update(st["models"])
                    entry["steps"].append({k: st[k] for k in ("source", "inputs", "models", "seeds")}
                                          | {"api": f"{base}_api.json", "prompt_id": st.get("prompt_id")})
                manifest["items"].append(entry)

    env, env_files = _environment(c, ex.alive)
    env["models"] = _model_info(env, all_models)
    manifest["environment"] = env
    if ui and api_graphs and ex.alive:
        log(f"Converting {len(api_graphs)} graph(s) to UI workflows with ComfyUI's front end...")
        ui_graphs = to_ui(c, api_graphs, log)
        for base, wf in ui_graphs.items():
            zip_files[f"{base}_workflow.json"] = {"text": json.dumps(wf, indent=1)}
        for it in manifest["items"]:
            for st in it["steps"]:
                b = st["api"][:-len("_api.json")]
                if b in ui_graphs:
                    st["workflow"] = f"{b}_workflow.json"
    counts = {}
    for it in manifest["items"]:
        counts[it["status"]] = counts.get(it["status"], 0) + 1
    manifest["counts"] = counts

    root_name = f"{eid}_comfyui"
    dest = dest or os.path.join(store.ep_dir(sid, eid), "out",
                                f"{eid}_comfyui_{_dt.datetime.now().strftime('%Y%m%d_%H%M%S')}.zip")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    tmp = dest + ".part"
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(f"{root_name}/README.md", readme(manifest))
        z.writestr(f"{root_name}/manifest.json", json.dumps(manifest, indent=1))
        for name, text in env_files.items():
            z.writestr(f"{root_name}/{name}", text)
        for name, spec in zip_files.items():
            if "text" in spec:
                z.writestr(f"{root_name}/{name}", spec["text"])
            else:
                z.write(spec["path"], f"{root_name}/{name}", compress_type=zipfile.ZIP_STORED)
        for name, spec in ex.inputs.items():
            arc = f"{root_name}/comfyui/input/{name}"
            if "bytes" in spec:
                z.writestr(arc, spec["bytes"], compress_type=zipfile.ZIP_STORED)
            else:
                z.write(spec["path"], arc, compress_type=zipfile.ZIP_STORED)
    os.replace(tmp, dest)
    log(f"Wrote {dest}")
    return {"file": store.rel(dest), "path": dest, "counts": counts, "items": len(manifest["items"])}


def readme(m: dict) -> str:
    c = m.get("counts", {})
    env = m.get("environment", {})
    lines = [
        f"# {m.get('title') or m['episode']}: ComfyUI workflows",
        "",
        f"Exported {m['exported']} from Reelwright ({m['scope']}).",
        "",
        "## How to use",
        "",
        "1. Copy everything in `comfyui/input/` into your ComfyUI `input/` folder. The workflows refer to these "
        "files by name (`rw_<hash>.<ext>`), so nothing else in your input folder is touched.",
        "2. In ComfyUI, drag a `stepNN_workflow.json` (or `stepNN_api.json`, which ComfyUI also loads) onto the "
        "canvas, then Queue. Seeds are set to *fixed*.",
        "3. Outputs land in ComfyUI's `output/reelwright_export/<shot>/`. Compare with `result.*` in the same "
        "folder of this export.",
        "",
        "An item with several steps ran them in that order: each later step's input file is the earlier step's "
        "output, already included under its hash name.",
        "",
        "## How exact is it",
        "",
        f"- exact: {c.get('exact', 0)} item(s). The graph is the one ComfyUI ran (logged by the studio, or saved "
        "by ComfyUI into the file or its history) and every input file is confirmed byte for byte. Same ComfyUI, "
        "models, custom nodes and GPU should give the same pixels (see Determinism).",
        f"- best_effort: {c.get('best_effort', 0)} item(s). The graph is the one ComfyUI ran, but at least one "
        "input was read from ComfyUI's input folder at export time and could not be confirmed: the studio reuses "
        "some upload names per shot (start frame, voice track), so a later render may have replaced it. The "
        "manifest marks each such input. Renders made after this export feature shipped are logged with their "
        "exact inputs.",
        f"- no_comfyui_graph: {c.get('no_comfyui_graph', 0)} item(s). Uploaded, made by a hosted engine "
        "(OpenArt, Higgsfield, MiniMax API), cut from another take with ffmpeg, or too old to recover. "
        "`why` in the manifest says which.",
        "",
        "Each item's `outside_comfyui` lists what the studio did around ComfyUI (ffmpeg mixing and muxing, "
        "chaining segments, likeness re-rolls, trims). Those steps are not in the workflow, so ComfyUI's output "
        "is the picture before them.",
        "",
        "## Environment",
        "",
        f"- ComfyUI {((env.get('system') or {}).get('comfyui_version')) or '?'}"
        + (f", commit {env['comfyui_commit'][:10]}" if env.get("comfyui_commit") else ""),
    ]
    if env.get("comfyui_local_patch"):
        lines.append(f"- This ComfyUI has a local change to its core code: `{env['comfyui_local_patch']}`. "
                     "Two-speaker InfiniteTalk needs it (`multi_audio_type = \"para\"`); apply it with `git apply`.")
    lines.append("- Custom nodes and model files (with sizes) are listed in `manifest.json` under `environment`. "
                 "The `reelwright_lipsync` node ships in the Reelwright repo under `comfy_nodes/`.")
    lines += ["", "## Determinism", "",
              "Re-running a graph on the same GPU, drivers, PyTorch and ComfyUI normally gives identical output. "
              "A different GPU, PyTorch or attention backend can change pixels slightly even with the same seed; "
              "the picture will match in content but not bit for bit.", ""]
    return "\n".join(lines)
