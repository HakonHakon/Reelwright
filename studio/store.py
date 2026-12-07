"""File-backed store for series, bible entries and episodes.

Layout (all JSON, editable by hand):
    studio_data/series/<sid>/series.json
    studio_data/series/<sid>/bible/style.json
    studio_data/series/<sid>/bible/props.json
    studio_data/series/<sid>/bible/characters/<cid>/character.json  (+ refs/, sheet/, voice file)
    studio_data/series/<sid>/bible/locations/<lid>/location.json    (+ plates/)
    studio_data/series/<sid>/episodes/<eid>/episode.json            (+ frames/, takes/, uploads/, out/)
"""

import copy
import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import threading
import uuid

from . import settings as _settings

_lock = threading.RLock()


def now() -> str:
    return _dt.datetime.now().isoformat(timespec="seconds")


def slug(text: str, fallback: str = "item") -> str:
    s = re.sub(r"[^a-z0-9]+", "_", (text or "").lower()).strip("_")
    return s[:40] or fallback


def root() -> str:
    return os.path.join(_settings.DATA_ROOT, "series")


def series_dir(sid: str) -> str:
    return os.path.join(root(), sid)


def _series_order_path() -> str:
    return os.path.join(root(), ".project-order.json")


def _series_updated(sid: str, fallback: str) -> tuple[str, float]:
    """Return the newest project-metadata modification time without scanning generated media."""
    latest = 0.0
    ignored_dirs = {"backups", "frames", "out", "plates", "refs", "sheet", "takes", "uploads", "voice"}
    for current, dirs, files in os.walk(series_dir(sid)):
        dirs[:] = [name for name in dirs if name not in ignored_dirs and not name.startswith(".")]
        for name in files:
            if not name.endswith(".json"):
                continue
            try:
                latest = max(latest, os.path.getmtime(os.path.join(current, name)))
            except OSError:
                continue
    if not latest:
        return fallback, 0.0
    return _dt.datetime.fromtimestamp(latest).isoformat(timespec="microseconds"), latest


def bible_dir(sid: str) -> str:
    return os.path.join(series_dir(sid), "bible")


def char_dir(sid: str, cid: str) -> str:
    return os.path.join(bible_dir(sid), "characters", cid)


def loc_dir(sid: str, lid: str) -> str:
    return os.path.join(bible_dir(sid), "locations", lid)


def ep_dir(sid: str, eid: str) -> str:
    return os.path.join(series_dir(sid), "episodes", eid)


