"""Beat film: the local production flow that gets the story right.

A scene is a list of BEATS. A beat is a moment you could photograph: who is in frame, where, who looks at whom, how
they feel. Each beat becomes a checked keyframe before any video is made:

  plan (LLM)  ->  empty set plate  ->  keyframe per beat  ->  video between keyframes  ->  cut + sound
                  Z-Image              Qwen 2511 edits,       Wan 2.2 first-last-frame
                                       local vision checks    (or a short i2v hold, trimmed by the checks)

Why: a video model given one picture and a sentence improvises (people look at the camera, entrances happen from
the wrong side). Here the story lives in the keyframes, each keyframe is edited from the one before it (same room,
clothes and faces), every keyframe must pass yes/no checks from a local vision model ("is she looking at him?"), and
the video model only has to move from one approved picture to the next.

Episode data lives in episode["film"] (see `normalize`). Engines are module-level functions so tests can replace them.
"""
from __future__ import annotations

import base64
import copy
import json
import math
import os
import re
import shutil
import subprocess
import time

import requests

from . import image_prompting, llm, settings as settings_mod, staging, store, workflows
from .comfy import Comfy

FPS_OUT = 32                        # Wan 16 fps doubled by RIFE
WAN_FPS = 16
MAX_CLIP_S = 5.0                    # Wan 2.2: 81 frames
MIN_CLIP_S = 0.4
CANDIDATES = 4
ROUNDS = 3                          # keyframe attempts before a beat is reported as failing
FRAMINGS = ["wide", "full", "medium", "medium close-up", "close-up"]


# ── settings ───────────────────────────────────────────────────────────

def cfg(s: dict) -> dict:
    """Beat-film settings with defaults (settings.json "film" overrides any of them).
    checker: the model that judges pictures. "" = the planner's model when that is a cloud/CLI model (Codex on this
    PC: 12/12 on a gaze test where the local model got 10/12), else the local vision_model through Ollama."""
    # rounds 1: a batch that fails stops drawing at once and goes to the Director (no blind retries)
    return {"vision_model": "qwen3.6:27b", "checker": "", "candidates": CANDIDATES, "rounds": 1, "director_attempts": 2,
            "image_engine": "agnes", "agnes_model": "", **(s.get("film") or {})}


# The picture models a project can choose on its Style & props page (style["film_images"]).
FILM_IMAGE_CHOICES = {
    "agnes:agnes-image-2.5-flash": "Agnes Image 2.5 Flash (cloud, free on the trial)",
    "agnes:agnes-image-2.1-flash": "Agnes Image 2.1 Flash (cloud, free on the trial)",
    "agnes:agnes-image-2.0-flash": "Agnes Image 2.0 Flash (cloud, free on the trial)",
    "local": "This PC: Z-Image for sets, Qwen Image Edit 2511 for beats",
}
LOCAL_IMAGE_MODELS = {"zimage", "flux_lora", "flux2_klein", "qwen_refs", "qwen_2511"}
DEFAULT_FILM_IMAGES = "agnes:agnes-image-2.5-flash"
FILM_VIDEO_CHOICES = {
    "ltx": "LTX-2.3 on this PC: natural acting, lips follow the spoken lines, sound (default)",
    "infinitetalk": "InfiniteTalk on this PC: timed dialogue with up to two on-screen speakers",
    "wan": "Wan 2.2 on this PC: silent, voices laid over the picture",
    "wan_fun_control": "Wan Fun Control on this PC: 3D camera depth, silent",
    "vivix": "Vivix W1 on OpenArt: cloud, 720p, silent; 25 credits per clip (stops at the credit budget)",
}
CREDIT_BUDGET = 400          # credits one film job may spend on Vivix before it stops and asks
DEFAULT_FILM_VIDEO = "ltx"


def with_project_images(s: dict, style: dict) -> dict:
    """Settings for one project: its chosen picture model (style film_images) decides the image engine."""
    choice = (style or {}).get("film_images") or DEFAULT_FILM_IMAGES
    engine, _, model = choice.partition(":")
    video = (style or {}).get("film_video") or DEFAULT_FILM_VIDEO
    return {**s, "film": {**(s.get("film") or {}), "image_engine": engine, "agnes_model": model,
                          "video_engine": video, "image_source": choice}}


def with_beat_image_model(s: dict, beat: dict) -> dict:
    """Override only this beat's keyframe generator; project defaults still drive every other image and the Director."""
    choice = beat.get("image_model") or ""
    if not choice or choice not in FILM_IMAGE_CHOICES:
        return s
    engine, _, model = choice.partition(":")
    return {**s, "film": {**(s.get("film") or {}), "image_engine": engine, "agnes_model": model}}


def valid_image_model(choice: str, s: dict | None = None) -> bool:
    if not choice or choice in FILM_IMAGE_CHOICES or choice in LOCAL_IMAGE_MODELS:
        return True
    s = s or settings_mod.load()
    try:
        from . import cloud, openart_images
        if choice.startswith((openart_images.CLI_PREFIX, openart_images.MCP_PREFIX)):
            openart_images.validate_source(choice)
            return True
        if choice.startswith("img:"):
            cloud.resolve_image(s, choice)
            return True
    except Exception:
        return False
    return False


def image_engine(s: dict) -> str:
    """"agnes" (Agnes AI Flash images: free on the trial, reference pictures in) when a key is saved, else "local"
    (Z-Image for sets, Qwen 2511 for edits)."""
    if cfg(s)["image_engine"] == "agnes":
        from . import agnes
        try:
            if agnes.status(s).get("ready"):
                return "agnes"
        except Exception:
            pass
    return "local"


def _fit(raw: bytes, size, dest: str) -> str:
    """Save provider image bytes as PNG at exactly `size` (centre crop to the aspect, then resize)."""
    import io
    from PIL import Image
    im = Image.open(io.BytesIO(raw)).convert("RGB")
    w, h = size
    scale = max(w / im.width, h / im.height)
    im = im.resize((max(w, round(im.width * scale)), max(h, round(im.height * scale))), Image.LANCZOS)
    left, top = (im.width - w) // 2, (im.height - h) // 2
    im.crop((left, top, left + w, top + h)).save(dest)
    return dest


def _agnes_images(s, prompt, refs, size, n, dest_dir, stem):
    """n Agnes pictures in parallel (one request each)."""
    from concurrent.futures import ThreadPoolExecutor
    from . import agnes
    os.makedirs(dest_dir, exist_ok=True)
    model = cfg(s)["agnes_model"] or agnes.DEFAULT_IMAGE_MODEL

    def one(i):
        raw = agnes.generate_images(s, model, prompt, 1, size[0], size[1], refs=refs)[0]
        return _fit(raw, size, os.path.join(dest_dir, f"{stem}_{i}.png"))
    with ThreadPoolExecutor(max_workers=min(4, n)) as pool:
        results = list(pool.map(lambda i: _try(one, i), range(n)))
    paths = [r for r in results if r]
    if not paths:
        raise RuntimeError("Agnes AI returned no pictures")
    return paths


def _try(fn, *a):
    try:
        return fn(*a)
    except Exception:
        return None


def checker_ref(s: dict) -> str:
    """The model reference that judges pictures; "ollama:<model>" means the local vision model."""
    ref = cfg(s)["checker"] or llm.ref(s, "planner") or ""
    return ref if ref and not ref.startswith("ollama:") else "ollama:" + cfg(s)["vision_model"]


def sizes(aspect: str) -> dict:
    """Exact project proportions at the Film image and video pixel budgets."""
    result = settings_mod.sizes_for_aspect(aspect if aspect in settings_mod.ASPECTS else "9:16", {
        "image": {"width": 1344, "height": 768}, "video": {"width": 832, "height": 480},
    })
    return {key: (size["width"], size["height"]) for key, size in result.items()}


def vivix_aspect(aspect: str) -> str:
    width, height = sizes(aspect)["video"]
    return "9:16" if width < height else "16:9"


# ── data model ─────────────────────────────────────────────────────────

