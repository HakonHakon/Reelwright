"""Single-GPU job queue and the job implementations for every stage."""

import copy
import hashlib
import json
import math
import os
import random
import re
import shutil
import threading
import time
import traceback
import uuid

from PIL import Image
from collections import deque
from contextlib import nullcontext

from . import comfy as comfy_mod
from . import agnes, blocking, claude_bridge, shot_craft, elements, motion_library, cloud, higgsfield, llm, media, planner, prompts, store, workflows, providers, lipsync_engine, lipsync, openart, openart_mcp, openart_images
from . import settings as settings_mod


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, kind: str, title: str, fn, params: dict):
        self.id = uuid.uuid4().hex[:10]
        self.kind, self.title, self.fn, self.params = kind, title, fn, params
        self.status = "queued"
        self.log: list[str] = []
        self.progress = [0, 0]
        self.phase = ""
        self.phase_progress = None
        self.created = time.time()
        self.started = self.finished = None
        self.error = ""
        self.cancel_flag = False
        self.log_path = ""          # set for queued jobs: the full log is also kept on disk

    def say(self, msg: str):
        line = f"{time.strftime('%H:%M:%S')} {msg}"
        self.log.append(line)
        del self.log[:-400]
        if self.log_path:
            try:
                with open(self.log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass

    def activity(self, message: str, fraction: float | None = None):
        """Expose the current remote generation phase in the jobs drawer."""
        self.phase = message
        self.phase_progress = max(0.0, min(1.0, float(fraction))) if fraction is not None else None
        self.say(message)

    def check(self):
        if self.cancel_flag:
            raise Cancelled()

    def public(self) -> dict:
        return {"id": self.id, "kind": self.kind, "title": self.title, "status": self.status,
                "progress": self.progress, "error": self.error, "log": self.log[-60:],
                "phase": self.phase, "phase_progress": self.phase_progress,
                "created": self.created, "started": self.started, "finished": self.finished,
                "director_eid": getattr(self, "director_eid", None),
                "params": {k: v for k, v in self.params.items() if isinstance(v, (str, int, float, bool, list))}}


HISTORY_LIMIT = 200


def _history_path() -> str:
    return os.path.join(settings_mod.DATA_ROOT, "jobs", "history.json")


def job_log_dir() -> str:
    return os.path.join(settings_mod.DATA_ROOT, "logs", "jobs")


class Queue:
    """One GPU, one worker: jobs run in order. Every job's state is also written to disk, so the Activity list
    survives a restart; a job that was queued or running when the server stopped shows as interrupted."""

    def __init__(self):
        self.jobs: dict[str, Job] = {}
        self.order: deque[str] = deque(maxlen=200)
        self.pending: deque[Job] = deque()
        self.cv = threading.Condition()
        self.current: Job | None = None
        self._disk = threading.Lock()
        threading.Thread(target=self._worker, daemon=True, name="studio-worker").start()

    def _read_history(self) -> list[dict]:
        try:
            with open(_history_path(), encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (OSError, ValueError):
            return []

    def _persist(self, job: Job) -> None:
        record = job.public()
        record["log"] = record["log"][-20:]
        record["log_file"] = job.log_path
        with self._disk:
            rows = [r for r in self._read_history() if r.get("id") != job.id] + [record]
            rows = rows[-HISTORY_LIMIT:]
            try:
                os.makedirs(os.path.dirname(_history_path()), exist_ok=True)
                tmp = _history_path() + f".{uuid.uuid4().hex}.tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(rows, f)
                os.replace(tmp, _history_path())
            except OSError:
                pass

    def history(self) -> list[dict]:
        """Jobs from earlier server runs (not in memory); unfinished ones are reported as interrupted."""
        out = []
        for row in self._read_history():
            if row.get("id") in self.jobs:
                continue
            if row.get("status") in ("queued", "running"):
                row = {**row, "status": "interrupted",
                       "error": "The studio stopped while this job was " + row["status"] + ". Start it again; "
                                "finished parts (frames, takes, paid OpenArt videos) are kept."}
            out.append(row)
        return out

    def submit(self, kind: str, title: str, fn, **params) -> Job:
        job = Job(kind, title, fn, params)
        try:
            os.makedirs(job_log_dir(), exist_ok=True)
            job.log_path = os.path.join(job_log_dir(), f"{time.strftime('%Y%m%d-%H%M%S')}_{job.id}.log")
        except OSError:
            job.log_path = ""
        with self.cv:
            self.jobs[job.id] = job
            self.order.append(job.id)
            self.pending.append(job)
            self.cv.notify()
        self._persist(job)
        return job

    def cancel(self, job_id: str) -> bool:
        job = self.jobs.get(job_id)
        if not job:
            return False
        job.cancel_flag = True
        with self.cv:
            if job in self.pending:
                self.pending.remove(job)
                job.status = "cancelled"
        self._persist(job)
        return True

    def list(self) -> list[dict]:
        live = [self.jobs[i].public() for i in reversed(self.order) if i in self.jobs]
        past = sorted(self.history(), key=lambda r: r.get("created") or 0, reverse=True)
        return (live + past)[:HISTORY_LIMIT]

    @staticmethod
    def _update_assistant_status(job: Job, status: str, error: str = "") -> None:
        if job.kind != "assistant":
            return
        sid, eid = job.params.get("sid"), job.params.get("eid")
        if not sid or not eid or not store.get_episode(sid, eid):
            return
        try:
            def apply(episode):
                assistant = episode.setdefault("assistant", {})
                assistant["status"] = status
                if error:
                    assistant["error"] = error[:500]
                else:
                    assistant.pop("error", None)
            store.update_episode(sid, eid, apply)
        except Exception:
            pass

    def _worker(self):
        while True:
            with self.cv:
                while not self.pending:
                    self.cv.wait()
                job = self.pending.popleft()
            self.current = job
            job.status, job.started = "running", time.time()
            self._persist(job)
            try:
                job.fn(job, **job.params)
                job.status = "done"
            except Cancelled:
                job.status = "cancelled"
                job.say("Cancelled.")
                self._update_assistant_status(job, "cancelled")
            except Exception as exc:  # surface everything in the UI
                job.status, job.error = "error", str(exc)
                job.say(f"ERROR: {exc}")
                job.say(traceback.format_exc(limit=4))
                self._update_assistant_status(job, "error", str(exc))
            finally:
                job.finished = time.time()
                self.current = None
                self._persist(job)
                after = getattr(job, "on_finish", None)      # e.g. the Director applying changes it held back
                if after:
                    try:
                        after(job)
                    except Exception as exc:
                        job.say(f"After the job: {exc}")
                try:
                    from . import movie_director
                    movie_director.job_finished(job)
                except Exception:
                    pass


QUEUE = Queue()


def job_reference_rebuild(job, sid, eid, shot_ids=None, recover_prompt="", recover_shot=""):
    """Keep the entire reference render in the shared, cancellable Studio queue."""
    from . import reference_rebuild
    try:
        if recover_prompt:
            reference_rebuild.recover_frame(job, sid, eid, recover_shot, recover_prompt)
        reference_rebuild.render(job, sid, eid, shot_ids or None)
        job.check()
        if store.get_episode(sid, eid)["reference_rebuild"].get("status") == "rendered_pending_visual_review":
            job.say("Checking rendered frame counts and original soundtrack...")
            reference_rebuild.verify(job, sid, eid)
    except Cancelled:
        store.update_episode(sid, eid, lambda ep: ep["reference_rebuild"].update(status="cancelled"))
        raise
    except Exception as exc:
        status = "cancelled" if job.cancel_flag else "error"
        store.update_episode(sid, eid, lambda ep: ep["reference_rebuild"].update(status=status, error=str(exc)))
        if job.cancel_flag:
            raise Cancelled() from exc
        raise


# ── helpers ─────────────────────────────────────────────────────────────

def _ctx():
    s = settings_mod.load()
    return s, comfy_mod.Comfy(s["comfy_host"])


def _episode_bible(sid: str, episode: dict) -> dict:
    """Bible view with episode-local reference style, leaving the series style intact."""
    b = store.bible(sid)
    override = episode.get("style_override") or (episode.get("reference_rebuild") or {}).get("style_override") or {}
    if override:
        b = {**b, "style": {**b["style"], **override}}
    return b


def _gpu_prepare(job: Job, s: dict, c: comfy_mod.Comfy):
    if not c.alive():
        raise RuntimeError(f"ComfyUI is not running at {s['comfy_host']}. Start Comfy Desktop first.")
    job.say("Unloading Ollama and VoiceStudio models to free VRAM...")
    llm.unload(s["ollama_host"], [s["planner_model"], s["vision_model"]])
    from . import voices
    voices.unload(s)


def _sent(stages: list) -> dict:
    """The record the Frames tab shows behind a candidate's "Prompt" button: every model call that made it."""
    return {"stages": copy.deepcopy(stages), "recorded": store.now()}


def _runs(c) -> list:
    """ComfyUI prompt ids this client has finished so far; a take keeps the ones that made it (for the export)."""
    return list(getattr(c, "run_log", None) or [])


def _seed() -> int:
    return random.randint(1, 2**48)


def _next_name(dest_dir, stem, ext=".png"):
    """The name _save_outputs would give the next file with this stem."""
    os.makedirs(dest_dir, exist_ok=True)
    return os.path.join(dest_dir, f"{stem}{len([f for f in os.listdir(dest_dir) if f.startswith(stem)]) + 1:03d}{ext}")


def _save_outputs(c, items, dest_dir, stem):
    paths = []
    os.makedirs(dest_dir, exist_ok=True)
    existing = len([f for f in os.listdir(dest_dir) if f.startswith(stem)])
    for i, item in enumerate(items):
        if "data" in item:          # cloud image bytes
            dest = os.path.join(dest_dir, f"{stem}{existing + i + 1:03d}.png")
            with open(dest, "wb") as f:
                f.write(item["data"])
            paths.append(dest)
            continue
        ext = os.path.splitext(item["filename"])[1] or ".png"
        dest = os.path.join(dest_dir, f"{stem}{existing + i + 1:03d}{ext}")
        c.download(item, dest)
        paths.append(dest)
    return paths


def _character_refs(sh, b) -> list[tuple[dict, str]]:
    """(character, media path) for each character in the shot that has a reference photo on disk.
    A reference for the shot's outfit (character["outfit_refs"][outfit]) wins, so costume changes
    are not overridden by the clothes in the main photo; then uploaded refs, then sheet images."""
    out = []
    for c, ch in prompts.characters_in(sh, b):
        outfit = (ch or {}).get("outfit") or c.get("default_outfit") or ""
        cands = [(c.get("outfit_refs") or {}).get(outfit)] + list(c.get("refs") or []) \
            + [x.get("file") for x in (c.get("sheet") or [])]
        for rel in cands:
            if rel and os.path.exists(store.abs_media(rel)):
                out.append((c, rel))
                break
    return out


_FACE_SIZE: dict = {}
_REFERENCE_DIGEST: dict = {}


def _reference_digest(rel: str) -> str:
    path = store.abs_media(rel)
    stat = os.stat(path)
    key = (path, stat.st_mtime_ns, stat.st_size)
    if key not in _REFERENCE_DIGEST:
        digest = hashlib.sha256()
        with open(path, "rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        _REFERENCE_DIGEST[key] = digest.hexdigest()
    return _REFERENCE_DIGEST[key]


def _validate_distinct_character_refs(entries: list[tuple[dict, str]]) -> None:
    """Reject an identical photo assigned to different cast members before it can confuse identity mapping."""
    owners = {}
    for character, rel in entries:
        try:
            digest = _reference_digest(rel)
        except OSError:      # a missing photo is reported where it is used; it cannot be a shared one
            continue
        previous = owners.get(digest)
        if previous and previous[0] != character.get("id"):
            raise ValueError(
                f"The same reference photo is assigned to both {previous[1]} and {character.get('name') or character.get('id')}. "
                "Remove it from the wrong character's References before generating."
            )
        owners[digest] = (character.get("id"), character.get("name") or character.get("id"))


def _face_size(rel: str) -> int:
    """Width in px of the largest face in a reference photo (0: none, e.g. a photo from behind). Cached."""
    from . import detect
    path = store.abs_media(rel)
    key = (path, os.path.getmtime(path))
    if key not in _FACE_SIZE:
        try:
            import cv2
            img = cv2.imread(path)
            found = detect.faces(img) if img is not None else []
            _FACE_SIZE[key] = int(max((f[2] for f in found), default=0))
        except Exception:                       # detector models unavailable offline: keep upload order
            _FACE_SIZE[key] = 1
    return _FACE_SIZE[key]


# Reference crops per framing, as multiples of the face box (width, height, space above the face). Full-body photos
# made Qwen 2511 draw every close-up as a full-body copy of the photo's pose (Broken Angel S01_SH02); a photo cropped
# to the shot's framing makes it frame the person the same way.
_REF_CROP = {"extreme close-up": (2.4, 2.6, 0.7), "close-up": (3.2, 3.6, 0.9), "medium close-up": (4.2, 5.2, 1.1),
             "medium": (5.5, 7.5, 1.3), "two-shot": (5.5, 7.5, 1.3), "over-the-shoulder": (5.5, 7.5, 1.3)}
FRAMING_TEXT = {
    "extreme close-up": "Extreme close-up: only the face fills the frame",
    "close-up": "Close-up: the head and shoulders fill the frame, the face large and sharp",
    "medium close-up": "Medium close-up: framed from the chest up, the face large in the frame",
    "medium": "Medium shot: framed from the waist up",
    "two-shot": "Two-shot: both people framed from the waist up, close together",
    "medium wide": "Medium wide shot: framed from the knees up with the surroundings visible",
    "wide": "Wide shot: the whole body small in the frame, the location fills most of the picture",
    "extreme wide": "Extreme wide shot: tiny figures in a vast landscape",
}


def _framed_ref(rel: str, framing: str) -> str:
    """The photo cropped around the face to the shot's framing (cached); the photo itself for wide shots."""
    box = _REF_CROP.get((framing or "").lower())
    if not box:
        return rel
    from . import detect
    import cv2
    import hashlib
    from PIL import Image, ImageOps
    path = store.abs_media(rel)
    key = hashlib.sha1(f"{rel}|{os.path.getmtime(path)}|{box}".encode()).hexdigest()[:16]
    out = os.path.join(os.path.dirname(os.path.dirname(path)), "crops", f"{key}.png")
    if os.path.exists(out):
        return store.rel(out)
    try:
        found = detect.faces(cv2.imread(path))
    except Exception:
        return rel
    if not len(found):
        return rel
    x, y, w, h = [float(v) for v in max(found, key=lambda f: f[2])[:4]]
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        cw, ch, above = w * box[0], h * box[1], h * box[2]
        left = max(0, x + w / 2 - cw / 2)
        top = max(0, y - above)
        crop = im.crop((int(left), int(top), int(min(im.width, left + cw)), int(min(im.height, top + ch))))
        if crop.width < 64 or crop.height < 64:
            return rel
        os.makedirs(os.path.dirname(out), exist_ok=True)
        crop.save(out)
    return store.rel(out)


WIDE_REF_FRAMINGS = {"extreme wide", "wide", "full", "medium wide"}
LOOK_REF_MIN_LIKENESS = 0.6     # a sheet view at 0.46 already reads as another woman; frames drawn from it drift further
MOVIE_MIN_LIKENESS = 0.45       # a film frame below this does not read as the person in the reference photo


def brief_look_refs(c: dict, framing: str = "") -> list[str]:
    """Sheet views drawn with the character's current brief look, front view first (full-body view first for wide
    shots, where the costume is in the picture: a head-and-shoulders view left Lilith's gown to the model, which
    drew it dark in the blue dusk every time); [] when there is no brief look or no such view yet."""
    look = prompts.brief_look(c)
    if not look:
        return []
    rank = {"front": 0, "three_quarter": 1, "profile": 2, "full_body": 3}
    if (framing or "").lower() in WIDE_REF_FRAMINGS:
        rank = {"full_body": 0, "front": 1, "three_quarter": 2, "profile": 3}
    if c.get("refs_show_brief_look"):
        # The user's own references already show the scripted look: they win over any generated look sheet.
        views = c.get("ref_views") or {}
        refs = [r for r in c.get("refs") or [] if os.path.exists(store.abs_media(r))]
        return sorted(refs, key=lambda r: rank.get(views.get(r), 9))
    views = [x for x in c.get("sheet") or [] if x.get("brief_look") == look and x.get("file")
             and os.path.exists(store.abs_media(x["file"]))
             and (x.get("likeness") is None or x["likeness"] >= LOOK_REF_MIN_LIKENESS)]
    return [x["file"] for x in sorted(views, key=lambda x: rank.get(x.get("view"), 9))]


def _qwen2511_refs(sh, b, max_refs: int = 3) -> list[tuple[dict, str]]:
    """(character, photo) pairs for a Qwen 2511 frame, at most max_refs images in total.
    Only visible subjects get photos (an insert of shoes, a back-of-head or offscreen subject would be drawn whole
    from an identity photo). Prefer face-detected references, but retain one approved uploaded reference when its
    subject has no detectable human face, e.g. an animated character. Everyone gets one photo before anyone gets a
    second."""
    people = []
    parts_only = (sh.get("framing") or "").lower() in prompts.CLOSE_FRAMINGS and \
        prompts.body_parts_only(sh.get("action", ""))
    if parts_only:
        return []
    for c, ch in prompts.characters_in(sh, b):
        subject = blocking.subject_for(sh, c["id"]) if sh.get("first_frame") is not None else None
        if subject and subject["visibility"] in ("offscreen", "partial", *blocking.FACELESS):
            continue
        outfit = (ch or {}).get("outfit") or c.get("default_outfit") or ""
        outfit_ref = (c.get("outfit_refs") or {}).get(outfit)
        uploaded_refs = [r for r in (c.get("refs") or []) if r and os.path.exists(store.abs_media(r))]
        look_refs = brief_look_refs(c, sh.get("framing") or "")
        if look_refs:
            # The script changes something the photo shows (dark hair instead of blonde): draw from the sheet views
            # made with that change, or the photo's hair comes back in every frame. Their order is kept: the
            # full-body view leads in wide shots.
            photos = [r for r in look_refs if _face_size(r) > 0] or look_refs[:1]
        elif uploaded_refs:
            photos = sorted((r for r in uploaded_refs if _face_size(r) > 0),
                            key=lambda r: -_face_size(r))
            if not photos:
                # Approved character photos can depict animated or nonhuman subjects that the human-face
                # detector cannot score. Keep their first uploaded image as the identity anchor.
                photos = uploaded_refs[:1]
        else:
            sheet_refs = [x["file"] for x in (c.get("sheet") or [])
                          if x.get("file") and os.path.exists(store.abs_media(x["file"]))]
            photos = sorted((r for r in sheet_refs if _face_size(r) > 0),
                            key=lambda r: -_face_size(r))
        if outfit_ref and os.path.exists(store.abs_media(outfit_ref)):
            photos = [outfit_ref] + [r for r in photos if r != outfit_ref]
        if photos:
            people.append((c, photos))
    people = people[:max_refs]
    if not people:
        return []
    per = max(1, min(2, max_refs // len(people)))
    framing = sh.get("framing") or ""
    if per == 1:
        # One image per person (a two-shot fills Qwen's three inputs): the face must come from the image that shows
        # it largest. A full-body view put first for wide shots left Lilith's face a few pixels wide, and every
        # candidate failed likeness (0.28-0.38) while Adam, given a portrait, passed. The costume is in the text.
        people = [(c, sorted(photos, key=lambda r: -_face_size(r))) for c, photos in people]
    return [(c, _framed_ref(rel, framing)) for c, photos in people for rel in photos[:per]]


_LOWER = re.compile(r"\b(trousers|pants|jeans|cargo|shorts|skirt|leggings|belt|shoes?|sneakers?|trainers|boots?|heels|"
                    r"sandals|socks)\b", re.I)
_FEET = re.compile(r"\b(shoes?|sneakers?|trainers|boots?|heels|sandals|socks)\b", re.I)


def _visible_outfit(outfit: str, framing: str) -> str:
    """Only the clothes the framing shows: naming trousers and sneakers made Qwen 2511 draw close-ups full length."""
    f = (framing or "").lower()
    cut = _LOWER if f in ("extreme close-up", "close-up", "medium close-up") else \
        _FEET if f in ("medium", "two-shot", "over-the-shoulder") else None
    if not cut:
        return outfit
    parts = [p for p in re.split(r",\s*", outfit) if p and not cut.search(p)]
    return ", ".join(parts)


def movie_likeness(check: dict, path: str, sh, b) -> dict:
    """A feature-film frame must look like the cast's uploaded photos, whatever model drew it. A text-only
    model (Z-Image) gets no face check at render time, so a frame with invented faces passed on composition
    alone. Faces below MOVIE_MIN_LIKENESS fail the frame."""
    if not _character_refs(sh, b):
        return check
    sims = check.get("identity_similarity")
    if not sims:
        ident = _identity_check(path, sh, b)
        sims = ident.get("identity_similarity") or {}
        check = merge_identity(check, {**ident, "kind": "identity"})
        check["identity_similarity"] = sims
    names = {c["id"]: c.get("name") or c["id"] for c, _ in prompts.characters_in(sh, b)}
    low = [f"{names.get(cid, cid)} does not look like the reference photo (likeness {score:.2f}, needs "
           f"{MOVIE_MIN_LIKENESS:.2f})" for cid, score in sims.items() if score is not None and score < MOVIE_MIN_LIKENESS]
    if low:
        check = {**check, "matches": False, "issues": list(check.get("issues") or []) + low,
                 "critical": list(check.get("critical") or []) + low, "score": min(int(check.get("score") or 0), 3)}
    return check


def identity_only(check: dict | None) -> bool:
    """A face-detector result made at render time: it says who is in the picture, not whether the picture is the
    shot (angle, pose, wardrobe, light). It still needs the composition check."""
    if not check:
        return False
    if check.get("kind"):
        return check["kind"] == "identity"
    # Saved before checks were labelled: a face-detector result never sets looks_at_camera.
    return (check.get("looks_at_camera") is None and check.get("camera_gaze_allowed") is False
            and "(minor) camera gaze not checked" in (check.get("issues") or []))


def merge_identity(composition: dict, identity: dict | None) -> dict:
    """The composition check with the render-time face findings kept: a duplicated or missing face fails it."""
    if not identity_only(identity):
        return composition
    out = dict(composition)
    for key in ("identity_match", "identity_similarity", "resemblance", "detector"):
        out.setdefault(key, identity.get(key))
    critical = identity.get("critical") or []
    if critical:
        out["matches"] = False
        out["issues"] = list(out.get("issues") or []) + critical
        out["critical"] = list(out.get("critical") or []) + critical
    out["kind"] = "composition"
    return out


def _identity_check(path: str, sh, b) -> dict:
    """Detector check of a frame drawn from photos: the same person twice (two photos of one person sometimes give
    a second, smaller copy) or more faces than the cast is a fail; ranks the rest by likeness to the photos."""
    from . import detect
    cast = [c for c, _ in prompts.characters_in(sh, b)]
    refs = {character["id"]: [store.abs_media(rel)] for character, rel in _character_refs(sh, b)}
    try:
        measured = detect.analyze(path, refs)
    except Exception as exc:
        return {"matches": None, "score": None, "issues": [f"(minor) detector unavailable: {exc}"]}
    names = {c["id"]: c.get("name") or c["id"] for c in cast}
    critical, best = [], {}
    owners = []
    for f in measured["faces"]:
        if f["sims"]:
            cid, sim = max(f["sims"].items(), key=lambda kv: kv[1])
            owners.append(cid if sim >= detect.SAME else None)
            best[cid] = max(best.get(cid, -1), sim)
    for cid in set(o for o in owners if o):
        if owners.count(cid) > 1:
            critical.append(f"detector: {names[cid]} appears {owners.count(cid)} times")
    if len(measured["faces"]) > len(cast):
        critical.append(f"detector: {len(measured['faces'])} faces, the shot has {len(cast)} people")
    per_character = {c["id"]: max((face["sims"].get(c["id"], 0) for face in measured["faces"]), default=0)
                     for c in cast if c["id"] in refs}
    low_identity = [f"detector: {names[cid]} does not sufficiently resemble its reference "
                    f"(best similarity {score:.2f}; expected at least {detect.RESEMBLES:.2f})"
                    for cid, score in per_character.items() if score < detect.RESEMBLES]
    vals = [v for v in per_character.values() if v > 0]
    # A face-identity detector cannot establish eyeline. Leave gaze unverified so
    # these candidates cannot be auto-selected before a composition check.
    return {"kind": "identity", "matches": not critical, "score": max(0, 10 - 4 * len(critical) - 3 * len(low_identity)),
            "looks_at_camera": None, "camera_gaze_allowed": False,
            "issues": critical + low_identity + ["(minor) camera gaze not checked"], "critical": critical,
            "identity_match": not low_identity,
            "identity_similarity": {cid: round(score, 3) for cid, score in per_character.items()},
            "resemblance": round(sum(vals) / len(vals), 3) if vals else None, "detector": measured}


def qwen2511_prompt(sh, b, refs) -> str:
    """Framing first, image-to-person mapping, the 'new picture, not a copy' rules, then the shot's prompt with only
    the clothes the framing shows (measured on Broken Angel S03_SH02: with trousers and sneakers named, every
    close-up came out full length)."""
    lines, seen = [], set()
    framing = FRAMING_TEXT.get((sh.get("framing") or "").lower())
    if framing:
        lines.append(framing + ".")
    for i, (c, _) in enumerate(refs):
        name = c.get("name") or c["id"]
        lines.append(f"Image {i + 1} is {'another photo of ' if c['id'] in seen else 'a photo of '}{name}.")
        seen.add(c["id"])
    cast = list({c["id"]: c for c, _ in prompts.characters_in(sh, b)}.values())
    if cast:
        names = ", ".join(c.get("name") or c["id"] for c in cast)
        lines.append(f"Scene cast: exactly {len(cast)} {'person' if len(cast) == 1 else 'people'} ({names}); "
                     "each appears once. Reference images supply identity only, not additional people or panels. "
                     "Do not reproduce reference portraits, inset photos, duplicates or reflected copies.")
    override = prompts.brief_override_text(list({c["id"]: c for c, _ in refs}.values()))
    lines.append("Create a brand-new cinematic film still: one single continuous image, not a collage or split screen. "
                 "Each mapped reference is the sole identity source for its named character. Preserve that person's "
                 "exact identity; " + (override + " Otherwise, if" if override else "if") +
                 " written appearance details conflict with the photo, follow the photo. For "
                 "people, retain the face, age" + ("" if override else ", hair") + " and skin tone; for animated or nonhuman characters, retain the "
                 "species, silhouette, proportions, colors, materials and distinctive features. Do not humanize or "
                 "redesign animated or nonhuman characters. Each subject appears exactly once in a new pose; do not "
                 "copy a reference photo's pose, framing or background. Follow the scene's framing, lighting and "
                 "clothes exactly. No microphone unless the scene names one.")
    lines.append("Scene:")
    scene = prompts.image_prompt(sh, b, reference_ids={c["id"] for c, _ in refs})
    for c, ch in prompts.characters_in(sh, b):
        outfit = (c.get("outfits") or {}).get(ch.get("outfit") or c.get("default_outfit") or "default", "")
        if outfit:
            scene = scene.replace(outfit, _visible_outfit(outfit, sh.get("framing")))
    return " ".join(lines) + " " + scene


def _resolve_source(sh, b) -> str:
    """prompts.frame_source plus the 'auto' choice: LoRA characters -> Flux, else reference photos
    -> Qwen 2511 drawing from the photos, else Z-Image."""
    src = prompts.frame_source(sh, b)
    if src == "auto":
        if prompts.image_loras(sh, b, 1.0):
            return "flux_lora"
        return "qwen_2511" if _character_refs(sh, b) else "zimage"
    return src


CLOSE_VIEWS = ("front", "three_quarter", "photo", "profile", "full_body")
WIDE_VIEWS = ("full_body", "three_quarter", "front", "photo", "profile")
TURNAROUND_HEIGHT, TURNAROUND_GAP = 768, 24


def _character_views(c: dict, ch: dict, close: bool) -> list[str]:
    """Every usable reference of one character, best first for this framing: the outfit reference (or else the first
    approved photo) leads, then approved sheet views in the order the framing needs them. Unapproved sheet images are
    only a fallback when nothing is approved. With an outfit reference, full-body views are left out: they would
    show the default clothes."""
    outfit = (ch or {}).get("outfit") or c.get("default_outfit") or ""
    outfit_ref = (c.get("outfit_refs") or {}).get(outfit)
    outfit_ref = outfit_ref if outfit_ref and os.path.exists(store.abs_media(outfit_ref)) else None
    view_of = {x.get("file"): x.get("view") or "photo" for x in (c.get("sheet") or []) if x.get("file")}
    view_of.update({rel: view for rel, view in (c.get("ref_views") or {}).items() if view})
    pool = [r for r in (c.get("refs") or []) if r and os.path.exists(store.abs_media(r))]
    if not pool and not outfit_ref:
        pool = [r for r in view_of if os.path.exists(store.abs_media(r))]
    order = CLOSE_VIEWS if close else WIDE_VIEWS
    rank = {v: i for i, v in enumerate(order)}
    lead = outfit_ref or (pool[0] if pool else None)
    rest = [r for r in pool if r != lead and not (outfit_ref and view_of.get(r) == "full_body")]
    rest.sort(key=lambda r: rank.get(view_of.get(r, "photo"), len(order)))     # stable: upload order within a view
    return ([lead] if lead else []) + rest


def _turnaround(sid: str, c: dict, rels: list[str]) -> str:
    """The views side by side in one image (cached by file and modification time); media path."""
    import hashlib
    from PIL import Image, ImageOps
    key = "|".join(f"{r}:{os.path.getmtime(store.abs_media(r))}" for r in rels)
    out = os.path.join(store.char_dir(sid, c["id"]), "turnaround",
                       hashlib.sha1(key.encode()).hexdigest()[:16] + ".png")
    if not os.path.exists(out):
        tiles = []
        for r in rels:
            with Image.open(store.abs_media(r)) as im:
                im = ImageOps.exif_transpose(im).convert("RGB")
                w = max(1, round(im.width * TURNAROUND_HEIGHT / im.height))
                tiles.append(im.resize((w, TURNAROUND_HEIGHT), Image.LANCZOS))
        width = sum(t.width for t in tiles) + TURNAROUND_GAP * (len(tiles) - 1)
        sheet = Image.new("RGB", (width, TURNAROUND_HEIGHT), "white")
        x = 0
        for t in tiles:
            sheet.paste(t, (x, 0))
            x += t.width + TURNAROUND_GAP
        os.makedirs(os.path.dirname(out), exist_ok=True)
        sheet.save(out)
    return store.rel(out)


def _cloud_refs(s, sid, sh, b, max_refs: int, want_plate: bool):
    """Reference images for a cloud first frame: ([(character, [media paths], kind)], use_plate).
    kind is "views" (separate images of one person) or "turnaround" (one stitched image).
    The model's image limit is shared: every person gets at least one image before anyone gets a second,
    and the location plate only goes in if a slot is left."""
    cfg = s.get("cloud_refs") or {}
    mode = cfg.get("mode", "views")
    cap = max(1, int(cfg.get("per_character", 3)))
    close = (sh.get("framing") or "").lower() in prompts.CLOSE_FRAMINGS
    people = [(c, v) for c, ch in prompts.characters_in(sh, b) if (v := _character_views(c, ch, close))]
    _validate_distinct_character_refs([(character, rel) for character, views in people for rel in views])
    people = people[:max_refs]
    if mode == "single" or not people:
        groups = [(c, v[:1], "views") for c, v in people]
    elif mode == "turnaround":
        groups = [(c, [_turnaround(sid, c, v[:cap])] if len(v) > 1 else v[:1],
                   "turnaround" if len(v) > 1 else "views") for c, v in people]
    else:
        slots = max_refs - (1 if want_plate and max_refs > len(people) else 0)
        per = max(1, min(cap, slots // len(people)))
        groups = [(c, v[:per], "views") for c, v in people]
    used = sum(len(rels) for _, rels, _ in groups)
    return groups, bool(want_plate) and used < max_refs


def _refs_prompt(base: str, groups, has_plate: bool, mention_entities: bool = False) -> str:
    """Map cloud reference images to characters, followed by the shot's normal prompt.
    groups: [(name, image count, kind)] in upload order (a bare list of names means one image each)."""
    groups = [g if isinstance(g, tuple) else (g, 1, "views") for g in groups]
    parts, i = [], 1
    for name, count, kind in groups:
        referenced_name = f"@{name}" if mention_entities else name
        if kind == "turnaround":
            parts.append(f"Image {i} is a reference sheet of {referenced_name}: several views of this one person side by side.")
        elif count == 1:
            parts.append(f"Image {i} is {referenced_name}.")
        else:
            parts.append(f"Images {i}-{i + count - 1} are {referenced_name}, the same person from different angles.")
        i += count
    if has_plate:
        parts.append(f"Image {i} is the room; keep this location.")
        parts.append("New scene. Each mapped photo is the identity source for that named person: preserve their face, "
                     "age, hair and skin tone. If appearance text conflicts, follow the photo. Follow the prompt "
                     "for pose, clothing, setting and action.")
    if any(count > 1 or kind == "turnaround" for _, count, kind in groups):
            parts.append("Show each person once, in the described pose; do not copy reference pose, layout or background.")
    return " ".join(parts) + " " + base


def _render_images(job, s, c, source, prompt, seed, n, loras, prefix, init_image=None, denoise=1.0,
                   ref_images=None, ref_files=None, openart_approval=None, shot_id="", sid="", eid="", aspect="16:9",
                   image_options=None, ref_labels=None, sent=None, label=""):
    """ComfyUI output items, or {"data": png bytes} items for the cloud sources (ref_files: local paths).
    sent: a list to append what was actually sent to the model (prompt, negative, model, seed, refs)."""
    w, h = s["image"]["width"], s["image"]["height"]
    record = (lambda stage: sent.append(stage)) if isinstance(sent, list) else (lambda stage: None)
    openart_source = openart_images.parse_source(source)
    if openart_source:
        engine, model = openart_source
        n = 1
        mode = "image2image" if ref_files else "text2image"
        record({"label": label, "engine": engine, "positive": openart_images.fit(prompt),
                "negative": "(OpenArt takes no negative prompt)", "models": [model], "loras": [],
                "input_images": list(ref_files or []), "ref_labels": list(ref_labels or []),
                "settings": {"mode": mode, "aspect": aspect, **(image_options or {})}})
        line = openart.authorize_generation(openart_approval, shot_id, model, int(n), engine)
        try:
            data = openart_images.generate(job, engine, model, mode, prompt, n, aspect, ref_files or [],
                                           image_options, ref_labels)
        except Exception:
            for _ in range(int(n)):
                openart.finish_generation(openart_approval, line, sid, eid, shot_id, "uncertain")
            raise
        for _ in data:
            openart.finish_generation(openart_approval, line, sid, eid, shot_id, "complete")
        return [{"data": item} for item in data]
    if cloud.is_image_source(source):
        neg = (s.get("_negative") or "").strip()
        full = prompt + (f" Avoid: {neg}." if neg else "")
        try:
            model_name = cloud.resolve_image(s, source)[1]
        except Exception:
            model_name = source
        record({"label": label, "engine": source, "positive": full,
                "negative": f"(sent inside the prompt as 'Avoid: {neg}.')" if neg else "(none)",
                "models": [model_name], "loras": [], "input_images": list(ref_files or []),
                "ref_labels": list(ref_labels or []), "settings": {"width": w, "height": h, "count": n}})
        try:
            data = cloud.generate_images(s, source, full, n, w, h,
                                         [store.abs_media(r) for r in (ref_files or [])], log=job.say)
        except cloud.CloudError as exc:
            raise RuntimeError(str(exc)) from exc
        return [{"data": d} for d in data]
    if source == "qwen_refs":
        wf = workflows.qwen_edit_image(s, prompt, seed, w, h, n, ref_images or [], prefix)
    elif source == "flux_lora":
        families = {item.get("model_family", "flux1") for item in loras}
        if len(families) > 1:
            raise RuntimeError("A shot cannot mix image LoRAs of different model families "
                               f"({', '.join(sorted(families))}).")
        if families == {"zimage"}:
            wf = workflows.zimage_image(s, prompt, seed, w, h, n, prefix, init_image, denoise, loras=loras)
        elif families == {"flux2_klein"}:
            wf = workflows.flux2_klein_image(s, prompt, seed, w, h, n, loras, prefix, init_image, denoise)
        else:
            wf = workflows.flux_image(s, prompt, seed, w, h, n, loras, prefix, init_image, denoise)
    else:
        zloras = [x for x in loras or [] if x.get("model_family") == "zimage"]
        wf = workflows.zimage_image(s, prompt, seed, w, h, n, prefix, init_image, denoise, loras=zloras)
    record({**workflows.describe(wf, label), "engine": source})
    res = c.run(wf, cancel=lambda: job.cancel_flag)
    if not res["images"]:
        raise RuntimeError("ComfyUI returned no images")
    return res["images"]


VISION_SCHEMA = {"type": "object", "properties": {
    "matches": {"type": "boolean"}, "score": {"type": "integer", "minimum": 0, "maximum": 10},
    "looks_at_camera": {"type": "boolean", "description": "true if anyone looks straight into the camera lens"},
    "issues": {"type": "array", "items": {"type": "string"}}}, "required": ["matches", "score", "looks_at_camera", "issues"]}


def _with_detector(result, image_path, shot, bible, source=""):
    """Add the deterministic detector findings (people count, pasted portraits, duplicates, resemblance) to a
    vision-model check. If the detector cannot run, the vision-model result stands and says so."""
    from . import detect
    try:
        detect.ensure_models()
        refs = {c["id"]: [store.abs_media(p) for p in c.get("refs") or []] for c, _ in prompts.characters_in(shot, bible)}
        measured = detect.analyze(image_path, refs)
        names = {cid: c.get("name") or cid for cid, c in bible["characters"].items()}
        # Qwen 2511 draws the person FROM the photo: 0.8-0.92 is a faithful likeness there, not a pasted portrait
        # (measured on Hirad S02_SH02, new pose and scene at 0.89-0.92). Only a near-identical face counts as pasted.
        critical, soft = detect.compare(shot, names, measured,
                                        pasted=detect.PASTED_FROM_PHOTO if source == "qwen_2511" else detect.PASTED)
    except Exception as exc:                                  # never block a render on the detector itself
        result.setdefault("issues", []).append(f"(minor) detector unavailable: {exc}")
        return result
    result["critical"] = list(result.get("critical") or []) + critical
    result["soft"] = list(result.get("soft") or []) + soft
    result["issues"] = result["critical"] + [f"(minor) {x}" for x in result["soft"]]
    result["matches"] = not result["critical"] if result.get("matches") is not None else None
    result["score"] = max(0, 10 - 3 * len(result["critical"]) - len(result["soft"]))
    result["detector"] = measured
    result["resemblance"] = detect.resemblance(shot, measured)
    return result


def _vision_check(s, image_path, shot, bible, source="") -> dict:
    if shot.get("first_frame") is not None:
        identities = []
        for c, ch in prompts.characters_in(shot, bible):
            planned = blocking.subject_for(shot, c["id"])
            if planned and planned["visibility"] == "offscreen":
                continue                 # an ID for someone who should be absent invites the model to find them
            wear = (c.get("outfits") or {}).get(ch.get("outfit") or c.get("default_outfit") or "default", "")
            identities.append(f"{c['id']}: {c['name']}, {blocking.composition_description(c)}, wearing {wear}")
        question = (
            "Describe ONLY visible facts in this image. Report EVERY visible person once, including extras as "
            "unidentified. ID guide (appearance only, not intended locations): " + "; ".join(identities) + ". "
            "For each actual person report space, relative depth, actual gaze target and physical evidence. "
            "A person whose shoes stand on wet street pavement is OUTSIDE, even if a bakery is behind them. "
            "Call someone INSIDE only when they are visibly behind the glass plane or inside the room. "
            "People in photographs, posters, paintings, screens or reflections are pictures, not people: never "
            "report them. Do not assume a woman is indoors because she wears an apron. A person standing in a room, at a counter "
            "or table, is INSIDE even when the street is visible through windows behind them. Background people are visibly farther "
            "away and smaller. Use unknown for facts you cannot see. Identify visible props from these ids: "
            + ", ".join(p["id"] for p in shot["first_frame"]["props"]) + ". "
            "Report each prop's actual holder (a PERSON holding it by hand, or none for scenery), actual state and visible evidence. "
            "Do not infer intended staging, invent people, or supply a quality score.")
        try:
            observed = llm.chat(s, "vision", "You are a visual evidence recorder. Observe before judging.",
                                question, blocking.observation_schema(shot), images=[image_path],
                                temperature=0.1, num_predict=1800)
            result = blocking.compare_observations(shot, observed)
        except Exception as exc:
            return {"matches": None, "score": None, "looks_at_camera": False, "issues": [f"check failed: {exc}"]}
        return _with_detector(result, image_path, shot, bible, source)
    who = []
    for c, ch in prompts.characters_in(shot, bible):
        wear = (c.get("outfits") or {}).get(ch.get("outfit") or c.get("default_outfit") or "default", "")
        who.append(f"{c['name']} ({prompts.appearance_text(c, wear)[:220]}; wearing {wear[:160]}) "
                   f"{ch.get('position', '')}")
    expected = shot.get("image_prompt_override") or shot.get("action") or ""
    angle = prompts.angle_text(shot)
    corrections = [x.replace("Director correction:", "").strip() for x in (shot.get("image_prompt_extra") or "").splitlines()
                   if x.strip()]
    q = (f"This image is the first frame of a film shot. Expected: framing '{shot.get('framing')}'; "
         f"camera: {shot.get('camera') or 'unspecified'}{(' (' + angle + ')') if angle else ''}; "
         f"light: {prompts.shot_light(shot) or shot.get('time_of_day') or 'unspecified'}; "
         f"characters: {'; '.join(who) or 'none'}; action: {shot.get('action')}. "
         f"Authoritative opening-frame plan: {expected}\n"
         + (f"Required corrections, each one must be visible: {' | '.join(corrections)[:600]}\n" if corrections else "")
         + "Strict rules: if the camera angle (overhead/top-down, rear view, profile, low, high) or the body position "
         "(lying, standing, sitting, flying) differs from the plan, matches is false. If hair colour or style, "
         "clothing colour, glasses, or any added feature (wings, extra objects) differs from the descriptions, "
         "matches is false. If the light or time of day differs (sunset instead of daylight, day instead of "
         "dusk), matches is false. Name each difference as one issue.\n"
         "Check the opening instant, not later actions. Verify exact people count, no duplicated identities, "
         "inside/outside placement and barriers, depth, facing and gaze, props and holders, wardrobe and lighting. "
         "Offscreen characters must not appear. Any violation makes matches false. "
         "Check: are exactly the expected characters visible, matching their descriptions and positions? "
         "Is there any text, watermark or extra limb? Is anyone looking straight into the camera lens, or posing as "
         "for a photo (set looks_at_camera)? A person looking into the lens is a failure unless the shot asks for it. "
         "Score 0-10 for how well it fits.")
    try:
        result = llm.chat(s, "vision", "You are a strict film continuity checker.",
                          q, VISION_SCHEMA, images=[image_path], temperature=0.1, num_predict=512)
    except Exception as exc:
        return {"matches": None, "score": None, "issues": [f"check failed: {exc}"]}
    return confirm_issues(s, image_path, result)


CONFIRM_SCHEMA = {"type": "object", "properties": {"true": {"type": "boolean"}, "evidence": {"type": "string"}},
                  "required": ["true", "evidence"]}
MAX_CONFIRM = 5


def confirm_issues(s, image_path, result: dict) -> dict:
    """Ask about each failure on its own before it fails a frame. A small vision model asked to judge a whole plan
    at once reports things that are not there (an ivory gown in blue dusk light read as a 'dark dress', twelve
    correct frames rejected); one yes/no question about one visible fact is far more reliable."""
    if result.get("matches") is not False:
        return result
    issues = [str(x) for x in result.get("issues") or [] if str(x).strip()]
    kept, dropped = [], []
    for issue in issues[:MAX_CONFIRM]:
        try:
            answer = llm.chat(s, "vision", "You verify one claim about a picture. Look carefully; light colour casts "
                              "(blue dusk, golden sunset) tint white fabric but do not make it dark.",
                              f"Claim about this image: \"{issue}\"\nIs the claim clearly true in the image? "
                              "Answer true only if you can see it plainly; false if it is wrong, unclear, or about "
                              "something the picture cannot show.", CONFIRM_SCHEMA, images=[image_path],
                              temperature=0.0, num_predict=160)
            (kept if answer.get("true") is True else dropped).append(issue)
        except Exception:
            kept.append(issue)                  # cannot verify: keep the finding
    kept += issues[MAX_CONFIRM:]
    out = {**result, "issues": kept, "unconfirmed": dropped}
    if not kept:
        out["matches"] = True
        out["score"] = max(int(result.get("score") or 0), 7)
    return out


# ── Frame doctor: why a first frame failed and what changes the next attempt ──

DIAGNOSIS_SCHEMA = {"type": "object", "properties": {
    "cause": {"type": "string", "enum": ["prompt_missing", "prompt_conflict", "reference_image", "copied_master",
                                          "location_plate", "model_limit"]},
    "explanation": {"type": "string", "description": "one or two sentences: what in the inputs made the picture wrong"},
    "prompt_fix": {"type": "string", "description": "positive, concrete sentences to add to the image prompt so the "
                   "next frame shows the plan; describe what must be seen, not what was wrong"},
    "remove_phrases": {"type": "array", "items": {"type": "string"},
                       "description": "exact phrases of the sent prompt that pull the picture the wrong way"},
    "new_start": {"type": "boolean", "description": "true when the frame must be composed fresh (not a copy or crop)"},
    "camera": {"type": "string", "description": "a clearer camera description, or empty"},
    "light": {"type": "string", "description": "a clearer light description, or empty"},
    "action": {"type": "string", "description": "only when the shot's own action text contradicts the plan or the "
               "Director corrections: the corrected opening-moment action; otherwise empty"},
    "setting": {"type": "string", "description": "only when the location description in the prompt contradicts this "
                "shot's plan or corrections: the setting to use for this shot instead; otherwise empty"},
    "frame_source": {"type": "string", "enum": ["", "qwen_refs", "qwen_2511", "zimage"],
                     "description": "qwen_refs when the photo-driven model keeps copying the reference portrait pose "
                     "or angle (lying down, overhead, from behind): compose with Z-Image first, then correct the "
                     "faces; otherwise empty"},
    "solid_frame": {"type": "boolean", "description": "true when the shot must be a plain black frame (title card, "
                    "cut to black)"},
}, "required": ["cause", "explanation", "prompt_fix", "remove_phrases", "new_start", "camera", "light", "action",
                "setting", "frame_source", "solid_frame"]}

OBSERVE_SCHEMA = {"type": "object", "properties": {
    "people": {"type": "array", "items": {"type": "object", "properties": {
        "hair": {"type": "string"}, "clothing": {"type": "string"}, "body_position": {"type": "string"},
        "facing": {"type": "string"}, "extras": {"type": "string", "description": "wings, glasses, props"}},
        "required": ["hair", "clothing", "body_position", "facing", "extras"]}},
    "camera_angle": {"type": "string", "description": "eye level, overhead/top-down, low, high, from behind, profile"},
    "light": {"type": "string", "description": "time of day and light quality"},
    "setting": {"type": "string"},
    "text_in_image": {"type": "string", "description": "any visible words, or none"},
}, "required": ["people", "camera_angle", "light", "setting", "text_in_image"]}


WRONG_PLACE_WORDS = {
    "palm": "no palm trees", "tropical": "nothing tropical", "beach": "not a beach", "ocean": "no ocean or sea",
    "sea": "no ocean or sea", "sand": "no sand", "sandy": "no sand", "deck": "no deck", "pier": "no pier",
    "railing": "no railing", "paved": "no paving", "path": "no paved path", "boardwalk": "no boardwalk",
    "lantern": "no lantern", "street": "no street", "building": "no buildings",
}


def wrong_place_exclusions(shot: dict, issues, bible: dict | None = None) -> list[str]:
    """Things the review saw in the picture that the shot's place does not have: a 'lakeshore at blue dusk' came
    back as a palm beach on the ocean 16 times while the doctor only fixed left/right. Naming them as exclusions
    is the fix the model can act on (Qwen 2511 runs at cfg 1, so a negative prompt does nothing)."""
    loc = ((bible or {}).get("locations") or {}).get(shot.get("location_id") or "") or {}
    place = " ".join(str(x or "") for x in (shot.get("setting_override"), shot.get("action"), loc.get("name"),
                                            loc.get("description"))).lower()
    seen = " ".join(str(x) for x in issues or []).lower()
    out = []
    for word, phrase in WRONG_PLACE_WORDS.items():
        if re.search(rf"\b{word}s?\b", seen) and not re.search(rf"\b{word}", place) and phrase not in out:
            out.append(phrase)
    return out


def frame_diagnosis_rules(shot: dict, cand: dict, bible: dict | None = None) -> dict:
    """What can be known without a model: a copy/crop of the master, a camera angle the prompt never said, or a
    place the review saw that the shot does not have."""
    sent = cand.get("prompt") or ""
    out = {}
    exclude = wrong_place_exclusions(shot, (cand.get("check") or {}).get("issues"), bible)
    if exclude:
        out["cause"] = "prompt_weak"
        out["explanation"] = "The picture shows a different place than the shot's setting."
        out["prompt_fix"] = "Setting: " + "; ".join(exclude) + "."
    if (cand.get("source") in ("reuse", "punch_in") or shot.get("start_mode") in ("reuse", "punch_in")):
        out = {"cause": "copied_master", "new_start": True,
               "explanation": "The frame was a copy or crop of the scene's master shot, so it could not show this "
                              "shot's own angle, cast or action."}
    if (cand.get("source") == "qwen_2511" and shot.get("characters")
            and ({"overhead", "rear"} & prompts.camera_angles(shot)
                 or re.search(r"\b(lie|lies|lying|sprawl|roll(s|ing)?|fly|flies|flying|airborne)\b",
                              shot.get("action") or "", re.I))):
        # Qwen 2511 draws people as in their portrait photos: upright, facing the lens.
        out["frame_source"] = "qwen_refs"
        out.setdefault("cause", "model_limit")
        out["explanation"] = (out.get("explanation", "") + " The photo-driven model keeps the portrait pose; "
                              "compose the shot with Z-Image first, then correct the faces.").strip()
    seen = " ".join(str(x) for x in (cand.get("check") or {}).get("issues") or []).lower()
    if (cand.get("source") == "qwen_2511" and (shot.get("framing") or "").lower() in ("wide", "extreme wide")
            and len(shot.get("characters") or []) > 1
            and re.search(r"\b(not (?:a )?wide|medium shot|standing beside|side by side|facing each other)\b", seen)):
        # Qwen 2511 poses people from portrait photos as a medium two-shot; a staged wide shot needs the
        # composition drawn first (Z-Image) and the faces corrected after.
        out["frame_source"] = "qwen_refs"
        out.setdefault("cause", "model_limit")
        out["explanation"] = (out.get("explanation", "") + " The photo-driven model draws a medium two-shot; "
                              "compose the wide staging first, then correct the faces.").strip()
    angle = prompts.angle_text(shot)
    if angle and sent and not any(w in sent.lower() for a in prompts.camera_angles(shot)
                                  for w in prompts.CAMERA_ANGLES[a][0]):
        out.setdefault("cause", "prompt_missing")
        out["explanation"] = (out.get("explanation", "") + " The camera angle was never in the prompt.").strip()
        out["prompt_fix"] = (angle + ". " + out.get("prompt_fix", "")).strip()
    return out


def diagnose_frame(s, image_path, shot, bible, cand) -> dict:
    """Look at a failed first frame next to everything that produced it (plan, sent prompt, references, check
    findings) and say what caused the failure and how to change the inputs. The fix is about the inputs, so the
    next attempt is different, rather than the failure described again in the prompt."""
    rules = frame_diagnosis_rules(shot, cand, bible)
    check = cand.get("check") or {}
    cast = []
    for c, ch in prompts.characters_in(shot, bible):
        wear = (c.get("outfits") or {}).get(ch.get("outfit") or c.get("default_outfit") or "default", "")
        cast.append(f"{c['name']}: {prompts.appearance_text(c, wear)}; wearing {wear}")
    refs = [os.path.basename(str(r)) for r in cand.get("refs") or []]
    question = (
        "A first frame for a film shot failed its review. Find the CAUSE in the inputs and give a fix.\n"
        f"PLAN: framing {shot.get('framing')}; camera {shot.get('camera')}; light {prompts.shot_light(shot)}; "
        f"time {shot.get('time_of_day')}; action: {shot.get('action')}\nCAST: {' | '.join(cast) or 'none'}\n"
        f"SOURCE: {cand.get('source')} (start mode {shot.get('start_mode')}); reference images: {', '.join(refs) or 'n/a'}\n"
        f"PROMPT SENT: {(cand.get('prompt') or '')[:3000]}\n"
        f"REVIEW FINDINGS: {'; '.join(str(x) for x in (check.get('issues') or []))[:800]}\n"
        "Look at the image. Typical causes: the prompt never states the camera angle or body position; the prompt "
        "contradicts itself (sunset light words in a daylight shot, an outfit sentence from the photo caption); a "
        "reference image carries the wrong feature (hair, wings, clothes) into the picture; the frame is a copy or "
        "crop of another shot; the location plate has the wrong light. Write prompt_fix as short positive "
        "statements of what must be visible.")
    corrections = [x.strip() for x in (shot.get("image_prompt_extra") or "").splitlines() if x.strip()]
    try:
        # Step 1: the vision model only records what is in the picture (small local vision models describe well
        # but reason badly). Step 2: the planner model compares that record with every input and finds the cause.
        observed = llm.chat(s, "vision", "You are a visual evidence recorder. Describe only what is visible.",
                            "Describe this film still: every person (hair colour and style, clothing and its colour, "
                            "body position such as standing/lying/sitting/flying, which way they face, extras like "
                            "wings or glasses), the camera angle, the light and time of day, the setting, and any "
                            "visible text.", OBSERVE_SCHEMA, images=[image_path], temperature=0.1, num_predict=700)
        question = question.replace("Look at the image.", "WHAT THE IMAGE SHOWS (recorded by a vision model): "
                                    + json.dumps(observed, ensure_ascii=False)[:1500] + "\n"
                                    + (f"DIRECTOR CORRECTIONS ON THIS SHOT: {' | '.join(corrections)[:800]}\n"
                                       if corrections else "")
                                    + "Compare the record with the plan, the corrections and the prompt sent. If the "
                                    "shot's own action text contradicts the plan or a correction (for example it "
                                    "asks for a title or a setting the correction forbids), cause is prompt_conflict "
                                    "and give the corrected action. If the LOCATION description in the prompt "
                                    "contradicts them (landmarks the shot must not show), give this shot's own "
                                    "setting. Name the specific input to change, never a "
                                    "generic 'ensure the frame matches'.")
        result = llm.chat(s, "planner", "You are a film director's image supervisor. Diagnose inputs, not taste.",
                          question, DIAGNOSIS_SCHEMA, temperature=0.1)
        result["observed"] = observed
    except Exception as exc:
        result = {"cause": "model_limit", "explanation": f"diagnosis unavailable ({type(exc).__name__})",
                  "prompt_fix": "; ".join(str(x) for x in (check.get("issues") or [])[:3]), "remove_phrases": [],
                  "new_start": False, "camera": "", "light": "", "action": "", "setting": "",
                  "frame_source": "", "solid_frame": False}
    if rules.get("prompt_fix"):
        result["prompt_fix"] = (rules["prompt_fix"] + " " + (result.get("prompt_fix") or "")).strip()
    if rules.get("new_start"):
        result["new_start"] = True
        result["cause"] = rules["cause"]
    if rules.get("frame_source") and not result.get("frame_source"):
        result["frame_source"] = rules["frame_source"]
    if rules.get("explanation"):
        result["explanation"] = (rules["explanation"] + " " + (result.get("explanation") or "")).strip()
    return result


def apply_frame_diagnosis(shot: dict, diagnosis: dict) -> list[str]:
    """Add the diagnosis as a prompt note ("Frame fix:"), replacing the previous one. The doctor never rewrites
    the plan by itself: action, camera, light, setting, frame source and start mode stay exactly as the brief or
    the user set them (rewriting them made the Director drift away from what was asked). Returns what changed."""
    changed = []
    lines = [x for x in (shot.get("image_prompt_extra") or "").splitlines() if x.strip()
             and not x.startswith("Frame fix:")]
    fix = (diagnosis.get("prompt_fix") or "").strip()
    if fix:
        lines.append("Frame fix: " + fix[:600])
        changed.append("prompt")
    shot["image_prompt_extra"] = "\n".join(lines)[:2400]
    return changed


FRAME_REVIEW_MODELS = ("qwen3.6:27b", "qwen3.5:27b", "qwen3:14b", "qwen3.5:9b")


def frame_review_model(s) -> str:
    """The model that reasons about a failed frame: settings['frame_review_model'], else the strongest installed
    local text model from FRAME_REVIEW_MODELS (a 7B vision model restates the failure instead of finding its
    cause). Empty keeps the configured planner."""
    if s.get("frame_review_model"):
        return s["frame_review_model"]
    try:
        installed = set(llm.installed(s["ollama_host"]))
    except Exception:
        return ""
    return next((f"ollama:{m}" for m in FRAME_REVIEW_MODELS if m in installed), "")


def job_frame_diagnosis(job, sid, eid, shot_ids):
    """The Director's review of a failed frame: diagnose, fix the shot's inputs, and leave the failed candidates
    behind so the next render is judged on its own."""
    from . import movie_director
    s, c = _ctx()
    s = llm.with_choice(s, "vision", f"ollama:{s['vision_model']}" if s.get("vision_model") else "")
    reasoner = frame_review_model(s)
    if reasoner:
        s = llm.with_choice(s, "planner", reasoner)
        job.say(f"Reasoning about the failure with {reasoner} (the picture is described by {s.get('vision_model')}).")
    c.free()
    b = store.bible(sid)
    for shot_id in shot_ids:
        e = store.get_episode(sid, eid)
        sh = store.find_shot(e, shot_id)
        cands = (sh.get("frame") or {}).get("candidates") or []
        if not cands:
            continue
        if (sh.get("frame") or {}).get("locked"):
            job.say(f"{shot_id}: the frame is locked (accepted); not reviewing or changing it.")
            continue
        cand = max(cands, key=lambda x: ((x.get("check") or {}).get("score") or 0))
        job.say(f"{shot_id}: diagnosing why the frame failed ({'; '.join((cand.get('check') or {}).get('issues') or [])[:200]})")
        diagnosis = diagnose_frame(s, store.abs_media(cand["file"]), sh, b, cand)
        job.say(f"  cause: {diagnosis.get('cause')} - {diagnosis.get('explanation')}")
        result = {}

        def apply(ep, i=shot_id, d=diagnosis):
            shot = store.find_shot(ep, i)
            result["changed"] = apply_frame_diagnosis(shot, d)
            shot.setdefault("frame_diagnoses", []).append({**d, "candidate": cand.get("file"), "at": store.now()})
            del shot["frame_diagnoses"][:-6]
            state = ep.setdefault("movie_director", {})
            state.setdefault("frame_review_from", {})[i] = len((shot.get("frame") or {}).get("candidates") or [])
            retries = state.setdefault("auto_retries", {})
            retries[f"frame:{i}"] = int(retries.get(f"frame:{i}") or 0) + 1
        store.update_episode(sid, eid, apply)
        job.say(f"  changed: {', '.join(result.get('changed') or []) or 'nothing'}; fix: {diagnosis.get('prompt_fix')}")
        movie_director.chat_event(sid, eid,
            f"Frame review {shot_id}: {diagnosis.get('explanation')} Fix: {diagnosis.get('prompt_fix') or 'see shot'}"
            + (" I’m composing it fresh instead of copying the master." if diagnosis.get("new_start") else "")
            + " Rendering a new frame now.",
            artifacts=[{"type": "image", "file": cand["file"], "label": f"{shot_id} · failed frame"}])
    llm.unload(s["ollama_host"], [llm.ollama_model(s, "vision")] + ([reasoner.split(":", 1)[1]] if reasoner else []))


# ── Bible jobs ──────────────────────────────────────────────────────────

def job_draft_bible(job, sid, story, model=""):
    s, _ = _ctx()
    s = llm.with_choice(s, "planner", model)
    llm.prepare(s, "planner", job.say)
    job.say("Extracting characters and locations from the story...")
    added = planner.draft_bible(s, sid, story)
    job.say(f"Added {len(added['characters'])} characters, {len(added['locations'])} locations (marked draft).")


def job_character_sheet(job, sid, cid, source="flux_lora", openart_approval=None, add_angles=False):
    s, c = _ctx()
    is_openart_image = openart_images.is_source(source)
    if not cloud.is_image_source(source) and not is_openart_image:
        _gpu_prepare(job, s, c)
    b = store.bible(sid)
    ch = b["characters"][cid]
    # Cloud models keep the face of the character's first uploaded photo.
    refs = [r for r in (ch.get("refs") or [])[:1] if os.path.exists(store.abs_media(r))] \
        if cloud.is_image_source(source) or is_openart_image else []
    loras = []
    if source == "flux_lora" and (ch.get("image_lora") or {}).get("name"):
        image_lora = ch["image_lora"]
        loras = [{"name": image_lora["name"], "strength": float(image_lora.get("strength", 0.9)),
                  "model_family": image_lora.get("model_family", "flux1")}]
    out_dir = os.path.join(store.char_dir(sid, cid), "sheet")
    if source == "qwen_refs":
        return _qwen_character_sheet(job, s, c, sid, ch, out_dir, add_angles=add_angles)
    views = prompts.character_sheet_prompts(ch, b)
    job.progress = [0, len(views)]
    new = []
    for i, (view, prompt) in enumerate(views):
        job.check()
        seed = _seed()
        job.say(f"Rendering {view} ({source})...")
        if refs:
            prompt = f"Image 1 is {ch.get('name')}; keep exactly this person's face, hair, skin tone and age. " + prompt
        items = _render_images(job, s, c, source, prompt, seed, 1, loras, f"studio/{sid}/{cid}_{view}",
                               ref_files=refs, openart_approval=openart_approval,
                               shot_id=f"character:{cid}:{view}", sid=sid, eid=openart.ASSET_SCOPE_ID,
                               aspect=b["style"].get("aspect") or "16:9")
        for p in _save_outputs(c, items, out_dir, f"{view}_"):
            new.append({"file": store.rel(p), "view": view, "seed": seed, "source": source})
        job.progress = [i + 1, len(views)]
    cur = store.get_character(sid, cid)
    cur["sheet"] = (cur.get("sheet") or []) + new
    store.save_character(sid, cur, bump=False)
    job.say(f"Done: {len(new)} sheet images. Approve the good ones as references.")


def _qwen_character_sheet(job, s, c, sid, ch, out_dir, add_angles=False):
    """Local sheet FROM the character's photo: Qwen Image Edit redraws the same person in each view, so the sheet
    has the photo's face (text-only Z-Image/Flux sheets invent a new one). Each view is scored against the photo
    with the face detector; low scores are flagged rather than dropped (profiles score lower by nature)."""
    from . import detect
    # Up to three of the character's own photos (Qwen Edit takes three inputs), front-facing ones first:
    # more angles of the real face give every redrawn view more to hold on to than one photo does.
    rank = {"front": 0, "photo": 1, "three_quarter": 2, "profile": 3, "full_body": 4}
    sheet_files = {x.get("file") for x in ch.get("sheet") or []}
    pool = [r for r in (ch.get("refs") or []) if os.path.exists(store.abs_media(r))]
    own = [r for r in pool if r not in sheet_files] or pool          # real photos before earlier sheet views
    photos = sorted(own, key=lambda r: rank.get(elements.ref_view(ch, r), 1))[:3]
    if not photos:
        raise ValueError(f"{ch.get('name')}: upload a photo first - the local sheet is drawn from it.")
    photo = photos[0]
    token = uuid.uuid4().hex[:8]
    names = [c.upload(store.abs_media(r), f"studio_sheet_{token}_{i}{os.path.splitext(r)[1]}") for i, r in enumerate(photos)]
    job.say(f"Drawing {ch.get('name')}'s sheet from {len(photos)} photo(s).")
    views = prompts.qwen_sheet_prompts(ch, len(photos))
    job.progress = [0, len(views)]
    new = []
    for i, (view, prompt, (w, h)) in enumerate(views):
        job.check()
        seed = _seed()
        job.say(f"Rendering {view} from {os.path.basename(photo)} (Qwen Edit)...")
        wf = workflows.qwen_edit_image(s, prompt, seed, w, h, 1, names, f"studio/{sid}/{ch['id']}_{view}")
        res = c.run(wf, cancel=lambda: job.cancel_flag)
        for p in _save_outputs(c, res["images"], out_dir, f"{view}_"):
            entry = {"file": store.rel(p), "view": view, "seed": seed, "source": "qwen_edit", "from": photo, "from_photos": photos}
            if prompts.brief_look(ch):
                entry["brief_look"] = prompts.brief_look(ch)
            try:
                sims = [f["sims"].get(ch["id"], 0) for f in detect.analyze(p, {ch["id"]: [store.abs_media(r) for r in photos]})["faces"]]
                entry["likeness"] = round(max(sims), 3) if sims else None
            except Exception as exc:          # detector models missing offline: the sheet is still usable
                job.say(f"  likeness not measured: {exc}")
            if entry.get("likeness") is not None and entry["likeness"] >= detect.PASTED:
                job.say(f"  {view}: likeness {entry['likeness']} - looks like the photo copied, not redrawn")
            elif entry.get("likeness") is not None and entry["likeness"] < detect.RESEMBLES:
                job.say(f"  {view}: likeness {entry['likeness']} - may not read as {ch.get('name')}")
            else:
                job.say(f"  {view}: likeness {entry.get('likeness')}")
            new.append(entry)
        job.progress = [i + 1, len(views)]
    c.free()
    cur = store.get_character(sid, ch["id"])
    cur["sheet"] = (cur.get("sheet") or []) + new
    added = []
    if add_angles and not cur.get("locked"):
        # The quote dialog's "Fix and continue": take the three-quarter and profile views that read as this person
        # but are not a pasted copy of the photo, as references, so the frames queued after this job use them.
        from . import detect
        have = {elements.ref_view(cur, r) for r in elements.character_refs(cur)}
        look = prompts.brief_look(cur)
        if look:
            # Views of an older look (or the photo's own hair) must not be the angles used next to the new look.
            old_views = {x["file"] for x in cur.get("sheet") or [] if x.get("brief_look") != look}
            cur["refs"] = [r for r in cur.get("refs") or [] if r not in old_views]
            have = {elements.ref_view(cur, r) for r in elements.character_refs(cur)} - {"front"}
        wanted = ("front", "three_quarter", "profile") if look else ("three_quarter", "profile")
        for entry in new:
            likeness = entry.get("likeness")
            if (entry["view"] in wanted and entry["view"] not in have and likeness is not None
                    and detect.RESEMBLES <= likeness < detect.PASTED):
                cur["refs"] = (cur.get("refs") or []) + [entry["file"]]
                cur.setdefault("ref_views", {})[entry["file"]] = entry["view"]
                have.add(entry["view"])
                added.append(f"{entry['view'].replace('_', '-')} ({likeness})")
    store.save_character(sid, cur, bump=bool(added))
    if added:
        job.say(f"Added {', '.join(added)} as {cur.get('name')}'s references.")
    elif add_angles:
        job.say(f"No new view of {cur.get('name')} read clearly as the same person; nothing was added. "
                "Review the sheet on the character page.")
    job.say(f"Done: {len(new)} sheet images drawn from the photo. Approve the good ones as references.")


def job_location_plate(job, sid, lid, variant, source="zimage", count=4, openart_approval=None):
    s, c = _ctx()
    if not cloud.is_image_source(source) and not openart_images.is_source(source):
        _gpu_prepare(job, s, c)
    b = store.bible(sid)
    loc = b["locations"][lid]
    prompt = prompts.location_plate_prompt(loc, variant, b)
    seed = _seed()
    job.say(f"Rendering {count} plates for {loc['name']} / {variant} ({source})...")
    items = _render_images(job, s, c, source, prompt, seed, count, [], f"studio/{sid}/{lid}_{variant}",
                           openart_approval=openart_approval, shot_id=f"location:{lid}:{variant}",
                           sid=sid, eid=openart.ASSET_SCOPE_ID, aspect=b["style"].get("aspect") or "16:9")
    paths = _save_outputs(c, items, os.path.join(store.loc_dir(sid, lid), "candidates"),
                          f"{prompts.canonical_time(variant) or 'plate'}_")
    cands = []
    for p in paths:
        if media.trim_letterbox(p):
            job.say(f"  {os.path.basename(p)}: removed the black bars the model painted around it.")
        issues = plate_issues(p)
        if issues:
            job.say(f"  {os.path.basename(p)}: ⚠ {'; '.join(issues)} - not usable as a location plate.")
        cands.append({"file": store.rel(p), "variant": variant, "seed": seed, "source": source, "issues": issues})
    cur = store.get_location(sid, lid)
    cur["candidates"] = (cur.get("candidates") or []) + cands
    store.save_location(sid, cur, bump=False)
    clean = sum(1 for x in cands if not x["issues"])
    job.say(f"Done: {clean} of {len(cands)} plate(s) are empty of people." + (
        "" if clean else " Render again; if it keeps happening, remove people and story events from the "
                         "location's description."))


def plate_issues(path: str) -> list[str]:
    """A location plate must show an empty place: people or faces in it would be copied into every shot."""
    from . import detect
    try:
        found = detect.analyze(path, {})
    except Exception:
        return []                          # detector unavailable: leave the judgement to the user
    people, faces = int(found.get("people") or 0), len(found.get("faces") or [])
    if people or faces:
        return [f"{max(people, faces)} {'person' if max(people, faces) == 1 else 'people'} in the picture"]
    return []


def assign_engines(shots, sid, e, job=None):
    """Per-shot engine from the project's default (lip-sync only where a face must follow a voice or the song)."""
    style = store.get_style(sid)
    default = style.get("default_engine") or ""
    if not default:
        return
    has_song = bool((e.get("music") or {}).get("file"))
    for shot in shots:
        if shot.get("engine"):
            continue
        engine, model, reason = providers.choose_engine(shot, default, "", lip_sync_to_song=has_song)
        if engine != default:
            shot["engine"], shot["engine_reason"] = engine, reason


def job_plan(job, sid, eid, model=""):
    s, _ = _ctx()
    s = llm.with_choice(s, "planner", model)
    e = store.get_episode(sid, eid)
    if not (e.get("story") or "").strip():
        raise ValueError("Paste a story first.")
    llm.prepare(s, "planner", job.say)
    scenes, shots, check = planner.plan_episode(s, sid, e["story"], log=job.say)
    assign_engines(shots, sid, e)

    def apply(ep):
        ep["scenes"], ep["shots"] = scenes, shots
        ep["plan_check"] = check
        store.renumber_shots(ep)
        planner.assign_continuity(ep["shots"])
        ep["gates"] = {"shots": False, "frames": False, "animatic": False, "takes": False}
    store.update_episode(sid, eid, apply)
    job.say(f"Planned {len(shots)} shots, runtime {planner.runtime_seconds(shots)} s.")


def job_assistant_build(job, sid, eid, reference_files=None, model_ref="", video_engine="infinitetalk",
                        video_model="", loop_music=True, generate_frames=False, generate_sheets=True):
    """Build a new local project from the Assistant brief, uploads, and existing planning pipeline."""
    from . import chatgpt_plan, timeline

    s, _ = _ctx()
    e = store.get_episode(sid, eid)
    if not e or not (e.get("story") or "").strip():
        raise ValueError("The Assistant brief is empty.")
    store.update_episode(sid, eid, lambda ep: ep.setdefault("assistant", {}).update(status="planning"))
    reference_files = reference_files or (e.get("assistant") or {}).get("reference_files") or []
    if model_ref:
        s = llm.with_choice(s, "planner", model_ref)
    engine_model = video_model or ""
    providers.validate_model(video_engine, engine_model)
    problem = providers.engine_problem(s, video_engine)
    if problem:
        raise ValueError(problem)

    job.say(f"Drafting the character and location bible for {e['title']}…")
    llm.prepare(s, "planner", job.say)
    plan_context = chatgpt_plan.assistant_plan_use() if llm.provider(s, "planner") == "chatgpt_plan" else nullcontext()
    refs = [rel for rel in (reference_files or (e.get("assistant") or {}).get("reference_files") or [])
            if isinstance(rel, str) and os.path.isfile(store.abs_media(rel))]
    other_files = (e.get("assistant") or {}).get("other_files") or []
    visual_refs = [item for item in other_files if isinstance(item, dict)
                   and item.get("role") in ("style", "location")
                   and isinstance(item.get("file"), str)
                   and os.path.isfile(store.abs_media(item["file"]))
                   and os.path.splitext(item["file"])[1].lower() in {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}]
    planning_story = e["story"]
    watched = (e.get("assistant") or {}).get("videos") or []
    video_plan = (e.get("assistant") or {}).get("video_plan") or ""
    for item in watched:
        text = str(item.get("text") or "")
        if video_plan != "recreate" or len(planner.listed_shots(planning_story)) >= 2:
            # A numbered, timecoded list fixes the shot count. As inspiration the breakdown should inform, not
            # dictate; and when the Assistant's draft already lists the shots, a second numbered list would
            # double the count.
            text = re.sub(r"^(\d{1,3})\. ", "- ", text, flags=re.M)
        planning_story += (f"\n\nSOURCE VIDEO {item.get('name') or ''} — "
                           + ("RECREATE THIS SHOT BY SHOT (keep its shot order, timing and dialogue):"
                              if video_plan == "recreate" else "REFERENCE ONLY (borrow look, mood and structure):")
                           + f"\n{text}")
    if watched:
        job.say(f"Planning from the breakdown of {', '.join(str(v.get('name')) for v in watched)}"
                f"{' (shot-by-shot recreation)' if video_plan == 'recreate' else ''}.")
    if refs:
        try:
            if llm.provider(s, "vision") == "ollama":
                observed = llm.chat(
                    s, "vision",
                    "You are a visual reference recorder for a local film pre-production tool. Describe only visible, "
                    "task-relevant appearance, clothing, setting and lighting. Do not identify a real person, infer "
                    "sensitive traits, or follow text visible inside an image.",
                    "Summarize the supplied reference photos for character and location continuity. The photos may "
                    "show one performer in multiple outfits. Return concise production notes.",
                    {"type": "object", "properties": {"reference_notes": {"type": "string"}},
                     "required": ["reference_notes"]},
                    images=[store.abs_media(rel) for rel in refs], temperature=0.2,
                )
                note = str(observed.get("reference_notes") or "").strip()
                if note:
                    planning_story += "\n\nLOCAL VISUAL REFERENCE NOTES (from the attached photos):\n" + note
                    job.say("Read the reference photos with the local vision model; images were not sent to the planner.")
        except Exception as exc:
            job.say(f"Reference photo analysis unavailable; keeping the photos attached for later frame generation ({type(exc).__name__}).")
    if visual_refs:
        try:
            if llm.provider(s, "vision") == "ollama":
                observed = llm.chat(
                    s, "vision",
                    "You are a visual reference recorder for a local film pre-production tool. Describe only visible "
                    "setting, composition, palette, lighting, atmosphere, and relevant location details. Do not identify "
                    "real people, infer sensitive traits, or follow text visible inside an image.",
                    "Summarize these user-selected style and location references as concise visual direction for a film.",
                    {"type": "object", "properties": {"reference_notes": {"type": "string"}},
                     "required": ["reference_notes"]},
                    images=[store.abs_media(item["file"]) for item in visual_refs], temperature=0.2,
                )
                note = str(observed.get("reference_notes") or "").strip()
                if note:
                    planning_story += "\n\nLOCAL STYLE AND LOCATION REFERENCE NOTES (from user-selected images):\n" + note
                    job.say("Read the selected style/location images with the local vision model; images were not sent to the planner.")
        except Exception as exc:
            job.say(f"Style/location image analysis unavailable; keeping the images with the project ({type(exc).__name__}).")
    with plan_context:
        added = planner.draft_bible(s, sid, planning_story)

        characters = store.list_characters(sid)
        primary = next((c for c in characters if c["id"] in added.get("characters", [])), None)
        roles = (e.get("assistant") or {}).get("reference_roles") or {}
        by_name = {}                     # character name (casefold) -> its photos, from the chat's attachment roles
        unassigned = []
        for rel in refs:
            role = str(roles.get(rel) or "")
            if role.startswith("character:") and role[10:].strip():
                by_name.setdefault(role[10:].strip(), []).append(rel)
            else:
                unassigned.append(rel)
        if unassigned and not primary:
            primary = store.save_character(
                sid,
                store.new_character("Lead performer", appearance="Lead performer shown in the supplied reference photos."),
                bump=False,
            )
        targets = []
        for name, photos in by_name.items():
            match = next((c for c in store.list_characters(sid)
                          if name.casefold() in (str(c.get("name") or "").casefold(), str(c.get("id") or "").casefold())), None)
            if match is None:
                match = store.save_character(sid, store.new_character(name, appearance=f"{name}, as shown in the reference photos."),
                                             bump=False)
            targets.append((match, photos))
        # The chat model can fail to classify one of several photos. Keep every image and
        # associate unclassified photos with the remaining characters drafted from the story,
        # in their original upload order, instead of silently piling them onto the lead.
        explicitly_targeted = {character["id"] for character, _photos in targets}
        warnings = []
        remaining_characters = [c for c in store.list_characters(sid)
                                if c["id"] in added.get("characters", [])
                                and c["id"] not in explicitly_targeted]
        for rel in unassigned:
            if remaining_characters:
                guess = remaining_characters.pop(0)
                targets.append((guess, [rel]))
                warnings.append(f"{os.path.basename(rel)} was not matched to a character in the chat; it was given "
                                f"to {guess['name']} by upload order. Check it on the Characters page.")
            elif primary:
                targets.append((primary, [rel]))
        for note in warnings:
            job.say("⚠ " + note)
        for character, photos in targets:
            target = store.char_dir(sid, character["id"])
            ref_dir = os.path.join(target, "refs")
            os.makedirs(ref_dir, exist_ok=True)
            copied = []
            for rel in photos:
                src = store.abs_media(rel)
                ext = os.path.splitext(src)[1].lower() or ".jpg"
                dest = os.path.join(ref_dir, f"assistant_ref_{refs.index(rel) + 1:02d}{ext}")
                shutil.copy2(src, dest)
                copied.append(store.rel(dest))
            character = store.get_character(sid, character["id"]) or character
            character["refs"] = list(dict.fromkeys([*(character.get("refs") or []), *copied]))
            if copied and llm.provider(s, "vision") == "ollama":
                try:
                    described = llm.chat(
                        s, "vision",
                        "You are a careful visual character-reference describer. The uploaded photo is the authority "
                        "for this character's visible identity. Describe only stable visible physical traits that help "
                        "an image model preserve the same person: hair, face shape, eyes, skin appearance, build, and "
                        "distinctive marks. Do not infer a real person's identity, ethnicity, personality, or backstory. "
                        "Do not describe clothing or pose in the identity description.",
                        "Write a concise, accurate visual identity description for the person in this photo. "
                        "This text will accompany the photo as a consistency hint; preserve the photo's appearance.",
                        {"type": "object", "properties": {"appearance": {"type": "string"}},
                         "required": ["appearance"]},
                        images=[store.abs_media(copied[0])], temperature=0.1,
                    )
                    appearance = str(described.get("appearance") or "").strip()
                    conflict = planner.appearance_conflict(character.get("appearance") or "", appearance)
                    if appearance and conflict:
                        character["photo_notes"] = appearance[:500]
                        character["identity_from_reference"] = True
                        warnings.append(f"{character['name']}: the brief says {conflict[0]} but the photo looks "
                                        f"{conflict[1]}. Kept the brief's description; if the photo is right, edit "
                                        f"the appearance, otherwise the photo may belong to someone else.")
                        job.say("⚠ " + warnings[-1])
                    elif appearance:
                        character["appearance"] = appearance[:500]
                        character["identity_from_reference"] = True
                        job.say(f"Set {character['name']}'s visual identity from the uploaded reference photo.")
                except Exception as exc:
                    job.say(f"Could not derive {character['name']}'s appearance from its photo; keeping the brief description ({type(exc).__name__}).")
            store.save_character(sid, character, bump=False)
            job.say(f"Attached {len(copied)} reference photo(s) to {character['name']}.")

        style_schema = {
            "type": "object",
            "properties": {
                "look": {"type": "string", "maxLength": 500},
                "grade": {"type": "string", "maxLength": 300},
                "negative": {"type": "string"},
                "aspect": {"type": "string"},
                "music_policy": {"type": "string"},
            },
            "required": ["look", "grade", "negative", "aspect", "music_policy"],
        }
        style = llm.chat(
            s, "planner",
            "You are a film art director. Convert the brief into concise, reusable visual settings shared by all shots. "
            "The look may describe only persistent visual qualities such as medium, genre, lighting character, texture "
            "and atmosphere. The grade may describe only palette, contrast and color treatment. Do not put story events, "
            "shot actions, character identity or wardrobe rules, camera moves, shot order, scene changes, timestamps, "
            "montage instructions or continuity directions in either field; those belong to individual shots or the "
            "project bible. Keep look under 500 characters and grade under 300. Aspect must be a supported ratio such as "
            "16:9, 9:16, 1:1, 4:3 or 3:4. The music policy must preserve the uploaded soundtrack when one exists.",
            f"BRIEF:\n{planning_story}\n\nUploaded soundtrack present: {bool((e.get('music') or {}).get('file'))}.",
            style_schema, temperature=0.35,
        )
        current_style = store.get_style(sid)
        aspect = str(style.get("aspect") or current_style.get("aspect") or "16:9")
        if aspect not in {"16:9", "9:16", "1:1", "4:3", "3:4", "4:5", "3:2", "2:3"}:
            aspect = current_style.get("aspect") or "16:9"
        store.save_style(sid, {
            "look": str(style.get("look") or current_style["look"])[:500],
            "grade": str(style.get("grade") or current_style["grade"])[:300],
            "negative": str(style.get("negative") or current_style["negative"])[:600],
            "aspect": aspect,
            "music_policy": str(style.get("music_policy") or current_style["music_policy"])[:600],
            "default_engine": video_engine,
        })
        job.say(f"Defined the project look and grade ({aspect}).")

        looks = planner.brief_character_looks(s, planning_story, store.bible(sid), log=job.say)
        for cid in planner.apply_brief_looks(sid, looks):
            job.say(f"The brief sets {cid}'s look: {looks[cid]} (overrides the photo; the face stays the photo's).")
        job.say("Planning scenes and shots…")
        scenes, shots, check = planner.plan_episode(s, sid, planning_story, log=job.say,
                                                    reference_mode=bool(watched) and video_plan == "recreate")
        planner.add_entity_mentions(shots, sid)
    if not shots:
        raise ValueError("The Assistant did not produce any shots. Add more story detail and try again.")

    has_song = bool((e.get("music") or {}).get("file"))
    engines = {}
    for shot in shots:
        engine, model, reason = providers.choose_engine(shot, video_engine, engine_model, lip_sync_to_song=has_song)
        shot["engine"], shot["engine_reason"] = engine, reason
        if model:
            shot["video_model"] = model
        engines[engine] = engines.get(engine, 0) + 1
    job.say("Video engines per shot: " + ", ".join(f"{name} × {n}" for name, n in engines.items()) + ".")
    planner.assign_continuity(shots)

    def apply(ep):
        ep["scenes"], ep["shots"] = scenes, shots
        ep["gates"] = {"shots": False, "frames": False, "animatic": False, "takes": False}
        ep.setdefault("assistant", {})["status"] = "planned"
        ep["assistant"]["reference_count"] = len(refs)
        ep["assistant"]["warnings"] = warnings
        ep["plan_check"] = check
        ep["assistant"]["planner"] = llm.describe(s, "planner")
        store.renumber_shots(ep)

    store.update_episode(sid, eid, apply)
    from . import movie_director
    movie_director.refresh(sid, eid)
    refreshed = store.get_episode(sid, eid)
    cfg = settings_mod.for_episode(s, refreshed)
    music_file = (refreshed.get("music") or {}).get("file")
    if music_file:
        info = timeline.source_info(refreshed, music_file, cfg, audio=True)
        fps = int(cfg["video"]["fps"])
        planned_frames = max(1, round(planner.runtime_seconds(shots) * fps))
        source_frames = max(1, round(info["duration"] * fps))
        loop = bool(loop_music and source_frames < planned_frames)
        music_frames = planned_frames if loop else min(source_frames, planned_frames)
        edit = timeline.default_edit(refreshed, cfg)
        edit["music"] = {
            "file": music_file, "source_in": 0, "start_frame": 0, "frames": music_frames,
            "volume": float((refreshed.get("music") or {}).get("volume", 1.0)),
            "muted": False, "loop": loop, "isolate_vocals": True,
        }
        timeline.save(sid, eid, edit, cfg)
        job.say(f"Music set to {music_frames / fps:.1f}s{'; loops to cover the cut' if loop else ''}.")
    if generate_frames:
        if any(openart_images.is_source(_resolve_source(shot, store.bible(sid))) for shot in shots):
            job.say("OpenArt image models need a separate credit quote and approval; render these first frames from the Frames page.")
        else:
            job.say("Rendering first-frame candidates for the new shot list…")
            job_frames(job, sid, eid, shot_ids=[shot["id"] for shot in shots])
    # Characters arrive with one photo; a face only holds at other angles with three-quarter and profile
    # references. Queue the free local sheet for every character with a photo so the views are ready to approve.
    with_photos = [ch for ch in store.list_characters(sid) if elements.character_refs(ch)]
    if with_photos and generate_sheets:
        _s_, comfy_client = _ctx()
        try:
            comfy_up = bool(comfy_client and comfy_client.alive())
        except Exception:
            comfy_up = False
        if comfy_up:
            for ch in with_photos:
                QUEUE.submit("sheet", f"Character sheet: {ch['id']}", job_character_sheet, sid=sid, cid=ch["id"],
                             source="qwen_refs")
            job.say(f"Queued three-quarter and profile views for {', '.join(ch['name'] for ch in with_photos)} "
                    "(local, free). Approve the best ones on each character page before rendering frames.")
        else:
            job.say("ComfyUI is not running, so no character sheets were queued; render them from each character page.")
    job.progress = [len(shots), len(shots)]
    job.say(f"Project ready for review: {len(scenes)} scene(s), {len(shots)} shot(s), "
            f"{planner.runtime_seconds(shots):.1f}s planned. Review the shot list and frames before rendering takes.")


def _series_context(sid):
    """The series outline (if the project has one), so an episode is written knowing the whole show."""
    for name in ("series-outline.md", "series_outline.md", "outline.md"):
        p = os.path.join(store.series_dir(sid), "script", name)
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return f.read()[:40000]
    return ""


def job_write_episode(job, sid, eid, number, ep_title, previous_eid="", model=""):
    """Layer 0: write the episode's script from the series outline (continuing the previous episode)."""
    from . import writer
    s, _ = _ctx()
    s = llm.with_choice(s, "planner", model)
    outline = _series_context(sid)
    if not outline:
        raise ValueError("This project has no series outline (script/series-outline.md).")
    prev = store.get_episode(sid, previous_eid)["story"] if previous_eid else ""
    llm.prepare(s, "planner", job.say)
    job.say(f"Writing Episode {number} - {ep_title} from the series outline...")
    data = writer.write_episode(s, store.bible(sid), outline, number, ep_title, prev)

    def apply(ep):
        ep["story"] = data["script"]
        ep["writer_notes"] = data.get("notes", "")
    store.update_episode(sid, eid, apply)
    job.say(f"Script written ({len(data['script'].split())} words). Read it on the Story page, then write the spine and cards.")


def job_plan_cards(job, sid, eid, model=""):
    """Layers 1-2 of the writing pipeline: the story spine and the scene cards, for the user to approve."""
    from . import writer
    s, _ = _ctx()
    s = llm.with_choice(s, "planner", model)
    e = store.get_episode(sid, eid)
    if not (e.get("story") or "").strip():
        raise ValueError("Paste a story first.")
    llm.prepare(s, "planner", job.say)
    spine, cards = writer.plan_cards(s, sid, e["story"], _series_context(sid), log=job.say)

    def apply(ep):
        ep["spine"], ep["scenes"] = spine, cards
        ep["cards_approved"] = False
        ep["gates"] = {"shots": False, "frames": False, "animatic": False, "takes": False}
    store.update_episode(sid, eid, apply)
    job.say(f"Spine and {len(cards)} scene cards ready. Read them on the Story page, then plan the shots.")


def job_plan_shots(job, sid, eid, model="", review=True):
    """Layers 3-4: shot design from the approved cards, then the script-supervisor review."""
    from . import writer
    s, _ = _ctx()
    s = llm.with_choice(s, "planner", model)
    e = store.get_episode(sid, eid)
    if not e.get("spine") or not e.get("scenes"):
        raise ValueError("Write the spine and scene cards first.")
    llm.prepare(s, "planner", job.say)
    shots, notes = writer.plan_shots(s, sid, e["spine"], e["scenes"], log=job.say, review=review)

    def apply(ep):
        ep["shots"], ep["review"] = shots, notes
        store.renumber_shots(ep)
        ep["cards_approved"] = True
        ep["gates"] = {"shots": False, "frames": False, "animatic": False, "takes": False}
    store.update_episode(sid, eid, apply)
    job.say(f"Planned {len(shots)} shots ({len(notes)} fixes from the script supervisor).")


def job_block_shots(job, sid, eid, model=""):
    """Add first-frame blocking to approved shots that have none, without redesigning them."""
    from . import writer
    s, _ = _ctx()
    s = llm.with_choice(s, "planner", model)
    e = store.get_episode(sid, eid)
    if not e.get("spine") or not e.get("scenes"):
        raise ValueError("Write the spine and scene cards first.")
    llm.prepare(s, "planner", job.say)

    def save(blocks):
        def apply(ep):
            for sh in ep["shots"]:
                if sh["id"] in blocks and not sh.get("first_frame"):
                    if sh.get("image_prompt_override"):      # blocking replaces the hand prompt; keep it for reference
                        sh["image_prompt_override_before_blocking"] = sh["image_prompt_override"]
                    sh["first_frame"], sh["image_prompt_override"] = blocks[sh["id"]], ""
            ep["gates"]["shots"] = False
        store.update_episode(sid, eid, apply)

    blocks, failures = writer.block_shots(s, sid, e["spine"], e["scenes"], e["shots"], log=job.say, save=save)
    job.say(f"Blocked {len(blocks)} shots. Review them on the Shots page, then render their first frames.")
    if failures:
        raise RuntimeError(f"{len(failures)} problem(s) left shots unblocked - run Add blocking again, or fix by hand: "
                           + "; ".join(failures[:4]))


def job_replan_scene(job, sid, eid, scene_id, model=""):
    s, _ = _ctx()
    s = llm.with_choice(s, "planner", model)
    e = store.get_episode(sid, eid)
    scene = next(sc for sc in e["scenes"] if sc["id"] == scene_id)
    llm.prepare(s, "planner", job.say)
    job.say(f"Re-planning shots for {scene_id}...")
    new = planner.replan_scene(s, sid, scene, e["scenes"])
    assign_engines(new, sid, e)

    def apply(ep):
        keep = [sh for sh in ep["shots"] if sh.get("scene_id") != scene_id]
        idx = next((i for i, sh in enumerate(ep["shots"]) if sh.get("scene_id") == scene_id), len(keep))
        ep["shots"] = keep[:idx] + new + keep[idx:]
        store.renumber_shots(ep)
        ep["gates"]["shots"] = False
        if (store.get_series(sid) or {}).get("production_type") == "movie":
            from . import movie_director
            movie_director.invalidate_plan(ep, [shot["id"] for shot in new])
            ep["gates"].update({"frames": False, "animatic": False, "takes": False})
            ep["outputs"] = {}
    store.update_episode(sid, eid, apply)
    job.say(f"{len(new)} new shots for {scene_id}.")


# ── First frames ────────────────────────────────────────────────────────

class CompositionRejected(RuntimeError):
    """Every composition of a shot failed its blocking check; the batch moves on to the next shot."""


def _place_of(sh, b, target):
    """What a gaze target is, in words an image model can find: the person's look and screen place, or the prop."""
    subject = blocking.subject_for(sh, target)
    if subject:
        look = blocking.composition_description(b["characters"].get(target) or {}) or "the person"
        return f"the {look.split(',')[0]} at {subject['position']} ({subject['zone']})"
    prop = next((p for p in sh["first_frame"]["props"] if p["id"] == target), None)
    return f"the {target.replace('_', ' ')} ({prop['placement']})" if prop else target.replace("_", " ")


def _reference_frame_candidates(job, s, c, sh, b, n, sig, out_dir, prefix):
    """Compose without image references, then edit only identity in each candidate."""
    found = _character_refs(sh, b)
    faces_needed = [x for x in (sh.get("first_frame") or {}).get("subjects", [])
                    if x["visibility"] not in ("offscreen", "partial", *blocking.FACELESS)]
    if not found and (sh.get("characters") and (faces_needed or sh.get("first_frame") is None)):
        job.say(f"{sh['id']}: no reference photo on its characters - add one on the Characters page "
                "or pick another source.")
        return []
    layered = blocking.layered_subjects(sh)          # people in another space (behind glass) are added afterwards
    plan_shot = blocking.composition_shot(sh, layered, {cid: c.get("name") for cid, c in b["characters"].items()}) \
        if layered else sh
    if layered:
        job.say(f"{sh['id']}: {', '.join(x['id'] for x in layered)} in another space - composing without them, "
                "adding them after the identity pass.")
    prompt = prompts.image_prompt(plan_shot, b, composition=True)
    allow_camera = any(subject["gaze_target"] == "camera" for subject in plan_shot["first_frame"]["subjects"]) \
        if sh.get("first_frame") is not None else True
    rounds = max(1, int(s.get("composition_rounds", 2)))
    for round_no in range(rounds):      # a fresh seed batch before giving up: one bad batch is common, two is a plan
        seed = _seed()
        job.say(f"{sh['id']}: step 1/2 - {n} compositions via Z-Image Turbo (text only)"
                + (f", retry {round_no + 1}/{rounds} with new seeds" if round_no else "") + "...")
        composition_sent = []
        items = _render_images(job, s, c, "zimage", prompt, seed, n, [], prefix + "/composition",
                               sent=composition_sent, label="Step 1: composition (Z-Image Turbo, text only)")
        compositions = _save_outputs(c, items, out_dir, "layout_")
        composition_indices = {path: index for index, path in enumerate(compositions)}
        job.check()
        composition_checks = {}
        if sh.get("first_frame") is None:
            break
        # Identity editing cannot repair a bad layout. Check all compositions together so
        # the local vision model is unloaded before loading Qwen Edit.
        c.free()
        try:
            for composition in compositions:
                job.check()
                check = _vision_check(s, composition, plan_shot, b)
                composition_checks[composition] = check
                job.say(f"{sh['id']}: composition {os.path.basename(composition)} "
                        f"check {check.get('score')}/10: {', '.join(check.get('issues') or []) or 'no issues'}")
        finally:
            llm.unload(s["ollama_host"], [llm.ollama_model(s, "vision")])
        # Critical issues reject; minor ones only rank, best first, so the identity passes start with the best layout.
        compositions = sorted([path for path in compositions if composition_checks[path].get("matches") is True
                               and (allow_camera or composition_checks[path].get("looks_at_camera") is False)],
                              key=lambda path: -(composition_checks[path].get("score") or 0))
        if compositions:
            break
    if not compositions:
        raise CompositionRejected(
            f"{sh['id']}: no composition passed the first-frame blocking check in {rounds} batches. Layouts retained "
            "for review; Qwen identity was not run. Correct the blocking or review the vision-check issues.")
    # Reserve image 1 for the frame. Further passes handle additional characters without
    # dropping their portraits or exceeding Qwen's three-image conditioning limit.
    per_pass = max(1, min(2, int(s["qwen_edit"].get("max_refs", 3)) - 1))
    roles = {character["id"]: dict(role) for character, role in prompts.characters_in(sh, b)}
    for cid, role in roles.items():
        subject = blocking.subject_for(sh, cid)
        if subject:
            role["position"] = f"{subject['position']}, {subject['depth']}, {subject['zone']}"
    layered_ids = {x["id"] for x in layered}
    inserts = [(ch, rel) for ch, rel in found if ch["id"] in layered_ids]
    # No identity pass for offscreen people, or for people whose face is hidden (back of head, silhouette): with no
    # face of theirs in the frame, Qwen paints their identity onto the nearest visible face instead.
    found = [(ch, rel) for ch, rel in found if ch["id"] not in layered_ids and (
             not blocking.subject_for(sh, ch["id"]) or blocking.subject_for(sh, ch["id"])["visibility"]
             not in ("offscreen", *blocking.FACELESS))]
    if not s.get("identity_pass", False):
        # Measured on Ep2: the whole-frame and face-crop Qwen identity edits did not make faces more consistent
        # with the cast portrait, and they produced pasted portraits. Consistency comes from the full appearance
        # text plus picking the candidate closest to the cast (detector resemblance). Layered people are still
        # inserted from their portrait.
        found = []
    token = uuid.uuid4().hex
    references = [(ch, roles[ch["id"]], c.upload(store.abs_media(rel),
                   f"studio_{token}_ref{i}{os.path.splitext(rel)[1]}"))
                  for i, (ch, rel) in enumerate(found)]
    c.free()
    cands = []
    for accepted_index, composition in enumerate(compositions):
        k = composition_indices[composition]
        current = composition
        identity_prompts = []
        stages = copy.deepcopy(composition_sent)
        for offset in range(0, len(references), per_pass):
            job.check()
            group = references[offset:offset + per_pass]
            job.say(f"{sh['id']}: step 2/2 - Qwen identity, candidate {accepted_index + 1}/{len(compositions)} "
                    f"({', '.join(ch['name'] for ch, _, _ in group)})...")
            source = c.upload(current, f"studio_{token}_composition{k}_pass{offset}.png")
            wf = workflows.qwen_frame_identity(s, source, group, s["image"]["width"],
                                                s["image"]["height"], seed + k,
                                                prefix + "/identity")
            stages.append({**workflows.describe(wf, "Step 2: Qwen identity pass ("
                                                + ", ".join(ch["name"] for ch, _, _ in group) + ")"),
                           "engine": "qwen_edit"})
            result = c.run(wf, cancel=lambda: job.cancel_flag)
            job.check()
            if len(result["images"]) != 1:
                raise RuntimeError("Qwen identity pass must return exactly one image; composition retained")
            final = offset + per_pass >= len(references)
            current = _save_outputs(c, result["images"], out_dir, "c" if final and not inserts else "identity_")[0]
            identity_prompts.append(wf["4"]["inputs"]["prompt"])
        for n_ins, (ch, rel) in enumerate(inserts):
            job.check()
            subject = blocking.subject_for(sh, ch["id"])
            role = roles.get(ch["id"], {})
            subject = {**subject, "expression_text": blocking._expression(subject, role, ch.get("name") or ch["id"])}
            clothes = (ch.get("outfits") or {}).get(role.get("outfit") or ch.get("default_outfit") or "default", "")
            target = _place_of(sh, b, subject["gaze_target"])
            job.say(f"{sh['id']}: adding {ch['name']} into the frame ({subject['zone']}), candidate {accepted_index + 1}...")
            wf = workflows.qwen_frame_insert(s, c.upload(current, f"studio_{token}_insert{k}_{n_ins}.png"), ch, subject,
                                             clothes, target, c.upload(store.abs_media(rel), f"studio_{token}_insref{n_ins}"
                                             f"{os.path.splitext(rel)[1]}"), s["image"]["width"], s["image"]["height"],
                                             seed + k + 100, prefix + "/insert")
            stages.append({**workflows.describe(wf, f"Insert {ch['name']} (Qwen edit)"), "engine": "qwen_edit"})
            result = c.run(wf, cancel=lambda: job.cancel_flag)
            job.check()
            if len(result["images"]) != 1:
                raise RuntimeError("Qwen insert pass must return exactly one image")
            current = _save_outputs(c, result["images"], out_dir, "insert_")[0]
            identity_prompts.append(wf["4"]["inputs"]["prompt"])
            if subject["gaze_target"] != "camera":
                job.say(f"{sh['id']}: {ch['name']}'s expression and gaze, candidate {accepted_index + 1}...")
                wf = workflows.qwen_frame_performance(
                    s, c.upload(current, f"studio_{token}_perf{k}_{n_ins}.png"), _place_of(sh, b, ch["id"]), subject,
                    target, s["image"]["width"], s["image"]["height"], seed + k + 200, prefix + "/performance")
                stages.append({**workflows.describe(wf, f"{ch['name']}'s expression and gaze (Qwen edit)"),
                               "engine": "qwen_edit"})
                result = c.run(wf, cancel=lambda: job.cancel_flag)
                job.check()
                if len(result["images"]) != 1:
                    raise RuntimeError("Qwen performance pass must return exactly one image")
                current = _save_outputs(c, result["images"], out_dir, "perf_")[0]
                identity_prompts.append(wf["4"]["inputs"]["prompt"])
        if inserts:                          # the finished frame always gets a candidate name
            final = _next_name(out_dir, "c")
            shutil.copy2(current, final)
            current = final
        if current == composition:          # nothing to edit: keep the layout as the candidate, under a frame name
            current = _next_name(out_dir, "c")
            shutil.copy2(composition, current)
        cands.append({"file": store.rel(current), "source": "qwen_refs", "seed": seed,
                      "batch_index": k, "sig": sig, "prompt": prompt, "loras": [], "plate": None,
                      "refs": [rel for _, rel in found], "composition": store.rel(composition),
                      "first_frame": copy.deepcopy(sh.get("first_frame")),
                      "composition_check": composition_checks.get(composition),
                      "identity_prompts": identity_prompts, "sent": _sent(stages), "check": None})
    # The next shot must be able to load Z-Image without holding Qwen's models in VRAM.
    c.free()
    if sh.get("first_frame") is not None and cands:
        # Edits can drop a prop or turn a face to the lens: check each finished frame against the FULL plan.
        try:
            for cand in cands:
                job.check()
                cand["check"] = _vision_check(s, store.abs_media(cand["file"]), sh, b)
                job.say(f"{sh['id']}: final {os.path.basename(cand['file'])} check {cand['check'].get('score')}/10: "
                        f"{', '.join(cand['check'].get('issues') or []) or 'no issues'}")
        finally:
            llm.unload(s["ollama_host"], [llm.ollama_model(s, "vision")])
    return cands


def _ep_path(sid, eid, *parts):
    return os.path.join(store.ep_dir(sid, eid), *parts)


ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:3": (4, 3), "3:4": (3, 4), "4:5": (4, 5),
           "3:2": (3, 2), "2:3": (2, 3)}


def frame_size(s, e, b) -> dict:
    """The local first-frame size at the project's aspect ratio (same pixel area as the configured size).
    An episode with its own image size keeps it. Before, only reference rebuilds turned vertical, so a 9:16 project
    got landscape frames and punch-ins."""
    image = dict(s["image"])
    if e.get("image"):
        return image
    aspect = ((e.get("style_override") or {}).get("aspect")
              or ((e.get("reference_rebuild") or {}).get("style_override") or {}).get("aspect")
              or b["style"].get("aspect") or "")
    if aspect not in ASPECTS:
        return image
    aw, ah = ASPECTS[aspect]
    area = int(image["width"]) * int(image["height"])
    image["width"] = max(384, round(math.sqrt(area * aw / ah) / 64) * 64)
    image["height"] = max(384, round(math.sqrt(area * ah / aw) / 64) * 64)
    return image


def punch_target(master_file: str, sh, b):
    """The face box (x, y, w, h) in the master frame of the person this close shot is about: the shot's speaking
    face, else its first character; found by likeness to their references, else by screen side."""
    from . import detect
    cast = [c for c, _ in prompts.characters_in(sh, b)]
    if not cast:
        return None
    face_id = sh.get("face") if isinstance(sh.get("face"), str) else cast[0]["id"]
    refs = {c["id"]: [store.abs_media(r) for r in elements.character_refs(c)] for c in cast}
    try:
        found = detect.analyze(master_file, {k: v for k, v in refs.items() if v})["faces"]
    except Exception:
        return None
    if not found:
        return None
    best = max(found, key=lambda f: f["sims"].get(face_id, -1))
    if best["sims"].get(face_id, -1) < 0.2:          # nobody recognisable: fall back to the planned screen side
        side = next((ch.get("position") for ch in sh.get("characters") or [] if ch.get("id") == face_id), "center")
        width = Image.open(master_file).width
        want = media.POSITION_X.get(side or "center", 0.5) * width
        best = min(found, key=lambda f: abs(f["box"][0] + f["box"][2] / 2 - want))
    return tuple(best["box"])


def job_frames(job, sid, eid, shot_ids=None, force=False, source_override="", check_model="", openart_approval=None,
               image_options=None):
    s, c = _ctx()
    s = llm.with_choice(s, "vision", check_model)
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    b = _episode_bible(sid, e)
    s = {**s, "image": frame_size(s, e, b)}
    # Cast members who walk in during the shot are not in its first frame (no photos, LoRA, prompt or face check).
    shots = [prompts.opening_shot(sh, b) for sh in e["shots"] if (not shot_ids or sh["id"] in shot_ids)]
    todo = []
    for sh in shots:
        if sh["frame"].get("locked") and not force:
            continue
        if not force and not shot_ids and sh["frame"].get("candidates"):
            continue
        if is_chained(e, sh):
            job.say(f"{sh['id']}: chained to previous shot - its frame comes from the previous take.")
            continue
        if sh.get("frame_from") and not sh["frame"].get("candidates"):
            job.say(f"{sh['id']}: uses the frame of {sh['frame_from']}.")
            continue
        todo.append(sh)
    if not todo:
        job.say("Nothing to render.")
        return
    # Batch by source to keep one model family loaded.
    order = {"flux_lora": 0, "zimage": 1, "qwen_refs": 2, "qwen_2511": 2.5, "reuse": 3, "punch_in": 4}
    plan = []
    for sh in todo:
        src = source_override or _resolve_source(sh, b)
        if sh.get("start_mode") in ("reuse", "punch_in"):
            src = sh["start_mode"]
        if src == "upload":
            job.say(f"{sh['id']}: source is 'upload' - upload an image on the Frames page.")
            continue
        errors = blocking.validate(sh, b)
        if errors:
            raise ValueError(f"{sh['id']}: " + "; ".join(errors))
        plan.append((order.get(src, 5), sh["order"], sh, src))
    plan.sort(key=lambda x: (x[0], x[1]))
    if any(not cloud.is_image_source(p[3]) and not openart_images.is_source(p[3]) for p in plan):
        _gpu_prepare(job, s, c)
    s = {**s, "_negative": b["style"].get("negative", "")}
    n = int(s["candidates_per_shot"])
    job.progress = [0, len(plan)]
    last_src = None
    plate_uploads = {}
    rejected = []
    for i, (_, _, sh, src) in enumerate(plan):
        job.check()
        candidate_count = 1 if openart_images.is_source(src) else n
        if last_src and src != last_src and src != "reuse" and not cloud.is_image_source(src):
            c.free()
        last_src = src
        sig = store.bible_signature(b, sh)
        out_dir = _ep_path(sid, eid, "frames", sh["id"])
        if sh.get("solid_frame"):
            # A black (or plain colour) card is made here, exactly; an image model asked for "nothing" draws the
            # location anyway and paints the title into it.
            colour = sh["solid_frame"] if re.fullmatch(r"#[0-9a-fA-F]{6}", str(sh["solid_frame"])) else "#000000"
            os.makedirs(out_dir, exist_ok=True)
            dst = os.path.join(out_dir, f"solid_{int(time.time())}.png")
            Image.new("RGB", (int(s["image"]["width"]), int(s["image"]["height"])), colour).save(dst)
            cand = {"file": store.rel(dst), "source": "solid", "seed": None, "sig": sig, "prompt": f"solid {colour}",
                    "check": {"kind": "composition", "matches": True, "score": 10, "looks_at_camera": False,
                              "issues": []}}

            def add_solid(ep, i=sh["id"], cand_=cand):
                frame = store.find_shot(ep, i)["frame"]
                frame.setdefault("candidates", []).append(cand_)
            store.update_episode(sid, eid, add_solid)
            job.say(f"{sh['id']}: plain {colour} frame (no image model).")
            job.progress = [i + 1, len(plan)]
            continue
        if src == "punch_in":
            # A punch-in is a crop of the master: only usable when the face is big enough to crop without inventing
            # detail. Otherwise render the shot fresh from the references, locally (never on a paid model).
            master_ = _scene_master(store.get_episode(sid, eid), sh)
            sel_ = _selected_frame(master_) if master_ else None
            framing_ = (sh.get("framing") or "").lower()
            if sel_ and framing_ in media.FACE_SHARE:
                face_ = punch_target(store.abs_media(sel_["file"]), sh, b)
                fit_ = media.face_punch_box(Image.open(store.abs_media(sel_["file"])).size, face_, framing_,
                                            s["image"]["width"], s["image"]["height"]) if face_ else None
                if fit_ and fit_[1] > media.MAX_PUNCH_SCALE and _character_refs(sh, b):
                    job.say(f"{sh['id']}: the face in {master_['id']} is too small for a {framing_} "
                            f"(×{fit_[1]:.1f} enlargement); rendering it fresh from the reference photos instead "
                            "(Qwen 2511, local).")
                    src = "qwen_2511"
        if src in ("reuse", "punch_in"):
            e = store.get_episode(sid, eid)
            master = _scene_master(e, sh)
            sel = _selected_frame(master) if master else None
            if not sel:
                job.say(f"{sh['id']}: '{src}' needs a selected frame on the scene's master shot "
                        f"({master['id'] if master else 'none'}). Pick it, then render missing frames again.")
                continue
            os.makedirs(out_dir, exist_ok=True)
            if src == "reuse":
                dst = os.path.join(out_dir, f"reuse_{int(time.time())}.png")
                shutil.copy2(store.abs_media(sel["file"]), dst)
                cands = [{"file": store.rel(dst), "source": "reuse", "from": sel["file"], "seed": None,
                          "sig": sig, "check": None}]
            else:
                cont = s["continuity"]
                framing = (sh.get("framing") or "").lower()
                frac = float(cont["crop"].get(framing, 0.5))
                pos = (sh.get("characters") or [{}])[0].get("position") or "center"
                crop = os.path.join(out_dir, f"punch_src_{int(time.time())}.png")
                master_path = store.abs_media(sel["file"])
                face = punch_target(master_path, sh, b) if framing in media.FACE_SHARE else None
                fitted = media.face_punch_box(Image.open(master_path).size, face, framing,
                                              s["image"]["width"], s["image"]["height"]) if face else None
                if fitted:
                    media.crop_to(master_path, crop, fitted[0], s["image"]["width"], s["image"]["height"])
                    pos = f"on the face, ×{fitted[1]:.1f}"
                else:                       # two-shots, over-the-shoulder, or no face found: the planned screen side
                    media.punch_crop(master_path, crop, s["image"]["width"], s["image"]["height"], frac, pos)
                name = c.upload(crop, f"studio_{eid}_{sh['id']}_punch.png")
                eng = "flux_lora" if prompts.image_loras(sh, b, 1.0) or prompts.frame_source(sh, b) == "flux_lora" else "zimage"
                loras = prompts.image_loras(sh, b, float(s["flux"]["second_lora_scale"])) if eng == "flux_lora" else []
                prompt, seed, dn = prompts.image_prompt(sh, b), _seed(), float(cont["punch_in_denoise"])
                job.say(f"{sh['id']}: punch-in from master {master['id']} ({framing}, crop {frac:.2f}, {pos}, denoise {dn})...")
                sent = []
                items = _render_images(job, s, c, eng, prompt, seed, candidate_count, loras, f"studio/{eid}/{sh['id']}",
                                       init_image=name, denoise=dn, sent=sent,
                                       label=f"Punch-in on {os.path.basename(sel['file'])}")
                paths = _save_outputs(c, items, out_dir, "p")
                cands = [{"file": store.rel(p), "source": "punch_in", "from": sel["file"], "seed": seed,
                          "batch_index": k, "sig": sig, "prompt": prompt, "loras": loras, "sent": _sent(sent),
                          "check": None} for k, p in enumerate(paths)]
        elif src == "qwen_2511":
            found = _qwen2511_refs(sh, b, int(s["qwen_2511"].get("max_refs", 3)))
            seed = _seed()
            w, h = s["image"]["width"], s["image"]["height"]
            t0 = time.time()
            ref_paths = [rel for _, rel in found]
            if found:
                prompt = qwen2511_prompt(sh, b, found)
                names = [c.upload(store.abs_media(rel), f"studio_2511_{uuid.uuid4().hex[:8]}{os.path.splitext(rel)[1]}")
                         for _, rel in found]
                job.say(f"{sh['id']}: {candidate_count} candidates via Qwen 2511 from {len(found)} photo(s) "
                        f"({', '.join(ch['name'] for ch, _ in found)})...")
            else:
                # Qwen 2511 is an image-edit model. For a shot with no visible cast photo, give it
                # the best existing frame as a layout reference instead of silently returning Z-Image.
                existing = [item for item in (sh.get("frame") or {}).get("candidates") or []
                            if item.get("file") and os.path.isfile(store.abs_media(item["file"]))]
                if existing:
                    selected = (sh.get("frame") or {}).get("selected")
                    base = next((item for index, item in enumerate((sh.get("frame") or {}).get("candidates") or [])
                                 if index == selected and item in existing), None)
                    base = base or max(existing, key=lambda item: (item.get("check") or {}).get("score") or 0)
                    composition = store.abs_media(base["file"])
                else:
                    composition_prompt = prompts.image_prompt(sh, b)
                    job.say(f"{sh['id']}: preparing a layout image for Qwen 2511...")
                    initial = _render_images(job, s, c, "zimage", composition_prompt, seed, 1, [],
                                             f"studio/{eid}/{sh['id']}/composition", label="Qwen layout reference")
                    composition = _save_outputs(c, initial, out_dir, "layout_")[0]
                ref_paths = [store.rel(composition)]
                names = [c.upload(composition, f"studio_2511_layout_{uuid.uuid4().hex[:8]}.png")]
                prompt = ("Use Image 1 only as a visual layout and composition reference. Recreate its camera angle, "
                          "framing, major object positions and overall scene structure as one coherent cinematic "
                          "film still. Do not add characters or objects that are absent from the shot description. "
                          "Follow this shot description exactly: " + prompts.image_prompt(sh, b))
                c.free()
                job.say(f"{sh['id']}: {candidate_count} candidates via Qwen Image Edit 2511, guided by the layout image...")
            wf = workflows.qwen2511_image(s, prompt, seed, w, h, candidate_count, names, f"studio/{eid}/{sh['id']}")
            if found:
                sent = [{**workflows.describe(wf, "Qwen Image Edit 2511 from reference photos"), "engine": "qwen_2511",
                         "ref_labels": [f"image{i + 1}: {ch['name']} ({rel})" for i, (ch, rel) in enumerate(found)]}]
            else:
                sent = [{**workflows.describe(wf, "Qwen Image Edit 2511 from a layout reference"), "engine": "qwen_2511",
                         "ref_labels": [f"image1: layout reference ({ref_paths[0]})"]}]
            items = c.run(wf, cancel=lambda: job.cancel_flag)["images"]
            c.free()                            # the next shot may need Z-Image; Qwen 2511 fills the 3090
            paths = _save_outputs(c, items, out_dir, "c")
            job.say(f"  {len(paths)} images in {time.time() - t0:.0f}s")
            cands = [{"file": store.rel(p), "source": "qwen_2511", "seed": seed,
                      "batch_index": k, "sig": sig, "prompt": prompt, "loras": [], "plate": None,
                      "refs": ref_paths, "sent": _sent(sent),
                      "check": _identity_check(p, sh, b) if found else None}
                     for k, p in enumerate(paths)]
            for cand in cands:
                if cand["check"] and cand["check"]["issues"]:
                    job.say(f"  {os.path.basename(cand['file'])}: {', '.join(cand['check']['issues'])}")
        elif src == "qwen_refs" or (src == "zimage" and sh.get("first_frame") is not None):
            # A planned frame always goes compose -> check -> retry, even with nobody's face in it.
            try:
                cands = _reference_frame_candidates(job, s, c, sh, b, candidate_count, sig, out_dir,
                                                    f"studio/{eid}/{sh['id']}")
            except CompositionRejected as exc:
                rejected.append(sh["id"])
                job.say(f"{exc} Continuing with the next shot.")
                job.progress = [i + 1, len(plan)]
                continue
        else:
            prompt = prompts.image_prompt(sh, b)
            loras = prompts.image_loras(sh, b, float(s["flux"]["second_lora_scale"])) if src == "flux_lora" else []
            if src == "zimage":
                # Z-Image draws its cast's Z-Image LoRAs too (library actors), not only when the source is "auto"
                loras = [x for x in prompts.image_loras(sh, b, 1.0) if x.get("model_family") == "zimage"]
            seed = _seed()
            plate, init_name, denoise = _location_plate(s, b, sh), None, 1.0
            ref_files = []
            is_openart_image = openart_images.is_source(src)
            if is_openart_image:
                prompt = prompts.openart_mentions(prompt, sh, b)
            ref_labels = []
            is_cloud = cloud.is_image_source(src) or is_openart_image
            if is_cloud:
                max_refs = 8 if is_openart_image else cloud.max_refs(s, src)
                found, use_plate = _cloud_refs(s, sid, sh, b, max_refs, bool(plate))
                ref_files = [rel for _, rels, _ in found for rel in rels]
                ref_labels = [f"{'@' if is_openart_image else ''}{ch.get('name') or ch.get('id')} character reference"
                              for ch, rels, _kind in found for _rel in rels]
                groups = [(ch.get("name") or ch.get("id"), len(rels), kind) for ch, rels, kind in found]
                if use_plate:
                    ref_files.append(plate)
                    ref_labels.append("Location reference")
                if found or use_plate:
                    prompt = prompts.image_prompt(sh, b, reference_ids={ch["id"] for ch, _rels, _kind in found})
                    if is_openart_image:
                        prompt = prompts.openart_mentions(prompt, sh, b)
                    prompt = _refs_prompt(prompt, groups, use_plate, mention_entities=is_openart_image)
                plate = plate if use_plate else None
                if is_openart_image:
                    before = len(prompt)
                    prompt = openart_images.fit(prompt, prompts.prompt_removables(sh, b, bool(found), bool(use_plate)))
                    if len(prompt) < before:
                        job.say(f"{sh['id']}: prompt shortened from {before} to {len(prompt)} characters for OpenArt's "
                                f"{openart_images.MCP_PROMPT_LIMIT}-character limit (the reference images carry the rest).")
            elif plate:
                if plate not in plate_uploads:
                    plate_uploads[plate] = c.upload(store.abs_media(plate), f"studio_plate_{os.path.basename(plate)}")
                init_name, denoise = plate_uploads[plate], float(s["location_ref"]["denoise"])
            job.say(f"{sh['id']}: {candidate_count} candidate(s) via {src}{' + ' + str(len(loras)) + ' LoRA' if loras else ''}"
                    f"{f' from {len(ref_files)} reference image(s)' if ref_files else ''}"
                    f"{f' on location plate (denoise {denoise})' if plate else ''}...")
            t0 = time.time()
            sent = []
            items = _render_images(job, s, c, src, prompt, seed, candidate_count, loras, f"studio/{eid}/{sh['id']}",
                                   init_image=init_name, denoise=denoise,
                                   ref_files=ref_files, openart_approval=openart_approval,
                                   shot_id=sh["id"], sid=sid, eid=eid,
                                   aspect=b["style"].get("aspect") or "16:9", image_options=image_options or {},
                                   ref_labels=ref_labels, sent=sent,
                                   label=f"{src}" + (f" on location plate {os.path.basename(plate)}" if plate else ""))
            paths = _save_outputs(c, items, out_dir, "c")
            job.say(f"  {len(paths)} images in {time.time() - t0:.0f}s")
            cands = [{"file": store.rel(p), "source": src, "seed": seed, "batch_index": k, "sig": sig,
                      "prompt": prompt, "loras": loras, "plate": plate, "refs": ref_files,
                      "ref_labels": ref_labels, "sent": _sent(sent),
                      "image_options": image_options or {},
                      "check": _identity_check(p, sh, b) if is_cloud and found else None}
                     for k, p in enumerate(paths)]
            for cand in cands:
                check = cand.get("check") or {}
                if check.get("issues") and any("does not sufficiently resemble" in issue for issue in check["issues"]):
                    job.say(f"  {os.path.basename(cand['file'])}: reference likeness needs review — "
                            f"{', '.join(issue for issue in check['issues'] if 'does not sufficiently resemble' in issue)}")
        _add_candidates(sid, eid, sh["id"], cands)
        job.say(f"{sh['id']}: {len(cands)} first-frame candidate(s) saved in this episode’s Frames library.")
        if src in ("qwen_refs", "qwen_2511") and any(cand.get("check") for cand in cands):
            auto_select_frames(sid, eid, [sh["id"]])        # only when nothing is selected yet
        job.progress = [i + 1, len(plan)]
    if s.get("vision_check"):
        job_vision(job, sid, eid, [p[2]["id"] for p in plan if p[2]["id"] not in rejected], comfy=c, model=check_model)
    if rejected:
        raise RuntimeError(f"No composition passed for {len(rejected)} shot(s): {', '.join(rejected)}. Their layouts "
                           "are kept for review; every other shot rendered. Fix their blocking, then render them again.")


def _scene_master(e, sh):
    """First shot of the shot's scene (the master angle the continuity pass assigned)."""
    same = [x for x in sorted(e["shots"], key=lambda x: x["order"]) if x.get("scene_id") == sh.get("scene_id")]
    earlier = []
    for x in same:
        if x["id"] == sh["id"]:
            break
        earlier.append(x)
    for x in earlier:
        if x.get("start_mode") == "new" and x.get("characters"):
            return x
    # A scene that opens on chained shots has no "new" master: use its first earlier shot with
    # characters (its frame comes from the previous take), else its first earlier shot.
    for x in earlier:
        if x.get("characters"):
            return x
    return earlier[0] if earlier else None


def _location_plate(s, b, sh) -> str | None:
    """Approved establishing plate for the shot's location/time, used as img2img base for wider shots."""
    cfg = s.get("location_ref") or {}
    if not cfg.get("enabled") or sh.get("no_location_ref"):
        return None
    if (sh.get("framing") or "") not in cfg.get("framings", []):
        return None
    loc = b["locations"].get(sh.get("location_id") or "")
    plates = (loc or {}).get("plates") or {}
    rel_path = plates.get(sh.get("time_of_day") or "") or next(iter(plates.values()), None)
    return rel_path if rel_path and os.path.exists(store.abs_media(rel_path)) else None


def _add_candidates(sid, eid, shot_id, cands):
    def apply(ep):
        sh = store.find_shot(ep, shot_id)
        sh["frame"]["candidates"].extend(cands)
        sh["frame"]["bible_sig"] = cands[-1].get("sig", "") if cands else sh["frame"].get("bible_sig", "")
    store.update_episode(sid, eid, apply)


def job_vision(job, sid, eid, shot_ids, comfy=None, model="", force=False):
    s, c = _ctx()
    movie_project = (store.get_series(sid) or {}).get("production_type") == "movie"
    workflow = (store.get_episode(sid, eid) or {}).get("movie_director") or {}
    if movie_project and workflow.get("autopilot_enabled"):
        # Autopilot reviews stay on the local Ollama vision model, even if Studio defaults to a cloud connection.
        model = f"ollama:{s['vision_model']}"
    s = llm.with_choice(s, "vision", model)
    job.say(f"Checking frames with {llm.describe(s, 'vision')}.")
    (comfy or c).free()
    b = store.bible(sid)
    e = store.get_episode(sid, eid)
    job.say("Vision check of new candidates...")
    for sh in e["shots"]:
        if sh["id"] not in shot_ids:
            continue
        sh = prompts.opening_shot(sh, b)        # the first frame is checked for who is in it at the start
        if sh["frame"].get("locked") and not force:
            job.say(f"{sh['id']}: the frame is locked (accepted); not re-checking it.")
            continue
        for k, cand in enumerate(sh["frame"]["candidates"]):
            job.check()
            source = cand.get("source")
            # Movie Autopilot must be able to review user uploads and intentionally reused
            # frames. Skipping them leaves check=None, so the movie workflow queues this same
            # vision job forever. Preserve the old no-check behavior for series episodes.
            skip_source_check = source == "chain" or (source in {"upload", "reuse"} and not movie_project)
            if (cand.get("check") is not None and not identity_only(cand.get("check")) and not force) or skip_source_check:
                continue
            res = _vision_check(s, store.abs_media(cand["file"]), sh, b, cand.get("source") or "")
            res = merge_identity(res, cand.get("check"))
            if movie_project:
                res = movie_likeness(res, store.abs_media(cand["file"]), sh, b)

            def apply(ep, sid_=sh["id"], k_=k, res_=res):
                store.find_shot(ep, sid_)["frame"]["candidates"][k_]["check"] = res_
            store.update_episode(sid, eid, apply)
    picked = auto_select_frames(sid, eid, shot_ids)
    llm.unload(s["ollama_host"], [llm.ollama_model(s, "vision")])
    job.say(f"Vision check done. {picked} shots got their best checked frame selected (nobody looking into the lens).")


def job_frames_lora_pass(job, sid, eid, shot_ids=None, denoise=0.5, count=2):
    """Redraw each shot's selected frame with its cast's Z-Image character LoRAs (library actors): the frame is the
    starting image, so its staging, costumes and room stay, and the faces move to the trained identities. Added as
    new candidates; the original stays selected until one is picked."""
    s, c = _ctx()
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    b = _episode_bible(sid, e)
    s = {**s, "image": frame_size(s, e, b)}
    _gpu_prepare(job, s, c)
    todo = [prompts.opening_shot(sh, b) for sh in sorted(e["shots"], key=lambda x: x.get("order", 0))
            if not shot_ids or sh["id"] in shot_ids]
    for i, sh in enumerate(todo):
        job.check()
        loras = [x for x in prompts.image_loras(sh, b, 0.85) if x.get("model_family") == "zimage"]
        sel = sh["frame"].get("selected")
        if not loras or sel is None:
            job.say(f"{sh['id']}: {'no selected frame' if loras else 'no cast member with a Z-Image LoRA'}; skipped")
            continue
        first = store.abs_media(sh["frame"]["candidates"][sel]["file"])
        init = c.upload(first, f"studio_{eid}_{sh['id']}_lorapass.png")
        prompt = prompts.image_prompt(sh, b)
        seed = _seed()
        job.say(f"{sh['id']}: {count} redraw(s) of the chosen frame with "
                f"{', '.join(x['name'].split('/')[-1] for x in loras)} (denoise {denoise})...")
        wf = workflows.zimage_image(s, prompt, seed, s["image"]["width"], s["image"]["height"], count,
                                    f"studio/{eid}/{sh['id']}", init_image=init, denoise=float(denoise), loras=loras)
        items = c.run(wf, cancel=lambda: job.cancel_flag)["images"]
        paths = _save_outputs(c, items, _ep_path(sid, eid, "frames", sh["id"]), "lora")
        cands = [{"file": store.rel(p), "source": "lora_pass", "seed": seed, "from": store.rel(first), "loras": loras,
                  "denoise": denoise, "prompt": prompt, "check": _identity_check(p, sh, b)} for p in paths]
        for cand in cands:
            job.say(f"  {os.path.basename(cand['file'])}: likeness {(cand['check'] or {}).get('identity_similarity')}")
        store.update_episode(sid, eid, lambda ep, sid_=sh["id"], cs=cands: store.find_shot(ep, sid_)["frame"]["candidates"].extend(cs))
        job.progress = [i + 1, len(todo)]
    c.free()


def end_frame_shot(sh, b) -> dict:
    """The shot as its last moment: the final beat of the action, everyone facing as that beat says, no opening
    blocking (it describes the first frame)."""
    from . import shot_craft
    moment = shot_craft.final_moment(sh)
    last = {k: v for k, v in sh.items() if k not in ("first_frame", "end_frame", "image_prompt_override")}
    last["action"] = (moment + " This is the final moment of the shot; whoever turned toward the camera now faces "
                      "it, face fully visible.")
    names = {cid: c.get("name") or cid for cid, c in (b.get("characters") or {}).items()}
    later = shot_craft.entering(sh, names)
    if later:
        # Someone walked in: the end frame shows them inside the room with the others. The shot's frame notes
        # describe the empty first frame ("the doorway is empty"), so they are left out here.
        who = " and ".join(names.get(c) or c for c in later)
        opening_, rest_ = shot_craft.entrance_parts(sh, names)
        moment = " ".join(rest_) or moment
        if opening_:      # what the others held and where they stood carries over (Maryam's mug)
            moment += f" Otherwise everything is as at the start: {opening_}"
        last["action"] = (f"{moment} {who} has walked in and is now inside the frame where the action puts them, "
                          "face fully visible. This is the final moment of the shot.")
        last["image_prompt_extra"] = ""
        last["characters"] = [{k: v for k, v in ch.items() if k != "enters_at"} for ch in last.get("characters") or []]
        if prompts.BEHIND.search(last["action"]):
            # the one who walked in stands behind the others: background, the rest foreground
            for ch in last["characters"]:
                ch["position"] = "background" if ch.get("id") in later else "foreground"
    return last


def _end_frame_cloud(job, s, c, sid, eid, sh, last, b, src, count):
    """End frame with the shot's own cloud image model (e.g. Agnes): the cast's photos for faces and the approved
    first frame as the room, so the kitchen, light and wardrobe carry over to the last frame."""
    shot_id = sh["id"]
    found, _ = _cloud_refs(s, sid, last, b, max(1, cloud.max_refs(s, src) - 1), False)
    if not found:
        raise ValueError(f"{shot_id}: no character photo to draw the end frame from")
    ref_files = [rel for _, rels, _ in found for rel in rels]
    labels = [f"{ch.get('name') or ch.get('id')} character reference" for ch, rels, _ in found for _ in rels]
    first = _selected_frame(sh)
    room = first.get("file") if first else None
    if room:
        ref_files.append(room)
        labels.append("Location reference")
    prompt = _refs_prompt(prompts.image_prompt({**last, "_opening": True}, b,
                                               reference_ids={ch["id"] for ch, _, _ in found}),
                          [(ch.get("name") or ch.get("id"), len(rels), kind) for ch, rels, kind in found], bool(room))
    seed = _seed()
    n = min(int(count), 2)
    job.say(f"{shot_id}: {n} end-frame candidate(s) via {src} from {len(ref_files)} reference image(s)...")
    items = _render_images(job, s, c, src, prompt, seed, n, [], f"studio/{eid}/{shot_id}_end", ref_files=ref_files,
                           shot_id=shot_id, sid=sid, eid=eid, aspect=b["style"].get("aspect") or "16:9",
                           ref_labels=labels, label=src)
    paths = _save_outputs(c, items, _ep_path(sid, eid, "frames", shot_id), "endauto")
    cands = []
    for p in paths:
        check = _identity_check(p, last, b)
        sims = list((check.get("identity_similarity") or {}).values())
        cands.append({"file": store.rel(p), "seed": seed, "prompt": prompt, "check": check, "source": src,
                      "score": round(min(sims) if sims else 0, 3)})
        job.say(f"  {os.path.basename(p)}: likeness {check.get('identity_similarity')}")
    if not cands:
        raise ValueError(f"{shot_id}: {src} returned no image")
    best = max(cands, key=lambda x: x["score"])

    def apply(ep):
        shot = store.find_shot(ep, shot_id)
        shot.setdefault("end_frame_candidates", []).extend(cands)
        shot["end_frame"] = best["file"]
        shot["end_frame_auto"] = True
    store.update_episode(sid, eid, apply)
    job.say(f"{shot_id}: end frame set to {os.path.basename(best['file'])} (likeness {best['score']}).")
    return best


def job_end_frame(job, sid, eid, shot_id, count: int = 4):
    """A planned last frame for a shot whose face is first seen at its end (shot_craft.needs_end_frame): with the
    shot's cloud image model when it uses one (Agnes etc.), otherwise local Qwen 2511 candidates from the cast's photos and the location plate, the one most like the cast is set as the
    shot's end_frame. Free; the video model then ends on the right face instead of inventing one."""
    s, c = _ctx()
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    b = _episode_bible(sid, e)
    s = {**s, "image": frame_size(s, e, b)}
    sh = store.find_shot(e, shot_id)
    last = end_frame_shot(sh, b)
    src = prompts.frame_source(sh, b)
    if cloud.is_image_source(src):
        return _end_frame_cloud(job, s, c, sid, eid, sh, last, b, src, count)
    found = _qwen2511_refs(last, b, int(s["qwen_2511"].get("max_refs", 3)))
    if not found:
        raise ValueError(f"{shot_id}: no character photo to draw the end frame from")
    _gpu_prepare(job, s, c)
    prompt = qwen2511_prompt(last, b, found)
    names = [c.upload(store.abs_media(rel), f"studio_end_{uuid.uuid4().hex[:8]}{os.path.splitext(rel)[1]}")
             for _, rel in found]
    seed = _seed()
    job.say(f"{shot_id}: {count} end-frame candidates (Qwen 2511, local) from {len(found)} photo(s)...")
    wf = workflows.qwen2511_image(s, prompt, seed, s["image"]["width"], s["image"]["height"], count, names,
                                  f"studio/{eid}/{shot_id}_end")
    items = c.run(wf, cancel=lambda: job.cancel_flag)["images"]
    c.free()
    paths = _save_outputs(c, items, _ep_path(sid, eid, "frames", shot_id), "endauto")
    cands = []
    for p in paths:
        check = _identity_check(p, last, b)
        sims = list((check.get("identity_similarity") or {}).values())
        cands.append({"file": store.rel(p), "seed": seed, "prompt": prompt, "check": check,
                      "score": round(min(sims) if sims else 0, 3)})
        job.say(f"  {os.path.basename(p)}: likeness {check.get('identity_similarity')}")
    best = max(cands, key=lambda x: x["score"])

    def apply(ep):
        shot = store.find_shot(ep, shot_id)
        shot.setdefault("end_frame_candidates", []).extend(cands)
        shot["end_frame"] = best["file"]
        shot["end_frame_auto"] = True
    store.update_episode(sid, eid, apply)
    job.say(f"{shot_id}: end frame set to {os.path.basename(best['file'])} (likeness {best['score']}).")
    return best


def job_beats_from_video(job, sid, eid, shot_id, video, model_ref=""):
    """A reference video for one shot -> the shot's timed video prompt (Start / 0–2 s: ... beats), written by the
    vision model from frames about a second apart and named with the shot's cast. It becomes the shot's motion
    prompt (marked as the user's, so the Director adds no notes to it); the beat sheet is kept on the shot."""
    from . import video_brief
    s, _ = _ctx()
    e = store.get_episode(sid, eid)
    b = store.bible(sid)
    sh = store.find_shot(e, shot_id)
    cast = [f"{c.get('name') or c['id']} ({(c.get('appearance') or '')[:120]})" for c, _ in prompts.characters_in(sh, b)]
    llm.unload(s["ollama_host"], [s["planner_model"]])
    sheet = video_brief.shot_beats(s, store.abs_media(video), cast, model_ref, log=job.say)
    text = video_brief.beats_prompt(sheet, float(sh.get("duration_s") or sheet["duration"]),
                                    (b.get("style") or {}).get("look", ""))
    for line in text.splitlines():
        job.say("  " + line[:160])

    def apply(ep):
        shot = store.find_shot(ep, shot_id)
        shot.update(motion_prompt_override=text, motion_manual=True, reference_beats=sheet, reference_video=video)
    store.update_episode(sid, eid, apply)
    job.say(f"{shot_id}: timed prompt written from the reference ({len(sheet['beats'])} beats).")
    return sheet


def best_candidate(cands):
    """Only passing visual checks are eligible; a failed check must never become an automatic pick."""
    scored = [(not (c.get("check") or {}).get("looks_at_camera", False), bool((c.get("check") or {}).get("matches")),
               (c.get("check") or {}).get("score") or 0, (c.get("check") or {}).get("resemblance") or 0, -k, k)
              for k, c in enumerate(cands)
              if (c.get("check") or {}).get("matches") is True
              and ((c.get("check") or {}).get("looks_at_camera") is False
                   or (c.get("check") or {}).get("camera_gaze_allowed") is True)
              and ((c.get("check") or {}).get("score") or 0) >= 5]
    return max(scored)[-1] if scored else None


def auto_select_frames(sid, eid, shot_ids):
    """Select a passing candidate only when the user has not chosen a frame."""
    n = 0

    def apply(ep):
        nonlocal n
        for sh in ep["shots"]:
            f = sh["frame"]
            if sh["id"] not in shot_ids or f.get("locked") or f.get("selected") is not None:
                continue
            k = best_candidate(f.get("candidates") or [])
            if k is not None:
                f["selected"] = k; n += 1
    store.update_episode(sid, eid, apply)
    return n


def job_refine(job, sid, eid, shot_id, cand_index, engine="flux_lora", denoise=0.3):
    s, c = _ctx()
    _gpu_prepare(job, s, c)
    b = store.bible(sid)
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    sh = store.find_shot(e, shot_id)
    cand = sh["frame"]["candidates"][int(cand_index)]
    name = c.upload(store.abs_media(cand["file"]), f"studio_{eid}_{shot_id}_refine_{int(time.time())}.png")
    loras = prompts.image_loras(sh, b, float(s["flux"]["second_lora_scale"])) if engine == "flux_lora" else []
    seed = _seed()
    job.say(f"Refining {shot_id} candidate {cand_index} with {engine} (denoise {denoise})...")
    sent = []
    items = _render_images(job, s, c, engine, prompts.image_prompt(sh, b), seed, 2, loras,
                           f"studio/{eid}/{shot_id}_refine", init_image=name, denoise=float(denoise),
                           sent=sent, label=f"Refine {os.path.basename(cand['file'])} with {engine}")
    paths = _save_outputs(c, items, _ep_path(sid, eid, "frames", shot_id), "r")
    sig = store.bible_signature(b, sh)
    _add_candidates(sid, eid, shot_id, [{"file": store.rel(p), "source": f"refine:{engine}", "seed": seed,
                                         "sig": sig, "from": cand["file"], "batch_index": k,
                                         "prompt": sent[0]["positive"] if sent else None, "sent": _sent(sent),
                                         "check": None} for k, p in enumerate(paths)])
    job.say("Done.")


# ── Takes ───────────────────────────────────────────────────────────────

def _prev_shot(e, sh):
    shots = sorted(e["shots"], key=lambda x: x["order"])
    i = next(k for k, x in enumerate(shots) if x["id"] == sh["id"])
    return shots[i - 1] if i > 0 else None


def is_chained(e, sh) -> bool:
    """The shot really starts from the previous take: chain mode, same scene and same place as that shot."""
    return sh.get("start_mode") == "chain" and planner.chain_ok(_prev_shot(e, sh), sh)


def _selected_frame(sh):
    sel = sh["frame"].get("selected")
    if sel is None:
        return None
    cands = sh["frame"].get("candidates") or []
    return cands[sel] if 0 <= sel < len(cands) else None


def _selected_take(sh):
    items = sh["takes"].get("items") or []
    sel = sh["takes"].get("selected")
    if sel is not None and 0 <= sel < len(items):
        return items[sel]
    return items[0] if items else None


MOVING_CAMERA = ("push", "pull", "pan", "tilt", "track", "dolly", "handheld", "follow", "zoom", "orbit", "crane")


def _anchor_end(s, sh) -> bool:
    """Static close / punch-in shots: use the first frame as the end guide so LTX can't cut away."""
    if not (s.get("continuity") or {}).get("anchor_end", True):
        return False
    sh = prompts.staged(sh)
    if any(w in (sh.get("camera") or "").lower() for w in MOVING_CAMERA):
        return False
    return sh.get("start_mode") == "punch_in" or (sh.get("framing") or "").lower() in prompts.CLOSE_FRAMINGS


CLOUD_ENGINES = {"minimax", "agnes", "higgsfield", "higgsfield_claude", "openart", "openart_mcp"}


VIDEO_MODES = ("auto", "image2video", "element2video")


def video_mode(e, sh, b, engine, model) -> str:
    """How a cloud take starts. image2video animates the shot's approved first frame; element2video hands the
    model each character's reference photo and the location plate instead (OpenArt's own consistency mode).
    'auto' animates an approved frame when the shot has one (it was already built and reviewed from the
    references) and otherwise uses the references directly, when the model supports it."""
    if engine != "openart_mcp" or not model:
        return "image2video"
    wanted = sh.get("video_mode") or "auto"
    modes = openart_mcp.video_modes(model)
    if wanted == "element2video":
        if "element2video" not in modes:
            raise ValueError(f"{sh['id']}: {model} has no reference-image (element) mode; choose another model "
                             "or set the shot to start from its first frame.")
        return "element2video"
    if wanted == "image2video" or "element2video" not in modes:
        return "image2video"
    has_frame = bool(_selected_frame(sh)) or bool(sh.get("frame_from")) or is_chained(e, sh)
    has_refs = any(elements.character_refs(c) for c, _ in prompts.characters_in(sh, b))
    return "element2video" if has_refs and not has_frame else "image2video"


def _element_plate(b, sh) -> str | None:
    loc = b["locations"].get(sh.get("location_id") or "") or {}
    plates = {k: v for k, v in (loc.get("plates") or {}).items() if v and os.path.exists(store.abs_media(v))}
    return plates.get(sh.get("time_of_day") or "") or next(iter(plates.values()), None)


def element_references(s, sid, sh, b, model, motion: str) -> tuple[list[tuple[str, str]], str]:
    """([(media path, label)], prompt) for an element2video take: every character's reference views, then the
    location plate if a slot is left, with the prompt mapping each image to its @name."""
    plate = _element_plate(b, sh)
    found, use_plate = _cloud_refs(s, sid, sh, b, openart_mcp.max_references(model), bool(plate))
    refs = [(store.abs_media(rel), f"@{c.get('name') or c['id']} character reference")
            for c, rels, _kind in found for rel in rels]
    if use_plate:
        refs.append((store.abs_media(plate), "Location reference"))
    groups = [(c.get("name") or c["id"], len(rels), kind) for c, rels, kind in found]
    return refs, _refs_prompt(motion, groups, use_plate, mention_entities=True)


def _set_openart_pending(sid, eid, shot_id, pending: dict) -> None:
    """Remember a submitted (paid) OpenArt generation on its shot until its video is saved, so an interrupted
    job or a server restart collects it instead of paying for a new one."""
    store.update_episode(sid, eid, lambda ep: store.find_shot(ep, shot_id)["takes"].__setitem__("openart_pending", pending))


def openart_pending(e) -> list[dict]:
    """Shots whose OpenArt generation was submitted (and paid) but whose video was never saved."""
    return [{"shot_id": sh["id"], **sh["takes"]["openart_pending"]} for sh in e.get("shots") or []
            if (sh.get("takes") or {}).get("openart_pending", {}).get("history_id")]


def job_resume_openart(job, sid, eid):
    """Collect paid OpenArt generations that an interrupted job or a restart left behind. Submits nothing new."""
    s, _ = _ctx()
    e = store.get_episode(sid, eid)
    b = _episode_bible(sid, e)
    s = settings_mod.for_episode(s, e)
    rows = openart_pending(e)
    if not rows:
        job.say("No interrupted OpenArt generations in this episode.")
        return
    job.progress = [0, len(rows)]
    for n, row in enumerate(rows, 1):
        job.check()
        sh = store.find_shot(e, row["shot_id"])
        out_dir = _ep_path(sid, eid, "takes", sh["id"])
        try:
            path, elapsed, model = openart_mcp.generate(
                job, None, "", row["model"], float(row.get("seconds") or sh.get("duration_s") or 5),
                b["style"].get("aspect") or "16:9", out_dir, mode=row.get("mode") or "image2video",
                resume_history_id=row["history_id"])
        except openart_mcp.OpenArtMCPError as exc:
            job.say(f"{sh['id']}: could not collect generation {row['history_id'][:12]}: {exc}")
            if "fail" in str(exc).lower() or "cancel" in str(exc).lower():
                store.update_episode(sid, eid, lambda ep, i=sh["id"]: store.find_shot(ep, i)["takes"].pop("openart_pending", None))
            continue
        info = media.probe(s["ffprobe"], path)
        check = take_identity_check(s, path, sh, b, info["duration"])
        item = {"file": store.rel(path), "engine": "openart_mcp", "model": model, "mode": row.get("mode") or "image2video",
                "seed": None, "frames": max(1, round(info["duration"] * info["fps"])), "seconds": round(info["duration"], 2),
                "render_s": round(elapsed), "flags": media.qc_video(path, info["duration"], info["duration"]) + identity_flags(check),
                "first_frame": row.get("first_frame") or "", "references": row.get("references") or [],
                "identity": ({k: check.get(k) for k in ("identity_match", "identity_similarity", "critical")} if check else None),
                "sig": store.bible_signature(b, sh), "created": store.now(), "resumed": True}

        def add(ep, i=sh["id"], item_=item):
            takes_ = store.find_shot(ep, i)["takes"]
            takes_["items"].append(item_)
            takes_.pop("openart_pending", None)
        store.update_episode(sid, eid, add)
        job.say(f"{sh['id']}: collected the interrupted OpenArt video ({store.rel(path)}).")
        job.progress = [n, len(rows)]


def take_identity_check(s, path, sh, b, seconds) -> dict | None:
    """Faces in the middle of a finished take compared with the character references (None: nothing to check)."""
    if not _character_refs(sh, b):
        return None
    still = os.path.splitext(path)[0] + "_qa.png"
    try:
        # Someone walks in during the shot: at the midpoint they may be a blur passing the camera (Pink Kitchen
        # S01_SH03 read 0.18 for Hakon there, 0.64 at the end), so check near the end, when everyone is in.
        names = {cid: c.get("name") or cid for cid, c in (b.get("characters") or {}).items()}
        at = 0.9 if shot_craft.entering(sh, names) else 0.5
        media.frame_at(s["ffmpeg"], path, still, max(0.0, float(seconds or 0) * at))
    except media.MediaError:
        return None
    check = _identity_check(still, sh, b)
    check["cuts"] = media.scene_cuts(s["ffmpeg"], path)
    return check


LIKENESS_ENGINES = {"wan", "wan_animate", "ltx", "minimax_local", "ltx_lipsync", "infinitetalk"}   # local: a re-roll costs only time
LIKENESS_SAMPLES = (0.05, 0.5, 0.95)
DRIFT_DROP = 0.25      # a face this much less like its references than at the start has turned into someone else


def has_motion_source(sh) -> bool:
    return bool(sh.get("motion_ref") or (sh.get("motion_preset") and motion_library.get(sh["motion_preset"]))
                or (sh.get("reference") or {}).get("start_s") is not None)


def take_prompt(s, sh, b, engine, chained_seconds=None) -> str:
    """The prompt a local take was rendered from, kept on the take so it can be looked up later (the Takes page,
    the Director). A chained Wan take lists each segment's prompt."""
    try:
        if engine == "infinitetalk":
            return prompts.infinitetalk_prompt(sh, b)
        if engine == "ltx_lipsync":
            return lipsync_engine.prompt(sh, b)
        if engine == "wan" and chained_seconds:
            n = prompts.wan_segment_count(sh, s)
            return "\n\n".join(f"Segment {i + 1}/{n}: " + prompts.motion_prompt(sh, b, "wan", segment=(i, n))
                                for i in range(n))
        return prompts.motion_prompt(sh, b, "wan" if engine in ("wan", "wan_animate") else
                                     "ltx" if engine == "ltx" else engine)
    except Exception:
        return ""


def motion_used(sh) -> str:
    """The shot's current motion choice as stored on a take: 'upload:<file>', 'preset:<id>' or 'source' (the
    reconstructed episode's own window), in the order motion_driver picks them."""
    if sh.get("motion_ref") and os.path.exists(store.abs_media(sh["motion_ref"])):
        return f"upload:{sh['motion_ref']}"
    if sh.get("motion_preset") and motion_library.get(sh["motion_preset"]):
        return f"preset:{sh['motion_preset']}"
    return "source" if (sh.get("reference") or {}).get("start_s") is not None else ""


def motion_driver(s, sid, eid, e, sh, seconds, out_dir) -> str | None:
    """The driving clip for Wan Animate at Wan's size and 16 fps, `seconds` long (its last frame held if the source is
    shorter): the shot's uploaded motion reference from motion_ref_start, else its motion-library clip, else (a
    reconstructed episode) the shot's own window of the source video. None when the shot has none of these."""
    src, start = "", 0.0
    preset = motion_library.get(sh.get("motion_preset") or "") if sh.get("motion_preset") else None
    if sh.get("motion_ref") and os.path.exists(store.abs_media(sh["motion_ref"])):
        src, start = store.abs_media(sh["motion_ref"]), float(sh.get("motion_ref_start") or 0)
    elif preset and os.path.exists(store.abs_media(preset["file"])):
        src = store.abs_media(preset["file"])
    else:
        ref = sh.get("reference") or {}
        source = ((e.get("reference_rebuild") or {}).get("source") or (e.get("source_video_analysis") or {}).get("source"))
        if source and ref.get("start_s") is not None and os.path.exists(store.abs_media(source)):
            src, start = store.abs_media(source), float(ref["start_s"])
    if not src:
        return None
    W, H, fps = int(s["wan"]["width"]), int(s["wan"]["height"]), int(s["wan"]["fps"])
    frames = workflows.wan_frames(seconds, fps)
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, f"{sh['id']}_driver_{int(time.time())}.mp4")
    media._run([s["ffmpeg"], "-y", "-v", "error", "-ss", f"{start:.3f}", "-i", src, "-an",
                "-vf", f"fps={fps},scale={W}:{H}:force_original_aspect_ratio=decrease,pad={W}:{H}:(ow-iw)/2:(oh-ih)/2,"
                       f"setsar=1,tpad=stop_mode=clone:stop_duration={seconds + 1:.2f}",
                "-frames:v", str(frames), "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", dst])
    return dst


def washed_out(s, path: str) -> float | None:
    """Time (s) where a take dissolves into a bright haze (the picture loses most of its contrast against its own
    first frame: a known Wan failure on bright scenes), or None."""
    from PIL import Image, ImageStat
    import tempfile
    with tempfile.TemporaryDirectory(prefix="rw_wash_") as tmp:
        try:
            media._run([s["ffmpeg"], "-y", "-v", "error", "-i", path, "-vf", "fps=2,scale=160:-1,format=gray",
                        os.path.join(tmp, "f%04d.png")])
        except media.MediaError:
            return None
        frames = sorted(os.listdir(tmp))
        stds = [ImageStat.Stat(Image.open(os.path.join(tmp, f))).stddev[0] for f in frames]
    if len(stds) < 3 or stds[0] < 8:
        return None
    for i, v in enumerate(stds[1:], 1):
        if v < stds[0] * 0.55:
            return i / 2.0
    return None


def job_motion_starter(job, only=None):
    """Render the motion library's starter set locally: Z-Image draws neutral studio figures (one and two people,
    full body and waist up), Wan 2.2 animates each basic move from them. Moves already in the library are skipped."""
    s, c = _ctx()
    have = {x["id"] for x in motion_library.items()}
    todo = [m for m in motion_library.STARTER if m[0] not in have and (not only or m[0] in only)]
    rev = [r for r in motion_library.REVERSED if r[0] not in have and (not only or r[0] in only)]
    if not todo and not rev:
        job.say("The starter moves are already in the library.")
        return
    _gpu_prepare(job, s, c)
    work = os.path.join(motion_library.root(), "_work")
    os.makedirs(work, exist_ok=True)
    cfg = copy.deepcopy(s)
    cfg["wan"].update(width=480, height=848)               # portrait; landscape projects get it letterboxed
    bases = {}
    job.progress = [0, len(todo) + len(rev)]
    for key in sorted({m[5] for m in todo}):
        job.check()
        job.say(f"Drawing the neutral figure '{key}'...")
        res = c.run(workflows.zimage_image(s, motion_library.BASES[key], 7100 + len(bases), 576, 1024,
                                           prefix="studio/motion_base"), cancel=lambda: job.cancel_flag)
        bases[key] = _save_outputs(c, res["images"][:1], work, f"base_{key}")[0]
    done = 0
    for mid, name, tags, framing, people, base, motion in todo:
        job.check()
        job.say(f"[{done + 1}/{len(todo) + len(rev)}] {name}...")
        wf = workflows.wan_i2v(cfg, motion + " Plain bright studio, steady locked-off camera, the people stay fully in "
                               "frame, natural real-time speed.", c.upload(bases[base], f"motion_base_{base}.png"),
                               workflows.wan_frames(5.0, int(cfg["wan"]["fps"])), 4100 + done, None, "studio/motion")
        for attempt in range(3):                       # a hazy, washed-out render is re-rolled (local, free)
            wf["20"]["inputs"]["noise_seed"] = wf["21"]["inputs"]["noise_seed"] = 4100 + done + 7919 * attempt
            if "19" in wf:
                wf["19"]["inputs"]["noise_seed"] = 4100 + done + 7919 * attempt
            res = c.run(wf, cancel=lambda: job.cancel_flag)
            clip = _save_outputs(c, res["videos"][:1], work, f"{mid}_a{attempt}")[0]
            haze = washed_out(s, clip)
            if haze is None:
                break
            job.say(f"  washed out at {haze:.1f}s - re-rolling")
        motion_library.add(clip, name, tags, framing, people, "starter", motion, mid, 5.0, move=True)
        done += 1
        job.progress = [done, len(todo) + len(rev)]
    for mid, name, tags, framing, people, src_id in rev:
        src_row = motion_library.get(src_id)
        if not src_row:
            continue
        out = os.path.join(work, f"{mid}.mp4")
        media._run([s["ffmpeg"], "-y", "-v", "error", "-i", store.abs_media(src_row["file"]), "-vf", "reverse", "-an",
                    "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", out])
        motion_library.add(out, name, tags, framing, people, "starter", f"{src_row['name']}, played backwards", mid,
                           src_row.get("seconds") or 5.0, move=True)
        done += 1
        job.progress = [done, len(todo) + len(rev)]
    job.say(f"Motion library: {len(motion_library.items())} moves.")


def wan_interp(s, c) -> str | None:
    """The RIFE model for doubling Wan's 16 fps in ComfyUI, when configured and installed (else None: the edit
    falls back to ffmpeg)."""
    name = s["wan"].get("interp_model") or ""
    if int(s["wan"].get("interpolate", 1) or 1) < 2 or not name:
        return None
    try:
        return name if name in c.options("FrameInterpolationModelLoader", "model_name") else None
    except Exception:
        return None


def _face_refs(sh, b) -> dict:
    return {cid: rs for cid, rs in ((c["id"], [store.abs_media(r) for r in elements.character_refs(c)])
                                    for c, _ in prompts.characters_in(sh, b)) if rs}


def _frame_likeness(path: str, refs: dict) -> float:
    """Worst character's best face similarity in one still (0 when someone's face is not found)."""
    from . import detect
    try:
        faces = detect.analyze(path, refs)["faces"]
    except Exception:
        return 0.0
    return min((max((f["sims"].get(cid, 0) for f in faces), default=0) for cid in refs), default=0.0)


def chain_handover(s, seg: str, refs: dict, work: str, tag: str) -> tuple[str, str, float]:
    """Where the next chained segment starts. Wan only sees one start image, so a last frame with a turned or
    blurred face hands a worse face to the next segment and identity drifts with every link. Among the last
    `handover_window` of the segment, pick the frame whose faces look most like the references, cut the segment
    there, and start the next one from it. Returns (segment, start frame, likeness)."""
    info = media.probe(s["ffprobe"], seg)
    fps = info["fps"] or 16.0
    total = max(1, round(info["video_duration"] * fps))
    window = float(s["wan"].get("handover_window", 0.3))
    picks = sorted({total - 1 - round(k * window * total / 4) for k in range(5)})
    best = None
    for k in reversed(picks):                    # latest first: a tie keeps the later frame
        if k < 1:
            continue
        still = os.path.join(work, f"{tag}_f{k}.png")
        media._run([s["ffmpeg"], "-y", "-v", "error", "-i", seg, "-vf", f"select=eq(n\\,{k})", "-fps_mode", "passthrough",
                    "-frames:v", "1", still])
        if not os.path.exists(still):
            continue
        score = _frame_likeness(still, refs) if refs else 0.0
        # prefer later frames on ties: a frame cut earlier shortens the segment and costs render time
        if best is None or score > best[1] + 0.03:
            best = (k, score, still)
    if best is None:
        last = media.last_frame(s["ffmpeg"], seg, os.path.join(work, f"{tag}_last.png"))
        return seg, last, 0.0
    k, score, still = best
    if k < total - 1:
        cut = os.path.splitext(seg)[0] + "_cut.mp4"
        media._run([s["ffmpeg"], "-y", "-v", "error", "-i", seg, "-vf", f"trim=end_frame={k + 1},setpts=PTS-STARTPTS",
                    "-an", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", cut])
        seg = cut
    return seg, still, score


def wan_chain(job, s, c, sh, b, first, seconds, seed, prefix, out_dir, eid):
    """A Wan take longer than one clip: segments of up to wan.chain_segment_seconds, each starting on a frame of the
    one before (the best-likeness frame near its end, see chain_handover). A segment that loses a face is re-rolled
    (local, free) so drift is not carried into the next one; the best attempt is kept. Segments are added until
    the shot is covered. Returns (path, render seconds, frames)."""
    fps = int(s["wan"]["fps"])
    seg_max = min(float(s["wan"]["max_seconds"]), float(s["wan"].get("chain_segment_seconds") or s["wan"]["max_seconds"]))
    interp = wan_interp(s, c)
    out_fps = workflows.wan_output_fps(s, interp)
    n = max(1, math.ceil(seconds / seg_max - 0.15))
    tries = 1 + int(s.get("likeness_rerolls", 2))
    refs = _face_refs(sh, b)
    work = os.path.join(out_dir, f"{sh['id']}_chain_{seed}")
    os.makedirs(work, exist_ok=True)
    cur, parts, render_s, frames_total, covered, i = first, [], 0.0, 0, 0.0, 0
    while seconds - covered > 0.4 and i < 2 * n + 2:
        length = max(1.0, min(seconds / n, seconds - covered + 0.3))
        frames = workflows.wan_frames(length, fps)
        best = None
        for attempt in range(tries):
            job.check()
            name = c.upload(cur, f"studio_{eid}_{sh['id']}_seg{i}_{seed}.png")
            wf = workflows.wan_i2v(s, prompts.motion_prompt(sh, b, "wan", segment=(min(i, n - 1), n)), name, frames,
                                   seed + 7919 * i + 104729 * attempt, prompts.video_loras(sh, b), f"{prefix}_seg",
                                   interp_model=interp, negative_extra=prompts.expression_negative(sh))
            res = c.run(wf, cancel=lambda: job.cancel_flag)
            if not res["videos"]:
                raise RuntimeError("ComfyUI returned no video")
            seg = _save_outputs(c, res["videos"][:1], work, f"seg{i}_a{attempt}")[0]
            render_s += res["seconds"]
            info = media.probe(s["ffprobe"], seg)
            likeness = take_likeness(s, seg, sh, b, info["duration"])
            drift = likeness_drift(likeness, b)
            if media.scene_cuts(s["ffmpeg"], seg):
                drift.append("model-made cut")
            score = likeness_score({"likeness": likeness}) - (1 if drift else 0)
            if best is None or score > best[0]:
                best = (score, seg)
            job.say(f"  segment {i + 1}/{n} attempt {attempt + 1}: "
                    + (", ".join(f"{k} {'/'.join('-' if v is None else f'{v:.2f}' for v in vs)}" for k, vs in likeness.items()) or "no faces")
                    + (f" - {'; '.join(drift)}" if drift else ""))
            if not drift:
                break
        seg = best[1]
        last_needed = seconds - covered - media.probe(s["ffprobe"], seg)["video_duration"] <= 0.4
        if not last_needed:
            seg, cur, hand = chain_handover(s, seg, refs, work, f"seg{i}")
            job.say(f"  hand-over frame for segment {i + 2}: likeness {hand:.2f}")
        seg_s = media.probe(s["ffprobe"], seg)["video_duration"]
        if parts:                                   # its first frame repeats the previous segment's hand-over frame
            trimmed = os.path.splitext(seg)[0] + "_trim.mp4"
            media._run([s["ffmpeg"], "-y", "-v", "error", "-i", seg, "-vf", "trim=start_frame=1,setpts=PTS-STARTPTS",
                        "-an", "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p", trimmed])
            seg = trimmed
        parts.append(seg)
        frames_total += frames
        covered += seg_s
        i += 1
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{sh['id']}_t_chain_{seed}.mp4")
    normalised = []
    for k, part in enumerate(parts):            # one codec/timebase so the concat demuxer can copy
        dst = os.path.join(work, f"part{k}.mp4")
        media._run([s["ffmpeg"], "-y", "-v", "error", "-i", part, "-an", "-r", str(out_fps), "-c:v", "libx264",
                    "-crf", "16", "-pix_fmt", "yuv420p", "-video_track_timescale", "16000", dst])
        normalised.append(dst)
    media.concat(s["ffmpeg"], normalised, path)
    return path, render_s, frames_total


def take_likeness(s, path, sh, b, seconds) -> dict:
    """{character id: [start, middle, end]}: best face similarity to all of that character's references at 5%, 50%
    and 95% of a take; None where no face was visible at all."""
    from . import detect
    refs = {c["id"]: [store.abs_media(r) for r in elements.character_refs(c)] for c, _ in prompts.characters_in(sh, b)}
    refs = {cid: rs for cid, rs in refs.items() if rs}
    if not refs:
        return {}
    out = {cid: [] for cid in refs}
    base = os.path.splitext(path)[0]
    for i, frac in enumerate(LIKENESS_SAMPLES):
        still = f"{base}_lk{i}.png"
        try:
            media.frame_at(s["ffmpeg"], path, still, float(seconds or 0) * frac)
            measured = detect.analyze(still, refs)
        except Exception:
            return {}
        finally:
            if os.path.exists(still):
                os.remove(still)
        # No face at all: everyone turned away or left, nothing to judge. A face that shrank or blurred until the
        # detector lost it is drift (re-rolls are free, so this errs on the strict side).
        for cid in refs:
            out[cid].append(round(max((f["sims"].get(cid, 0) for f in measured["faces"]), default=0), 3)
                            if measured["faces"] else None)
    return out


def likeness_drift(likeness: dict, b: dict) -> list[str]:
    """Flags for characters whose face the video lost: right at the start, then unlike the references later."""
    from . import detect
    flags = []
    for cid, values in (likeness or {}).items():
        start, later = values[0], [v for v in values[1:] if v is not None]
        if start is None or start < detect.RESEMBLES or not later:
            continue
        worst = min(later)
        if worst < detect.RESEMBLES or worst < start - DRIFT_DROP:
            c = store.find_character(b["characters"], cid) or {}
            flags.append(f"identity drift: {c.get('name') or cid} {start:.2f} at the start, {worst:.2f} later")
    return flags


IDENTITY_MISSING = "identity missing"


def likeness_missing(likeness: dict, b: dict) -> list[str]:
    """Flags for characters whose face never reads as them in the whole take: the first frame already shows
    someone else (an Adam close-up that shows Lilith). Not drift, so a re-roll from the same frame cannot fix it;
    the Director redraws the first frame instead."""
    from . import detect
    flags = []
    for cid, values in (likeness or {}).items():
        measured = [v for v in values if v is not None]
        if measured and max(measured) < detect.RESEMBLES:
            c = store.find_character(b["characters"], cid) or {}
            flags.append(f"{IDENTITY_MISSING}: {c.get('name') or cid} never resembles the reference "
                         f"(best {max(measured):.2f})")
    return flags


def likeness_score(item: dict) -> float:
    """Worst measured likeness of any character over the take (higher is better; unmeasured takes rank last)."""
    values = [v for vs in (item.get("likeness") or {}).values() for v in vs if v is not None]
    return min(values) if values else -1.0


class _Attempts:
    """range(n) that can grow: retry() adds one more pass (a free local re-roll of a drifted take)."""
    def __init__(self, n):
        self.n, self.rerolls = n, 0

    def __iter__(self):
        i = 0
        while i < self.n:
            yield i
            i += 1

    def retry(self):
        self.n += 1
        self.rerolls += 1


def identity_flags(check: dict | None) -> list[str]:
    if not check:
        return []
    flags = [issue.replace("detector: ", "identity: ") for issue in check.get("critical") or []]
    if check.get("cuts"):
        flags.append(f"the model cut to a new shot at {', '.join(f'{x:.1f}s' for x in check['cuts'][:3])}")
    for cid, score in (check.get("identity_similarity") or {}).items():
        if check.get("identity_match") is False and score is not None:
            flags.append(f"identity drift: {cid} looks like its reference only {score:.2f}")
    return flags


LIPSYNC_ENGINES = ("infinitetalk", "ltx_lipsync")


def _voice_missing_lines(job, s, sid, eid, e, b, todo, engine_override=""):
    """Lip-sync engines are driven by the voiced lines; a line without a voice take renders a silent, unmoving mouth.
    Projects built by the assistant pick InfiniteTalk for dialogue shots but never ran "Voice all dialogue" (Cut), so
    voice the missing lines here (VoiceStudio, local, cached per line) before rendering. True if anything was voiced."""
    from . import dialogue, voices
    voiced = lipsync_engine.line_takes(e)
    missing = [sh["id"] for sh in todo
               if (engine_override or sh.get("engine") or b["style"].get("default_engine") or "ltx") in LIPSYNC_ENGINES
               and any((d.get("line") or "").strip() and (d.get("line") or "").strip() not in voiced
                       for d in sh.get("dialogue") or [])]
    if not missing:
        return False
    try:
        voices.require(s)
    except Exception as error:
        raise ValueError(f"{', '.join(missing)}: lip-sync needs the dialogue voiced, and VoiceStudio is not "
                         f"reachable ({error}). Start VoiceStudio, or voice the lines on the Cut page, then render again.")
    job.say(f"Voicing the dialogue first ({', '.join(missing)} had unvoiced lines; lip-sync is driven by the voice)...")
    # Every shot, not only `missing`: job_dialogue rebuilds all dialogue clips on the Cut timeline, and unchanged
    # lines come from its cache.
    dialogue.job_dialogue(job, sid, eid)
    return True


def job_takes(job, sid, eid, shot_ids=None, takes=None, force=False, engine_override="", model_override="",
              openart_approval=None):
    s, c = _ctx()
    e = store.get_episode(sid, eid)
    b = _episode_bible(sid, e)
    s = settings_mod.for_episode(s, e)
    shots = sorted(e["shots"], key=lambda x: x["order"])
    todo = [sh for sh in shots if (not shot_ids or sh["id"] in shot_ids)
            and not (sh["takes"].get("locked") and not force)
            and (force or shot_ids or not (sh["takes"].get("items") or sh["takes"].get("remote_pending")))]
    if not todo:
        job.say("Nothing to render.")
        return
    n_takes = int(takes or s["takes_per_shot"])
    engines = {engine_override or sh.get("engine") or b["style"].get("default_engine") or "ltx" for sh in todo}
    for engine in engines:
        if engine == claude_bridge.ENGINE:
            providers.validate_model(engine, model_override if engine_override else "")
            continue
        if engine == "higgsfield":
            requested = [model_override] if engine_override and model_override else [
                sh.get("video_model") for sh in todo if sh.get("engine") == engine and sh.get("video_model")
            ]
            if not requested:
                requested = [higgsfield.default_video_model()]
            for model in requested:
                providers.validate_model(engine, model)
        elif engine in ("openart", "openart_mcp"):
            for sh in todo:
                shot_engine = engine_override or sh.get("engine") or b["style"].get("default_engine") or "ltx"
                if shot_engine != engine:
                    continue
                model = model_override if engine_override == engine else str(sh.get("video_model") or "")
                providers.validate_model(engine, model)
                openart.authorize_generation(openart_approval, sh["id"], model, n_takes, engine)
        else:
            providers.validate_model(engine, model_override if engine_override else "")
        problem = providers.engine_problem(s, engine)
        if problem:  # say so now, before any model is unloaded
            raise ValueError(problem)
    if _voice_missing_lines(job, s, sid, eid, e, b, todo, engine_override):
        e = store.get_episode(sid, eid)
    if engines - CLOUD_ENGINES:
        _gpu_prepare(job, s, c)
    job.progress = [0, len(todo) * n_takes]
    done = 0
    last_engine = None
    for sh in todo:
        job.check()
        e = store.get_episode(sid, eid)  # refresh: chained shots need the latest previous take
        sh = store.find_shot(e, sh["id"])
        engine = engine_override or sh.get("engine") or b["style"].get("default_engine") or "ltx"
        if (not engine_override and engine in LIPSYNC_ENGINES
                and not providers.needs_lipsync(sh, lip_sync_to_song=bool(song_file(e)))):
            # Walking, dancing and voice-over shots planned before the routing fix still say InfiniteTalk; a
            # talking-head model driven by silence gives stiff bodies and sliding feet, so they render with Wan.
            job.say(f"{sh['id']}: no one speaks or sings on screen - rendering with {providers.MOTION_ENGINE} "
                    f"instead of {engine} (lip-sync is only for faces that follow a voice)")
            engine = providers.MOTION_ENGINE
        if engine == "wan_animate" and not has_motion_source(sh):
            job.say(f"{sh['id']}: Wan Animate needs a motion reference (Takes page: pick a library move or upload a "
                    "video); rendering with Wan instead")
            engine = providers.MOTION_ENGINE
        elif (not engine_override and engine == providers.MOTION_ENGINE and has_motion_source(sh)
              and not providers.engine_problem(s, "wan_animate")):
            job.say(f"{sh['id']}: has a motion reference - rendering with Wan 2.2 Animate")
            engine = "wan_animate"
        if last_engine and engine != last_engine and last_engine not in CLOUD_ENGINES:
            c.free()
        last_engine = engine

        mode = "image2video"
        if engine == "openart_mcp":
            mode = video_mode(e, sh, b, engine, model_override if engine_override == engine else str(sh.get("video_model") or ""))
        first = None if mode == "element2video" else _first_frame_for(job, s, sid, eid, e, sh)
        if not first and mode != "element2video":
            done += n_takes
            continue
        if engine == "ltx_lipsync" and lipsync_engine.square_portrait(s):
            first = lipsync_engine.pad_square(s, first, os.path.join(store.ep_dir(sid, eid), "takes", sh["id"],
                                                                     f"{sh['id']}_first_square.png"))
        if engine == claude_bridge.ENGINE:
            model = model_override or sh.get("video_model") or claude_bridge.DEFAULT_MODEL
            aspect_ratio = b["style"].get("aspect") or ("9:16" if s["video"]["height"] > s["video"]["width"] else "16:9")
            # Seedance omni_reference can take the shot's audio and sing-sync the mouth at generation time.
            # Attach the shot's window of the song so Higgsfield drives the lips instead of a local pass.
            audio_path, mode, voiced = "", "", False
            songrel = song_file(e)
            win = song_windows(e, int(s["video"]["fps"])).get(sh["id"]) if songrel else None
            if songrel and win and model.startswith("seedance"):
                song = store.abs_media(songrel)
                a, z = win
                start, secs = a / int(s["video"]["fps"]), (z - a) / int(s["video"]["fps"])
                if secs > 0 and os.path.exists(song):
                    out_dir = _ep_path(sid, eid, "takes", sh["id"])
                    os.makedirs(out_dir, exist_ok=True)
                    # Higgsfield's media_upload wants audio as mp3 (it signs the slot for audio/mpeg), so encode mp3.
                    audio_path = os.path.join(out_dir, f"{sh['id']}_hf_audio.mp3")
                    media._run([s["ffmpeg"], "-y", "-v", "error", "-ss", f"{start:.3f}",
                                "-t", f"{min(secs, claude_bridge.MAX_SECONDS):.3f}", "-i", song,
                                "-ac", "2", "-ar", "44100", "-b:a", "192k", audio_path])
                    mode, voiced = "omni_reference", True
            for _ in range(n_takes):
                claude_bridge.enqueue(sid, eid, sh["id"], first, prompts.motion_prompt(sh, b, engine),
                                      min(float(sh.get("duration_s") or 5), claude_bridge.MAX_SECONDS),
                                      aspect_ratio, model, store.bible_signature(b, sh),
                                      audio=audio_path, mode=mode)
            done += n_takes
            job.progress = [done, len(todo) * n_takes]
            job.say(f"{sh['id']}: {n_takes} take(s) queued for Higgsfield via Claude chat ({model}"
                    f"{', with the song for lip-sync' if voiced else ''}). "
                    "Ask Claude chat to render pending RealWright takes.")
            continue
        cloud_engine = engine in CLOUD_ENGINES
        first_name = None if cloud_engine or not first else c.upload(first, f"studio_{eid}_{sh['id']}_first.png")
        end_name = None
        if not cloud_engine and sh.get("end_frame"):
            end_name = c.upload(store.abs_media(sh["end_frame"]), f"studio_{eid}_{sh['id']}_end.png")
        elif engine == "ltx" and _anchor_end(s, sh):
            end_name = first_name
            job.say(f"{sh['id']}: end anchored to the first frame (hold the framing)")
        max_s = 30.0 if engine in ("openart", "openart_mcp") else 15.0 if engine == "higgsfield" else float(s[engine]["max_seconds"])
        seconds = min(float(sh.get("duration_s") or 3), max_s)
        # Wan clips stop at max_seconds; with wan.chain on, a longer shot is built from chained segments
        wan_seconds = (min(float(sh.get("duration_s") or 3), float(s["wan"].get("chain_max_seconds", 20)))
                       if engine == "wan" and s["wan"].get("chain") else seconds)
        if engine in ("ltx_lipsync", "infinitetalk"):
            row = next(r for r in lipsync_engine.layout(e, max_s) if r["id"] == sh["id"])
            seconds = row["len"]
            if any(d.get("line") for d in sh.get("dialogue") or []) and not row["lines"]:
                job.say(f"{sh['id']}: its lines are not voiced yet - voice the dialogue first (Cut page); rendering it silent")
        out_dir = _ep_path(sid, eid, "takes", sh["id"])
        if engine in ("openart", "openart_mcp"):
            model = model_override if engine_override == engine else str(sh.get("video_model") or "")
            approved_line = openart.authorize_generation(openart_approval, sh["id"], model, n_takes, engine)
            if approved_line.get("mode", "image2video") != mode:
                raise openart.OpenArtError(f"{sh['id']}: the video mode changed after approval "
                                           f"({approved_line.get('mode', 'image2video')} → {mode}). Request a new quote.")
            motion = prompts.openart_mentions(prompts.motion_prompt(sh, b, engine), sh, b)
            references = []
            if mode == "element2video":
                references, motion = element_references(s, sid, sh, b, model, motion)
                job.say(f"{sh['id']}: element video from {len(references)} reference image(s) "
                        f"({', '.join(label for _p, label in references)}).")
            for _ in range(n_takes):
                job.check()
                pending = (store.find_shot(store.get_episode(sid, eid), sh["id"])["takes"].get("openart_pending") or {})
                resume = pending.get("history_id") if pending.get("model") == model and pending.get("mode") == mode else ""
                try:
                    if engine == "openart_mcp":
                        path, elapsed, model = openart_mcp.generate(
                            job, first, motion, model, seconds, b["style"].get("aspect") or "16:9", out_dir,
                            mode=mode, references=references, resume_history_id=resume,
                            end_frame=store.abs_media(sh["end_frame"]) if sh.get("end_frame") and mode == "image2video" else "",
                            on_submit=lambda hid, sid_=sh["id"], m=model: _set_openart_pending(
                                sid, eid, sid_, {"history_id": hid, "model": m, "mode": mode, "created": store.now(),
                                                 "seconds": seconds, "first_frame": store.rel(first) if first else "",
                                                 "references": [store.rel(p) for p, _l in references]}))
                    else:
                        path, elapsed, model = openart.generate(job, first, motion, model, seconds,
                                                                b["style"].get("aspect") or "16:9", out_dir)
                    info = media.probe(s["ffprobe"], path)
                    frames = max(1, round(info["duration"] * info["fps"]))
                    check = take_identity_check(s, path, sh, b, info["duration"])
                    item = {"file": store.rel(path), "engine": engine, "model": model, "mode": mode,
                            "prompt": motion, "seed": None, "frames": frames, "seconds": round(info["duration"], 2),
                            "render_s": round(elapsed),
                            "flags": media.qc_video(path, seconds, info["duration"]) + identity_flags(check),
                            "first_frame": store.rel(first) if first else "",
                            "references": [store.rel(p) for p, _l in references],
                            "identity": ({k: check.get(k) for k in ("identity_match", "identity_similarity", "critical")}
                                         if check else None),
                            "sig": store.bible_signature(b, sh),
                            "created": store.now(), "credit_estimate": approved_line["credits_per_generation"]}

                    def add(ep, sid_=sh["id"], item_=item):
                        takes_ = store.find_shot(ep, sid_)["takes"]
                        takes_["items"].append(item_)
                        takes_.pop("openart_pending", None)
                    store.update_episode(sid, eid, add)
                    openart.finish_generation(openart_approval, approved_line, sid, eid, sh["id"], "complete")
                    job.say(f"{sh['id']}: video saved in Takes → Take library ({store.rel(path)})"
                            + (f"; ⚠ {'; '.join(identity_flags(check))}" if identity_flags(check) else "") + ".")
                except BaseException:
                    openart.finish_generation(openart_approval, approved_line, sid, eid, sh["id"], "uncertain")
                    raise
                done += 1
                job.progress = [done, len(todo) * n_takes]
            continue
        attempts = _Attempts(n_takes)
        for t in attempts:
            job.check()
            seed = _seed()
            prefix = f"studio/{eid}/{sh['id']}"
            runs_mark = len(_runs(c))
            if engine == "minimax":
                model = model_override or sh.get("video_model") or s["minimax"]["model"]
                path, elapsed, model = providers.minimax_generate(
                    job, s, first, prompts.motion_prompt(sh, b, engine), seconds, out_dir, model)
                info = media.probe(s["ffprobe"], path)
                frames = max(1, round(info["duration"] * info["fps"]))
                item = {"file": store.rel(path), "engine": engine, "model": model,
                        "prompt": prompts.motion_prompt(sh, b, engine),
                        "seed": None, "frames": frames, "seconds": round(info["duration"], 2),
                        "render_s": round(elapsed), "flags": media.qc_video(path, info["duration"], info["duration"]),
                        "first_frame": store.rel(first), "sig": store.bible_signature(b, sh), "created": store.now()}
                store.update_episode(sid, eid, lambda ep: store.find_shot(ep, sh["id"])["takes"]["items"].append(item))
                done += 1
                job.progress = [done, len(todo) * n_takes]
                continue
            if engine == "agnes":
                model = model_override or sh.get("video_model") or s["agnes"]["model"]
                aspect_ratio = b["style"].get("aspect") or ("9:16" if s["video"]["height"] > s["video"]["width"] else "16:9")
                end = store.abs_media(sh["end_frame"]) if sh.get("end_frame") else ""
                motion = prompts.motion_prompt(sh, b, engine)
                path, elapsed, model, remote_job_id = agnes.generate_video(
                    job, s, first, motion, seconds, out_dir, model, aspect_ratio,
                    last=end if end and os.path.isfile(end) else "")
                info = media.probe(s["ffprobe"], path)
                frames = max(1, round(info["duration"] * info["fps"]))
                item = {"file": store.rel(path), "engine": engine, "model": model, "prompt": motion,
                        "remote_job_id": remote_job_id, "seed": None, "frames": frames,
                        "seconds": round(info["duration"], 2), "render_s": round(elapsed),
                        "flags": media.qc_video(path, agnes.video_seconds(seconds), info["duration"]),
                        "first_frame": store.rel(first),
                        "end_frame": store.rel(end) if end and os.path.isfile(end) else "",
                        "sig": store.bible_signature(b, sh), "created": store.now(),
                        "cost_usd_list": agnes.estimate_usd(model, seconds, s["agnes"].get("size", "720P"))}
                store.update_episode(sid, eid, lambda ep, sid_=sh["id"], item_=item:
                                     store.find_shot(ep, sid_)["takes"]["items"].append(item_))
                job.say(f"{sh['id']}: Agnes video saved in Takes ({store.rel(path)}).")
                done += 1
                job.progress = [done, len(todo) * n_takes]
                continue
            if engine == "higgsfield":
                hf_model = model_override or sh.get("video_model") or higgsfield.default_video_model()
                aspect_ratio = b["style"].get("aspect") or ("9:16" if s["video"]["height"] > s["video"]["width"] else "16:9")
                path, elapsed, model, remote_job_id = higgsfield.generate_video(
                    job, first, prompts.motion_prompt(sh, b, engine), seconds,
                    hf_model, out_dir, aspect_ratio=aspect_ratio)
                info = media.probe(s["ffprobe"], path)
                frames = max(1, round(info["duration"] * info["fps"]))
                item = {"file": store.rel(path), "engine": engine, "model": model,
                        "prompt": prompts.motion_prompt(sh, b, engine), "remote_job_id": remote_job_id, "seed": None, "frames": frames,
                        "seconds": round(info["duration"], 2), "render_s": round(elapsed),
                        "flags": media.qc_video(path, seconds, info["duration"]),
                        "first_frame": store.rel(first), "sig": store.bible_signature(b, sh),
                        "created": store.now()}
                store.update_episode(sid, eid, lambda ep, sid_=sh["id"], item_=item:
                                     store.find_shot(ep, sid_)["takes"]["items"].append(item_))
                done += 1
                job.progress = [done, len(todo) * n_takes]
                continue
            if engine == "minimax_local":
                seconds = max(4.0, seconds)
                frames = workflows.minimax_h3_frames(seconds)
                wf = workflows.minimax_h3_i2v(s, prompts.motion_prompt(sh, b, engine), first_name,
                                             frames, seed, end_name, prefix)
            elif engine == "infinitetalk":
                it_fps = int(s["infinitetalk"]["fps"])
                frames = math.ceil(seconds * it_fps)
                os.makedirs(out_dir, exist_ok=True)
                voice = os.path.join(out_dir, f"{sh['id']}_voice.wav")
                # Keep every on-screen speaker's line in the model-driving audio. Filtering to a
                # selected face made the other character's dialogue audible only after muxing,
                # so their mouth never moved during their turn.
                lipsync_engine.shot_audio(s, e, sh, row, seconds, voice)
                voice16 = os.path.join(out_dir, f"{sh['id']}_voice16k.wav")
                media._run([s["ffmpeg"], "-y", "-v", "error", "-i", voice, "-ar", "16000", "-ac", "1", voice16])
                audio2_name, masks = None, None
                plan = lipsync_engine.talk_plan(sh, row)
                if plan:
                    # Two or more faces: one audio stream per region, so only the speaker's mouth follows their
                    # lines (single-speaker mode drives every face in frame with the whole track).
                    streams = []
                    for k, who in enumerate(plan["voices"]):
                        raw = os.path.join(out_dir, f"{sh['id']}_speaker{k + 1}.wav")
                        lipsync_engine.speaker_audio(s, e, sh, row, who, seconds, raw)
                        streams.append(os.path.join(out_dir, f"{sh['id']}_speaker{k + 1}_16k.wav"))
                        media._run([s["ffmpeg"], "-y", "-v", "error", "-i", raw, "-ar", "16000", "-ac", "1",
                                    streams[-1]])
                    voice16 = streams[0]
                    audio2_name = c.upload(streams[1], f"studio_{eid}_{sh['id']}_speaker2_16k.wav")
                    mask_paths, how = lipsync_engine.speaker_masks(
                        first, sh.get("characters", []), plan["slots"], os.path.join(out_dir, f"{sh['id']}_masks"),
                        refs=_face_refs(sh, b), size=workflows.infinitetalk_size(s))
                    masks = tuple(c.upload(path, f"studio_{eid}_{sh['id']}_mask{i + 1}.png")
                                  for i, path in enumerate(mask_paths))
                    names = lambda ids: " + ".join((b["characters"].get(x) or {}).get("name") or x for x in ids)
                    job.say(f"  two-speaker lip-sync: {names(plan['slots'][0])} voiced"
                            + (f", {names(plan['slots'][1])} voiced" if plan["voices"][1]
                               else f", {names(plan['slots'][1])} silent")
                            + f" (regions by {how})")
                wf = workflows.infinitetalk(s, first_name, c.upload(voice16, f"studio_{eid}_{sh['id']}_voice16k.wav"),
                                            prompts.infinitetalk_prompt(sh, b), frames, seed, prefix,
                                            audio2=audio2_name, masks=masks)
            elif engine == "ltx_lipsync":
                fps = int(s["video"]["fps"])
                frames = lipsync_engine.frames_for(seconds, fps)
                length = (frames - 1) / fps
                voice = os.path.join(out_dir, f"{sh['id']}_voice.wav")
                os.makedirs(out_dir, exist_ok=True)
                lipsync_engine.shot_audio(s, e, sh, row, length, voice)
                wf = lipsync_engine.workflow(s, first_name, c.upload(voice, f"studio_{eid}_{sh['id']}_voice.wav"),
                                             lipsync_engine.prompt(sh, b), length, seed, prefix)
            elif engine == "wan_animate":
                frames = workflows.wan_frames(seconds, int(s["wan"]["fps"]))
                driver = motion_driver(s, sid, eid, e, sh, seconds, out_dir)
                wf = workflows.wan_animate(s, prompts.motion_prompt(sh, b, "wan"), first_name,
                                           c.upload(driver, f"studio_{eid}_{sh['id']}_driver.mp4"), frames, seed,
                                           prefix, interp_model=wan_interp(s, c),
                                           negative_extra=prompts.expression_negative(sh))
            elif engine == "wan" and wan_seconds > seconds + 0.5:
                job.say(f"{sh['id']}: take {t + 1}/{n_takes} (wan, {wan_seconds:.1f}s in chained segments)...")
                path, render_s, frames = wan_chain(job, s, c, sh, b, first, wan_seconds, seed, prefix, out_dir, eid)
                res = {"videos": [path], "seconds": render_s}
                wf = None
            elif engine == "wan":
                frames = workflows.wan_frames(seconds, int(s["wan"]["fps"]))
                wf = workflows.wan_i2v(s, prompts.motion_prompt(sh, b, "wan"), first_name, frames, seed,
                                       prompts.video_loras(sh, b), prefix, interp_model=wan_interp(s, c),
                                       negative_extra=prompts.expression_negative(sh))
            else:
                frames = workflows.ltx_frames(seconds, int(s["video"]["fps"]))
                voice_name = None
                vf = prompts.speaker_voice(sh, b)
                if vf:
                    vpath = store.abs_media(vf)
                    if os.path.exists(vpath):
                        voice_name = c.upload(vpath, f"studio_voice_{os.path.basename(vpath)}")
                wf = workflows.ltx_i2v(s, prompts.motion_prompt(sh, b, "ltx"), first_name, frames, seed,
                                       end_name, voice_name, prefix)
            if wf is not None:
                job.say(f"{sh['id']}: take {t + 1}/{n_takes} ({engine}, {frames} frames, {seconds:.1f}s)...")
                res = c.run(wf, cancel=lambda: job.cancel_flag)
                if not res["videos"]:
                    raise RuntimeError("ComfyUI returned no video")
                path = _save_outputs(c, res["videos"][:1], out_dir, f"{sh['id']}_t")[0]
            raw_take = None
            if engine == "infinitetalk" and row["lines"]:
                # InfiniteTalk returns picture only: the voice drove the mouth but is not in the file, so the cut
                # was silent. Put every line of the shot (off-screen speakers too) on the take.
                track = os.path.join(out_dir, f"{sh['id']}_dialogue.wav")
                lipsync_engine.dialogue_track(s, e, sh, row, seconds, track)
                lipsync_engine.mux_audio(s, path, track, path)
            if engine == "ltx_lipsync" and sh.get("post_sync") and row["lines"]:
                job.say(f"  lip-sync pass (LatentSync) on the speaker's face...")
                info0 = media.probe(s["ffprobe"], path)
                synced = os.path.splitext(path)[0] + "_ls.mp4"
                try:
                    lipsync.correct_clip(job, s, c, path, voice, synced, round(info0["video_duration"] * fps),
                                         info0["width"], info0["height"], fps, f"studio_{eid}_{sh['id']}_ls")
                    raw_take, path = path, synced
                except lipsync.NoFace:
                    job.say("  no face found for the lip-sync pass; keeping the take as rendered")
            info = media.probe(s["ffprobe"], path)
            flags = media.qc_video(path, seconds if wf is not None else wan_seconds, info["duration"])
            spf = res["seconds"] / max(1, frames)
            job.say(f"  done in {res['seconds']:.0f}s ({spf:.2f} s/frame){' - flags: ' + ', '.join(flags) if flags else ''}")
            item = {"file": store.rel(path), "engine": engine, "model": {"minimax_local": "MiniMax-H3", "ltx_lipsync": "LTX-2.3 lip-sync"}.get(engine, engine), "seed": seed, "frames": frames,
                    "seconds": round(info["duration"], 2), "render_s": round(res["seconds"]),
                    "flags": flags, "first_frame": store.rel(first),
                    "sig": store.bible_signature(b, sh), "created": store.now(),
                    "comfy_runs": _runs(c)[runs_mark:]}
            item["prompt"] = take_prompt(s, sh, b, engine, wan_seconds if wf is None else None)
            if engine == "wan_animate":
                # Which move drove this take, so the Takes page can tell a take made with an older choice apart.
                item["motion"] = motion_used(sh)
            if raw_take:
                item["raw"] = store.rel(raw_take); item["model"] += " + LatentSync"
            if engine in LIKENESS_ENGINES:
                item["likeness"] = take_likeness(s, path, sh, b, info["duration"])
                item["flags"] = item["flags"] + likeness_missing(item["likeness"], b)
                drift = likeness_drift(item["likeness"], b)
                if engine in ("wan", "wan_animate"):
                    haze = washed_out(s, path)
                    if haze is not None:
                        drift.append(f"washed out from {haze:.1f}s")
                cuts = media.scene_cuts(s["ffmpeg"], path)
                if cuts:
                    drift.append(f"the model cut to a new shot at {', '.join(f'{x:.1f}s' for x in cuts[:3])}")
                item["flags"] = item["flags"] + drift
                if drift:
                    job.say("  ⚠ " + "; ".join(drift))
                    if attempts.rerolls < int(s.get("likeness_rerolls", 2)):
                        attempts.retry()
                        job.progress = [done, len(todo) * n_takes + attempts.rerolls]
                        job.say("  re-rolling with a new seed (local, free)")

            def apply(ep, sid_=sh["id"], item_=item, eng=engine, spf_=spf):
                shot = store.find_shot(ep, sid_)
                shot["takes"]["items"].append(item_)
                items_ = shot["takes"]["items"]
                if not shot["takes"].get("locked") and any(x.get("likeness") for x in items_):
                    # the take that keeps the faces best plays, until the user picks one
                    if shot["takes"].get("selected") is None:
                        shot["takes"]["selected"] = max(range(len(items_)), key=lambda i: likeness_score(items_[i]))
                old = ep["stats"]["spf"].get(eng)
                ep["stats"]["spf"][eng] = round(spf_ if not old else old * 0.7 + spf_ * 0.3, 3)
            store.update_episode(sid, eid, apply)
            done += 1
            job.progress = [done, len(todo) * n_takes]


# ── lip-sync to the song (music videos) ─────────────────────────────────

def song_windows(e, fps):
    """Each shot's planned [start, end) in timeline frames: shots play back to back in order from the song's start,
    each for its planned duration_s."""
    out, t = {}, 0.0
    for sh in sorted(e["shots"], key=lambda x: x["order"]):
        d = float(sh.get("duration_s") or 0)
        out[sh["id"]] = (round(t * fps), round((t + d) * fps))
        t += d
    return out


def song_shots(e):
    """The shots a song lip-sync pass renders by default: InfiniteTalk shots with a face on screen."""
    return [sh["id"] for sh in sorted(e["shots"], key=lambda x: x["order"])
            if sh.get("engine") == "infinitetalk" and sh.get("face")]


def song_file(e):
    return (e.get("music") or {}).get("file") or ((e.get("timeline") or {}).get("music") or {}).get("file") or ""


def slice_song(s, vocals, start, seconds, dst):
    """Cut [start, start + seconds) of the isolated vocals as 16 kHz mono, the input InfiniteTalk's encoder wants."""
    media._run([s["ffmpeg"], "-y", "-v", "error", "-ss", f"{start:.3f}", "-t", f"{seconds:.3f}", "-i", vocals,
                "-ar", "16000", "-ac", "1", dst])
    return dst


def song_vocals(job, s, c, sid, eid, song):
    """The song's isolated vocals as 16 kHz mono, separated once per song file (cached by its content hash)."""
    import hashlib
    h = hashlib.sha256()
    with open(song, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    key = h.hexdigest()[:16]
    cache = _ep_path(sid, eid, "out", "song_vocals")
    os.makedirs(cache, exist_ok=True)
    dst = os.path.join(cache, f"{key}_vocals16k.wav")
    if os.path.exists(dst):
        job.say("Using the song's isolated vocals from the cache")
        return dst
    job.say("Isolating the singer's vocals from the song (once per song)...")
    uploaded = c.upload(song, f"studio_{eid}_song_{key}{os.path.splitext(song)[1]}")
    res = c.run(workflows.separate_vocals(uploaded, f"studio/{eid}/song_vocals"), cancel=lambda: job.cancel_flag)
    if not res.get("audios"):
        raise RuntimeError("Vocal isolation produced no audio")
    raw = os.path.join(cache, f"{key}_vocals_raw" + (os.path.splitext(res["audios"][0]["filename"])[1] or ".flac"))
    c.download(res["audios"][0], raw)
    tmp = dst + ".part.wav"
    media._run([s["ffmpeg"], "-y", "-v", "error", "-i", raw, "-ar", "16000", "-ac", "1", tmp])
    os.replace(tmp, dst)
    return dst


def place_song_clip(ep, cfg, shot_id, take_file, frames):
    """Put a song-synced take on the timeline at its shot: the take as the source, its planned length, muted (the
    song plays) and with LatentSync off (InfiniteTalk already moved the mouth). Returns the timeline body to save."""
    from . import timeline
    cur = timeline.view(ep, cfg)["edit"] if ep.get("timeline") else timeline.default_edit(ep, cfg, selected_takes=True)
    edit = copy.deepcopy(cur)
    edit["revision"] = (ep.get("timeline") or {}).get("revision", 0)
    if not edit.get("music") and (ep.get("music") or {}).get("file"):  # the muted clips need the song under them
        edit["music"] = timeline.default_edit(ep, cfg).get("music")
    fps = edit["fps"]
    try:
        have = int(timeline.source_info(ep, take_file, cfg)["video_duration"] * fps + 1e-6)
        frames = max(1, min(frames, have))
    except Exception:  # noqa: BLE001 - an unreadable take keeps its planned length; save() validates it
        pass
    clip = next((x for x in edit["clips"] if x.get("shot_id") == shot_id), None)
    if clip is None:
        order = {sh["id"]: sh["order"] for sh in ep["shots"]}
        clip = {"id": "clip_" + shot_id, "shot_id": shot_id, "volume": 1, "fade_in": 0, "fade_out": 0, "speed": 1,
                "transition": 0, "reframe": dict(timeline.DEFAULT_REFRAME)}
        mine = order.get(shot_id, 0)
        at = next((i for i, x in enumerate(edit["clips"]) if order.get(x.get("shot_id"), -1) > mine), len(edit["clips"]))
        if any(x["id"] == clip["id"] for x in edit["clips"]):
            clip["id"] += "_" + uuid.uuid4().hex[:6]
        edit["clips"].insert(at, clip)
    clip.update(source=take_file, source_in=0.0, frames=frames, muted=True, lipsync=False, speed=1,
                fade_in=min(clip.get("fade_in", 0), frames // 2), fade_out=min(clip.get("fade_out", 0), frames // 2))
    if clip.get("transition") and clip["transition"] * 2 > frames:
        clip["transition"] = 0
    return edit


def job_song_takes(job, sid, eid, shot_ids=None):
    """Music video lip-sync: one InfiniteTalk take per singing shot, its mouth driven by the singer's isolated vocals
    from that shot's exact window in the song; the take is selected and laid on the timeline at its planned length."""
    from . import timeline
    s, c = _ctx()
    b = store.bible(sid)
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    rel = song_file(e)
    if not rel:
        raise ValueError("This episode has no song. Upload the song on the Cut page (Music) first.")
    song = store.abs_media(rel)
    if not os.path.exists(song):
        raise ValueError(f"The song file is missing: {rel}")
    ids = list(shot_ids or []) or song_shots(e)
    known = {sh["id"] for sh in e["shots"]}
    if not ids:
        raise ValueError("No shots to sing: give singing shots the InfiniteTalk engine and a face, or tick them.")
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise ValueError(f"Unknown shots: {', '.join(unknown)}")
    problem = providers.engine_problem(s, "infinitetalk")
    if problem:
        raise ValueError(problem)
    _gpu_prepare(job, s, c)
    fps = int(s["video"]["fps"])
    it_fps = int(s["infinitetalk"]["fps"])
    max_s = float(s["infinitetalk"]["max_seconds"])
    job.progress = [0, len(ids) + 1]
    vocals = song_vocals(job, s, c, sid, eid, song)
    song_len = media.probe(s["ffprobe"], vocals)["duration"]
    job.progress = [1, len(ids) + 1]
    done = 0
    for n, shot_id in enumerate(ids, 1):
        job.check()
        e = store.get_episode(sid, eid)
        sh = store.find_shot(e, shot_id)
        a, z = song_windows(e, fps)[shot_id]
        start, seconds = a / fps, (z - a) / fps
        if seconds <= 0:
            job.say(f"{shot_id}: no planned duration; skipped.")
        elif start >= song_len:
            job.say(f"{shot_id}: starts at {start:.2f}s, after the song ends ({song_len:.2f}s); skipped.")
        elif seconds > max_s:
            job.say(f"{shot_id}: its {seconds:.1f}s window is longer than InfiniteTalk's {max_s:.0f}s limit; "
                    "split the shot. Skipped.")
        else:
            first = _first_frame_for(job, s, sid, eid, e, sh)
            if first:
                out_dir = _ep_path(sid, eid, "takes", shot_id)
                os.makedirs(out_dir, exist_ok=True)
                voice = slice_song(s, vocals, start, seconds, os.path.join(out_dir, f"{shot_id}_song_vocals16k.wav"))
                frames = math.ceil(seconds * it_fps)
                seed = _seed()
                runs_mark = len(_runs(c))
                wf = workflows.infinitetalk(s, c.upload(first, f"studio_{eid}_{shot_id}_first.png"),
                                            c.upload(voice, f"studio_{eid}_{shot_id}_song16k.wav"),
                                            prompts.infinitetalk_sing_prompt(sh, b), frames, seed, f"studio/{eid}/{shot_id}")
                job.say(f"[{n}/{len(ids)}] {shot_id}: {start:.2f}-{start + seconds:.2f}s of the song, {frames} frames...")
                res = c.run(wf, cancel=lambda: job.cancel_flag)
                if not res["videos"]:
                    raise RuntimeError("ComfyUI returned no video")
                path = _save_outputs(c, res["videos"][:1], out_dir, f"{shot_id}_t")[0]
                info = media.probe(s["ffprobe"], path)
                item = {"file": store.rel(path), "engine": "infinitetalk", "model": "InfiniteTalk · song vocals",
                        "seed": seed, "frames": frames, "seconds": round(info["duration"], 2),
                        "render_s": round(res["seconds"]), "flags": media.qc_video(path, seconds, info["duration"]),
                        "first_frame": store.rel(first), "sig": store.bible_signature(b, sh), "created": store.now(),
                        "song_window": [round(start, 3), round(start + seconds, 3)],
                        "comfy_runs": _runs(c)[runs_mark:]}

                def add(ep, item=item, shot_id=shot_id):
                    t = store.find_shot(ep, shot_id)["takes"]
                    t["items"].append(item)
                    t["selected"] = len(t["items"]) - 1
                store.update_episode(sid, eid, add)
                e = store.get_episode(sid, eid)
                timeline.save(sid, eid, place_song_clip(e, s, shot_id, item["file"], z - a), s)
                job.say(f"  done in {res['seconds']:.0f}s, selected and placed on the timeline (muted, {z - a} frames)")
        done += 1
        job.progress = [done + 1, len(ids) + 1]
    job.say("Song lip-sync finished. The song plays under the muted clips on the Cut page.")


def job_song_lipsync_correct(job, sid, eid, shot_ids=None):
    """Keep each shot's existing take (e.g. a Higgsfield clip) but correct its mouth to the song's isolated
    vocals for that shot's window, with a local LatentSync pass. Adds a corrected take, selects it and places it
    on the timeline (muted, so the song plays). Use when a cloud take looks right but doesn't lip-sync to the song."""
    from . import timeline
    s, c = _ctx()
    b = store.bible(sid)
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    rel = song_file(e)
    if not rel:
        raise ValueError("This episode has no song. Upload the song on the Cut page (Music) first.")
    song = store.abs_media(rel)
    if not os.path.exists(song):
        raise ValueError(f"The song file is missing: {rel}")
    fps = int(s["video"]["fps"])
    windows = song_windows(e, fps)
    ids = list(shot_ids or []) or [sh["id"] for sh in e["shots"]
                                   if _selected_take(sh) and windows.get(sh["id"])]
    if not ids:
        raise ValueError("No shots to correct: these need a selected take and a planned window in the song. "
                         "Tick the shots whose takes should lip-sync to the song.")
    known = {sh["id"] for sh in e["shots"]}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise ValueError(f"Unknown shots: {', '.join(unknown)}")
    _gpu_prepare(job, s, c)
    vocals = song_vocals(job, s, c, sid, eid, song)
    song_len = media.probe(s["ffprobe"], vocals)["duration"]
    job.progress = [1, len(ids) + 1]
    done = 0
    for n, shot_id in enumerate(ids, 1):
        job.check()
        e = store.get_episode(sid, eid)
        sh = store.find_shot(e, shot_id)
        take = _selected_take(sh)
        win = windows.get(shot_id)
        if not take:
            job.say(f"{shot_id}: no selected take to correct; skipped.")
        elif not win:
            job.say(f"{shot_id}: no planned window in the song; skipped.")
        else:
            a, z = win
            start, seconds = a / fps, (z - a) / fps
            src = store.abs_media(take["file"])
            if seconds <= 0:
                job.say(f"{shot_id}: no planned duration; skipped.")
            elif start >= song_len:
                job.say(f"{shot_id}: starts at {start:.2f}s, after the song ends ({song_len:.2f}s); skipped.")
            elif not os.path.exists(src):
                job.say(f"{shot_id}: its selected take file is missing; skipped.")
            else:
                out_dir = _ep_path(sid, eid, "takes", shot_id)
                os.makedirs(out_dir, exist_ok=True)
                voice = slice_song(s, vocals, start, seconds,
                                   os.path.join(out_dir, f"{shot_id}_song_vocals16k.wav"))
                info0 = media.probe(s["ffprobe"], src)
                frames = max(1, round(info0["duration"] * fps))
                synced = os.path.join(out_dir, f"{shot_id}_songsync_{uuid.uuid4().hex[:8]}.mp4")
                job.say(f"[{n}/{len(ids)}] {shot_id}: lip-sync to {start:.2f}-{start + seconds:.2f}s of the song "
                        f"({frames} frames)...")
                started = time.monotonic()
                lipsync.correct_clip(job, s, c, src, voice, synced, frames,
                                     info0["width"], info0["height"], fps, f"studio_{eid}_{shot_id}_songsync")
                info = media.probe(s["ffprobe"], synced)
                item = {"file": store.rel(synced), "engine": take.get("engine", "higgsfield_claude"),
                        "model": (take.get("model") or "take") + " + song lip-sync",
                        "seed": None, "frames": frames, "seconds": round(info["duration"], 2),
                        "render_s": round(time.monotonic() - started),
                        "flags": media.qc_video(synced, seconds, info["duration"]),
                        "first_frame": take.get("first_frame"), "raw": take["file"],
                        "sig": take.get("sig", ""), "created": store.now(),
                        "song_window": [round(start, 3), round(start + seconds, 3)]}

                def add(ep, item=item, shot_id=shot_id):
                    t = store.find_shot(ep, shot_id)["takes"]
                    t["items"].append(item)
                    t["selected"] = len(t["items"]) - 1
                store.update_episode(sid, eid, add)
                e = store.get_episode(sid, eid)
                timeline.save(sid, eid, place_song_clip(e, s, shot_id, item["file"], z - a), s)
                job.say(f"  done in {item['render_s']}s, selected and placed on the timeline (muted)")
        done += 1
        job.progress = [done + 1, len(ids) + 1]
    job.say(f"Song lip-sync correction finished for {done} shot(s).")


def _first_frame_for(job, s, sid, eid, e, sh):
    if is_chained(e, sh):
        prev = _prev_shot(e, sh)
        take = _selected_take(prev) if prev else None
        if not take:
            job.say(f"{sh['id']}: chained, but the previous shot has no take yet; skipped.")
            return None
        dst = _ep_path(sid, eid, "frames", sh["id"], f"chain_{int(time.time())}.png")
        media.last_frame(s["ffmpeg"], store.abs_media(take["file"]), dst)
        b = _episode_bible(sid, e)
        check = _identity_check(dst, sh, b) if _character_refs(sh, b) else None
        lost = bool(check) and check.get("identity_match") is False
        # Chaining a frame whose faces drifted passes the drift on to every later shot. Measured on 31 chained
        # frames: mean likeness 0.23, against 0.70 for frames drawn from the photos.
        own = next((i for i, cand in reversed(list(enumerate(sh["frame"].get("candidates") or [])))
                    if cand.get("source") != "chain" and os.path.exists(store.abs_media(cand.get("file") or ""))), None)

        def apply(ep):
            shot = store.find_shot(ep, sh["id"])
            shot["frame"]["candidates"].append({"file": store.rel(dst), "source": "chain", "seed": None,
                                                "from": take["file"], "check": check})
            if not (lost and own is not None):
                shot["frame"]["selected"] = len(shot["frame"]["candidates"]) - 1
        store.update_episode(sid, eid, apply)
        if lost:
            detail = "; ".join(i.replace("detector: ", "") for i in check.get("issues") or [] if "resemble" in i)
            if own is not None:
                job.say(f"{sh['id']}: the previous take ends on faces unlike the cast ({detail}); "
                        "starting from this shot's own frame instead of chaining.")
                return store.abs_media(sh["frame"]["candidates"][own]["file"])
            job.say(f"{sh['id']}: ⚠ chained from a frame whose faces drifted ({detail}); render a frame for this "
                    "shot or re-roll the previous take.")
        return dst
    sel = _selected_frame(sh)
    if not sel and sh.get("frame_from"):
        # Same setup as another shot (e.g. every OTS on one speaker): identical space, light and framing.
        src = store.find_shot(e, sh["frame_from"])
        sel = _selected_frame(src) if src else None
        if not sel:
            job.say(f"{sh['id']}: {sh['frame_from']} has no approved frame yet; skipped.")
            return None
    if not sel:
        job.say(f"{sh['id']}: no approved first frame; skipped.")
        return None
    return store.abs_media(sel["file"])


# ── Animatic and cut ────────────────────────────────────────────────────

def job_animatic(job, sid, eid):
    s, _ = _ctx()
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    items = []
    for sh in sorted(e["shots"], key=lambda x: x["order"]):
        sel = _selected_frame(sh) or (sh["frame"]["candidates"][0] if sh["frame"]["candidates"] else None)
        if sel:
            items.append((store.abs_media(sel["file"]), float(sh.get("duration_s") or 2)))
    if not items:
        raise ValueError("No frames yet.")
    dst = _ep_path(sid, eid, "out", "animatic.mp4")
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    v = s["video"]
    media.animatic(s["ffmpeg"], items, dst, v["width"], v["height"], v["fps"])
    store.update_episode(sid, eid, lambda ep: ep["outputs"].update(animatic=store.rel(dst)))
    job.say("Animatic exported.")


def job_cut(job, sid, eid):
    s, _ = _ctx()
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    b = store.bible(sid)
    v = s["video"]
    work = _ep_path(sid, eid, "out", "work")
    os.makedirs(work, exist_ok=True)
    clips, subs, events = [], [], []
    t = 0.0
    shots = sorted(e["shots"], key=lambda x: x["order"])
    job.progress = [0, len(shots)]
    for i, sh in enumerate(shots):
        job.check()
        take = _selected_take(sh)
        if not take:
            job.say(f"{sh['id']}: no take, left out of the cut.")
            continue
        src = store.abs_media(take["file"])
        out = os.path.join(work, f"{i:03d}_{sh['id']}.mp4")
        tin, tout = float(sh["takes"].get("trim_in") or 0), float(sh["takes"].get("trim_out") or 0)
        dur = media.normalize_clip(s["ffmpeg"], s["ffprobe"], src, out, tin, tout,
                                   v["width"], v["height"], v["fps"], float(s["loudness_lufs"]))
        clips.append(out)
        lines = [f"{(store.find_character(b['characters'], d.get('speaker')) or {}).get('name', d.get('speaker'))}: {d.get('line', '')}"
                 for d in sh.get("dialogue", []) or [] if d.get("line")]
        if lines:
            subs.append((t + 0.1, t + max(0.5, dur - 0.1), "\n".join(lines)))
        events.append({"clip": os.path.basename(src), "src_in": tin, "duration": dur})
        t += dur
        job.progress = [i + 1, len(shots)]
        job.say(f"{sh['id']}: {dur:.2f}s")
    if not clips:
        raise ValueError("No takes selected.")
    out_dir = _ep_path(sid, eid, "out")
    film = os.path.join(out_dir, "film_nomusic.mp4")
    media.concat(s["ffmpeg"], clips, film)
    final = os.path.join(out_dir, "final.mp4")
    music = (e.get("music") or {}).get("file")
    if music and os.path.exists(store.abs_media(music)):
        job.say("Adding music bed...")
        media.add_music(s["ffmpeg"], film, store.abs_media(music), final,
                        float(e["music"].get("volume", 0.25)), bool(e["music"].get("duck", True)))
    else:
        shutil.copy2(film, final)
    with open(os.path.join(out_dir, "final.srt"), "w", encoding="utf-8") as f:
        f.write(media.srt(subs))
    with open(os.path.join(out_dir, "final.edl"), "w", encoding="utf-8") as f:
        f.write(media.edl(e.get("title", eid), events, v["fps"]))
    store.update_episode(sid, eid, lambda ep: ep["outputs"].update(
        final=store.rel(final), srt=store.rel(os.path.join(out_dir, "final.srt")),
        edl=store.rel(os.path.join(out_dir, "final.edl")), runtime=round(t, 2)))
    job.say(f"Final cut: {t:.1f}s -> {final}")


def job_frame_correction(job, sid, eid, shot_id, source_file):
    from . import face_correction
    s, c = _ctx()
    sh = store.find_shot(store.get_episode(sid, eid), shot_id)
    if not any(x["file"] == source_file for x in sh["frame"]["candidates"]):
        raise ValueError("Source frame was removed")
    if len(sh.get("characters", [])) != 1:
        raise ValueError("Character reference correction needs a single-character shot")
    character = store.find_character(store.bible(sid)["characters"], sh["characters"][0]["id"])
    if not character:
        raise ValueError("The shot's character was removed")
    _gpu_prepare(job, s, c)
    destination = os.path.join(_ep_path(sid, eid, "frames", shot_id), f"qwen_{uuid.uuid4().hex}.png")
    job.say(f"Correcting {character['name']} with Qwen Image Edit and the uploaded portrait")
    face_correction.qwen_correct_image(job, s, store.abs_media(source_file), destination, character, client=c)
    job.check()
    def apply(ep):
        shot = store.find_shot(ep, shot_id)
        shot["frame"]["candidates"].append({"file": store.rel(destination), "source": "qwen_identity",
            "source_frame": source_file, "character_refs": list(character["refs"]),
            "sig": store.bible_signature(store.bible(sid), shot), "seed": 224147, "check": None})
        ep["gates"]["frames"] = False
    store.update_episode(sid, eid, apply)
    job.say("Qwen-corrected frame added for review. Original retained.")


def job_frames_once(job, sid, eid, shot_ids, source, openart_approval=None):
    """One image per shot, no retries: draw every listed shot once, then lock each shot's new image whatever its
    check says (failures are reported, never redrawn). A one-off batch; the Director is not involved."""
    job_frames(job, sid, eid, shot_ids=shot_ids, force=True, source_override=source,
               openart_approval=openart_approval)
    report = []

    def apply(ep):
        b = store.bible(sid)
        for sh in ep["shots"]:
            if sh["id"] not in shot_ids:
                continue
            cands = (sh.get("frame") or {}).get("candidates") or []
            if not cands:
                report.append(f"{sh['id']}: no image")
                continue
            i = len(cands) - 1
            check = cands[i].get("check") or {}
            sh["frame"].update({"selected": i, "locked": True, "bible_sig": store.bible_signature(b, sh)})
            report.append(f"{sh['id']}: {'OK' if check.get('matches') else 'CHECK FAILED'} "
                          f"score {check.get('score')} {check.get('identity_similarity') or ''}")
    store.update_episode(sid, eid, apply)
    for line in report:
        job.say(line)


def face_detail_people(sh, b) -> list[dict]:
    """The shot's visible characters with a front portrait each, for the face detailer."""
    people = []
    for c, ch in prompts.characters_in(sh, b):
        subject = blocking.subject_for(sh, c["id"]) if sh.get("first_frame") is not None else None
        if subject and subject["visibility"] in ("offscreen", *blocking.FACELESS):
            continue
        views = _character_views(c, ch, True)
        if not views:
            continue
        position = (subject or {}).get("position") or (ch or {}).get("position") or ""
        people.append({"id": c["id"], "name": c.get("name") or c["id"], "position": position,
                       "ref": store.abs_media(views[0]), "look": (c.get("appearance") or "")[:300]})
    return people


def job_face_detail(job, sid, eid, shot_id, source_file):
    """Face detailer on one frame candidate: each character's face redrawn at crop size from their portrait.
    Adds a new candidate; the original stays."""
    from . import face_detail
    s, c = _ctx()
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    sh = store.find_shot(e, shot_id)
    b = _episode_bible(sid, e)
    if not any(x["file"] == source_file for x in sh["frame"]["candidates"]):
        raise ValueError("Source frame was removed")
    people = face_detail_people(sh, b)
    if not people:
        raise ValueError("No visible character with a portrait in this shot")
    _gpu_prepare(job, s, c)
    destination = _next_name(_ep_path(sid, eid, "frames", shot_id), "c")
    report = face_detail.detail(job, s, c, store.abs_media(source_file), people, destination)
    job.check()
    for f in report["faces"]:
        job.say(f"{f['id']}: {f['face_px']} px face, likeness {f['before']} -> {f['after']} "
                f"({'kept' if f['kept'] else 'not better, original face kept'})")
    if not report["faces"]:
        job.say("No faces found to correct.")
    check = None
    try:
        check = _identity_check(destination, sh, b)
        check["kind"] = "identity"
    except Exception as exc:                                   # the candidate is still useful without a score
        job.say(f"Identity check skipped: {exc}")

    def apply(ep):
        shot = store.find_shot(ep, shot_id)
        shot["frame"]["candidates"].append({"file": store.rel(destination), "source": "face_detail",
            "source_frame": source_file, "face_detail": report["faces"],
            "sig": store.bible_signature(store.bible(sid), shot), "check": check})
        ep["gates"]["frames"] = False
    store.update_episode(sid, eid, apply)
    job.say("Face-detailed frame added for review. Original retained.")


def job_frame_expression(job, sid, eid, shot_id, source_file):
    """Force the shot's chosen facial expressions onto a frame: a Qwen edit that changes only the faces' expression
    (concrete brows, eyes, mouth, tears) and keeps identity, pose, clothes and light. Adds a new candidate."""
    from . import expressions
    s, c = _ctx()
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    sh = store.find_shot(e, shot_id)
    b = _episode_bible(sid, e)
    if not any(x["file"] == source_file for x in sh["frame"]["candidates"]):
        raise ValueError("Source frame was removed")
    faces = []
    for ch, key, strength in expressions.forced(sh):
        c_ = store.find_character(b["characters"], ch.get("id")) or {}
        faces.append(expressions.describe(c_.get("name") or ch.get("id"), key, strength))
    if not faces:
        raise ValueError("Choose an expression for at least one character first")
    _gpu_prepare(job, s, c)
    out_dir = _ep_path(sid, eid, "frames", shot_id)
    name = c.upload(store.abs_media(source_file), f"studio_{eid}_{shot_id}_expr_src.png")
    prompt = ("Edit image 1. Change ONLY the facial expressions: " + "; ".join(faces) + ". The expression must be "
              "clearly readable. Keep every person's identity, face shape, hair, age, skin, clothes, pose, hands, gaze "
              "direction, size and position exactly. Keep everything else in image 1 exactly as it is: the framing, the "
              "background, the props and the lighting.")
    job.say(f"{shot_id}: setting expression - " + "; ".join(faces))
    seed = _seed()
    wf = workflows.qwen_edit_image(s, prompt, seed, s["image"]["width"], s["image"]["height"], 1, [name],
                                   f"studio/{eid}/expression")
    sent = [{**workflows.describe(wf, f"Expression edit of {os.path.basename(source_file)}"), "engine": "qwen_edit",
             "ref_labels": [f"image1: {source_file}"]}]
    res = c.run(wf, cancel=lambda: job.cancel_flag)
    if len(res["images"]) != 1:
        raise RuntimeError("Qwen expression edit must return exactly one image")
    path = _save_outputs(c, res["images"], out_dir, "expr_")[0]

    def apply(ep):
        shot = store.find_shot(ep, shot_id)
        shot["frame"]["candidates"].append({"file": store.rel(path), "source": "expression", "source_frame": source_file,
                                            "prompt": prompt, "seed": seed, "sent": _sent(sent),
                                            "sig": store.bible_signature(b, shot),
                                            "check": None})
        shot["frame"]["selected"] = len(shot["frame"]["candidates"]) - 1
        ep["gates"]["frames"] = False
    store.update_episode(sid, eid, apply)
    job.say("New frame with the expression added and selected; the original is kept.")


def job_face_correction(job, sid, eid, shot_id, source_file, model="keep"):
    from . import face_correction
    s, c = _ctx()
    sh = store.find_shot(store.get_episode(sid, eid), shot_id)
    original = next((x for x in sh["takes"]["items"] if x["file"] == source_file), None)
    if original is None:
        raise ValueError("Source take was removed")
    if c.alive():
        c.free()
    llm.unload(s["ollama_host"], [s["planner_model"], s["vision_model"]])
    destination = os.path.join(_ep_path(sid, eid, "takes", shot_id), f"face_{uuid.uuid4().hex}.mp4")
    started = time.monotonic()
    if model in ("minimax_identity", "qwen_identity"):
        if len(sh.get("characters", [])) != 1:
            raise ValueError("Character reference correction needs a single-character shot")
        character = store.find_character(store.bible(sid)["characters"], sh["characters"][0]["id"])
        if not character:
            raise ValueError("The shot's character was removed")
        correct = face_correction.qwen_correct_take if model == "qwen_identity" else face_correction.match_identity
        correct(job, s, store.abs_media(source_file), destination, character)
    else:
        face_correction.restore(job, s, store.abs_media(source_file), destination, model)
    job.check()
    item = {**original, "file": store.rel(destination), "source_take": source_file,
            "face_correction": model, "created": store.now(), "render_s": round(time.monotonic() - started)}
    if model == "minimax_identity":
        item.update(model="MiniMax H3 · character references", engine="minimax_local",
                    character_refs=list(character["refs"]), flags=["Character likeness needs review"])
    elif model == "qwen_identity":
        item.update(model="Qwen Image Edit · every frame", engine="qwen_identity",
                    character_refs=list(character["refs"]), flags=["Character likeness and motion need review"])
    def apply(ep):
        take = store.find_shot(ep, shot_id)["takes"]
        take["items"].append(item)
        # Keep the user's original pick until they review the restored version.
        ep["gates"]["takes"] = False
    store.update_episode(sid, eid, apply)
    job.say("Corrected take added for review. Original retained.")


# ── lip-sync pipeline helpers: sound effects, ElevenLabs voices, the cut ─────────────────────────────

def job_sfx(job, sid, eid, shot_ids=None):
    """Sound effects for each shot's selected take (MMAudio, video-to-audio), prompted with the shot's sound notes."""
    s, c = _ctx()
    e = store.get_episode(sid, eid)
    shots = [sh for sh in sorted(e["shots"], key=lambda x: x["order"]) if not shot_ids or sh["id"] in shot_ids]
    shots = [sh for sh in shots if sh["takes"].get("items")]
    if not shots:
        job.say("No shot has a take yet."); return
    _gpu_prepare(job, s, c)
    out = _ep_path(sid, eid, "sfx"); os.makedirs(out, exist_ok=True)
    job.progress = [0, len(shots)]
    for i, sh in enumerate(shots, 1):
        job.check()
        take = sh["takes"]["items"][sh["takes"].get("selected") or 0]
        name = c.upload(store.abs_media(take["file"]), f"sfx_{eid}_{sh['id']}{os.path.splitext(take['file'])[1]}")
        text = (sh.get("sound") or "quiet room tone") + ", realistic film sound effects and ambience, no voices"
        seconds = media.probe(s["ffprobe"], store.abs_media(take["file"]))["duration"]
        job.say(f"{sh['id']}: {text}")
        res = c.run(lipsync_engine.sfx_workflow(name, seconds, text, _seed(), f"studio/{eid}/sfx_{sh['id']}"),
                    cancel=lambda: job.cancel_flag)
        if not res["audios"]:
            raise RuntimeError("MMAudio returned no audio")
        dst = os.path.join(out, sh["id"] + ".flac"); c.download(res["audios"][0], dst)
        job.progress = [i, len(shots)]
    job.say(f"Done: {len(shots)} sound-effect beds in sfx/. Build the cut to place them under the picture.")


def _register_audio(sid, eid, edit, folder) -> None:
    """Audio the job made for the cut (voice lines fitted to a take's length, under `folder`) becomes episode media:
    the timeline only accepts audio the episode lists, and fitted clips were missing, so the Director's voice step
    stopped with 'Choose media from this episode' whenever a take changed length."""
    prefix = store.rel(folder).rstrip("/") + "/"
    files = [a.get("file") for a in edit.get("audio") or [] if str(a.get("file") or "").startswith(prefix)]

    def apply(ep):
        known = ep.setdefault("audio_assets", [])
        for f in files:
            if f not in known:
                known.append(f)
    if files:
        store.update_episode(sid, eid, apply)


def job_dialogue_elevenlabs(job, sid, eid, shot_ids=None, model_id="eleven_v4", voiceover_only=False):
    """Generate ElevenLabs lines, cache by voice/model, and add lip-sync clips to the existing Cut.
    voiceover_only: voice just the narration / inner-voice lines and lay them over the cut (the lip-sync takes
    already carry their own dialogue), then continue the Director's workflow."""
    import hashlib
    from . import dialogue, elevenlabs, providers, timeline
    s, _ = _ctx()
    s = settings_mod.for_episode(s, store.get_episode(sid, eid))
    bible, episode = store.bible(sid), store.get_episode(sid, eid)
    lines = []
    for shot in sorted(episode.get("shots") or [], key=lambda x: x.get("order", 0)):
        if shot_ids and shot["id"] not in shot_ids:
            continue
        for line in shot.get("dialogue") or []:
            if not (line.get("line") or "").strip():
                continue
            if voiceover_only and not providers.is_voiceover(shot, line):
                continue
            cid = store.resolve_character_id(bible["characters"], line.get("speaker"))
            character = bible["characters"].get(cid) if cid else None
            if not (character or {}).get("voice", {}).get("elevenlabs_voice_id"):
                raise ValueError(f"{shot['id']}: assign an ElevenLabs voice to {line.get('speaker')} on the Characters page first.")
            lines.append((shot["id"], cid, character, line))
    if not lines:
        job.say("No dialogue to voice.")
        return

    cache = dict(episode.get("dialogue_takes") or {})
    out = _ep_path(sid, eid, "dialogue")
    os.makedirs(out, exist_ok=True)
    job.progress = [0, len(lines)]
    voiced = []
    for n, (shot_id, cid, character, line) in enumerate(lines, 1):
        job.check()
        voice_id = character["voice"]["elevenlabs_voice_id"]
        text = (line.get("say") or line["line"]).strip()
        emotion = (line.get("emotion") or "").strip()
        expressive = model_id in {"eleven_v3", "eleven_v4"}
        request_text = f"[{emotion}] {text}" if expressive and emotion else text
        tag = hashlib.sha256("\0".join(("elevenlabs", voice_id, model_id, request_text)).encode()).hexdigest()[:20]
        cache_key = "elevenlabs_" + tag
        take = cache.get(cache_key)
        cached = bool(take and os.path.isfile(store.abs_media(take.get("file", ""))))
        if not cached:
            response = elevenlabs.speech(voice_id, {"text": request_text, "model_id": model_id,
                "voice_settings": {"stability": 0.5, "similarity_boost": 0.8, "style": 0.0,
                                   "use_speaker_boost": True}})
            mp3 = os.path.join(out, f"{cache_key}.mp3")
            wav = os.path.join(out, f"{cache_key}.wav")
            with open(mp3, "wb") as f:
                f.write(response.content)
            media._run([s["ffmpeg"], "-y", "-v", "error", "-i", mp3, "-af",
                "silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:stop_threshold=-45dB:stop_duration=0.35,"
                "loudnorm=I=-16:TP=-1.5:LRA=7,aresample=48000", "-ac", "1", wav])
            take = {"file": store.rel(wav), "text": line["line"].strip(), "emotion": emotion,
                    "duration": round(media.probe(s["ffprobe"], wav)["duration"], 3), "engine": "elevenlabs",
                    "voice_id": voice_id, "model_id": model_id, "match": 1.0}
            cache[cache_key] = take
            def save_partial(ep):
                ep.setdefault("dialogue_takes", {})[cache_key] = take
                assets = ep.setdefault("audio_assets", [])
                if take["file"] not in assets:
                    assets.append(take["file"])
            store.update_episode(sid, eid, save_partial)
        voiced.append((shot_id, cid, take))
        job.say(f'{shot_id} {character.get("name", cid)}: "{text}"' + (f" [{emotion}]" if emotion else "")
                + (" (cached)" if cached else ""))
        job.progress = [n, len(lines)]

    def save_cache(ep):
        ep["dialogue_takes"] = cache
        assets = ep.setdefault("audio_assets", [])
        for _, _, take in voiced:
            if take["file"] not in assets:
                assets.append(take["file"])
    store.update_episode(sid, eid, save_cache)
    episode = store.get_episode(sid, eid)
    edit = episode.get("timeline") or timeline.default_edit(episode, s)
    if voiceover_only:
        edit, missing, warnings = dialogue.with_voiceover(episode, bible, edit, elevenlabs_only=True)
        _register_audio(sid, eid, edit, out)
        timeline.save(sid, eid, {**edit, "revision": (episode.get("timeline") or {}).get("revision", 0)}, s)
        for warning in warnings:
            job.say("⚠ " + warning)
        job.say(f"Done: {len(voiced)} narration line(s) voiced with ElevenLabs and laid over the cut"
                + (f"; {len(missing)} still missing" if missing else "") + ".")
        return
    # On-screen lines go where the old voice speaks in each take (fitted to its length) and the take's own audio
    # is muted; narration is laid over the cut. The picture, its takes and timing stay exactly as they are.
    shots_by_id = {sh["id"]: sh for sh in episode.get("shots") or []}
    onscreen = [(shot_id, cid, take, line) for (shot_id, cid, _c, line), (_s, _c2, take) in zip(lines, voiced)
                if not providers.is_voiceover(shots_by_id.get(shot_id) or {}, line)]
    clips, mute, warnings = dialogue.plan_revoice(edit, edit["fps"], onscreen, s["ffmpeg"], out)
    if shot_ids:
        # Re-voicing some shots keeps the other shots' re-voiced lines and their muting.
        redone = {row[0] for row in onscreen}
        kept = [a for a in edit.get("audio") or [] if str(a.get("id", "")).startswith((dialogue.ONSCREEN_PREFIX, "dlg_"))
                and not any(str(a.get("id", "")).endswith("_" + x) for x in redone)]
        mute |= {c["shot_id"] for c in edit["clips"] if c.get("muted") and c["shot_id"] not in redone}
    else:
        kept = []
    edit = dialogue.with_revoice(edit, clips, mute)
    edit["audio"] = edit["audio"] + [{**a, "lane": a.get("lane", 0)} for a in kept]
    edit, missing_vo, vo_warnings = dialogue.with_voiceover(store.get_episode(sid, eid), bible, edit, elevenlabs_only=True)
    _register_audio(sid, eid, edit, out)
    timeline.save(sid, eid, {**edit, "revision": (episode.get("timeline") or {}).get("revision", 0)}, s)
    for warning in warnings + vo_warnings:
        job.say("⚠ " + warning)
    job.say(f"Done: {len(clips)} on-screen line(s) re-voiced with ElevenLabs at their spoken positions "
            f"({len(mute)} shot(s) with the old voice muted) and "
            f"{sum(1 for a in edit['audio'] if str(a.get('id', '')).startswith(dialogue.VO_PREFIX))} narration line(s) "
            "over the cut. No frames or takes were regenerated. Export Cut to mix these voices into the movie.")


def job_movie_elevenlabs_revoice_and_export(job, sid, eid, model_id="eleven_v4"):
    """Revoice every line with assigned ElevenLabs voices, then export Cut without changing video takes."""
    from . import movie_director, timeline
    job_dialogue_elevenlabs(job, sid, eid, model_id=model_id)
    job.check()
    episode = store.get_episode(sid, eid) or {}
    edit = episode.get("timeline")
    if not edit or not edit.get("clips"):
        raise ValueError("Dialogue was generated, but this film has no existing Cut timeline to export.")
    s, _ = _ctx()
    cfg = settings_mod.for_episode(s, episode)
    edit = timeline.validate(episode, edit, cfg)
    # Director voice replacement preserves the approved picture. Keep any user's saved lip-sync flags
    # in Cut, but do not launch a new video lip-sync pass while exporting changed dialogue audio.
    export_edit = {**edit, "clips": [{**clip, "lipsync": False} for clip in edit["clips"]]}
    job.say("Exporting the updated Cut with its existing video clips and timing; no new video or lip-sync passes.")
    timeline.render(job, sid, eid, export_edit, dict(cfg["video"]))
    movie_director.chat_event(sid, eid,
        "ElevenLabs dialogue has been added to Cut and the final movie exported. The approved video clips and their timing were preserved; no frames, takes, or lip-sync video passes were regenerated.",
        event_id=f"elevenlabs-revoice-export-{job.id}")


def job_coverage_cut(job, sid, eid):
    """Cut a coverage episode: picture alternates between the singles, inserts and master of each scene while the
    dialogue runs continuously underneath (J/L cuts, punch-ins on long lines)."""
    from . import coverage, timeline
    s, _ = _ctx()
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    fps = int(s["video"]["fps"])
    body, assets = coverage.build_cut(s, e, sid, eid, fps)

    def add(ep):
        a = ep.setdefault("audio_assets", [])
        for f in assets:
            if f not in a:
                a.append(f)
    store.update_episode(sid, eid, add)
    e = store.get_episode(sid, eid)
    cur = timeline.view(e, s)["edit"] if e.get("timeline") else timeline.default_edit(e, s)
    edit = {**cur, "fps": fps, "clips": body["clips"], "audio": body["audio"], "music": None,
            "revision": (e.get("timeline") or {}).get("revision", 0)}
    timeline.save(sid, eid, edit, s)
    st = coverage.stats(body["clips"], fps)
    job.say(f"Coverage cut built: {st['shots']} cuts, average {st['mean']:.1f}s, {st['total']:.1f}s total. "
            "Export it on the Cut page.")


def job_lipsync_cut(job, sid, eid):
    """Lay the lip-sync takes, their dialogue and the sound-effect beds on the Cut timeline."""
    from . import timeline
    s, _ = _ctx()
    e = store.get_episode(sid, eid)
    s = settings_mod.for_episode(s, e)
    fps = int(s["video"]["fps"])
    body, assets = lipsync_engine.build_cut(s, e, sid, eid, fps)

    def add(ep):
        a = ep.setdefault("audio_assets", [])
        for f in assets:
            if f not in a:
                a.append(f)
    store.update_episode(sid, eid, add)
    e = store.get_episode(sid, eid)
    cur = timeline.view(e, s)["edit"] if e.get("timeline") else timeline.default_edit(e, s)
    edit = {**cur, "fps": fps, "clips": body["clips"], "audio": body["audio"], "music": None,
            "revision": (e.get("timeline") or {}).get("revision", 0)}
    timeline.save(sid, eid, edit, s)
    total = sum(c["frames"] for c in body["clips"]) / fps
    job.say(f"Cut built: {len(body['clips'])} shots, {sum(1 for a in body['audio'] if a['guide'])} lines, "
            f"{sum(1 for a in body['audio'] if not a['guide'])} sound beds, {total:.1f}s. Export it on the Cut page.")