def _read(path: str, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return copy.deepcopy(default)


def _write(path: str, data) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def _unique(base: str, existing) -> str:
    cand, n = base, 2
    while cand in existing:
        cand = f"{base}_{n}"
        n += 1
    return cand


# ── Series ──────────────────────────────────────────────────────────────

DEFAULT_STYLE = {
    # Live action by default: cast actors are real people, and an animated default turned their likeness LoRAs into
    # cartoons in projects made without a brief. A brief or the Director's edit_style sets an animated look.
    "look": "photorealistic live-action film, real human faces, natural skin texture, true-to-life proportions, "
            "shallow depth of field",
    "grade": "warm cinematic colour grade, gentle contrast",
    "aspect": "16:9",
    "negative": "cartoon, 3D render, CGI, animation, anime, illustration, text, watermark, logo, subtitles, "
                "deformed hands, extra fingers",
    "music_policy": "no music in shots; score added at the cut",
    "default_frame_source": "qwen_2511",     # falls back to Z-Image text for shots with no visible face
    "default_engine": "infinitetalk",
    "version": 1,
}


def list_series() -> list[dict]:
    out = []
    if os.path.isdir(root()):
        for sid in sorted(os.listdir(root())):
            if sid.startswith("."):
                continue
            s = _read(os.path.join(series_dir(sid), "series.json"))
            if s:
                updated, updated_ts = _series_updated(sid, s.get("created", ""))
                s = {**s, "updated": updated, "_updated_ts": updated_ts}
                out.append(s)
    order = _read(_series_order_path())
    if isinstance(order, list):
        rank = {sid: index for index, sid in enumerate(order) if isinstance(sid, str)}
        out.sort(key=lambda s: (s["id"] not in rank, rank.get(s["id"], 0), -s["_updated_ts"]))
    else:
        out.sort(key=lambda s: (s["_updated_ts"], s.get("created", ""), s["id"]), reverse=True)
    for series in out:
        series.pop("_updated_ts", None)
    return out


def save_series_order(ids: list[str]) -> list[str]:
    if not isinstance(ids, list) or not all(isinstance(sid, str) for sid in ids):
        raise ValueError("Project order must be a list of project IDs.")
    with _lock:
        existing = {series["id"] for series in list_series()}
        if len(ids) != len(existing) or len(set(ids)) != len(ids) or set(ids) != existing:
            raise ValueError("Project order must include every project exactly once.")
        _write(_series_order_path(), ids)
    return ids


def create_series(name: str, production_type: str = "series") -> dict:
    if production_type not in {"series", "movie"}:
        raise ValueError("Production type must be 'series' or 'movie'.")
    with _lock:
        existing = {s["id"] for s in list_series()}
        sid = _unique(slug(name, "series"), existing)
        s = {"id": sid, "name": name or sid, "created": now(), "production_type": production_type}
        _write(os.path.join(series_dir(sid), "series.json"), s)
        _write(os.path.join(bible_dir(sid), "style.json"),
               {**DEFAULT_STYLE, **_settings.load().get("style_defaults", {})})
        _write(os.path.join(bible_dir(sid), "props.json"), [])
        order = _read(_series_order_path())
        if isinstance(order, list):
            _write(_series_order_path(), [sid, *(item for item in order if item != sid)])
        return s


def get_series(sid: str) -> dict | None:
    return _read(os.path.join(series_dir(sid), "series.json"))


# ── Bible ───────────────────────────────────────────────────────────────

def get_style(sid: str) -> dict:
    return {**DEFAULT_STYLE, **(_read(os.path.join(bible_dir(sid), "style.json"), {}) or {})}


def save_style(sid: str, style: dict) -> dict:
    with _lock:
        cur = get_style(sid)
        style = {**cur, **style, "version": int(cur.get("version", 1)) + 1}
        _write(os.path.join(bible_dir(sid), "style.json"), style)
    if style.get("aspect") and style.get("aspect") != cur.get("aspect"):
        for ep in list_episodes(sid):
            update_episode(sid, ep["id"], lambda e: apply_aspect(e, style["aspect"]))
    return style


def apply_aspect(e: dict, aspect: str) -> dict:
    """Give the episode frame and video sizes in the project's shape. An episode whose sizes someone set by hand
    (not from an aspect) keeps them; 16:9 needs no override. Without this a 9:16 project exported vertical takes
    onto the default 1024x576 landscape canvas, a small strip between black bars."""
    if (e.get("video") or e.get("image")) and not e.get("sizes_from_aspect"):
        return e
    sizes = _settings.sizes_for_aspect(aspect, _settings.load())
    if not sizes or aspect == "16:9":
        for key in ("video", "image", "sizes_from_aspect"):
            if e.get("sizes_from_aspect"):
                e.pop(key, None)
        return e
    e["video"], e["image"], e["sizes_from_aspect"] = sizes["video"], sizes["image"], aspect
    return e


def get_props(sid: str) -> list:
    return _read(os.path.join(bible_dir(sid), "props.json"), []) or []


def save_props(sid: str, props: list) -> None:
    _write(os.path.join(bible_dir(sid), "props.json"), props)


def new_character(name: str, **fields) -> dict:
    c = {
        "id": slug(name, "character"), "name": name, "trigger": "",
        "appearance": "", "outfits": {"default": ""}, "default_outfit": "default",
        "acting_notes": "", "never_change": [],
        "image_lora": {"name": "", "strength": 0.9, "model_family": "flux1"},
        "video_lora": {"name": "", "strength": 0.8},
        "voice": {"file": "", "wpm": 140, "description": ""},
        "frame_source": "",          # "" = inherit series default
        "refs": [], "sheet": [], "version": 1, "draft": False,
    }
    c.update({k: v for k, v in fields.items() if v is not None})
    return c


def list_characters(sid: str) -> list[dict]:
    base = os.path.join(bible_dir(sid), "characters")
    out = []
    if os.path.isdir(base):
        for cid in sorted(os.listdir(base)):
            if cid.startswith("."):
                continue
            c = _read(os.path.join(base, cid, "character.json"))
            if c:
                out.append(c)
    return out


def get_character(sid: str, cid: str) -> dict | None:
    return _read(os.path.join(char_dir(sid, cid), "character.json"))


def save_character(sid: str, c: dict, bump: bool = True) -> dict:
    with _lock:
        if not c.get("id"):
            c["id"] = _unique(slug(c.get("name"), "character"), {x["id"] for x in list_characters(sid)})
        cur = get_character(sid, c["id"])
        if cur and bump:
            c["version"] = int(cur.get("version", 1)) + 1
        _write(os.path.join(char_dir(sid, c["id"]), "character.json"), c)
        return c


def new_location(name: str, **fields) -> dict:
    loc = {
        "id": slug(name, "location"), "name": name, "description": "",
        "variants": {"day": ""}, "palette": "", "ambience": "",
        "plates": {}, "candidates": [], "version": 1, "draft": False,
    }
    loc.update({k: v for k, v in fields.items() if v is not None})
    return loc


def list_locations(sid: str) -> list[dict]:
    base = os.path.join(bible_dir(sid), "locations")
    out = []
    if os.path.isdir(base):
        for lid in sorted(os.listdir(base)):
            if lid.startswith("."):
                continue
            loc = _read(os.path.join(base, lid, "location.json"))
            if loc:
                out.append(loc)
    return out


def get_location(sid: str, lid: str) -> dict | None:
    return _read(os.path.join(loc_dir(sid, lid), "location.json"))


def save_location(sid: str, loc: dict, bump: bool = True) -> dict:
    with _lock:
        if not loc.get("id"):
            loc["id"] = _unique(slug(loc.get("name"), "location"), {x["id"] for x in list_locations(sid)})
        cur = get_location(sid, loc["id"])
        if cur and bump:
            loc["version"] = int(cur.get("version", 1)) + 1
        _write(os.path.join(loc_dir(sid, loc["id"]), "location.json"), loc)
        return loc


def resolve_character_id(chars: dict, key) -> str | None:
    """Map a shot/scene character reference to a live bible id.

    Exact id first, then a case-insensitive id, then the one character whose name (or its slug)
    matches. So 'Sam' from the planner, or a 'sam' left behind after that character was deleted and
    another one renamed to Sam, still finds the character now called Sam."""
    if not key:
        return None
    if key in chars:
        return key
    k = str(key).strip().lower()
    for cid in chars:
        if cid.lower() == k:
            return cid
    ks = slug(k, "")
    hits = [cid for cid, c in chars.items()
            if (c.get("name") or "").strip().lower() == k or (ks and slug(c.get("name"), "") == ks)]
    return hits[0] if len(hits) == 1 else None


def find_character(chars: dict, key) -> dict | None:
    cid = resolve_character_id(chars, key)
    return chars.get(cid) if cid else None


def normalize_cast(chars: dict, item: dict) -> bool:
    """Rewrite a scene's or shot's character ids and dialogue speakers to live bible ids and drop
    duplicate cast entries. Unknown ids are kept so a character re-created later can still match.
    Returns True when anything changed."""
    changed = False
    if isinstance(item.get("characters"), list):
        seen, cast = set(), []
        for ch in item["characters"]:
            cid = resolve_character_id(chars, ch.get("id")) or ch.get("id")
            if cid != ch.get("id"):
                ch["id"], changed = cid, True
            if cid in seen:
                changed = True
                continue
            seen.add(cid)
            cast.append(ch)
        item["characters"] = cast
    for d in item.get("dialogue") or []:
        cid = resolve_character_id(chars, d.get("speaker")) if isinstance(d, dict) else None
        if cid and cid != d.get("speaker"):
            d["speaker"], changed = cid, True
    return changed


def relink_characters(sid: str) -> int:
    """After characters are created, renamed or deleted, point every episode's scenes and shots at
    the live bible ids. Returns the number of scenes/shots that changed."""
    chars = {c["id"]: c for c in list_characters(sid)}
    total = 0
    for ep in list_episodes(sid):
        with _lock:
            e = get_episode(sid, ep["id"])
            if e is None:
                continue
            n = sum(normalize_cast(chars, item) for item in (e.get("scenes") or []) + (e.get("shots") or []))
            if n:
                _write(os.path.join(ep_dir(sid, ep["id"]), "episode.json"), e)
        total += n
    return total


def bible(sid: str) -> dict:
    return {
        "style": get_style(sid),
        "characters": {c["id"]: c for c in list_characters(sid)},
        "locations": {l["id"]: l for l in list_locations(sid)},
        "props": get_props(sid),
    }


def bible_signature(b: dict, shot: dict) -> str:
    """Hash the bible dependencies and the shot's actual prompt inputs for stale detection."""
    parts = [f"style:{b['style'].get('version', 1)}"]
    loc = b["locations"].get(shot.get("location_id") or "")
    if loc:
        parts.append(f"loc:{loc['id']}:{loc.get('version', 1)}")
    for ch in shot.get("characters", []):
        c = find_character(b["characters"], ch.get("id"))
        if c:
            parts.append(f"char:{c['id']}:{c.get('version', 1)}")
    inputs = {key: shot.get(key) for key in (
        "first_frame", "screen_text", "framing", "camera", "characters", "location_id", "time_of_day",
        "action", "image_prompt_override", "image_prompt_extra", "setting_override")}
    parts.append(json.dumps(inputs, sort_keys=True, ensure_ascii=False))
    return hashlib.sha1("|".join(parts).encode()).hexdigest()[:12]


# ── Episodes ────────────────────────────────────────────────────────────

def list_episodes(sid: str) -> list[dict]:
    base = os.path.join(series_dir(sid), "episodes")
    out = []
    if os.path.isdir(base):
        for eid in sorted(os.listdir(base)):
            if eid.startswith("."):
                continue
            e = _read(os.path.join(base, eid, "episode.json"))
            if e:
                film = e.get("film") if isinstance(e.get("film"), dict) else {}
                film_scenes = film.get("scenes") if isinstance(film.get("scenes"), list) else []
                film_beats = sum(len(scene.get("beats") or []) for scene in film_scenes if isinstance(scene, dict))
                out.append({k: e.get(k) for k in ("id", "title", "created")} | {
                    "shots": len(e.get("shots", [])), "has_film": bool(film), "film_beats": film_beats,
                })
    return out


def _rewrite_prefix(node, old: str, new: str) -> None:
    """Rewrite media paths that belong to one episode. Bible paths must be left alone."""
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str):
                if old in value:
                    node[key] = value.replace(old, new)
            else:
                _rewrite_prefix(value, old, new)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            if isinstance(value, str):
                if old in value:
                    node[i] = value.replace(old, new)
            else:
                _rewrite_prefix(value, old, new)