def _slug(text: str, fallback: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return s[:40] or fallback


def normalize(film: dict | None) -> dict:
    """Fill ids and defaults; keep everything already made (keyframes, clips) untouched."""
    film = copy.deepcopy(film or {})
    film.setdefault("version", 1)
    film.setdefault("brief", "")
    film.setdefault("scenes", [])
    film.setdefault("output", {})
    for si, sc in enumerate(film["scenes"], 1):
        sc["id"] = sc.get("id") or f"SC{si}"
        sc.setdefault("title", sc["id"])
        sc.setdefault("location", "")
        sc.setdefault("plate", {"candidates": [], "earlier": [], "selected": None})
        sc["plate"].setdefault("candidates", [])
        sc["plate"].setdefault("earlier", [])
        sc.setdefault("cast", [])
        sc.setdefault("blocking", "")
        sc.setdefault("positions", [])
        for bi, b in enumerate(sc.setdefault("beats", []), 1):
            b["id"] = b.get("id") or f"{sc['id']}_B{bi}"
            b["cut"] = True if bi == 1 else bool(b.get("cut"))
            b.setdefault("text", "")
            b.setdefault("framing", "wide")
            b.setdefault("frame_prompt", "")
            b.setdefault("motion", "")
            b["duration"] = round(max(0.0, min(MAX_CLIP_S, float(b.get("duration") or 0))), 2)
            if b.get("duration_min"):
                b["duration"] = max(b["duration"], float(b["duration_min"]))
            b.setdefault("present", [])
            b.setdefault("new_in_frame", [])
            b.setdefault("checks", [])
            if not isinstance(b.get("image_model"), str):
                b.pop("image_model", None)
            b.setdefault("facts", [])
            b.setdefault("dialogue", [])
            b.setdefault("keyframe", {"candidates": [], "selected": None, "approved": False, "status": ""})
            b.setdefault("clip", {})
            clip = b["clip"]
            if isinstance(clip, dict):
                history = clip.get("history")
                if not isinstance(history, list):
                    history = clip["history"] = []
                if clip.get("file") and not any(x.get("file") == clip["file"] for x in history if isinstance(x, dict)):
                    history.append({k: copy.deepcopy(v) for k, v in clip.items() if k not in ("history", "selected")})
                if clip.get("file"):
                    clip.setdefault("selected", clip["file"])
    return film


def beats(film: dict):
    """(scene, index, beat) for every beat in film order."""
    for sc in film["scenes"]:
        for i, b in enumerate(sc["beats"]):
            yield sc, i, b


def find_beat(film: dict, bid: str):
    for sc, i, b in beats(film):
        if b["id"] == bid:
            return sc, i, b
    raise KeyError(bid)


def clip_plan(sc: dict) -> list[dict]:
    """How each beat's clip is made.

    A beat whose next beat continues the same camera setup (cut=False) moves from its keyframe to the next one
    (first-last-frame): both ends are approved pictures, so the action cannot go anywhere else. The last beat of a
    setup holds for its duration (image-to-video from its keyframe), checked frame by frame and trimmed where the
    picture stops matching the beat. A duration under MIN_CLIP_S means "no clip": the keyframe only ends the
    previous movement."""
    out = []
    bs = sc["beats"]
    for i, b in enumerate(bs):
        nxt = bs[i + 1] if i + 1 < len(bs) else None
        dur = float(b.get("duration") or 0)
        end_ref = b.get("end_reference", "")
        if end_ref == "hold":
            nxt = None
        elif end_ref:
            nxt = next((candidate for candidate in bs if candidate["id"] == end_ref and candidate is not b), None)
        if nxt is not None and (end_ref or not nxt["cut"]):
            out.append({"beat": b["id"], "mode": "flf", "to": nxt["id"], "seconds": max(1.0, dur or 2.0)})
        elif dur >= MIN_CLIP_S:
            out.append({"beat": b["id"], "mode": "hold", "to": None, "seconds": dur})
    return out


def clip_history(beat):
    clip = beat.get("clip") or {}
    options = [item for item in clip.get("history") or [] if item.get("file")]
    if clip.get("file") and all(item["file"] != clip["file"] for item in options):
        options.append({k: v for k, v in clip.items() if k not in ("history", "selected", "locked")})
    return options


def pick_clip(beat, file):
    clip = beat.get("clip") or {}
    history = clip_history(beat)
    item = next((item for item in history if item["file"] == file), None)
    if item is None:
        raise ValueError("Choose one of this shot's saved takes")
    if clip.get("locked") and file != clip.get("file"):
        raise ValueError("Unlock the selected take before switching takes")
    beat["clip"] = {**copy.deepcopy(item), "history": history, "selected": file, "locked": bool(clip.get("locked"))}


def edit_take(beat, *, lock=None, trim=None):
    clip = beat.get("clip") or {}
    if not clip.get("file"):
        raise ValueError("Select a take first")
    if trim is not None:
        if clip.get("locked"):
            raise ValueError("Unlock the take before changing its trims")
        if not isinstance(trim, list) or len(trim) != 2:
            raise ValueError("Provide take in and out seconds")
        a, b = [float(value) for value in trim]
        duration = duration_of(store.abs_media(clip["file"]))
        if not math.isfinite(a) or not math.isfinite(b) or not 0 <= a < b <= duration + .001:
            raise ValueError("Take in and out must fit inside the take")
        clip["trim_in_manual"], clip["trim_manual"] = round(a, 3), round(b, 3)
        for item in clip.get("history") or []:
            if item["file"] == clip["file"]:
                item.update(trim_in_manual=clip["trim_in_manual"], trim_manual=clip["trim_manual"])
    if lock is not None:
        if type(lock) is not bool:
            raise ValueError("Take lock must be on or off")
        clip["locked"] = lock


CAMERA_LOOK = re.compile(r"(?<!never )(?<!not )\b(looks?|looking|stares?|staring|gazes?) (straight |directly )?"
                         r"(into|at|to) the (camera|lens|viewer)", re.IGNORECASE)
EYE_CONTACT_Q = "Is any person's gaze directed straight into the camera lens (eye contact with the viewer)?"


def default_checks(b: dict, names: dict) -> list[dict]:
    """Checks every keyframe gets on top of the planner's: how many people, nobody looking into the lens (image
    models love eye contact; a reaction aimed at the camera reads as aimed at nobody), and no lettering."""
    n = len(b.get("present") or [])
    who = ", ".join(names.get(c, c) for c in b.get("present") or []) or "nobody"
    out = [{"q": f"Are exactly {n} people visible in the frame ({who})? Count every person in the foreground and "
                 f"middle ground, even partly visible; ignore only tiny far-away passers-by in the distance.",
            "expect": True, "auto": True}]
    to_camera = any((f.get("looks_at") or "") == "camera" for f in b.get("facts") or [])
    if n and not to_camera and not CAMERA_LOOK.search(b.get("frame_prompt") or ""):
        out.append({"q": EYE_CONTACT_Q, "expect": False, "auto": True})
    out.append({"q": "Is there any written text, caption, logo or watermark in the image?", "expect": False, "auto": True})
    return out


FEELINGS = {   # feeling words -> what the face must visibly show (the vision model judges visible facts, not moods)
    ("shock", "shocked", "stunned", "astonished", "surprised", "horrified", "disbelief"):
        "eyes wide open and mouth open in shock (not smiling, not calm)",
    ("happy", "joy", "joyful", "delighted", "proud", "pleased", "amused", "grinning", "smug"):
        "smiling",
    ("calm", "relaxed", "content", "peaceful", "unaware", "neutral"): "relaxed and calm (not shocked, mouth closed)",
    ("sad", "upset", "hurt", "grief", "crying"): "sad (not smiling)",
    ("angry", "furious", "annoyed", "irritated"): "angry, frowning (not smiling)",
    ("scared", "afraid", "fearful", "terrified"): "frightened, eyes wide (not smiling)",
}


# Strong feelings are story points and must show; mild ones (calm, curious, attentive, pleased...) only rank pictures:
# the baseline stopped The Envelope on "her face reads neutral, not curious" in a picture that told the story fine.
STRONG_FEELINGS = ("shock", "shocked", "stunned", "astonished", "horrified", "disbelief", "crying", "tears", "sad",
                   "grief", "angry", "furious", "scared", "afraid", "terrified", "laughing", "overjoyed", "ecstatic")


def feeling_is_strong(feeling: str) -> bool:
    f = (feeling or "").lower()
    return any(re.search(rf"\b{w}\b", f) for w in STRONG_FEELINGS)


def _visible_feeling(feeling: str) -> str:
    f = (feeling or "").lower()
    for words, face in FEELINGS.items():
        if any(re.search(rf"\b{w}\b", f) for w in words):
            return face
    return f"clearly {f}"


FACING_TEXT = {
    "camera": "{who} faces the camera.",
    "away": "{who} has turned around: we see {who}'s back, facing into the room.",
    "left": "{who} is turned to face the LEFT side of the picture (seen from the side).",
    "right": "{who} is turned to face the RIGHT side of the picture (seen from the side).",
}
FACING_Q = {   # which way a body faces, as the viewer sees the picture
    "camera": "Is {name} facing the camera, so we see the front of {name}'s body and face?",
    "away": "Has {name} turned away from the camera, so we see {name}'s back (or the back of the head)?",
    "left": "Is {name} turned toward the LEFT side of the picture (side view or three-quarter view)?",
    "right": "Is {name} turned toward the RIGHT side of the picture (side view or three-quarter view)?",
}


def _place(where: str) -> str:
    """Only the place of a 'where' (an edit once wrote 'inside the doorway, clear of the jamb, both hands on his
    hips' and the pose became a hard check): the words before the first comma, 'with' or 'and'."""
    w = re.split(r",|;|\bwith\b|\band\b|\bboth\b|\bhis\b|\bher\b", where or "", maxsplit=1)[0]
    return w.strip().rstrip(".")[:80]


def fact_checks(b: dict, sc: dict, names: dict) -> list[dict]:
    """Fixed-wording checks built from the beat's facts (who looks at whom, how they feel), so a check never depends
    on how the planner phrased it. Gaze is always about the EYES: a head turned toward someone while the eyes look
    into the camera fails."""
    present = set(b.get("present") or [])
    side = {p.get("id"): (p.get("side") or "").lower() for p in sc.get("positions") or []}
    out = []
    for f in b.get("facts") or []:
        who = f.get("who")
        if who not in present:
            continue
        name = names.get(who, who)
        target = (f.get("looks_at") or "").strip()
        facing = (f.get("facing") or "").strip().lower()
        if facing in FACING_Q:
            out.append({"q": FACING_Q[facing].format(name=name), "expect": True, "auto": True})
        if target in names and target != who:
            tname = names[target]
            if target in present:
                # Depth matters: someone in the foreground facing the camera cannot see a person behind them however
                # far their head or eyes turn; they have to turn around.
                out.append({"q": f"Are {name} and {tname} placed so that {name} can actually see {tname}: {name}'s "
                                 f"face and body turned toward {tname} (if {tname} is behind {name}, deeper in the "
                                 f"room, {name} has turned around and we see {name}'s back or side)?",
                            "expect": True, "auto": True})
                if facing != "away":
                    out.append({"q": f"Are {name}'s eyes looking at {tname} (not at the camera, not elsewhere)?",
                                "expect": True, "auto": True})
            elif side.get(target) in ("left", "right") and facing != "away":
                out.append({"q": f"Are {name}'s face and eyes turned toward the {side[target].upper()} side of the "
                                 f"picture (where {tname} is), away from the camera?", "expect": True, "auto": True})
            elif facing == "camera":
                out.append({"q": f"Are {name}'s eyes looking just past the camera, slightly off to one side, not "
                                 f"straight into the lens?", "expect": True, "auto": True})
        elif target == "camera":
            out.append({"q": f"Is {name} looking straight into the camera?", "expect": True, "auto": True})
        if (f.get("feeling") or "").strip() and facing != "away":      # a face seen from behind shows nothing
            out.append({"q": f"Does {name}'s face look {_visible_feeling(f['feeling'])}?", "expect": True, "auto": True,
                        "soft": not feeling_is_strong(f["feeling"])})
        place = _place(f.get("where") or "")
        if place and b.get("framing", "wide") in ("wide", "full", "medium"):
            out.append({"q": f"Is {name} {place}?", "expect": True, "auto": True})
    looks = {f.get("who"): f for f in b.get("facts") or [] if f.get("who") in present}
    for a, fa in looks.items():
        tb = fa.get("looks_at")
        fb = looks.get(tb) or {}
        if tb in present and fb.get("looks_at") == a and a < tb and "away" not in (fa.get("facing"), fb.get("facing")):
            out.append({"q": f"Are {names.get(a, a)} and {names.get(tb, tb)} looking straight into each other's eyes "
                             f"(clear eye contact between them, not past each other)?", "expect": True, "auto": True})
    return out


def facts_to_text(facts: list[dict]) -> str:
    """Text form of beat facts, including an optional explicit pose map preset."""
    lines = []
    for f in facts or []:
        pose = f.get("pose") if f.get("pose") in staging.POSE_TYPES else ""
        line = f"{f.get('who')} -> {f.get('looks_at') or '-'}"
        if f.get("feeling") or pose:
            line += ": " + (f.get("feeling") or "")
        if pose:
            line += f"; pose={pose}"
        if f.get("where"):
            line += f" @ {f['where']}"
        lines.append(line)
    return "\n".join(lines)


def text_to_facts(text: str) -> list[dict]:
    out = []
    for line in (text or "").splitlines():
        line, _, where = line.partition("@")
        m = re.match(r"\s*([\w-]+)\s*->\s*([\w-]*)\s*(?::\s*(.*))?$", line)
        if m:
            feeling = (m.group(3) or "").strip()
            pose_match = re.search(r"\s*;\s*pose=([a-z_]+)\s*$", feeling, re.I)
            pose = pose_match.group(1).lower() if pose_match else ""
            if pose_match:
                feeling = feeling[:pose_match.start()].strip()
            fact = {"who": m.group(1), "looks_at": "" if m.group(2) in ("", "-") else m.group(2),
                    "feeling": feeling[:60], "where": where.strip()[:200]}
            if pose in staging.POSE_TYPES:
                fact["pose"] = pose
            out.append(fact)
    return out


def wardrobe_checks(b: dict, sc: dict, names: dict) -> list[dict]:
    """Every person in the picture wears their scene costume (image edits swap outfits between people)."""
    wear = {c.get("id"): (c.get("wardrobe") or "").strip().rstrip(".") for c in sc.get("cast") or []}
    out = []
    for cid in b.get("present") or []:
        if wear.get(cid):
            out.append({"q": f"Is {names.get(cid, cid)} wearing {wear[cid]} (the clothes visible in the picture "
                             f"match; answer false if {names.get(cid, cid)} wears someone else's clothes)?",
                        "expect": True, "auto": True})
    return out


PHOTO_Q = ("Does the whole picture, including every face, look like a real photograph of real people (not a painting, "
           "illustration, cartoon, 3D render or airbrushed CGI)?")


def style_checks(style: dict) -> list[dict]:
    """A live-action project rejects pictures that drift into illustration (a smoothed, painted face reads as a
    different film)."""
    look = (style or {}).get("look", "").lower()
    if any(w in look for w in ("photoreal", "live-action", "live action", "real human")):
        return [{"q": PHOTO_Q, "expect": True, "auto": True, "soft": True}]   # ranks only: Codex calls most AI
                                                                              # pictures airbrushed
    return []


FRAMING_Q = {
    "medium": "Is the shot framed from about the waist up (a medium shot), not a full-body or wide shot?",
    "medium close-up": "Is the shot framed from about the chest up (a medium close-up), with faces large in the frame?",
    "close-up": "Is it a close-up, one face filling most of the frame?",
}
CLEAN_Q = ("Is this one clean frame of a single shot: no double exposure, no two pictures blended or overlaid, no "
           "ghosted or see-through figures, no cut to another angle?")


def framing_checks(b: dict) -> list[dict]:
    """Closer shots must really be closer: the planner asked for medium close-ups and got full shots, and the video
    model then 'zoomed' between them with a double exposure."""
    q = FRAMING_Q.get(b.get("framing") or "")
    return [{"q": q, "expect": True, "auto": True}] if q and b.get("present") else []


def all_checks(b: dict, names: dict, sc: dict | None = None) -> list[dict]:
    return ([{**c, "soft": True} for c in b.get("checks") or [] if (c.get("q") or "").strip()]
            + fact_checks(b, sc or {}, names)
            + wardrobe_checks(b, sc or {}, names) + framing_checks(b) + default_checks(b, names))


# ── planning ───────────────────────────────────────────────────────────

PLAN_SCHEMA = {
    "type": "object", "required": ["scenes"],
    "properties": {"title": {"type": "string"}, "scenes": {"type": "array", "items": {
        "type": "object", "required": ["title", "location", "cast", "blocking", "beats"],
        "properties": {
            "title": {"type": "string"},
            "location": {"type": "string"},
            "cast": {"type": "array", "items": {"type": "object", "required": ["id", "wardrobe"], "properties": {
                "id": {"type": "string"}, "wardrobe": {"type": "string"}}}},
            "blocking": {"type": "string"},
            "positions": {"type": "array", "items": {"type": "object", "required": ["id", "side"], "properties": {
                "id": {"type": "string"}, "side": {"type": "string", "enum": ["left", "right", "center"]}}}},
            "beats": {"type": "array", "items": {
                "type": "object",
                "required": ["text", "cut", "framing", "present", "frame_prompt", "motion", "duration", "facts",
                             "checks"],
                "properties": {
                    "text": {"type": "string"}, "cut": {"type": "boolean"},
                    "framing": {"type": "string", "enum": FRAMINGS},
                    "present": {"type": "array", "items": {"type": "string"}},
                    "new_in_frame": {"type": "array", "items": {"type": "string"}},
                    "frame_prompt": {"type": "string"}, "motion": {"type": "string"},
                    "duration": {"type": "number"},
                    "facts": {"type": "array", "items": {"type": "object",
                                                         "required": ["who", "looks_at", "feeling", "where", "facing"],
                                                         "properties": {"who": {"type": "string"},
                                                                        "facing": {"type": "string", "enum": [
                                                                            "camera", "away", "left", "right"]},
                                                                        "looks_at": {"type": "string"},
                                                                        "feeling": {"type": "string"},
                                                                        "where": {"type": "string"},
                                                                        "pose": {"type": "string", "enum": list(staging.POSE_TYPES)}}}},
                    "checks": {"type": "array", "items": {"type": "object", "required": ["q", "expect"], "properties": {
                        "q": {"type": "string"}, "expect": {"type": "boolean"}}}},
                    "dialogue": {"type": "array", "items": {"type": "object", "required": ["speaker", "line"],
                                                            "properties": {"speaker": {"type": "string"},
                                                                           "line": {"type": "string"},
                                                                           "emotion": {"type": "string"}}}},
                }}},
        }}}},
}

PLAN_SYSTEM = """You turn a short film idea into BEATS that a local image model draws and a local vision model checks.

A beat is one moment you could photograph. The video model only moves between consecutive beat pictures, so every
story point that matters (who enters, from where, who looks at whom, the reaction) must be its own beat.

Rules:
- Scenes: one location each. `location` describes the EMPTY set (no people) including every door, window or object a
  beat needs (e.g. "an open doorway on the LEFT in the background"). Photographic, specific, one paragraph.
- `blocking`: fix screen positions once for the wide setup: who stands where (LEFT / RIGHT / CENTER, foreground or
  background), where entrances come from. Close-ups keep that geometry: a character standing on the RIGHT looks
  toward the LEFT edge of frame at someone on the LEFT, and vice versa (180-degree rule).
- `cut`: false keeps the same static camera as the previous beat (the picture is an edit of the previous one: only
  what changes is described). true starts a new camera setup (a different framing of the same room). The first beat
  of every scene has cut true.
- A close-up or medium shot that leaves someone out: say so in its frame_prompt ("Close-up of the woman alone; the
  man is outside the frame") so the edit drops them.
- `frame_prompt`: one copy-ready image prompt following the image-prompt guidance below. For a continuing setup,
  write an edit of the previous beat. For a new setup, describe the new crop and what to change in the supplied
  set or continuity image. Describe emotions as visible facts (eyes wide, mouth open). Keep text out of the image.
- `motion`: what physically happens in the video that STARTS at this beat (until the next beat, or during the hold),
  for EVERY person in the picture, not only the one the beat is about: "Maryam keeps walking toward the camera,
  talking on her phone; Hakon runs up behind her". Anyone the story has walking keeps walking until a beat stops
  them (a person left out of the motion freezes on screen). When someone walks but stays the same size and place
  from one picture to the next, the camera moves with them: say so ("the camera tracks back with her").
- SHOTS: faces must read. At least a third of the beats are "medium" or closer, and every moment of recognition,
  eye contact, reaction or speech is a "medium close-up" or "close-up". Use wide/full shots for entrances, walks and
  where people stand in the room, not for the whole film.
- `duration`: seconds of that video. Beats followed by a cut=false beat: the time the action really takes, at least
  2 s for a turn toward someone and 2-4 s for walking in. The last beat of a setup: 0 if the next cut follows at
  once; a REACTION (shock, a look, a grin) always holds 1.5-3 s so the audience sees it. Never above 5.
- `present`: character ids visible in this beat's picture. `new_in_frame`: ids that were NOT in the previous picture.
- `positions`: every cast member's screen side in the scene's wide setup (left, right or center).
- `facts`: one entry per person in the picture: `looks_at` = the character id their EYES are on (also when that
  person is outside a close-up's frame), or "camera" only if the story wants eye contact with the viewer, or "" for
  nowhere in particular (eating, reading, looking out of a window); `feeling` = one or two words for what their face
  shows (calm, unaware, shocked, proud, sad...); `where` = ONLY the place they are, a few words ("inside the
  open doorway", "by the counter on the right"); no framing, no gaze, no pose; "" in close-ups. These become fixed checks automatically ("Are Maryam's eyes looking
  at Hakon, not at the camera?", "Does her face look shocked?"), so be exact: someone who has noticed another
  person looks at them; someone who has not noticed does not.
  `facing` = the coarse torso direction for staging: camera, away, left or right. The image prompt states the exact
  shoulder positions, face angle and eye direction separately.
  `pose` (optional) = a body pose preset from standing, sitting_chair, sitting_floor, reclining, lying_back,
  lying_side, lying_front, kneeling, crouching, squatting, bending, leaning, walking, running, reaching,
  arms_raised or arms_crossed. Set it to match the beat; use the beat text for finer gestures and hand actions.
- DEPTH: to look at someone you must FACE them. A person in the foreground facing the camera cannot see someone
  standing behind them (deeper in the room), however far the head or eyes turn sideways. When they notice that
  person, the beat has them TURN AROUND: facing "away" (back to the camera) or "left"/"right" toward them, with
  their motion written as a full turn of the body ("she turns all the way round to face him"). Never "facing camera"
  while looking at someone behind them.
- 180-DEGREE RULE: the camera stays on one side of the action for the whole scene; no reverse angles. A close-up
  or medium shot of someone looking at a person outside the frame shows them three-quarter, body and eyes turned
  toward the side of the picture where that person stood in the wide shot (facing "left" or "right" accordingly).
  Two people talking face each other: each faces the other's side.
- `checks`: 1-3 extra yes/no questions for what facts cannot say: actions, props ("Is the man standing
  inside the doorway on the LEFT?" -> true; "Is she holding the mug below her chin?" -> true). Never ask about gaze,
  feelings, people counts, eye contact or text: those are added automatically.
- Wardrobe stays the same for the whole scene; write it once per cast member, concrete colours.
- Dialogue only when the brief has speech; speaker is a character id.
- Keep the film to the brief's length; a beat is usually 1-4 s of screen time.
- Write every field in ENGLISH, whatever language the idea is written in (only spoken dialogue lines keep the
  language the film is spoken in).
Answer with JSON only."""


def costume_bank(film: dict | None) -> dict:
    """{cid: {wardrobe, file}}: the checked costume pictures this film already has (kept when beats are re-planned)."""
    bank = dict((film or {}).get("costumes") or {})
    for sc in (film or {}).get("scenes") or []:
        for c in sc.get("cast") or []:
            if c.get("costume"):
                bank[c["id"]] = {"wardrobe": c.get("wardrobe") or "", "file": c["costume"]}
    return bank


SIDE_X = {"left": 0.0, "center": 0.5, "right": 1.0}


def fix_geometry(sc: dict) -> None:
    """Make every look physically possible from the scene's screen sides: someone who looks at a person beside them
    faces that person's side (left/right); a close-up of someone looking at a person outside the frame faces where
    that person stood. 'away' (turned round toward someone behind) is kept. The planner got these wrong in about one
    beat in three (Hakon facing right while looking at Maryam on his left)."""
    x = {p.get("id"): SIDE_X.get(p.get("side"), 0.5) for p in sc.get("positions") or []}
    for b in sc.get("beats") or []:
        for f in b.get("facts") or []:
            who, tgt = f.get("who"), f.get("looks_at")
            if not tgt or tgt == "camera" or who not in x or tgt not in x or f.get("facing") == "away":
                continue
            if x[tgt] == x[who]:
                continue
            want = "left" if x[tgt] < x[who] else "right"
            if f.get("facing") in ("left", "right", "camera") and f.get("facing") != want:
                f["facing"] = want


def add_turns(sc: dict) -> None:
    """A turn from facing the camera to facing away (or back) in one movement made Wan spin the actor through odd
    poses. Insert an in-between beat with them side-on toward the person they turn to, and split the time."""
    beats = sc.get("beats") or []
    x = {p.get("id"): SIDE_X.get(p.get("side"), 0.5) for p in sc.get("positions") or []}
    out = []
    for i, b in enumerate(beats):
        out.append(b)
        nb = beats[i + 1] if i + 1 < len(beats) else None
        if not nb or nb.get("cut"):
            continue
        before = {f.get("who"): f for f in b.get("facts") or []}
        turned = [f for f in nb.get("facts") or [] if {before.get(f.get("who"), {}).get("facing"), f.get("facing")}
                  == {"camera", "away"}]
        if not turned:
            continue
        mid = copy.deepcopy(nb)
        mid.pop("id", None)
        mid["dialogue"], mid["checks"] = [], []
        turns = []
        for f in mid.get("facts") or []:
            if any(t.get("who") == f.get("who") for t in turned):
                tgt = f.get("looks_at") or ""
                me = x.get(f.get("who"), 0.5)
                f["facing"] = ("left" if x.get(tgt, me) < me else "right") if tgt in x and x[tgt] != me else "left"
                f["feeling"] = (before.get(f.get("who")) or {}).get("feeling") or f.get("feeling")
                turns.append(f"{f['who']}'s chest and shoulders turn partway toward screen {f['facing'].upper()}, "
                             "with the head following")
        mid["text"] = "Turning: " + (nb.get("text") or "")
        mid["frame_prompt"] = "Keep the current frame boundaries. " + ". ".join(turns) + "."
        mid["motion"] = nb.get("motion") or b.get("motion") or ""
        total = float(b.get("duration") or 2.0)
        b["duration"] = mid["duration"] = round(max(1.0, total / 2), 2)
        out.append(mid)
    sc["beats"] = out


def plan(s: dict, brief: str, cast: list[dict], style: dict, aspect: str, costumes: dict | None = None) -> dict:
    """Ask the planner model for scenes and beats. `cast` items: {id, name, appearance}. `costumes` (from
    costume_bank) are people already dressed: their wardrobe is kept word for word and their costume picture reused."""
    costumes = costumes or {}
    who = "\n".join(f"- id `{c['id']}`: {c['name']}: {c.get('appearance') or ''}"
                    + (f" ALREADY DRESSED, wardrobe exactly: {costumes[c['id']]['wardrobe']}" if c["id"] in costumes else "")
                    for c in cast) or "- (no saved cast)"
    user = (f"Film idea:\n{brief.strip()}\n\nCast (use these ids):\n{who}\n\nPicture style: {style.get('look', '')}\n"
            f"Frame: {aspect}, static camera unless the story needs a move.")
    out = llm.chat(s, "planner", PLAN_SYSTEM + "\n\n" + image_prompting.GUIDANCE, user, PLAN_SCHEMA, temperature=0.4)
    known = {c["id"] for c in cast}
    for sc in out.get("scenes") or []:
        sc["cast"] = [c for c in sc.get("cast") or [] if c.get("id") in known]
        for b in sc.get("beats") or []:
            b["present"] = [c for c in b.get("present") or [] if c in known]
            b["new_in_frame"] = [c for c in b.get("new_in_frame") or [] if c in known]
            b["dialogue"] = [d for d in b.get("dialogue") or [] if d.get("speaker") in known and d.get("line")]
            b["facts"] = [{**f, "looks_at": f.get("looks_at") if f.get("looks_at") in known | {"camera"} else ""}
                          for f in b.get("facts") or [] if f.get("who") in known]
            for fact in b["facts"]:
                if fact.get("pose") not in staging.POSE_TYPES:
                    fact.pop("pose", None)
        sc["positions"] = [p for p in sc.get("positions") or [] if p.get("id") in known]
    for sc in out.get("scenes") or []:
        fix_geometry(sc)
        add_turns(sc)
    for sc in out.get("scenes") or []:
        for c in sc.get("cast") or []:
            if c.get("id") in costumes:
                c["wardrobe"], c["costume"] = costumes[c["id"]]["wardrobe"], costumes[c["id"]]["file"]
    return normalize({"brief": brief, "title": out.get("title") or "", "scenes": out.get("scenes") or [],
                      "costumes": costumes})


# ── engines (replaced in tests) ────────────────────────────────────────

def _comfy(s):
    """ComfyUI, with the GPU cleared of Ollama models first (one 3090: a loaded vision or planner model leaves
    the image and video models too little memory)."""
    try:
        host = s["ollama_host"].rstrip("/")
        for m in requests.get(f"{host}/api/ps", timeout=5).json().get("models") or []:
            requests.post(f"{host}/api/generate", json={"model": m["name"], "keep_alive": 0}, timeout=60)
    except (requests.RequestException, ValueError, KeyError):
        pass
    return Comfy(s["comfy_host"])


def _save(c, res, kind, dest_dir, stem):
    os.makedirs(dest_dir, exist_ok=True)
    out = []
    for i, item in enumerate(res[kind]):
        ext = os.path.splitext(item["filename"])[1]
        out.append(c.download(item, os.path.join(dest_dir, f"{stem}_{i}{ext}")))
    return out


def gen_plate(s, prompt, seed, size, n, dest_dir, stem):
    if image_engine(s) == "agnes":
        try:
            return _agnes_images(s, prompt, [], size, n, dest_dir, stem)
        except Exception:
            pass                       # the free queue can be full: draw locally instead
    c = _comfy(s)
    wf = workflows.zimage_image(s, prompt, seed, size[0], size[1], batch=n, prefix=f"film/{stem}")
    from . import media
    return [media.size_image(path, *size) for path in _save(c, c.run(wf), "images", dest_dir, stem)]


def gen_edit(s, prompt, images, seed, size, n, dest_dir, stem):
    if image_engine(s) == "agnes":
        try:
            return _agnes_images(s, prompt, list(images)[:4], size, n, dest_dir, stem)
        except Exception:
            pass
    c = _comfy(s)
    images = list(images)
    if len(images) > 3:            # Qwen takes three: keep image 1, the first reference and the pose map (last)
        images = images[:2] + images[-1:]
    names = [c.upload(p, f"film_{os.path.basename(os.path.dirname(p))}_{os.path.basename(p)}") for p in images[:3]]
    wf = workflows.qwen2511_image(s, prompt, seed, size[0], size[1], batch=n, ref_images=names, prefix=f"film/{stem}")
    from . import media
    return [media.size_image(path, *size) for path in _save(c, c.run(wf), "images", dest_dir, stem)]


def render_clip(s, prompt, first, last, seconds, size, seed, dest, loras=None):
    """Wan 2.2 (first-last-frame when `last` is given), 16 fps doubled to 32 by RIFE. Returns the mp4 path."""
    c = _comfy(s)
    s2 = copy.deepcopy(s)
    s2["wan"]["width"], s2["wan"]["height"] = int(size[0]), int(size[1])
    frames = max(17, min(81, int(round(seconds * WAN_FPS / 4)) * 4 + 1))
    stem = os.path.splitext(os.path.basename(dest))[0]
    wf = workflows.wan_i2v(s2, prompt, c.upload(first, f"film_{stem}_a.png"), frames, seed, character_loras=loras,
                           prefix=f"film/{stem}", interp_model=s2["wan"].get("interp_model"))
    if last:
        wf["13"] = {"class_type": "LoadImage", "inputs": {"image": c.upload(last, f"film_{stem}_b.png")}}
        wf["12"]["class_type"] = "WanFirstLastFrameToVideo"
        wf["12"]["inputs"]["end_image"] = ["13", 0]
    res = c.run(wf)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    c.download(res["videos"][0], dest)
    return dest


def free_gpu(s):
    try:
        _comfy(s).free()
    except Exception:
        pass


def vision(s, image: str, checks: list[dict]) -> list[bool | None]:
    """Answer each yes/no check about one picture with the local vision model (one call, JSON booleans)."""
    model = cfg(s)["vision_model"]
    qs = "\n".join(f"q{i + 1}: {c['q']}" for i, c in enumerate(checks))
    hint = "{" + ", ".join(f'"q{i + 1}": true' for i in range(len(checks))) + "}"
    body = {"model": model, "stream": False, "think": False, "format": "json", "keep_alive": "2m",
            "options": {"temperature": 0},
            "messages": [{"role": "user", "images": [base64.b64encode(open(image, "rb").read()).decode()],
                          "content": "Look at this film frame and answer each question strictly from what is visible "
                                     "(true = yes, false = no).\n" + qs + "\nAnswer ONLY with JSON like " + hint}]}
    r = requests.post(f"{s['ollama_host'].rstrip('/')}/api/chat", json=body, timeout=600)
    r.raise_for_status()
    try:
        data = json.loads(r.json()["message"]["content"])
    except (ValueError, KeyError):
        return [None] * len(checks)
    out = []
    for i in range(len(checks)):
        v = data.get(f"q{i + 1}")
        out.append(v if isinstance(v, bool) else None)
    return out


CHECK_SYSTEM = ("You check film frames for a director before any video is made. Judge only what is visible in each "
                "picture. Be strict about eyes: where the PUPILS point, not where the head is turned; a head turned "
                "toward someone with the eyes on the camera is NOT looking at them. Count every person, even partly "
                "visible or blurred in the background. When unsure, answer the way that makes the picture fail.")


def check_many(s, items: list[tuple[str, list[dict]]]) -> list[list]:
    """Answers for several pictures: [(image, checks)] -> [[True/False/None per check]].
    With a cloud checker, pictures that share the same checks go in one call (all candidates of a beat at once)."""
    ref = checker_ref(s)
    if ref.startswith("ollama:"):
        free_gpu(s)
        out = [vision(s, img, checks) for img, checks in items]
        unload_vision(s)
        return out
    out = [None] * len(items)
    groups = {}
    for i, (img, checks) in enumerate(items):
        groups.setdefault(json.dumps([c["q"] for c in checks]), []).append(i)
    for key, idx in groups.items():
        qs = json.loads(key)
        for part in range(0, len(idx), 8):
            chunk = idx[part:part + 8]
            schema = {"type": "object", "required": ["images"], "properties": {"images": {"type": "array", "items": {
                "type": "object", "required": ["n", "answers"], "properties": {
                    "n": {"type": "integer"},
                    "answers": {"type": "array", "items": {"type": "boolean"}}}}}}}
            user = (f"{len(chunk)} images, numbered 1..{len(chunk)} in the order attached. For EACH image answer every "
                    f"question below with true (yes) or false (no), in this order:\n" +
                    "\n".join(f"{k + 1}. {q}" for k, q in enumerate(qs)))
            try:
                res = llm.chat({**s, "planner": ref}, "planner",
                               CHECK_SYSTEM, user, schema, images=[items[i][0] for i in chunk], temperature=0)
                by_n = {r.get("n"): r.get("answers") or [] for r in res.get("images") or []}
            except llm.LLMError:
                by_n = {}
            for k, i in enumerate(chunk):
                ans = by_n.get(k + 1) or []
                out[i] = [a if isinstance(a, bool) else None for a in (ans + [None] * len(qs))[:len(qs)]]
    for i, (img, checks) in enumerate(items):      # the cloud checker failed: judge those locally
        if out[i] is None or all(a is None for a in out[i]):
            out[i] = vision(s, img, checks)
    return out


def unload_vision(s):
    try:
        requests.post(f"{s['ollama_host'].rstrip('/')}/api/generate",
                      json={"model": cfg(s)["vision_model"], "keep_alive": 0}, timeout=60)
    except requests.RequestException:
        pass


def frame_at(video: str, t: float, dest: str) -> str:
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, t):.3f}", "-i", video, "-frames:v", "1", dest],
                   check=True)
    return dest


def has_audio(path: str) -> bool:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=index", "-of",
                          "csv=p=0", path], capture_output=True, text=True).stdout.strip()
    return bool(out)


def duration_of(path: str) -> float:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                         capture_output=True, text=True).stdout.strip()
    try:
        return float(out)
    except ValueError:
        return 0.0


# ── scoring ────────────────────────────────────────────────────────────

def score(checks: list[dict], answers: list) -> dict:
    """{passed, score, failed, soft_failed} for one picture. Soft checks (the planner's own prop and pose
    questions) only rank candidates; the fixed checks (eyes, feelings, clothes, people, eye contact, text) decide."""
    missed = [c for c, a in zip(checks, answers) if a is not c.get("expect", True)]
    failed = [c["q"] for c in missed if not c.get("soft")]
    ok = len(checks) - len(missed)
    return {"passed": not failed, "score": round(ok / max(1, len(checks)), 3), "failed": failed,
            "soft_failed": [c["q"] for c in missed if c.get("soft")]}


def pick(candidates: list[dict]) -> dict | None:
    """Best candidate: passing first, then the highest score, then the earliest."""
    if not candidates:
        return None
    return sorted(candidates, key=lambda c: (not c.get("passed"), -float(c.get("score") or 0)))[0]


def trim_point(samples: list[tuple[float, bool]], min_keep: float = 0.8) -> float | None:
    """Where a hold clip stops matching its beat: the last passing sample time before the first failing sample,
    or None if every sample passes. Never shorter than min_keep (the start is the approved keyframe)."""
    last_ok = 0.0
    for t, ok in samples:
        if not ok:
            return max(min_keep, last_ok)
        last_ok = t
    return None