def _clone_ignore(_directory, names):
    return [n for n in names if n in ("episode.json", "backups") or n.endswith(".tmp") or n.startswith(".deleted")]


def clone_episode(sid: str, eid: str, title: str | None = None) -> dict:
    """Copy an episode, including frames, takes and the cut, under a new id.

    Paths that point into this episode are rewritten. Bible references are not.
    Internal backups are not copied."""
    with _lock:
        src = get_episode(sid, eid)
        if src is None:
            raise KeyError(eid)
        existing = {e["id"] for e in list_episodes(sid)}
        title = (title or f"{src.get('title') or eid} copy").strip() or f"{eid} copy"
        new_id = _unique(slug(title, "episode"), existing)
        data = copy.deepcopy(src)
        data["id"] = new_id
        data["title"] = title
        data["created"] = now()
        old = f"series/{sid}/episodes/{eid}/"
        new = f"series/{sid}/episodes/{new_id}/"
        _rewrite_prefix(data, old, new)
        _rewrite_prefix(data, old.replace("/", os.sep), new.replace("/", os.sep))
        dst = ep_dir(sid, new_id)
        try:
            shutil.copytree(ep_dir(sid, eid), dst, ignore=_clone_ignore)
            _write(os.path.join(dst, "episode.json"), data)
        except Exception:
            if os.path.isdir(dst):
                shutil.rmtree(dst, ignore_errors=True)
            raise
        return data