# ── prompts ────────────────────────────────────────────────────────────

def _look(style: dict) -> str:
    return (style.get("look") or "photorealistic live-action film still").strip().rstrip(".")


def plate_prompt(sc: dict, style: dict) -> str:
    return (f"{_look(style)}. {sc['location'].strip()} The place is completely empty: no people, no animals, no "
            f"figures in mirrors or doorways. Static camera at eye level, the whole set visible. No text, no letters.")


def keyframe_prompt(sc: dict, b: dict, chars: dict, wardrobe: dict, first_of_scene: bool, *, edit=True) -> str:
    """Use a complete edit prompt as written, or supply context for older beat notes."""
    written = b["frame_prompt"].strip()
    if written.casefold().startswith(image_prompting.EDIT_START.casefold()):
        if edit:
            return image_prompting.EDIT_START + written[len(image_prompting.EDIT_START):]
        written = written[len(image_prompting.EDIT_START):].strip()
    lines = [image_prompting.EDIT_START, written] if edit else [written]
    for cid in b.get("present") or []:
        c = chars.get(cid) or {}
        bits = [f"{c.get('name') or cid}: {c.get('appearance') or ''}".strip()]
        if wardrobe.get(cid):
            bits.append(f"wearing {wardrobe[cid]}")
        fact = next((f for f in b.get("facts") or [] if f.get("who") == cid), {})
        body_pose = staging._person_pose(fact, staging._person_text(b, cid, c.get("name") or cid))
        if not b.get("custom_pose_map") and (fact.get("pose") or body_pose != "standing"):
            bits.append(f"body pose: {staging.POSE_TYPES[body_pose]}")
        lines.append(" ".join(bits) + ".")
    for f in b.get("facts") or []:
        who = (chars.get(f.get("who")) or {}).get("name") or f.get("who")
        t = f.get("looks_at") or ""
        if t in chars:
            lines.append(f"{who}'s eyes look at {(chars[t] or {}).get('name') or t}, not at the camera.")
        if f.get("feeling"):
            lines.append(f"{who}'s face: {_visible_feeling(f['feeling'])}.")
        if f.get("facing") in FACING_TEXT:
            lines.append(FACING_TEXT[f["facing"]].format(who=who))
    if wardrobe and edit:
        lines.append("Each added person looks and is dressed exactly like their full-body picture (images 2 and 3); "
                     "nobody takes another person's clothes.")
    # The scene's blocking is NOT included: it names people who are not in this picture yet (an entrance through a
    # doorway drew a stranger standing in it). The planner already wrote the positions into frame_prompt.
    if not edit:
        keep = ""
    elif b["cut"]:
        keep = (f"This is a NEW camera setup: reframe as a {b['framing']} shot of the same room and light as image 1. "
                "Keep identities, hairstyles and clothing the same unless the beat changes them.")
        cast_ids = [c.get("id") for c in sc.get("cast") or []]
        others = [c for c in cast_ids if c not in (b.get("present") or [])]
        if others and not first_of_scene:
            keep += " " + ", ".join((chars.get(c) or {}).get("name") or c for c in others) + \
                    " from image 1 is outside this frame and must not appear."
    else:
        keep = ("Keep the setting, lighting, identities, hairstyles and outfits from image 1, "
                "except for changes requested in the beat.")
    lines.append(keep)
    n = len(b.get("present") or [])
    who = ", ".join((chars.get(c) or {}).get("name") or c for c in b.get("present") or [])
    lines.append(f"Photorealistic film still, {b['framing']} shot. Exactly {n} {'person' if n == 1 else 'people'} "
                 f"in the picture ({who}); nobody else anywhere: doorways, windows, hallways and the background are "
                 f"empty of people. Nobody looks into the camera unless stated. No text.")
    return " ".join(x for x in lines if x)


def gaze_text(b: dict, names: dict, nb: dict | None = None) -> str:
    """Who looks at whom during the clip, from the beat it starts at and the beat it lands on: the pictures pass their
    eye checks, but without this the video lets the eyes wander between them (Hakon: 'eye contact has to be
    improved' on The Tap)."""
    facts = {f.get("who"): f for f in (b.get("facts") or [])}
    for f in (nb or {}).get("facts") or []:
        facts[f.get("who")] = f                      # where the move ends wins
    present = set(b.get("present") or []) | set((nb or {}).get("present") or [])
    out, done = [], set()
    for who, f in facts.items():
        tgt = f.get("looks_at") or ""
        if who not in present or tgt not in names or tgt == who or who in done:
            continue
        back = facts.get(tgt) or {}
        if back.get("looks_at") == who and tgt in present:
            out.append(f"{names.get(who, who)} and {names[tgt]} look straight into each other's eyes and hold "
                       f"that eye contact.")
            done |= {who, tgt}
        else:
            out.append(f"{names.get(who, who)} keeps looking at {names[tgt]}.")
            done.add(who)
    if out:
        out.append("Nobody looks into the camera.")
    return " ".join(out)


KEEP_MOVING = ("Everyone in the picture keeps doing what they are doing all the way through (whoever walks keeps "
               "walking); nobody freezes or stands still unless the action says so.")


def clip_prompt(b: dict, style: dict, names: dict | None = None, nb: dict | None = None) -> str:
    gaze = gaze_text(b, names or {}, nb)
    return f"{b['motion'].strip()} {KEEP_MOVING} {gaze} Static camera unless stated. {_look(style)}."


# ── jobs ───────────────────────────────────────────────────────────────

class _Ctx:
    """What a film job needs: settings, sizes, cast, and the episode's film (saved after every step)."""

    def __init__(self, job, sid, eid):
        self.job, self.sid, self.eid = job, sid, eid
        self.image_source = ""
        self.openart_approval = None
        self.s = settings_mod.load()
        self.bible = store.bible(sid)
        self.style = self.bible.get("style") or {}
        self.s = with_project_images(self.s, self.style)
        self.film = normalize(store.get_episode(sid, eid).get("film"))
        self.size = sizes(self.style.get("aspect") or "9:16")
        if any(sc.get('set3d') for sc in self.film['scenes']):
            from .locations3d import video_size
            self.size['video'] = video_size(self.style)
        self.s = settings_mod.for_episode(self.s, {
            "video": dict(zip(("width", "height"), self.size["video"])),
            "image": dict(zip(("width", "height"), self.size["image"])),
        })
        if any(sc.get('set3d') for sc in self.film['scenes']):
            self.s['infinitetalk']['pixels'] = self.size['video'][0] * self.size['video'][1]
        self.chars = dict(self.bible.get("characters") or {})
        self.names = {k: v.get("name") or k for k, v in self.chars.items()}
        self.dir = os.path.join(store.ep_dir(sid, eid), "film")
        self.seed = int(time.time()) % 100000

    def save(self):
        film = self.film

        def apply(ep):
            ep["film"] = film
        store.update_episode(self.sid, self.eid, apply)

    def say(self, msg):
        self.job.say(msg)

    def abs(self, rel):
        return store.abs_media(rel)

    def ref_photos(self, cid: str, k: int = 2) -> list[str]:
        """Up to k reference photos of a character, full body first."""
        c = self.chars.get(cid) or {}
        refs = [r for r in c.get("refs") or [] if os.path.exists(store.abs_media(r))]
        body = [r for r in refs if "full" in r or "body" in r]
        ordered = body + [r for r in refs if r not in body]
        if not ordered:
            ordered = [x["file"] for x in c.get("sheet") or [] if x.get("file")]
        return [store.abs_media(r) for r in ordered[:k]]


def _check_images(cx: _Ctx, items: list[tuple[str, list[dict]]]) -> list[dict]:
    """Judge several pictures (one call per check set with the cloud checker, one GPU swap with the local one)."""
    cx.job.check()
    return [{"answers": a} for a in check_many(cx.s, items)]


def make_plates(cx: _Ctx, force=False):
    for scene_id in [sc["id"] for sc in cx.film["scenes"]]:
        sc = next(sc for sc in cx.film["scenes"] if sc["id"] == scene_id)
        if sc.get("set3d"):
            from . import locations3d
            locations3d.render_plates(cx.job, cx.sid, cx.eid, scene_id=sc["id"])
            cx.film = normalize(store.get_episode(cx.sid, cx.eid).get("film"))
            continue
        if sc["plate"].get("selected") and not force:
            continue
        cx.say(f"{sc['id']}: drawing the empty set...")
        source = cfg(cx.s).get("image_source") or ""
        if source and source not in FILM_IMAGE_CHOICES:
            refs = [cx.abs(sc["plate"]["selected"])] if sc["plate"].get("selected") else []
            paths = render_model_images(cx, source, plate_prompt(sc, cx.style), refs, cx.seed + 1,
                                        cfg(cx.s)["candidates"], os.path.join(cx.dir, sc["id"]),
                                        f"plate_{time.time_ns()}", f"set:{sc['id']}")
        else:
            paths = gen_plate(cx.s, plate_prompt(sc, cx.style), cx.seed + 1, cx.size["image"], cfg(cx.s)["candidates"],
                              os.path.join(cx.dir, sc["id"]), "plate")
        checks = [{"q": "Is there any person, human figure or silhouette anywhere in the image?", "expect": False},
                  {"q": "Is there any written text, logo or watermark?", "expect": False}]
        res = _check_images(cx, [(p, checks) for p in paths])
        cands = [{"file": store.rel(p), **score(checks, r["answers"])} for p, r in zip(paths, res)]
        old = sc.get("plate") or {}
        earlier = [*(old.get("earlier") or []), *(old.get("candidates") or [])]
        sc["plate"] = {"candidates": cands, "earlier": earlier,
                        "selected": (pick(cands) or {}).get("file")}
        cx.save()


def _costume_file(sc: dict, cid: str) -> str | None:
    return next((c.get("costume") for c in sc.get("cast") or [] if c.get("id") == cid and c.get("costume")), None)


def make_costumes(cx: _Ctx, sc: dict, force=False):
    """One checked picture per cast member of the scene: that person, in the scene's clothes, full body on a plain
    background. People are added to beats from this picture, so the clothes arrive already on the right person
    (an edit told 'add the man in a pink sports bra' put the pink top on the woman, and his photo's own shirt on him)."""
    for c in sc.get("cast") or []:
        if c.get("costume") and not force and os.path.exists(cx.abs(c["costume"])):
            continue
        cx.film.setdefault("costumes", {})
        cid, name = c["id"], cx.names.get(c["id"], c["id"])
        refs = cx.ref_photos(cid, 2)
        if not refs:
            continue
        ch = cx.chars.get(cid) or {}
        prompt = (f"Full-body photo of the same person as in the images ({name}: {ch.get('appearance') or ''}), "
                  f"standing upright facing the camera, arms relaxed, on a plain light grey studio background. "
                  f"Exactly the same face, head and body. Wearing {c.get('wardrobe') or 'the same clothes'}; nothing "
                  f"from the photos' clothes stays. {_look(cx.style)}. One person only, no text.")
        checks = [{"q": f"Is the person wearing {(c.get('wardrobe') or '').rstrip('.')}?", "expect": True},
                  {"q": "Is exactly one person visible, full body from head to feet?", "expect": True},
                  {"q": "Is there any written text, logo or watermark?", "expect": False}]
        best = None
        for rnd in range(int(cfg(cx.s)["rounds"])):
            cx.job.check()
            cx.say(f"{sc['id']}: dressing {name} for the scene (try {rnd + 1})")
            source = cfg(cx.s).get("image_source") or ""
            stem = f"costume_{cid}_r{rnd}_{cx.seed}"
            if source and source not in FILM_IMAGE_CHOICES:
                paths = render_model_images(cx, source, prompt, refs, cx.seed + 13 * rnd + 3,
                                            cfg(cx.s)["candidates"], os.path.join(cx.dir, sc["id"]), stem,
                                            f"costume:{sc['id']}:{cid}")
            else:
                paths = gen_edit(cx.s, prompt, refs, cx.seed + 13 * rnd + 3, cx.size["image"],
                                 cfg(cx.s)["candidates"], os.path.join(cx.dir, sc["id"]), stem)
            res = _check_images(cx, [(p, checks) for p in paths])
            cands = [{"file": store.rel(p), **score(checks, r["answers"])} for p, r in zip(paths, res)]
            best = pick(([best] if best else []) + cands)
            c["costume_earlier"] = [*(c.get("costume_earlier") or []), *(c.get("costume_candidates") or [])]
            c["costume_candidates"] = cands
            if best and best["passed"]:
                break
        if best:
            c["costume"] = best["file"]
            cx.film["costumes"][cid] = {"wardrobe": c.get("wardrobe") or "", "file": best["file"]}
            cx.say(f"   {name}: {'costume ready' if best['passed'] else 'closest costume used: ' + '; '.join(best['failed'])}")
        cx.save()


def _beat_inputs(cx: _Ctx, sc: dict, i: int) -> list[str]:
    """Images for a beat's edit. Image 1 is what the picture is edited from; then the costume pictures of the people
    it needs.
    - same shot (cut=False): the previous picture, plus the costume of anyone who enters;
    - a new shot that keeps everyone of the previous picture: the previous picture (light, room, faces carry over);
    - a new shot that leaves someone out (a close-up after a two-shot): the empty set plus the costumes of who is in
      it; edited from the previous picture, the left-out person stayed in every close-up."""
    b = sc["beats"][i]
    prev = sc["beats"][i - 1]["keyframe"].get("selected") if i > 0 else None
    prev_present = set(sc["beats"][i - 1].get("present") or []) if i > 0 else set()
    present = list(b.get("present") or [])
    plate = sc["plate"].get("selected")
    if sc.get("set3d"):
        from . import locations3d
        engine = b.get("engine") or cfg(cx.s).get("video_engine") or DEFAULT_FILM_VIDEO
        plate = locations3d.plate_for(sc, b, engine=engine, image=dict(zip(("width", "height"), cx.size["video"])))
        base, need = plate, present
    elif i == 0 or not prev or b.get("start_from") == "set":
        base, need = plate, present
    elif not b["cut"]:
        base, need = prev, [c for c in present if c not in prev_present] or (b.get("new_in_frame") or [])
    elif prev_present <= set(present):
        base, need = prev, [c for c in present if c not in prev_present] or present[:1]
    else:
        base, need = plate, present
    images = [cx.abs(base)] if base else []
    for cid in need:
        costume = _costume_file(sc, cid)
        images += [cx.abs(costume)] if costume else cx.ref_photos(cid, 1)
    return images[:3]


LIKENESS_MIN = 0.3      # SFace cosine: below this a face no longer reads as the actor (measured 2026-11-29)


def likeness(cx: _Ctx, path: str, present: list[str]) -> dict:
    """{cid: best face similarity to that actor's photos} for the people in a picture; a person whose face is not
    found (back of the head, profile) is left out rather than failed."""
    try:
        from . import detect
        refs = {cid: cx.ref_photos(cid, 4) for cid in present}
        faces = detect.analyze(path, refs).get("faces") or []
    except Exception:
        return {}
    out, used = {}, set()
    pairs = sorted(((f["sims"].get(cid, -1), k, cid) for k, f in enumerate(faces) for cid in present), reverse=True)
    for sim, k, cid in pairs:
        if cid in out or k in used or sim < 0:
            continue
        out[cid], used = round(sim, 3), used | {k}
    return out


LIKENESS_CLOSE = 0.42   # medium shots and closer: a big face must clearly be the actor


def _apply_likeness(cx, cand: dict, path: str, present: list[str], framing: str = "wide") -> dict:
    sims = likeness(cx, path, present)
    cand["likeness"] = sims
    need = LIKENESS_CLOSE if framing in ("medium", "medium close-up", "close-up") else LIKENESS_MIN
    low = [f"Face: {cx.names.get(c, c)} does not look like the actor ({v:.2f})" for c, v in sims.items()
           if v < need]
    if low:
        cand["failed"] = list(cand.get("failed") or []) + low
        cand["passed"] = False
    if sims:   # a closer likeness ranks higher among candidates that pass the same checks
        cand["score"] = round(float(cand.get("score") or 0) + 0.1 * min(sims.values()), 3)
    return cand


REPAIR_PROMPT_SCHEMA = {"type": "object", "required": ["prompt"], "properties": {"prompt": {"type": "string"}}}


def repair_prompt(cx, beat, checks, candidate, refs, pose_note=""):
    """Have a vision-capable writer confirm the visible failures before composing the edit."""
    evidence = [{"check": check["q"], "expected": check.get("expect", True),
                 "reported": (candidate.get("answers") or {}).get(check["q"])}
                for check in checks if check["q"] in (candidate.get("failed") or [])]
    context = json.dumps({"frame_prompt_used": candidate.get("prompt") or beat.get("frame_prompt"),
                          "framing": beat.get("framing"), "facts": beat.get("facts"),
                          "vision_check_evidence": evidence, "reported_failures": candidate.get("failed") or [],
                          "pose_reference": pose_note},
                         ensure_ascii=False)
    ref = checker_ref(cx.s) or f"ollama:{cfg(cx.s)['vision_model']}"
    result = llm.chat(llm.with_choice(cx.s, "vision", ref), "vision", image_prompting.GUIDANCE,
                      "Image 1 is the candidate to edit. Any other images are visual references. Describe only corrections "
                      "supported by the pictures and required by the beat. Return an empty prompt if there is no "
                      "verified correction.\n" + context, REPAIR_PROMPT_SCHEMA, images=refs, temperature=0.2)
    prompt = str(result.get("prompt") or "").strip()
    if not prompt:
        return ""
    if prompt.casefold().startswith(image_prompting.EDIT_START.casefold()):
        return image_prompting.EDIT_START + prompt[len(image_prompting.EDIT_START):]
    return f"{image_prompting.EDIT_START} {prompt}"


class BeatStuck(RuntimeError):
    """A beat that the Director could not get right: production stops there until someone fixes it."""


POSE_NOTE = ("The people match the body poses and positions of the stick figures in the LAST image (an OpenPose map: each "
             "coloured figure is one person, at that place and size; a figure without face points is seen from "
             "BEHIND, back to the camera). Do not draw the stick figures.")


def _pose_map(cx: _Ctx, sc: dict, b: dict) -> str | None:
    """The beat's staging as a stick-figure map (studio/staging.py), or None when staging is off or nobody is in it.
    Measured: on the beat that stopped every baseline Pink Kitchen run (she turns round to face him), the pose map
    made all 8 pictures (Agnes and Qwen) show her turned round; without it none did."""
    if custom := b.get("custom_pose_map"):
        path = cx.abs(custom)
        if not os.path.isfile(path):
            raise ValueError(f"{b['id']}: the uploaded pose map is missing. Replace or remove it before redrawing.")
        return path
    if not cfg(cx.s).get("staging", True) or not b.get("present"):
        return None
    from . import staging
    dest = os.path.join(cx.dir, sc["id"], f"{b['id']}_pose.png")
    try:
        return staging.pose_map(b, sc, cx.size["image"], dest, cx.names)
    except Exception as exc:
        cx.say(f"   (no pose map: {exc})")
        return None


def _film_edit(cx: _Ctx, s: dict, source: str, prompt: str, images: list[str], seed: int, n: int,
               dest_dir: str, stem: str, beat: dict) -> list[str]:
    """Draw with the chosen model while retaining established automatic defaults."""
    if not source or (source in FILM_IMAGE_CHOICES and not cx.image_source):
        return gen_edit(s, prompt, images, seed, cx.size["image"], n, dest_dir, stem)
    return render_model_images(cx, source, prompt, images, seed, n, dest_dir, stem, beat["id"])


def image_billing_problem(s, source):
    from . import agnes, cloud
    if cloud.is_image_source(source) and not agnes.free_image_source(source):
        connection, _ = cloud.resolve_image(s, source)
        if not cloud._is_local(connection):
            return "This API model has no pre-generation price quote. Generation is blocked to prevent an unapproved charge."
    return ""


def render_model_images(cx, source, prompt, images, seed, n, dest_dir, stem, operation):
    from . import cloud, jobs, openart_images
    s = copy.deepcopy(cx.s)
    s["image"]["width"], s["image"]["height"] = map(int, cx.size["image"])
    source = ("img:" + source) if source.startswith("agnes:") else source
    if source == "local":
        source = "qwen_2511" if images else "zimage"
    problem = image_billing_problem(s, source)
    if problem:
        raise ValueError(problem)
    external = cloud.is_image_source(source) or openart_images.is_source(source)
    if not external and source not in LOCAL_IMAGE_MODELS:
        raise ValueError("Choose a connected image model.")
    c = None if external else _comfy(s)
    images = [path for path in images if path and os.path.isfile(path)]
    ref_names, init = [], None
    if source in {"qwen_2511", "qwen_refs"}:
        if not images:
            raise ValueError("Upload a reference picture to use this image-edit model.")
        refs = images if len(images) <= 3 else [*images[:2], images[-1]]
        ref_names = [c.upload(path, f"film_{stem}_{i}.png") for i, path in enumerate(refs)]
    elif c and images:
        init = c.upload(images[0], f"film_{stem}_init.png")
    items = jobs._render_images(cx.job, s, c, source, prompt, seed, n, [], f"film/{stem}",
                                ref_images=ref_names, init_image=init, denoise=0.85 if init else 1.0,
                                ref_files=[store.rel(p) for p in images], openart_approval=cx.openart_approval,
                                shot_id=operation, sid=cx.sid, eid=cx.eid,
                                aspect=cfg(s).get("aspect") or cx.style.get("aspect") or "9:16",
                                label=f"Film {operation}")
    return jobs._save_outputs(c, items, dest_dir, f"{stem}_")

def _draw_rounds(cx: _Ctx, sc: dict, i: int, kf: dict, checks: list[dict]):
    """Up to `rounds` tries: a fresh draw, then repairs of the closest picture."""
    b = sc["beats"][i]
    wardrobe = {c["id"]: c.get("wardrobe", "") for c in sc.get("cast") or []}
    images = [path for path in _beat_inputs(cx, sc, i) if os.path.isfile(path)]
    conf = cfg(cx.s)
    pose = _pose_map(cx, sc, b)
    pose_note = ("Match the body poses and positions in the last reference image. Use it only for pose and staging, "
                 "not for identity, clothing or background." if b.get("custom_pose_map") else POSE_NOTE)
    image_settings = with_beat_image_model(cx.s, b)
    configured = cfg(cx.s).get("image_source") or ""
    source = str(cx.image_source or b.get("image_model") or (configured if configured not in FILM_IMAGE_CHOICES else ""))
    if not images:
        if cx.image_source and kf.get("selected") and os.path.isfile(cx.abs(kf["selected"])):
            images.append(cx.abs(kf["selected"]))
        elif not source or (source in {"qwen_refs", "qwen_2511"} and not pose):
            raise ValueError(f"{b['id']}: upload or select a set or reference picture first.")
    prompt = keyframe_prompt(sc, b, cx.chars, wardrobe, i == 0, edit=bool(images))
    if sc.get('set3d'):
        prompt += (' Image 1 is the exact rendered room and camera for this beat. Keep its canvas, crop, lens, '
                   'walls, window and furniture fixed. Add only the specified people at the required framing; '
                   'do not move or reframe the background to fit them.')
    if pose:
        if source in {"zimage", "flux_lora", "flux2_klein"} and (b.get("custom_pose_map") or any(
                fact.get("pose") for fact in b.get("facts") or [])):
            raise ValueError("Use Qwen Image Edit or a model with image references to follow the selected pose map.")
        b["pose_map"] = store.rel(pose)
        images = images + [pose]
        prompt += " " + pose_note
    else:
        b.pop("pose_map", None)
    kf["prompt"] = prompt
    for rnd in range(1 if cx.image_source else int(conf["rounds"])):
        cx.job.check()
        best = pick(kf["candidates"])
        tag = f"{b['id']}_a{kf.get('attempt', 0)}r{rnd}_{cx.seed}"
        if rnd and best:
            # Repair the closest picture instead of drawing new ones: fixing one or two things in an otherwise
            # right picture succeeds far more often than a fresh draw getting everything right at once.
            refs = [cx.abs(best["file"])] + [path for path in images[1:2] if path != pose]
            if pose:
                refs.append(pose)
            try:
                fix = repair_prompt(cx, b, checks, best, refs, pose_note if pose else "")
            except llm.LLMError as exc:
                cx.say(f"{b['id']}: could not verify a correction ({exc})")
                break
            if not fix:
                cx.say(f"{b['id']}: no visible correction could be verified")
                break
            cx.say(f"{b['id']}: repairing the closest picture (try {rnd + 1}) - {fix[:160]}")
            paths = _film_edit(cx, image_settings, source, fix, refs, cx.seed + 101 * (i + 1) + 7 * rnd,
                               conf["candidates"], os.path.join(cx.dir, sc["id"]), tag, b)
        else:
            cx.say(f"{b['id']}: drawing {conf['candidates']} pictures (try {rnd + 1}) - {b['text'][:80]}")
            paths = _film_edit(cx, image_settings, source, prompt, images, cx.seed + 101 * (i + 1) + 7 * rnd + 31 * kf.get("attempt", 0),
                               conf["candidates"], os.path.join(cx.dir, sc["id"]), tag, b)
        composite_metadata = {}
        if sc.get("set3d"):
            from . import locations3d
            pasted = []
            for raw in paths:
                try:
                    path, evidence = locations3d.paste_keyframe(cx.job, sc, b, raw,
                        actor_refs={cid: cx.ref_photos(cid, 4) for cid in b.get('present') or []})
                except (ValueError, RuntimeError) as exc:
                    # Preserve the failed picture for diagnosis without selecting an uncomposited room.
                    reason = '3D actor preparation: ' + str(exc)
                    kf['candidates'].append({'file': store.rel(raw), 'passed': False, 'failed': [reason],
                                             'preprocessing_failed': True, 'generator': source})
                    cx.say(f'{b["id"]}: {reason}')
                    continue
                pasted.append(path)
                composite_metadata[path] = evidence
            paths = pasted
        res = _check_images(cx, [(p, checks) for p in paths]) if paths else []
        for p, r in zip(paths, res):
            sc_ = _apply_likeness(cx, score(checks, r["answers"]), p, b.get("present") or [], b.get("framing") or "wide")
            kf["candidates"].append({"file": store.rel(p), **sc_,
                                     "answers": {c["q"]: a for c, a in zip(checks, r["answers"])}, **({"composite3d": composite_metadata[p]} if p in composite_metadata else {})})
            cx.say(f"   {os.path.basename(p)}: " + ("passed" if sc_["passed"] else "failed: " + "; ".join(sc_["failed"])[:200]))
        best = pick(kf["candidates"])
        kf["selected"] = best["file"] if best and not best.get('preprocessing_failed') else None
        kf["status"] = "passed" if best and best["passed"] else "failing"
        kf["approved"] = False
        cx.save()
        if kf["status"] == "passed":
            return True
    return False


DIRECTOR_SYSTEM = """You are the film's Director. A beat's picture keeps failing its checks. Look at the closest
picture (image 1) and the picture it was made from (image 2), read which checks failed, and fix the BEAT so the
image model can get it right. Think like a director staging actors in a real room:
- Depth: to look at someone you must face them. A person facing the camera cannot see someone standing behind them;
  they must turn around (facing away from the camera, or side-on toward them).
- Image editing keeps what it is given: when the previous picture holds a pose that is far from the new one (she
  faces the camera, she must now face the back of the room), start from the empty set and the costumes instead
  (start_from "set") and describe the whole new picture.
- Use the image-prompt guidance for frame_prompt. Keep the crop and attributes already working unless the beat
  requires a change. The next redraw starts from the continuity image or the empty set and costumes, as selected by
  start_from. Write the prompt for that input and use the failed result as evidence.
- Preserve any explicit body pose from the beat facts (for example sitting_chair, kneeling, crouching or lying_side).
- Keep the story of the beat. Change facts only when they are physically impossible or contradict the story (for
  example 'facing right' for someone who must look at a person on the left).
- give_up only when the beat cannot work as written; then ask the user one short question.
- Write everything in ENGLISH, whatever language the story or the user uses."""

DIRECTOR_SCHEMA = {"type": "object", "required": ["diagnosis", "frame_prompt", "facts", "start_from", "give_up",
                                                  "question"],
                   "properties": {
                       "diagnosis": {"type": "string"},
                       "frame_prompt": {"type": "string"},
                       "facts": {"type": "array", "items": {"type": "object",
                                                            "required": ["who", "looks_at", "feeling", "where", "facing"],
                                                            "properties": {"who": {"type": "string"},
                                                                           "looks_at": {"type": "string"},
                                                                           "feeling": {"type": "string"},
                                                                           "where": {"type": "string"},
                                                                           "pose": {"type": "string", "enum": list(staging.POSE_TYPES)},
                                                                           "facing": {"type": "string", "enum": [
                                                                               "camera", "away", "left", "right"]}}}},
                       "start_from": {"type": "string", "enum": ["previous", "set"]},
                       "give_up": {"type": "boolean"},
                       "question": {"type": "string"}}}


def _director_llm(s, user, images):
    return llm.chat(s, "planner", DIRECTOR_SYSTEM + "\n\n" + image_prompting.GUIDANCE, user, DIRECTOR_SCHEMA, images=images, temperature=0.3)