def create_episode(sid: str, title: str) -> dict:
    with _lock:
        existing = {e["id"] for e in list_episodes(sid)}
        eid = _unique(slug(title, "episode"), existing)
        e = {
            "id": eid, "title": title or eid, "created": now(), "story": "",
            "scenes": [], "shots": [],
            "gates": {"shots": False, "frames": False, "animatic": False, "takes": False},
            "stats": {"spf": {}}, "music": {"file": "", "volume": 0.25, "duck": True},
            "outputs": {},
        }
        apply_aspect(e, get_style(sid).get("aspect") or "")
        _write(os.path.join(ep_dir(sid, eid), "episode.json"), e)
        return e


def get_episode(sid: str, eid: str) -> dict | None:
    return _read(os.path.join(ep_dir(sid, eid), "episode.json"))


def save_episode(sid: str, e: dict) -> dict:
    with _lock:
        _write(os.path.join(ep_dir(sid, e["id"]), "episode.json"), e)
        return e


def update_episode(sid: str, eid: str, fn) -> dict:
    """Atomic read-modify-write; fn mutates the episode dict in place."""
    with _lock:
        e = get_episode(sid, eid)
        if e is None:
            raise KeyError(f"episode {sid}/{eid} not found")
        fn(e)
        _write(os.path.join(ep_dir(sid, eid), "episode.json"), e)
        return e