def director_fix(cx: _Ctx, sc: dict, i: int, kf: dict) -> dict:
    """Ask the Director to restage a failing beat; apply its changes to the beat. Returns its answer."""
    b = sc["beats"][i]
    best = pick(kf["candidates"]) or {}
    start = (_beat_inputs(cx, sc, i) or [None])[0]
    prev = sc["beats"][i - 1] if i else None
    user = json.dumps({
        "story_so_far": [x["text"] for x in sc["beats"][:i]], "this_beat": b["text"],
        "next_beat": sc["beats"][i + 1]["text"] if i + 1 < len(sc["beats"]) else "",
        "scene_blocking": sc.get("blocking"), "cast": {c["id"]: c.get("wardrobe") for c in sc.get("cast") or []},
        "names": cx.names, "framing": b["framing"], "new_shot": b["cut"],
        "previous_beat_facts": (prev or {}).get("facts"), "facts": b.get("facts"),
        "frame_prompt_used": b.get("frame_prompt"), "start_from_now": b.get("start_from") or "previous",
        "failed_checks": best.get("failed"), "reported_check_answers": best.get("answers"), "pictures_tried": len(kf.get("candidates") or []),
    }, ensure_ascii=False)
    images = [cx.abs(best["file"])] if best.get("file") else []
    if start:
        images.append(start)
    ans = _director_llm(cx.s, "Image 1 = closest failing picture, image 2 = the picture it was edited from.\n" + user,
                        images)
    known = set(cx.names)
    old_facts = {f.get("who"): f for f in b.get("facts") or []}
    facts = [{**old_facts.get(f.get("who"), {}), **f,
              "looks_at": f.get("looks_at") if f.get("looks_at") in known | {"camera"} else ""}
             for f in ans.get("facts") or [] if f.get("who") in known]
    for fact in facts:
        if fact.get("pose") not in staging.POSE_TYPES:
            fact.pop("pose", None)
    note = {"at": time.time(), "diagnosis": (ans.get("diagnosis") or "")[:600], "give_up": bool(ans.get("give_up")),
            "question": (ans.get("question") or "")[:300], "picture": best.get("file")}
    if not ans.get("give_up"):
        if (ans.get("frame_prompt") or "").strip():
            b["frame_prompt"] = ans["frame_prompt"].strip()[:2000]
        if facts:
            b["facts"] = facts
        b["start_from"] = ans.get("start_from") if ans.get("start_from") in ("previous", "set") else "previous"
        note["changed"] = {"frame_prompt": b["frame_prompt"][:300], "start_from": b["start_from"],
                           "facts": facts_to_text(b.get("facts"))}
    b.setdefault("director_notes", []).append(note)
    _director_message(cx, b, note)
    cx.save()
    return note


def _director_message(cx: _Ctx, b: dict, note: dict):
    """Show the Director's work in its chat panel, with the picture it looked at."""
    if note["give_up"]:
        text = (f"I stopped at beat {b['id']} ({b['text']}). {note['diagnosis']} "
                f"{note['question'] or 'Tell me how you want this moment staged.'}")
    else:
        text = (f"Beat {b['id']} ({b['text']}) kept failing: {note['diagnosis']} I restaged it "
                f"({'from the empty set' if b.get('start_from') == 'set' else 'from the previous picture'}): "
                f"{b['frame_prompt'][:300]} Drawing it again.")
    turn = {"role": "assistant", "content": text, "actions": [], "choices": [], "at": time.time(),
            "artifacts": [{"type": "image", "file": note["picture"], "label": f"{b['id']}: closest picture so far"}]
            if note.get("picture") else []}

    def add(ep):
        d = ep.setdefault("director", {"messages": []})
        d["messages"] = ((d.get("messages") or []) + [turn])[-60:]
    try:
        store.update_episode(cx.sid, cx.eid, add)
    except Exception:
        pass


def make_keyframe(cx: _Ctx, sc: dict, i: int, force=False) -> dict:
    """Draw one beat until its picture passes. When the tries run out, the Director restages the beat and it is drawn
    again; if that fails too, production STOPS here (BeatStuck): nothing later is drawn on a wrong picture."""
    b = sc["beats"][i]
    kf = b["keyframe"]
    if not force and kf.get("selected") and (kf.get("status") == "passed" or kf.get("approved")):
        return kf
    if force or kf.get("status") == "stuck":
        kf["earlier"] = (kf.get("earlier") or []) + (kf.get("candidates") or [])
        kf["candidates"] = []
        kf.pop("manual", None)
    kf["status"] = "drawing"
    attempts = 0 if cx.image_source else int(cfg(cx.s).get("director_attempts", 2))
    for attempt in range(attempts + 1):
        kf["attempt"] = attempt
        checks = all_checks(b, cx.names, sc) + style_checks(cx.style)
        if _draw_rounds(cx, sc, i, kf, checks):
            return kf
        if attempt == attempts:
            break
        cx.say(f"⚠ {b['id']}: no picture passed. Asking the Director to restage the beat...")
        try:
            note = director_fix(cx, sc, i, kf)
        except llm.LLMError as exc:
            cx.say(f"   the Director could not be reached: {exc}")
            break
        cx.say(f"   Director: {note['diagnosis'][:300]}")
        if note["give_up"]:
            break
        kf["earlier"] = (kf.get("earlier") or []) + kf["candidates"]   # the beat changed: old scores do not apply
        kf["candidates"] = []
    kf["status"] = "stuck"
    cx.save()
    last = (b.get("director_notes") or [{}])[-1]
    raise BeatStuck(f"Stopped at beat {b['id']} ({b['text']}): no picture passed its checks"
                    + (f". Director: {last.get('diagnosis')}" if last.get("diagnosis") else "")
                    + (f" {last.get('question')}" if last.get("question") else "")
                    + ". Edit the beat (or pick a picture yourself) and press Make film to continue from here.")


def dependents(film: dict, beat_ids) -> list[str]:
    """The beats to redraw with these: every later beat is an edit of the picture before it, so a redrawn beat
    takes the rest of its scene with it (the room, clothes and faces flow down the chain)."""
    out = []
    for sc in film["scenes"]:
        hit = False
        for b in sc["beats"]:
            hit = hit or b["id"] in beat_ids
            if hit:
                out.append(b["id"])
    return out


def _progress(cx: _Ctx, done: int, total: int):
    if hasattr(cx.job, "progress"):
        cx.job.progress = [done, total]


def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    name = "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"
    for path in (f"/usr/share/fonts/truetype/dejavu/{name}", name):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap(draw, text: str, font, width: int, lines: int) -> list[str]:
    words, out, cur = (text or "").split(), [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= width:
            cur = test
        else:
            out.append(cur)
            cur = w
        if len(out) == lines:
            break
    if cur and len(out) < lines:
        out.append(cur)
    if len(out) == lines and " ".join(out) != " ".join(words):
        out[-1] = out[-1].rstrip(".,;") + "…"
    return out


def storyboard_page(film: dict, title: str, dest: str, panel_w: int = 360) -> str | None:
    """One comic-book page of the film: every beat's chosen picture as a numbered panel in film order, with its
    caption under it; scenes start a new row with their title; a stopped or failing beat gets a red frame."""
    from PIL import Image, ImageDraw
    panels = []
    for sc in film.get("scenes") or []:
        for n, b in enumerate(sc.get("beats") or [], 1):
            panels.append((sc, n, b))
    if not panels:
        return None
    first = next((store.abs_media(b["keyframe"]["selected"]) for _, _, b in panels
                  if (b.get("keyframe") or {}).get("selected")), None)
    ratio = 16 / 9
    if first and os.path.exists(first):
        with Image.open(first) as im:
            ratio = im.height / im.width
    ph = int(panel_w * ratio)
    cols = 4 if ratio > 1 else 3
    gutter, cap_h, head_h, scene_h = 18, 64, 110, 40
    f_title, f_scene, f_num, f_cap = _font(34, True), _font(22, True), _font(20, True), _font(16)
    # layout: rows per scene
    rows = []
    for sc in film.get("scenes") or []:
        beats = sc.get("beats") or []
        for k in range(0, len(beats), cols):
            rows.append((sc if k == 0 else None, [(sc, k + j + 1, b) for j, b in enumerate(beats[k:k + cols])]))
    width = cols * panel_w + (cols + 1) * gutter
    height = head_h + sum((scene_h if sc else 0) + ph + cap_h + gutter for sc, _ in rows) + gutter
    page = Image.new("RGB", (width, height), (250, 248, 242))
    d = ImageDraw.Draw(page)
    d.text((gutter, 24), title or "Storyboard", font=f_title, fill=(20, 20, 20))
    brief = _wrap(d, film.get("brief") or "", f_cap, width - 2 * gutter, 2)
    for k, line in enumerate(brief):
        d.text((gutter, 66 + 20 * k), line, font=f_cap, fill=(90, 90, 90))
    y = head_h
    for sc, row in rows:
        if sc:
            d.text((gutter, y + 8), f"{sc.get('id')}  {sc.get('title') or ''}", font=f_scene, fill=(20, 20, 20))
            y += scene_h
        for j, (s_, n, b) in enumerate(row):
            x = gutter + j * (panel_w + gutter)
            kf = b.get("keyframe") or {}
            path = store.abs_media(kf["selected"]) if kf.get("selected") else None
            if path and os.path.exists(path):
                with Image.open(path) as im:
                    page.paste(im.convert("RGB").resize((panel_w, ph)), (x, y))
            else:
                d.rectangle((x, y, x + panel_w, y + ph), fill=(225, 222, 215))
                d.text((x + 16, y + ph // 2 - 10), "not drawn yet", font=f_cap, fill=(120, 120, 120))
            bad = kf.get("status") in ("stuck", "failing")
            d.rectangle((x - 2, y - 2, x + panel_w + 1, y + ph + 1), outline=(200, 30, 30) if bad else (20, 20, 20),
                        width=4 if bad else 3)
            # number badge
            d.rectangle((x, y, x + 40, y + 30), fill=(20, 20, 20))
            d.text((x + 8, y + 4), str(n), font=f_num, fill=(255, 255, 255))
            if kf.get("status") == "stuck":
                d.rectangle((x + panel_w - 150, y, x + panel_w, y + 30), fill=(200, 30, 30))
                d.text((x + panel_w - 142, y + 6), "stopped here", font=f_cap, fill=(255, 255, 255))
            shot = "new shot" if b.get("cut") else "same shot"
            cap = f"{b.get('text') or ''} ({b.get('framing') or ''}, {shot})"
            for k, line in enumerate(_wrap(d, cap, f_cap, panel_w, 3)):
                d.text((x, y + ph + 6 + 19 * k), line, font=f_cap, fill=(30, 30, 30))
        y += ph + cap_h + gutter
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    page.save(dest, quality=90)
    return dest


def make_storyboard(cx: _Ctx) -> str | None:
    """The storyboard page, made again whenever pictures change (kept in film["storyboard"])."""
    try:
        dest = os.path.join(cx.dir, "out", f"storyboard_{cx.seed}.jpg")
        title = (store.get_episode(cx.sid, cx.eid) or {}).get("title") or cx.film.get("title") or "Storyboard"
        if storyboard_page(cx.film, title, dest):
            cx.film["storyboard"] = store.rel(dest)
            cx.save()
            return dest
    except Exception as exc:
        cx.say(f"(storyboard not made: {exc})")
    return None


def make_keyframes(cx: _Ctx, beat_ids=None, force=False, exact=False):
    """Draw missing keyframes; with beat_ids, redraw those and every later beat of their scenes. The storyboard page
    is made at the end, and also when a beat stops the film (it then shows where)."""
    if not exact:
        make_plates(cx)
        for sc in cx.film["scenes"]:
            make_costumes(cx, sc)
    redo = set(beat_ids or []) if exact else (set(dependents(cx.film, beat_ids)) if beat_ids else set())
    todo = [(sc, i) for sc in cx.film["scenes"] for i, b in enumerate(sc["beats"]) if not redo or b["id"] in redo]
    try:
        for n, (sc, i) in enumerate(todo):
            _progress(cx, n, len(todo))
            b = sc["beats"][i]
            make_keyframe(cx, sc, i, force=force or b["id"] in redo)
    finally:
        make_storyboard(cx)
    _progress(cx, len(todo), len(todo))


def on_screen_lines(b: dict) -> list[dict]:
    """Lines spoken by someone in the picture (their mouth must move); other lines are voice-over."""
    return [d for d in b.get("dialogue") or [] if d.get("speaker") in (b.get("present") or [])
            and str(d.get("line") or "").strip()]


def _beat_voice(cx: _Ctx, b: dict) -> str | None:
    """The beat's on-screen lines joined into one track (0.3 s apart) for LTX to act to, or None."""
    files = [cx.abs(d["audio"]) for d in on_screen_lines(b) if d.get("audio") and os.path.exists(cx.abs(d["audio"]))]
    if not files:
        return None
    if len(files) == 1:
        return files[0]
    dest = os.path.join(cx.dir, "voices", f"{b['id']}_lines.wav")
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    ins = sum((["-i", f] for f in files), [])
    graph = "".join(f"[{k}:a]apad=pad_dur=0.3[a{k}];" for k in range(len(files))) + \
        "".join(f"[a{k}]" for k in range(len(files))) + f"concat=n={len(files)}:v=0:a=1[a]"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *ins, "-filter_complex", graph, "-map", "[a]", dest], check=True)
    return dest


def _talk_audio(cx, lines, destination, seconds, speaker=None):
    inputs = ["-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono"]
    filters, labels, cursor = [], ["[0:a]"], 0.0
    for line in lines:
        path = cx.abs(line["audio"])
        start = line.get("start", cursor)
        cursor = max(cursor, start + duration_of(path) + .3)
        if speaker is not None and speaker != line["speaker"]:
            continue
        inputs += ["-i", path]
        index = len(labels)
        filters.append(f"[{index}:a]aresample=16000,aformat=channel_layouts=mono,adelay={round(start * 1000)}:all=1[line{index}]")
        labels.append(f"[line{index}]")
    graph = ";".join(filters + ["".join(labels) + f"amix=inputs={len(labels)}:normalize=0[mix]"])
    subprocess.run([cx.s["ffmpeg"], "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[mix]",
                    "-t", str(seconds), destination], check=True)


def talk_duration(cx, lines):
    """End of the last line on the same clock used by the audio mixer."""
    end = 0.0
    for line in lines:
        start = line.get("start", end + .3 if end else 0.0)
        end = max(end, start + duration_of(cx.abs(line["audio"])))
    return end


def _infinitetalk_beat(cx, sc, b, first, dest, seconds, seed):
    import tempfile
    from . import film_video, lipsync_engine, media

    present = list(dict.fromkeys(b.get("present") or []))
    if not 1 <= len(present) <= 2:
        raise ValueError(f"{b['id']}: choose a beat with one or two visible people for InfiniteTalk.")
    lines = on_screen_lines(b)
    if not lines or any(not line.get("audio") or not os.path.isfile(cx.abs(line["audio"])) for line in lines):
        raise ValueError(f"{b['id']}: add voiced dialogue for an on-screen speaker before using InfiniteTalk.")
    seconds = max(seconds, talk_duration(cx, lines) + .1)
    fps = int(cx.s["infinitetalk"]["fps"])
    frames = math.ceil(seconds * fps)
    seconds = frames / fps
    c = _comfy(cx.s)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="film_talk_") as work:
        first = cx.abs(first)
        prefix = os.path.splitext(os.path.basename(dest))[0]
        mixed = os.path.join(work, "mixed.wav")
        _talk_audio(cx, lines, mixed, seconds)
        if sc.get('set3d'):
            shutil.copy2(mixed, os.path.splitext(dest)[0] + '.input.wav')
        tracks, masks = [c.upload(mixed, f"{prefix}_voice.wav")], None
        if len(present) == 2:
            positions = {item["id"]: item.get("side") for item in sc.get("positions") or []}
            characters = [{"id": cid, "position": positions.get(cid)} for cid in present]
            paths, how = lipsync_engine.speaker_masks(
                first, characters, [[cid] for cid in present], work,
                refs={cid: cx.ref_photos(cid, 4) for cid in present}, size=workflows.infinitetalk_size(cx.s))
            cx.say(f"{b['id']}: separating speaker regions by {how}")
            masks = tuple(c.upload(path, f"{prefix}_mask{i}.png") for i, path in enumerate(paths))
            tracks = []
            for i, cid in enumerate(present):
                voice = os.path.join(work, f"speaker{i}.wav")
                _talk_audio(cx, lines, voice, seconds, speaker=cid)
                tracks.append(c.upload(voice, f"{prefix}_speaker{i}.wav"))
        prompt = film_video.prompt_for(b, cx.names, _look(cx.style), [line["speaker"] for line in lines])
        workflow = workflows.infinitetalk(cx.s, c.upload(first, f"{prefix}_first.png"), tracks[0],
                                           prompt, frames, seed, f"film/{prefix}",
                                           audio2=tracks[1] if masks else None, masks=masks)
        if sc.get('set3d'):
            from .locations3d import run_comfy
            result = run_comfy(cx.job, c, workflow)
        else:
            result = c.run(workflow, cancel=lambda: cx.job.cancel_flag)
        silent = os.path.join(work, "silent.mp4")
        c.download(result["videos"][0], silent)
        media._run([cx.s["ffmpeg"], "-v", "error", "-y", "-i", silent, "-i", mixed, "-map", "0:v:0",
                    "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac", "-t", str(seconds), dest])
    return seconds