def find_shot(e: dict, shot_id: str) -> dict:
    for s in e.get("shots", []):
        if s["id"] == shot_id:
            return s
    raise KeyError(f"shot {shot_id} not found")


def renumber_shots(e: dict) -> None:
    """Keep ids stable once assets exist; only fill missing ids and order."""
    used = {s["id"] for s in e["shots"] if s.get("id")}
    for i, s in enumerate(e["shots"]):
        s["order"] = i
        if not s.get("id"):
            sc = s.get("scene_id") or "S00"
            n = 1
            while f"{sc}_SH{n:02d}" in used:
                n += 1
            s["id"] = f"{sc}_SH{n:02d}"
            used.add(s["id"])


def rel(path: str) -> str:
    """Path relative to the data root, with forward slashes (for /media URLs)."""
    return os.path.relpath(path, _settings.DATA_ROOT).replace("\\", "/")


def abs_media(relpath: str) -> str:
    p = os.path.abspath(os.path.join(_settings.DATA_ROOT, relpath))
    if os.path.commonpath([p, os.path.abspath(_settings.DATA_ROOT)]) != os.path.abspath(_settings.DATA_ROOT):
        raise ValueError("path escapes data root")
    return p


def archive_dir(path: str) -> None:
    """Recoverable deletion; hidden siblings are excluded from all listings."""
    path = os.path.abspath(path)
    base = os.path.abspath(root())
    if os.path.commonpath([path, base]) != base or path == base:
        raise ValueError("invalid archive path")
    with _lock:
        if not os.path.isdir(path):
            raise KeyError("item not found")
        os.replace(path, os.path.join(os.path.dirname(path),
                   f".deleted_{os.path.basename(path)}_{uuid.uuid4().hex}"))


def remove_assets(group: dict, list_key: str, indices: list[int]) -> None:
    items = group[list_key]
    deleted = set(indices)
    if any(type(i) is not int or i < 0 or i >= len(items) for i in deleted):
        raise ValueError("invalid asset index")
    selected = group.get("selected")
    group[list_key] = [x for i, x in enumerate(items) if i not in deleted]
    if selected is not None:
        group["selected"] = None if selected in deleted else selected - sum(i < selected for i in deleted)
    group["locked"] = False