class OverBudget(RuntimeError):
    """The next paid clip would take the film job past its credit budget."""


def make_clips(cx: _Ctx, beat_ids=None, force=False):
    default_engine = cfg(cx.s).get("video_engine") or DEFAULT_FILM_VIDEO
    spent, budget, price = 0, int(cfg(cx.s).get("credit_budget") or CREDIT_BUDGET), 0
    jobs_ = []
    for sc in cx.film["scenes"]:
        by = {b["id"]: b for b in sc["beats"]}
        for cp in clip_plan(sc):
            b = by[cp["beat"]]
            if beat_ids and b["id"] not in beat_ids:
                continue
            if b["clip"].get("locked"):
                cx.say(f"{b['id']}: locked take retained. Unlock before rerendering.")
                continue
            engine = b.get("engine") or default_engine
            if engine not in FILM_VIDEO_CHOICES:
                cx.say(f"{b['id']}: use Generate take in the shot editor to render with {engine}.")
                continue
            if b["clip"].get("file") and not force and not b["clip"].get("stale"):
                expected = _clip_key(b, by.get(cp["to"]), engine)
                previous = b["clip"].get("from") or []
                same_inputs = previous == expected or (previous == expected[:2]
                                                       and (b["clip"].get("engine") or default_engine) == engine)
                if same_inputs:
                    continue
            first = b["keyframe"].get("selected")
            last = by[cp["to"]]["keyframe"].get("selected") if cp["to"] else None
            ready = first and (b["keyframe"].get("approved") or b["keyframe"].get("status") == "passed")
            next_ready = not cp["to"] or (last and (by[cp["to"]]["keyframe"].get("approved")
                                                       or by[cp["to"]]["keyframe"].get("status") == "passed"))
            if not ready or not next_ready:
                cx.say(f"⚠ {b['id']}: picture must pass its checks or be approved before video; no video made")
                continue
            jobs_.append((sc, b, cp, first, last, by.get(cp["to"]), engine))
    engines = {item[-1] for item in jobs_}
    if "vivix" in engines:
        from . import film_video
        price = film_video.vivix_quote("9:16" if cx.size["image"][0] < cx.size["image"][1] else "16:9")
    if engines.intersection({"ltx", "infinitetalk"}):
        make_voices(cx)          # the spoken lines drive the mouths, so they exist before the video
    for n, (sc, b, cp, first, last, nb, engine) in enumerate(jobs_, 1):
        cx.job.check()
        _progress(cx, n - 1, len(jobs_))
        cx.say(f"[{n}/{len(jobs_)}] {b['id']}: {'moving to ' + cp['to'] if cp['to'] else 'holding'} "
               f"for {cp['seconds']:.1f}s - {b['motion'][:80]}")
        dest = os.path.join(cx.dir, sc["id"], f"{b['id']}_clip_{engine}_{cx.seed}_{time.time_ns()}.mp4")
        for attempt in range(2):
            got = _render_beat_clip(cx, engine, sc, b, nb, cp, first, last, dest, n + 97 * attempt, spent, budget, price)
            spent = got["spent"]
            faces = _clip_faces(cx, dest, b, nb)
            clean = _clip_clean(cx, dest)
            if (faces["ok"] and clean["ok"]) or attempt:
                break
            why = faces["worst"] and f"a face drifts from the actor in the video ({faces['worst']})"
            why = why or f"the video blends two pictures or cuts at {clean['at']}s"
            cx.say(f"   {b['id']}: {why}; making it again")
        seconds, voice = got["seconds"], got["voice"]
        history = copy.deepcopy(clip_history(b))
        clip = {"file": store.rel(dest), "mode": cp["mode"], "to": cp["to"], "seconds": seconds,
                "from": _clip_key(b, nb, engine), "trim": None, "trim_manual": None, "checks": [], "engine": engine,
                "lipsync": bool(voice), "faces": faces["sims"]}
        if got.get('composite3d'):
            clip['composite3d'] = got['composite3d']
        history.append(copy.deepcopy(clip))
        clip["history"], clip["selected"] = history, clip["file"]
        b["clip"] = clip
        cx.save()
    # Check the movement against the beats (one GPU swap for all clips).
    if jobs_:
        _check_clips(cx, [(sc, b, nb) for sc, b, _, _, _, nb, _ in jobs_])


def _render_beat_clip(cx: _Ctx, engine: str, sc, b, nb, cp, first, last, dest, n, spent, budget, price) -> dict:
    """Render one beat's clip with the chosen engine. Returns {seconds, voice, spent}."""
    seconds, voice = cp["seconds"], None
    output = dest
    if engine == 'wan_fun_control' and not sc.get('set3d'):
        raise ValueError('Wan Fun Control needs a saved 3D location and rendered camera passes')
    if sc.get('set3d'):
        from . import locations3d
        if engine == 'ltx':
            from . import film_video
            voice = _beat_voice(cx, b)
            if voice:
                seconds = max(seconds, round(duration_of(voice) + .5, 2))
                if duration_of(voice) > film_video.MAX_SECONDS:
                    raise ValueError('Split this spoken line into shorter beats before rendering its 3D camera')
        elif engine == 'infinitetalk':
            if int(cx.s['infinitetalk']['fps']) != 25:
                raise ValueError('The approved InfiniteTalk camera path requires native25fps')
            seconds = max(seconds, talk_duration(cx, on_screen_lines(b)) + .1)
        if engine == 'wan_fun_control' and last:
            raise ValueError('Fun Control uses a starting picture and camera depth; choose first picture only')
        locations3d.prepare_video(cx, sc, b, engine, seconds, nb if last else None)
        dest = os.path.splitext(output)[0] + f'_model_{cx.seed + n}.mp4'
    if engine == "vivix":
        from . import film_video
        if spent + price > budget:
            raise OverBudget(f"Stopped before {b['id']}: the next Vivix clip ({price} credits) would pass this "
                             f"job's budget of {budget} credits ({spent} spent). Make video again to continue.")
        hi = (720, 1280) if cx.size["video"][0] < cx.size["video"][1] else (1280, 720)
        seconds = film_video.render_vivix(cx.job, cx.s, clip_prompt(b, cx.style, cx.names, nb), cx.abs(first),
                                          cx.abs(last) if last else None, seconds, dest, hi)
        spent += price
        cx.film["credits_spent"] = int(cx.film.get("credits_spent") or 0) + price
        cx.say(f"   Vivix: {price} credits ({spent} this job, budget {budget})")
    elif engine == "infinitetalk":
        seconds = _infinitetalk_beat(cx, sc, b, first, dest, seconds, cx.seed + n)
        voice = True
    elif engine == "ltx":
        from . import film_video
        voice = _beat_voice(cx, b)
        if voice:                               # the clip lasts as long as the line, plus a breath
            seconds = max(seconds, round(duration_of(voice) + 0.5, 2))
        film_video.render_clip(cx.s, film_video.prompt_for(b, cx.names, _look(cx.style),
                                                           [d["speaker"] for d in on_screen_lines(b)],
                                                           gaze=gaze_text(b, cx.names, nb)),
                               cx.abs(first), cx.abs(last) if last else None, seconds, cx.seed + n, dest,
                               cx.size["video"], voice=voice, **({'job': cx.job} if sc.get('set3d') else {}))
    elif sc.get('set3d') and engine in {'wan', 'wan_fun_control'}:
        locations3d.render_wan(cx, b, first, last, seconds, dest, cx.seed + n,
                               clip_prompt(b, cx.style, cx.names, nb), control=engine == 'wan_fun_control')
    else:
        render_clip(cx.s, clip_prompt(b, cx.style, cx.names, nb), cx.abs(first), cx.abs(last) if last else None,
                    seconds, cx.size["video"], cx.seed + n, dest)
    result = {"seconds": seconds, "voice": voice, "spent": spent}
    if sc.get('set3d'):
        from . import media
        media.size_video(cx.s['ffmpeg'], cx.s['ffprobe'], dest, *cx.size['video'])
        startup = {'image': cx.abs(first), 'audio': os.path.splitext(dest)[0] + '.input.wav'} if engine == 'infinitetalk' else None
        pasted, metadata = locations3d.paste_video(cx.job, b, dest, cx.s, **({'startup_hold': startup} if startup else {}))
        shutil.copy2(pasted, output)
        result['composite3d'] = metadata
        result['seconds'] = metadata['frames'] / metadata['fps']
        cx.video3d = {**getattr(cx, 'video3d', {}), b['id']: metadata}
    return result


def _clip_clean(cx: _Ctx, path: str) -> dict:
    """One clean shot all the way through? Vivix once laid a ghostly close-up over a medium shot for 1.5 s."""
    try:
        d = duration_of(path) or 2.0
        times = [round(d * f, 2) for f in (0.25, 0.5, 0.75)]
        imgs = [frame_at(path, t, path.replace(".mp4", f"_clean{t:.2f}.jpg")) for t in times]
        ans = check_many(cx.s, [(img, [{"q": CLEAN_Q, "expect": True}]) for img in imgs])
    except Exception:
        return {"ok": True, "at": None}
    bad = [t for t, a in zip(times, ans) if a and a[0] is False]
    return {"ok": not bad, "at": bad[0] if bad else None}


def _clip_faces(cx: _Ctx, path: str, b: dict, nb: dict | None) -> dict:
    """Do the faces in the video still look like the actors? Two frames (30% and 70%); a face found below
    LIKENESS_MIN fails. Faces not found (turned away, too small) do not count against it."""
    present = sorted(set(b.get("present") or []) | set((nb or {}).get("present") or []))
    sims = {}
    try:
        d = duration_of(path) or 2.0
        for t in (d * 0.3, d * 0.7):
            img = frame_at(path, t, path.replace(".mp4", f"_face{t:.2f}.jpg"))
            for cid, v in likeness(cx, img, present).items():
                sims[cid] = min(v, sims.get(cid, 1.0))
    except Exception:
        return {"ok": True, "sims": {}, "worst": ""}
    low = {c: v for c, v in sims.items() if v < LIKENESS_MIN}
    worst = ", ".join(f"{cx.names.get(c, c)} {v:.2f}" for c, v in low.items())
    return {"ok": not low, "sims": sims, "worst": worst}


def _clip_key(b, nb, engine=""):
    return [b["keyframe"].get("selected"), (nb or {}).get("keyframe", {}).get("selected") if nb else None,
            engine or b.get("engine") or ""]


def _check_clips(cx: _Ctx, items):
    for sc, b, nb in items:
        clip = b["clip"]
        path = cx.abs(clip["file"])
        dur = duration_of(path) or clip["seconds"]
        if clip["mode"] == "hold":
            checks = all_checks(b, cx.names, sc)
            times = [round(t, 2) for t in _frange(0.5, dur - 0.05, 0.4)]
        else:   # moving between two approved pictures: sanity in the middle (one clean shot, no text)
            checks = [{"q": CLEAN_Q, "expect": True, "auto": True}] + default_checks(nb or b, cx.names)[-1:]
            times = [round(dur * f, 2) for f in (0.35, 0.65)]
        samples = []
        cx.job.check()
        imgs = [frame_at(path, t, path.replace(".mp4", f"_t{t:.2f}.jpg")) for t in times]
        for t, img, ans in zip(times, imgs, check_many(cx.s, [(img, checks) for img in imgs])):
            ok = score(checks, ans)
            samples.append((t, ok["passed"]))
            clip["checks"].append({"t": t, **ok, "frame": store.rel(img)})
        if clip["mode"] == "hold":
            cut = trim_point(samples)
            clip["trim"] = round(cut, 2) if cut is not None else None
            if cut is not None:
                cx.say(f"   {b['id']}: the picture drifts from the beat after {cut:.1f}s; trimmed there")
        bad = [c for c in clip["checks"] if not c["passed"]]
        clip["status"] = "passed" if not bad or clip["mode"] == "hold" else "check"
        for item in clip.get("history") or []:
            if item.get("file") == clip.get("file"):
                item.update({k: copy.deepcopy(v) for k, v in clip.items() if k not in ("history", "selected")})
                break
        if bad and clip["mode"] != "hold":
            cx.say(f"   ⚠ {b['id']}: mid-move frames failed ({'; '.join(bad[0]['failed'])[:160]})")
        cx.save()


def _frange(a, b, step):
    t = a
    while t <= b + 1e-6:
        yield t
        t += step


def make_voices(cx: _Ctx, beat_id=None):
    """Voice every dialogue line (VoiceStudio, the studio's per-character voices). Placed at its beat's start."""
    from . import dialogue
    lines = [(b, d) for _, _, b in beats(cx.film) if not beat_id or b["id"] == beat_id
             for d in b.get("dialogue") or []]
    if not lines:
        return
    cache = {}
    free_gpu(cx.s)          # the video model fills the 3090; VoiceStudio ran out of memory mid-line without this
    for b, d in lines:
        cx.job.check()
        try:
            _ensure_voice(cx, d["speaker"])
            ref, ref_text = dialogue.voice_reference(cx.job, cx.s, cx.sid, d["speaker"])
            hit, _ = dialogue.voice_line(cx.job, cx.s, cx.sid, cx.eid, ref, ref_text, d["line"],
                                         d.get("emotion", ""), cache)
        except Exception as exc:          # a missing voice never stops a film: the line stays silent
            cx.say(f"⚠ {b['id']}: no voice for {cx.names.get(d['speaker'], d['speaker'])}'s line ({exc}); left silent")
            continue
        d["audio"] = hit["file"]
        d["audio_s"] = hit.get("duration")
    cx.save()


def _ensure_voice(cx: _Ctx, cid: str):
    """A character without a voice gets a voice description from their look, so VoiceStudio can design one."""
    c = store.get_character(cx.sid, cid) or {}
    v = c.get("voice") or {}
    if v.get("file") or (v.get("description") or "").strip():
        return
    look = (c.get("appearance") or "").lower()
    who = "woman" if re.search(r"\b(woman|girl|female|she)\b", look) else "man" if re.search(r"\b(man|boy|male|he)\b", look) else "adult"
    age = re.search(r"\b(late|early|mid)[- ]?(\d0)s\b|\b(\d0)s\b", look)
    desc = f"a natural, warm speaking voice of a {who}" + (f" in their {age.group(0)}" if age else "") + \
        ", clear and expressive, conversational"
    v["description"] = desc
    store.save_character(cx.sid, {**c, "voice": v}, bump=False)
    cx.say(f"{cx.names.get(cid, cid)} had no voice: designing one ({desc}).")


def segments(film: dict) -> list[dict]:
    """The cut: every clip in order with in/out points. A first-last-frame clip that continues the previous clip of
    the same setup drops its first frame (it is the previous clip's last frame)."""
    out = []
    for sc in film["scenes"]:
        prev_to = None
        for b in sc["beats"]:
            clip = b.get("clip") or {}
            if not clip.get("file"):
                continue
            start = clip.get("trim_in_manual", 1.0 / FPS_OUT if prev_to == b["id"] else 0.0)
            end = clip.get("trim_manual") if clip.get("trim_manual") is not None else clip.get("trim")
            out.append({"beat": b["id"], "file": clip["file"], "start": start, "end": end})
            prev_to = clip.get("to")
    return out


def cut(cx: _Ctx, music: bool = True):
    segs = segments(cx.film)
    if not segs:
        raise ValueError("No video clips yet: make the keyframes and the video first")
    out_dir = os.path.join(cx.dir, "out")
    os.makedirs(out_dir, exist_ok=True)
    w, h = cx.size["video"]
    if any((b.get("clip") or {}).get("engine") == "vivix" for _, _, b in beats(cx.film)):
        w, h = (720, 1280) if w < h else (1280, 720)        # Vivix is 720p: do not throw that away in the cut
    inputs, chains = [], []
    for i, sg in enumerate(segs):
        inputs += ["-i", cx.abs(sg["file"])]
        trim = f"trim=start={sg['start']:.4f}" + (f":end={sg['end']:.3f}" if sg["end"] else "")
        atrim = f"atrim=start={sg['start']:.4f}" + (f":end={sg['end']:.3f}" if sg["end"] else "")
        chains.append(f"[{i}:v]{trim},setpts=PTS-STARTPTS,fps={FPS_OUT},scale={w}:{h},setsar=1[v{i}]")
        # each clip's own sound (LTX: the lip-synced line or room silence); a silent Wan clip gets silence
        src = f"[{i}:a]" if has_audio(cx.abs(sg["file"])) else \
            f"anullsrc=r=48000:cl=stereo,atrim=0:{(sg['end'] or duration_of(cx.abs(sg['file']))):.3f}[n{i}];[n{i}]"
        chains.append(f"{src}{atrim},asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[s{i}]")
    graph = ";".join(chains) + ";" + "".join(f"[v{i}][s{i}]" for i in range(len(segs))) + \
        f"concat=n={len(segs)}:v=1:a=1[vv][a];[vv]format=yuv420p[v]"
    silent = os.path.join(out_dir, f"picture_{cx.seed}.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", graph, "-map", "[v]", "-map", "[a]",
                    "-c:v", "libx264", "-crf", "18", "-c:a", "aac", "-b:a", "192k", silent], check=True)
    total = duration_of(silent)
    # Beat start times on the cut, for dialogue placement.
    starts, t = {}, 0.0
    for sg in segs:
        starts[sg["beat"]] = t
        t += ((sg["end"] or duration_of(cx.abs(sg["file"]))) - sg["start"])
    audio = []
    for _, _, b in beats(cx.film):
        baked = (b.get("clip") or {}).get("lipsync")
        for d in b.get("dialogue") or []:
            if baked and d in on_screen_lines(b):
                continue                            # already in the clip's own sound, in sync with the mouth
            if d.get("audio") and b["id"] in starts:
                audio.append((cx.abs(d["audio"]), starts[b["id"]] + 0.2))
    score_file = (cx.film.get("music") or {}).get("file")
    if music and not score_file:
        score_file = make_music(cx, total)
    final = os.path.join(out_dir, f"film_{cx.seed}.mp4")
    mix_in, mix = ["-i", silent], ["[0:a]volume=1.0[a0]"]
    k = 1
    if score_file:
        mix_in += ["-i", cx.abs(score_file)]
        vol = 0.35 if audio else 0.8
        mix.append(f"[{k}:a]atrim=0:{total:.3f},volume={vol},afade=t=out:st={max(0, total - 0.8):.2f}:d=0.8[a{k}]")
        k += 1
    for path, at in audio:
        mix_in += ["-i", path]
        mix.append(f"[{k}:a]adelay={int(at * 1000)}|{int(at * 1000)}[a{k}]")
        k += 1
    if mix:
        graph = ";".join(mix) + ";" + "".join(f"[a{i}]" for i in range(0, k)) + \
            f"amix=inputs={k}:normalize=0,atrim=0:{total:.3f}[a]"
        subprocess.run(["ffmpeg", "-v", "error", "-y", *mix_in, "-filter_complex", graph, "-map", "0:v", "-map",
                        "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", final], check=True)
    else:
        shutil.copy(silent, final)
    cx.film["output"] = {"file": store.rel(final), "seconds": round(duration_of(final), 2), "made": time.time()}
    cx.save()
    cx.say(f"Film: {store.rel(final)} ({cx.film['output']['seconds']}s)")
    return final


def make_music(cx: _Ctx, seconds: float) -> str | None:
    """A short ACE-Step score for the cut (local). Mood from the brief; skipped if ACE-Step is not installed."""
    c = _comfy(cx.s)
    if not c.has_node("TextEncodeAceStepAudio1.5"):
        return None
    tags = (cx.film.get("music") or {}).get("tags") or "light cinematic underscore, warm, gentle, film score"
    dur = max(6.0, round(seconds + 1, 1))
    wf = {
        "1": {"class_type": "UNETLoader", "inputs": {"unet_name": "acestep_v1.5_turbo.safetensors", "weight_dtype": "default"}},
        "2": {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["1", 0], "shift": 3}},
        "3": {"class_type": "DualCLIPLoader", "inputs": {"clip_name1": "qwen_0.6b_ace15.safetensors",
                                                        "clip_name2": "qwen_1.7b_ace15.safetensors", "type": "ace", "device": "default"}},
        "4": {"class_type": "VAELoader", "inputs": {"vae_name": "ace_1.5_vae.safetensors"}},
        "5": {"class_type": "TextEncodeAceStepAudio1.5", "inputs": {
            "clip": ["3", 0], "tags": tags + ", instrumental, no vocals", "lyrics": "[Instrumental]", "seed": cx.seed,
            "bpm": 100, "duration": dur, "timesignature": "4", "language": "en", "keyscale": "C major",
            "generate_audio_codes": True, "cfg_scale": 2.0, "temperature": 0.85, "top_p": 0.9, "top_k": 0, "min_p": 0.0}},
        "6": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        "7": {"class_type": "EmptyAceStep1.5LatentAudio", "inputs": {"seconds": dur, "batch_size": 1}},
        "8": {"class_type": "KSampler", "inputs": {"model": ["2", 0], "positive": ["5", 0], "negative": ["6", 0],
                                                  "latent_image": ["7", 0], "seed": cx.seed, "steps": 8, "cfg": 1,
                                                  "sampler_name": "euler", "scheduler": "simple", "denoise": 1}},
        "9": {"class_type": "VAEDecodeAudio", "inputs": {"samples": ["8", 0], "vae": ["4", 0]}},
        "10": {"class_type": "SaveAudio", "inputs": {"audio": ["9", 0], "filename_prefix": "film/score"}},
    }
    cx.say(f"Scoring {dur:.0f}s of music ({tags})...")
    try:
        res = c.run(wf)
    except Exception as exc:
        cx.say(f"⚠ no music: {exc}")
        return None
    dest = os.path.join(cx.dir, "out", f"score_{cx.seed}.flac")
    c.download(res["audios"][0], dest)
    cx.film["music"] = {**(cx.film.get("music") or {}), "file": store.rel(dest), "tags": tags}
    cx.save()
    return store.rel(dest)


# ── job entry points (jobs.QUEUE.submit) ───────────────────────────────

def job_plan(job, sid, eid, brief=""):
    s = settings_mod.load()
    b = store.bible(sid)
    ep = store.get_episode(sid, eid)
    brief = (brief or (ep.get("film") or {}).get("brief") or ep.get("story") or "").strip()
    if not brief:
        raise ValueError("Write what happens in the film first")
    cast = [{"id": c["id"], "name": c.get("name") or c["id"], "appearance": c.get("appearance") or ""}
            for c in (b.get("characters") or {}).values()]
    job.say(f"Planning beats with {llm.describe(s, 'planner')}...")
    bank = costume_bank(ep.get("film"))
    if bank:
        job.say("Keeping the costumes already made for " + ", ".join(sorted(bank)))
    film = plan(s, brief, cast, b.get("style") or {}, (b.get("style") or {}).get("aspect") or "9:16", costumes=bank)
    for key in ("bench", "director_control"):          # settings of the film itself survive a re-plan
        if key in (ep.get("film") or {}):
            film[key] = ep["film"][key]

    def apply(e):
        e["film"] = film
    store.update_episode(sid, eid, apply)
    n = sum(len(sc["beats"]) for sc in film["scenes"])
    job.say(f"{len(film['scenes'])} scene(s), {n} beats.")


def job_keyframes(job, sid, eid, beat_ids=None, force=False, exact=False, source=None, openart_approval=None):
    cx = _Ctx(job, sid, eid)
    # Keep the job's selected provider and one-use credit authorization available to
    # _draw_rounds/_film_edit, matching jobs.job_frames_once's worker contract.
    cx.image_source = source or ""
    cx.openart_approval = openart_approval
    make_keyframes(cx, beat_ids=beat_ids or None, force=force, exact=exact)


def job_plates(job, sid, eid, scene_id=None):
    cx = _Ctx(job, sid, eid)
    for sc in cx.film["scenes"]:
        if not scene_id or sc["id"] == scene_id:
            sc["plate"]["selected"] = None
    make_plates(cx)


def job_clips(job, sid, eid, beat_ids=None, force=False):
    cx = _Ctx(job, sid, eid)
    make_clips(cx, beat_ids=beat_ids or None, force=force)


def job_cut(job, sid, eid, music=True):
    cx = _Ctx(job, sid, eid)
    make_voices(cx)
    cut(cx, music=music)


def animatic(cx: _Ctx) -> str:
    """Render a stills-only animatic from approved beat pictures and any existing dialogue/music audio."""
    items = []
    for sc, _, b in beats(cx.film):
        kf = b.get("keyframe") or {}
        image = kf.get("selected")
        if not image or not (kf.get("approved") or kf.get("status") == "passed"):
            raise ValueError(f"{b['id']}: picture must pass its checks or be approved before making an animatic")
        path = cx.abs(image)
        if not os.path.isfile(path):
            raise ValueError(f"{b['id']}: selected picture is missing")
        items.append((sc, b, path, max(0.4, float(b.get("duration") or 1.5))))
    if not items:
        raise ValueError("Plan beats and make their pictures before making an animatic")
    w, h = cx.size["video"]
    out_dir = os.path.join(cx.dir, "out")
    os.makedirs(out_dir, exist_ok=True)
    inputs, filters = [], []
    starts, t = {}, 0.0
    for i, (sc, b, path, seconds) in enumerate(items):
        inputs += ["-loop", "1", "-t", f"{seconds:.3f}", "-i", path]
        filters.append(f"[{i}:v]scale={w}:{h}:force_original_aspect_ratio=decrease,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,"
                       f"setsar=1,fps={FPS_OUT},trim=duration={seconds:.3f},setpts=PTS-STARTPTS[v{i}]")
        starts[b["id"]] = t
        t += seconds
    filters.append("".join(f"[v{i}]" for i in range(len(items))) + f"concat=n={len(items)}:v=1:a=0,format=yuv420p[v]")
    silent = os.path.join(out_dir, f"animatic_silent_{cx.seed}.mp4")
    subprocess.run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(filters),
                    "-map", "[v]", "-an", "-c:v", "libx264", "-crf", "20", "-r", str(FPS_OUT), silent], check=True)
    audio_inputs, mix, n = ["-i", silent], [f"anullsrc=r=48000:cl=stereo,atrim=duration={t:.3f}[a0]"], 1
    for _, b, _, _ in items:
        for d in b.get("dialogue") or []:
            if d.get("audio") and os.path.isfile(cx.abs(d["audio"])):
                audio_inputs += ["-i", cx.abs(d["audio"])]
                delay = int(starts[b["id"]] * 1000 + 200)
                mix.append(f"[{n}:a]adelay={delay}|{delay}[a{n}]")
                n += 1
    music = (cx.film.get("music") or {}).get("file")
    if music and os.path.isfile(cx.abs(music)):
        audio_inputs += ["-i", cx.abs(music)]
        mix.append(f"[{n}:a]atrim=0:{t:.3f},volume=0.5[a{n}]")
        n += 1
    final = os.path.join(out_dir, f"animatic_{cx.seed}.mp4")
    graph = ";".join(mix) + ";" + "".join(f"[a{i}]" for i in range(n)) + \
        f"amix=inputs={n}:normalize=0,atrim=0:{t:.3f}[a]"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *audio_inputs, "-filter_complex", graph,
                    "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", final], check=True)
    cx.film["animatic"] = {"file": store.rel(final), "seconds": round(duration_of(final), 2), "made": time.time()}
    cx.save()
    cx.say(f"Animatic: {store.rel(final)} ({cx.film['animatic']['seconds']}s)")
    return final


def job_animatic(job, sid, eid):
    animatic(_Ctx(job, sid, eid))


def job_make(job, sid, eid, brief=""):
    """Everything: plan (if there are no beats yet), set, keyframes, video, voices, cut."""
    ep = store.get_episode(sid, eid)
    if brief or not (ep.get("film") or {}).get("scenes"):
        job_plan(job, sid, eid, brief)
    cx = _Ctx(job, sid, eid)
    make_keyframes(cx)
    make_clips(cx)
    make_voices(cx)
    from . import film_cut
    film_cut.render(job, sid, eid)
