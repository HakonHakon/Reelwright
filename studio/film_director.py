"""The Director's control over the beat film (studio/beatfilm.py): every change it can make to beats, scenes, sets,
costumes, pictures and the cut, checked before it is applied, and the pictures it is shown when it is asked.

director.check()/apply() hand the film action types to check()/apply() here. Jobs are started through the
`submit_film(step, **params)` callable the server passes in (steps: plan/make/plates/keyframes/clips/cut/stop)."""
from __future__ import annotations

import json
import math
import os
import re
import uuid

from . import beatfilm, film_cut, settings, staging, store, locations3d

ACTIONS = ["edit_beat", "add_beat", "delete_beat", "move_beat", "pick_picture", "use_picture", "approve_picture",
           "set_scene_location3d", "set_beat_camera", "render_plates",
           "set_beat_engine", "redraw_beat", "remake_beat_video",
           "pick_clip", "trim_clip", "trim_take", "lock_take", "replace_cut_take", "sing_take", "review_word_sync", "make_animatic",
           "edit_cut", "place_line", "set_music", "set_music_volume", "add_title", "make_music", "sync_words",
           "edit_scene", "redraw_set", "redress", "pick_set_picture", "pick_costume_picture",
           "cast_library_character", "lock_character", "unlock_character", "draw_pictures", "make_videos",
           "set_director_control",
           "edit_film", "cut_film", "make_film", "plan_film", "stop_film"]
BEAT_FIELDS = ["text", "frame_prompt", "motion", "duration", "framing", "checks", "facts", "cut", "present",
               "new_in_frame", "start_from", "end_reference", "dialogue", "engine", "image_model"]
SCENE_FIELDS = ["title", "location", "blocking", "positions"]       # plus "wardrobe:<character id>"
FILM_FIELDS = ["brief", "music"]
JOB_ACTIONS = {"redraw_beat", "remake_beat_video", "redraw_set", "redress", "cut_film", "make_film", "plan_film", "render_plates",
               "stop_film", "make_animatic", "make_music", "draw_pictures", "make_videos", "sync_words", "sing_take"}


class Invalid(ValueError):
    pass


# ── lookups ────────────────────────────────────────────────────────────

def _film(e: dict) -> dict:
    return beatfilm.normalize(e.get("film"))


def _object(value):
    config = json.loads(value)
    if not isinstance(config, dict):
        raise ValueError("Use a JSON object for location/camera choices")
    return config


def _beat(film: dict, bid: str):
    try:
        return beatfilm.find_beat(film, bid)
    except KeyError:
        raise Invalid(f"no beat {bid!r} in this film") from None


def _scene(film: dict, scid: str) -> dict:
    sc = next((x for x in film["scenes"] if x["id"] == scid), None)
    if not sc:
        raise Invalid(f"no scene {scid!r} in this film")
    return sc


def _ids(value: str, known: set, what: str) -> list[str]:
    ids = [x.strip() for x in re.split(r"[,\s]+", value or "") if x.strip()]
    bad = [x for x in ids if x not in known]
    if bad:
        raise Invalid(f"unknown character(s) in {what}: {', '.join(bad)}")
    return ids


def dialogue_lines(lines, chars, previous=()):
    if len(lines) > 30:
        raise Invalid("Use up to 30 lines per beat")
    result = []
    for row in lines:
        if not isinstance(row, dict) or row.get("speaker") not in chars or not str(row.get("line") or "").strip():
            raise Invalid("Choose a character and enter text for each dialogue line")
        speaker, text = row["speaker"], str(row["line"]).strip()[:1500]
        old = next((line for line in previous if (line.get("speaker"), line.get("line")) == (speaker, text)), {})
        result.append({**old, "speaker": speaker, "line": text})
        if row.get("start") is not None:
            try:
                result[-1]["start"] = film_cut._duration(row["start"], "Dialogue start", high=5)
            except ValueError as exc:
                raise Invalid(str(exc)) from exc
        else:
            result[-1].pop("start", None)
    return result


def beat_value(field: str, value, chars: set):
    """A beat field from the Director's text (or JSON value), validated."""
    if field == "engine":
        from . import film_manual, openart, openart_mcp
        engine = str(value or "").strip()
        if engine.lower() in ("", "inherit"):
            return ""
        try:
            film_manual.validate_video(engine)
        except (ValueError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
            raise Invalid(str(exc)) from exc
        return engine
    if field == "duration":
        try:
            return round(max(0.0, min(5.0, float(value))), 2)
        except (TypeError, ValueError):
            raise Invalid("duration must be a number of seconds (0-5)") from None
    if field == "framing":
        if str(value).strip() not in beatfilm.FRAMINGS:
            raise Invalid(f"framing must be one of {', '.join(beatfilm.FRAMINGS)}")
        return str(value).strip()
    if field == "cut":
        if isinstance(value, bool):
            return value
        v = str(value).strip().lower()
        if v not in ("true", "false", "yes", "no", "new shot", "same shot"):
            raise Invalid("cut is true (a new shot) or false (the same shot continues)")
        return v in ("true", "yes", "new shot")
    if field == "start_from":
        if str(value).strip() not in ("previous", "set"):
            raise Invalid("start_from is previous or set")
        return str(value).strip()
    if field == "image_model":
        model = str(value).strip()
        if not beatfilm.valid_image_model(model):
            raise Invalid("image_model must be a supported Film image model")
        return model
    if field in ("present", "new_in_frame"):
        return value if isinstance(value, list) and set(value) <= chars else _ids(str(value), chars, field)
    if field == "checks":
        if isinstance(value, list):
            return [{"q": str(c.get("q", ""))[:300], "expect": bool(c.get("expect", True))} for c in value if c.get("q")]
        out = []
        for line in str(value).splitlines():
            m = re.match(r"\s*(yes|no)\s*[:\-]\s*(.+)", line, re.IGNORECASE)
            if m:
                out.append({"q": m.group(2).strip()[:300], "expect": m.group(1).lower() == "yes"})
        if str(value).strip() and not out:
            raise Invalid("checks are lines like 'yes: Is she holding the mug?'")
        return out
    if field == "facts":
        facts = value if isinstance(value, list) else beatfilm.text_to_facts(str(value))
        if not facts:
            raise Invalid("facts are lines like 'maryam -> hakon: shocked @ by the counter' (and facing via edit "
                          "of frame_prompt), one per person")
        for f in facts:
            if f.get("who") not in chars or (f.get("looks_at") or "") not in chars | {"", "camera"}:
                raise Invalid("facts name an unknown character")
            if f.get("facing") and f["facing"] not in beatfilm.FACING_Q:
                raise Invalid("facing is camera, away, left or right")
            if f.get("pose") and f["pose"] not in staging.POSE_TYPES:
                raise Invalid("unknown body pose")
        return facts
    if field == "dialogue":
        if isinstance(value, list):
            lines = value
        else:
            lines = []
            for line in str(value).splitlines():
                m = re.fullmatch(r"\s*([\w-]+)(?:\s*@\s*(\d+(?:\.\d+)?))?\s*:\s*(.+)", line)
                if m:
                    lines.append({"speaker": m.group(1), "start": m.group(2), "line": m.group(3)})
                elif line.strip():
                    raise Invalid("Use 'character_id: line' or 'character_id @ seconds: line'")
        return dialogue_lines(lines, chars)
    return str(value).strip()[:2000]


def _parse_new_beat(value: str, chars: set) -> dict:
    """add_beat value: plain text (what happens) or a JSON object of beat fields."""
    v = (value or "").strip()
    if not v:
        raise Invalid("say what happens in the new beat")
    if v.startswith("{"):
        try:
            data = json.loads(v)
        except ValueError:
            raise Invalid("the new beat is not valid JSON") from None
        beat = {k: beat_value(k, data[k], chars) for k in BEAT_FIELDS if k in data}
        if not beat.get("text"):
            raise Invalid("the new beat needs a text")
        return beat
    return {"text": v[:400], "frame_prompt": v[:2000]}


def _new_id(film: dict, sc: dict) -> str:
    used = {b["id"] for _, _, b in beatfilm.beats(film)}
    n = len(sc["beats"]) + 1
    while f"{sc['id']}_B{n}" in used:
        n += 1
    return f"{sc['id']}_B{n}"


def _candidate(b: dict, value: str) -> str:
    kf = b.get("keyframe") or {}
    cands = [*(kf.get("earlier") or []), *(kf.get("candidates") or [])]
    v = (value or "").strip()
    if v.isdigit() and 1 <= int(v) <= len(cands):
        return cands[int(v) - 1]["file"]
    if any(c["file"] == v for c in cands):
        return v
    raise Invalid(f"beat {b['id']} has {len(cands)} pictures; name one by its number")


def _picture_source(sid: str, film: dict, value: str) -> tuple[str, dict]:
    """Resolve a source beat or an approved character/library reference photo."""
    v = (value or "").strip()
    for _, _, source in beatfilm.beats(film):
        if source["id"] == v:
            path = (source.get("keyframe") or {}).get("selected")
            if path:
                if not os.path.isfile(store.abs_media(path)):
                    raise Invalid(f"beat {v}'s selected picture is no longer available")
                item = next((x for x in [*((source.get("keyframe") or {}).get("candidates") or []),
                                         *((source.get("keyframe") or {}).get("earlier") or [])]
                             if x.get("file") == path), {"file": path})
                return path, item
            raise Invalid(f"beat {v} has no selected picture")
        pictures = [*((source.get("keyframe") or {}).get("candidates") or []),
                    *((source.get("keyframe") or {}).get("earlier") or [])]
        item = next((p for p in pictures if p.get("file") == v), None)
        if item:
            if not os.path.isfile(store.abs_media(v)):
                raise Invalid("that beat picture is no longer available")
            return v, item
    allowed = {p for c in store.list_characters(sid) for p in (c.get("refs") or [])}
    try:
        from . import character_library
        allowed.update(p for c in character_library.list_entries() for p in (c.get("refs") or []))
    except Exception:
        pass
    if v in allowed:
        if not os.path.isfile(store.abs_media(v)):
            raise Invalid("that character-library photo is no longer available")
        return v, {"file": v, "manual": True}
    raise Invalid("use_picture needs a beat ID or a photo from the character library")


# ── check ──────────────────────────────────────────────────────────────

def busy(sid: str, eid: str) -> bool:
    """A film job is working on this episode (it saves its own copy of the film, so edits now would be lost)."""
    from . import jobs
    return any(j.get("kind") == "film" and j.get("status") in ("queued", "running")
               and (j.get("params") or {}).get("sid") == sid and (j.get("params") or {}).get("eid") == eid
               for j in jobs.QUEUE.list())


def check(sid: str, eid: str, kind: str, target: str, field: str, value: str) -> str:
    e = store.get_episode(sid, eid)
    film = _film(e)
    chars = set(store.bible(sid)["characters"])
    if kind in {"set_scene_location3d", "set_beat_camera", "render_plates"}:
        try:
            if kind == "set_scene_location3d":
                config = _object(value)
                scene = _scene(film, target)
                locations3d.bind_scene(scene, config.get("location_id"), config.get("version"),
                                       light=config.get("light"), marks=config.get("marks"), prop_state=config.get('prop_state'))
                return f"Use saved 3D location {config.get('location_id') or 'set pictures'} for {target}"
            if kind == "set_beat_camera":
                config = _object(value)
                scene, _, beat = _beat(film, target)
                if config.get("side", "right_of_axis") != "right_of_axis" or config.get("allow_axis_cross"):
                    raise ValueError("Keep the established axis side; crossing needs the user's explicit camera choice")
                style = store.get_style(sid)
                image = dict(zip(("width", "height"), locations3d.video_size(style)))
                locations3d.set_beat_camera(scene, beat, config, image=image,
                    engine=beat.get("engine") or style.get("film_video") or beatfilm.DEFAULT_FILM_VIDEO)
                return f"Solve {target}'s {config.get('name') or 'framing'} camera with {config.get('preset') or 'locked'} move"
            scenes = [_scene(film, target)] if target else film["scenes"]
            if not any(scene.get("set3d") for scene in scenes):
                raise ValueError("Choose a 3D location before rendering its camera plates")
            return f"Render native camera plates for {target or 'the 3D scenes'}"
        except (OSError, ValueError, TypeError, KeyError) as exc:
            raise Invalid(str(exc)) from exc
    if kind == "review_word_sync":
        from . import film_word_sync
        try:
            film_word_sync.review(film, target, value.strip())
        except ValueError as exc:
            raise Invalid(str(exc)) from exc
        return f"Mark the lip-sync preview {value.strip()}"
    if kind in {"trim_take", "lock_take", "replace_cut_take", "sing_take"}:
        _, _, beat = _beat(film, target)
        try:
            if kind == "trim_take":
                beatfilm.edit_take(beat, trim=json.loads(value))
            elif kind == "lock_take":
                if value.strip().lower() not in ("on", "off"):
                    raise ValueError("Use on or off")
                beatfilm.edit_take(beat, lock=value.strip().lower() == "on")
            elif kind == "replace_cut_take":
                film_cut.replace_take(e, target, film_cut.current(film)["revision"], settings.for_episode(settings.load(), e))
            else:
                from . import film_word_sync
                film_word_sync.song_take_plan(e, target, settings.for_episode(settings.load(), e))
        except (ValueError, TypeError, OSError, film_cut.media.MediaError) as exc:
            raise Invalid(str(exc)) from exc
        return {"trim_take": "Trim selected take", "lock_take": "Set take lock", "replace_cut_take": "Replace take in cut",
                "sing_take": "Generate a local singing take"}[kind] + f" for {target}"
    if kind == "sync_words":
        from . import film_word_sync
        try:
            film_word_sync.plan(e, json.loads(value), target)
        except ValueError as exc:
            raise Invalid(str(exc)) from exc
        return f"Render a separate word-range lip-sync preview for {target}"
    if kind == "plan_film":
        brief = value.strip() or film.get("brief") or ""
        if not brief.strip():
            raise Invalid("say what happens in the film (plan_film value)")
        return "Plan the film's beats from scratch and make it: " + brief[:120]
    if kind == "edit_film":
        if field not in FILM_FIELDS:
            raise Invalid(f"the film has no editable field {field!r} (use {', '.join(FILM_FIELDS)})")
        return f"Set the film's {field} to {value.strip()[:80]!r}"
    if kind == "stop_film":
        return "Stop the film job that is running"
    if not film["scenes"]:
        raise Invalid("this film has no beats yet; use plan_film")
    if kind == "make_film":
        return "Make everything still missing in the film and cut it"
    if kind == "cut_film":
        return "Cut the film again" + (f" with music: {value.strip()[:80]}" if value.strip() else "")
    if kind == "edit_beat":
        if field not in BEAT_FIELDS:
            raise Invalid(f"beats have no editable field {field!r} (use {', '.join(BEAT_FIELDS)})")
        scene, _, beat = _beat(film, target)
        parsed = beat_value(field, value, chars)
        if field == "end_reference" and parsed not in {"", "hold", *(b["id"] for b in scene["beats"] if b is not beat)}:
            raise Invalid("Choose another beat in this scene for the end picture")
        return f"Beat {target}: set {field} to {value.strip()[:80]!r}"
    if kind == "add_beat":
        scid = target.split("_B")[0] if "_B" in target else target.split(":")[0]
        _scene(film, scid)
        if "_B" in target:
            _beat(film, target)
        _parse_new_beat(value, chars)
        return f"Add a beat {'after ' + target if '_B' in target else 'to ' + scid}: {value.strip()[:80]}"
    if kind in ("delete_beat", "redraw_beat"):
        _beat(film, target)
        return (f"Delete beat {target}" if kind == "delete_beat"
                else f"Redraw beat {target}'s picture and the beats after it in its scene")
    if kind == "move_beat":
        _beat(film, target)
        where, _, other = value.strip().partition(":")
        if where not in ("before", "after", "start", "end"):
            raise Invalid("move_beat value is 'before:<beat id>', 'after:<beat id>', 'start' or 'end'")
        if where in ("before", "after"):
            sc_a, _, _ = _beat(film, target)
            sc_b, _, _ = _beat(film, other.strip())
            if sc_a["id"] != sc_b["id"]:
                raise Invalid("a beat can only move within its scene")
        return f"Move beat {target} {value.strip()}"
    if kind == "pick_picture":
        _, _, b = _beat(film, target)
        _candidate(b, value)
        return f"Use picture {value.strip()} for beat {target}"
    if kind == "use_picture":
        _beat(film, target)
        if not value.strip():
            raise Invalid("name a source beat or a character-library photo")
        if value.strip() == target:
            raise Invalid("choose a picture from another beat")
        _picture_source(sid, film, value)
        return f"Use the picture from {value.strip()} for beat {target}"
    if kind == "approve_picture":
        _, _, b = _beat(film, target)
        if not b["keyframe"].get("selected"):
            raise Invalid(f"beat {target} has no picture to approve")
        return f"Approve beat {target}'s selected picture as is"
    if kind == "set_beat_engine":
        _beat(film, target)
        beat_value("engine", value, chars)
        return f"Set beat {target}'s video engine to {value.strip() or 'the project default'}"
    if kind == "remake_beat_video":
        _, _, b = _beat(film, target)
        if not b["keyframe"].get("selected"):
            raise Invalid(f"beat {target} has no picture yet")
        model = beat_value("engine", value, chars) if value.strip() else ""
        return f"Make beat {target}'s video again" + (f" with {model}" if model else "")
    if kind == "pick_clip":
        _, _, b = _beat(film, target)
        file = value.strip()
        try:
            beatfilm.pick_clip(b, file)
        except ValueError as exc:
            raise Invalid(str(exc)) from exc
        return f"Use clip {file} for beat {target}"
    if kind == "trim_clip":
        _, _, b = _beat(film, target)
        clip = b.get("clip") or {}
        if not clip.get("file"):
            raise Invalid(f"beat {target} has no selected clip to trim")
        try:
            trim = float(value)
        except (TypeError, ValueError):
            if value.strip().lower() in ("clear", "none", "auto"):
                return f"Clear the manual trim on beat {target}"
            raise Invalid("trim_clip value must be seconds or 'clear'") from None
        if not math.isfinite(trim) or trim <= 0 or trim > float(clip.get("seconds") or 0):
            raise Invalid("trim_clip must be after zero and within the clip duration")
        return f"Trim beat {target}'s clip to {trim:.2f} seconds"
    if kind == "make_animatic":
        return "Make a stills animatic from the approved beat pictures"
    if kind == "edit_cut":
        try:
            proposed = json.loads(value)
            film_cut.validate(e, proposed, settings.for_episode(settings.load(), e))
        except (ValueError, TypeError, KeyError) as exc:
            raise Invalid(f"cut edit must be a valid cut JSON object: {exc}") from exc
        return "Apply the proposed Film cut segments, timings, music, dialogue and titles"
    if kind == "place_line":
        _, _, b = _beat(film, target)
        try:
            index = int(field)
            start = float(value)
        except (TypeError, ValueError):
            raise Invalid("place_line field is a dialogue line number and value is its start time in seconds") from None
        if index < 0 or index >= len(b.get("dialogue") or []) or not math.isfinite(start) or start < 0:
            raise Invalid("place_line needs a known dialogue line and a non-negative start time")
        return f"Place {target} dialogue line {index + 1} at {start:.2f} seconds"
    if kind == "set_music":
        file = "" if value.strip().lower() in ("none", "clear") else value.strip()
        proposed = film_cut.current(film)
        proposed["music"]["file"] = file or None
        try:
            film_cut.validate(e, proposed, settings.for_episode(settings.load(), e))
        except (ValueError, TypeError, KeyError) as exc:
            raise Invalid(str(exc)) from exc
        return f"Set the Film cut music to {file or 'none'}"
    if kind == "set_music_volume":
        if field == "duck":
            if value.strip().lower() not in ("true", "false", "on", "off"):
                raise Invalid("music duck must be true or false")
        elif field == "volume":
            try:
                volume = float(value)
            except (TypeError, ValueError):
                raise Invalid("music volume must be between 0 and 2") from None
            if not math.isfinite(volume) or not 0 <= volume <= 2:
                raise Invalid("music volume must be between 0 and 2")
        else:
            raise Invalid("set_music_volume field is volume or duck")
        return f"Set Film cut music {field} to {value}"
    if kind == "add_title":
        try:
            title = json.loads(value)
            if not isinstance(title, dict) or not str(title.get("text") or "").strip():
                raise ValueError("include title text")
            _duration = float(title.get("duration", 2))
            if not math.isfinite(_duration) or _duration <= 0:
                raise ValueError("title duration must be positive")
        except (ValueError, TypeError) as exc:
            raise Invalid(f"add_title value must be title JSON: {exc}") from exc
        return f"Add the title {str(title['text'])[:80]!r} to the Film cut"
    if kind == "make_music":
        return "Generate a local Film cut score" + (f" with mood {value.strip()[:80]!r}" if value.strip() else "")
    if kind == "edit_scene":
        sc = _scene(film, target)
        if field.startswith("wardrobe:"):
            cid = field.split(":", 1)[1]
            if cid not in {c["id"] for c in sc.get("cast") or []}:
                raise Invalid(f"{cid} is not in scene {target}")
        elif field not in SCENE_FIELDS:
            raise Invalid(f"scenes have no editable field {field!r} (use {', '.join(SCENE_FIELDS)}, wardrobe:<id>)")
        if field == "positions":
            _positions(value, chars)
        return f"Scene {target}: set {field} to {value.strip()[:80]!r}"
    if kind == "redraw_set":
        _scene(film, target)
        return f"Draw scene {target}'s empty set again"
    if kind == "redress":
        cid = target.split(":")[-1]
        if cid not in chars:
            raise Invalid(f"no character {cid!r}")
        return f"Dress {cid} again" + (f" in {value.strip()[:80]}" if value.strip() else "") + \
            " and redraw the beats they are in"
    if kind == "pick_set_picture":
        sc = _scene(film, target)
        if value not in {x.get("file") for x in [*(sc.get("plate") or {}).get("earlier", []), *(sc.get("plate") or {}).get("candidates", [])]}:
            raise Invalid("that picture is not in this set's history")
        return f"Use {value.rsplit('/', 1)[-1]} as scene {target}'s set picture"
    if kind == "pick_costume_picture":
        sc = _scene(film, target)
        cid = field.removeprefix("costume:")
        person = next((c for c in sc.get("cast", []) if c.get("id") == cid), None)
        if not person or value not in {x.get("file") for x in [*(person.get("costume_earlier") or []), *(person.get("costume_candidates") or [])]}:
            raise Invalid("that picture is not in this costume's history")
        return f"Use {value.rsplit('/', 1)[-1]} as {cid}'s scene costume"
    if kind == "cast_library_character":
        _scene(film, target)
        from . import character_library
        entry = character_library.get(field)
        if not entry:
            raise Invalid(f"no library actor {field!r}")
        return f"Cast {entry['name']} in scene {target}" + (f" as {value.strip()}" if value.strip() else "")
    if kind in ("lock_character", "unlock_character"):
        if target not in chars:
            raise Invalid(f"no character {target!r}")
        return f"{'Lock' if kind == 'lock_character' else 'Unlock'} {target}'s identity"
    if kind in ("draw_pictures", "make_videos"):
        if not list(beatfilm.beats(film)):
            raise Invalid("plan the film before making pictures or video")
        return "Draw the film's checked pictures" if kind == "draw_pictures" else "Make video for the film's approved beats"
    if kind == "set_director_control":
        if value.strip().lower() not in ("true", "false", "on", "off"):
            raise Invalid("Director control must be true or false")
        return "Let the Director apply its actions automatically" if value.strip().lower() in ("true", "on") else "Wait for approval before the Director applies actions"
    raise Invalid(f"unknown film action {kind!r}")


def _positions(value: str, chars: set) -> list[dict]:
    out = []
    for part in re.split(r"[,;\n]+", value or ""):
        m = re.match(r"\s*([\w-]+)\s*[:=]\s*(left|right|center)\s*$", part, re.IGNORECASE)
        if m:
            if m.group(1) not in chars:
                raise Invalid(f"unknown character {m.group(1)}")
            out.append({"id": m.group(1), "side": m.group(2).lower()})
    if not out:
        raise Invalid("positions are like 'maryam: right, hakon: left'")
    return out


# ── apply ──────────────────────────────────────────────────────────────

def apply(sid: str, eid: str, kind: str, target: str, field: str, value: str, submit_film=None) -> dict:
    if kind != "stop_film" and busy(sid, eid):
        # The server stops the job and applies this when it has stopped (app._film_take_over); never here.
        raise Invalid("a film job is running on this film; it has to stop before this change goes in")
    chars = set(store.bible(sid)["characters"])
    result = {}

    def need_jobs():
        if submit_film is None:
            raise Invalid("film jobs cannot be started here")

    def edit(fn):
        def wrap(ep):
            film = beatfilm.normalize(ep.get("film"))
            fn(film)
            ep["film"] = beatfilm.normalize(film)
        store.update_episode(sid, eid, wrap)

    def save_cut(fn):
        def update(film):
            old = film_cut.current(film)
            proposed = film_cut.current(film)
            fn(proposed)
            proposed["revision"] = old["revision"]
            episode = store.get_episode(sid, eid)
            film["cut"] = film_cut.validate({**episode, "film": film}, proposed,
                                            settings.for_episode(settings.load(), episode))
            film["music"] = {**(film.get("music") or {}), "tags": film["cut"]["music"]["tags"]}
        edit(update)

    if kind == "set_scene_location3d":
        config = _object(value)
        edit(lambda film: locations3d.bind_scene(_scene(film, target), config.get("location_id"), config.get("version"),
             light=config.get("light"), marks=config.get("marks"), prop_state=config.get('prop_state')))
        if config.get("location_id"):
            locations3d.link_bible_location(sid, _scene(_film(store.get_episode(sid, eid)), target)["set3d"])
    elif kind == "set_beat_camera":
        config = _object(value)
        check(sid, eid, kind, target, field, value)
        style = store.get_style(sid)
        image = dict(zip(("width", "height"), locations3d.video_size(style)))
        def update_camera(film):
            scene, _, beat = _beat(film, target)
            locations3d.set_beat_camera(scene, beat, config, image=image,
                engine=beat.get("engine") or style.get("film_video") or beatfilm.DEFAULT_FILM_VIDEO)
        edit(update_camera)
    elif kind == "render_plates":
        need_jobs()
        check(sid, eid, kind, target, field, value)
        result["job"] = submit_film("plates3d", scene_id=target or None)
    elif kind == "review_word_sync":
        from . import film_word_sync
        edit(lambda film: film_word_sync.review(film, target, value.strip()))
    elif kind == "sing_take":
        need_jobs()
        result["job"] = submit_film("sing-take", beat=target)
    elif kind == "lock_take":
        edit(lambda film: beatfilm.edit_take(_beat(film, target)[2], lock=value.strip().lower() == "on"))
    elif kind == "trim_take":
        edit(lambda film: beatfilm.edit_take(_beat(film, target)[2], trim=json.loads(value)))
    elif kind == "replace_cut_take":
        episode = store.get_episode(sid, eid)
        revision = film_cut.current(_film(episode))["revision"]
        edit(lambda film: film.update(cut=film_cut.replace_take({**episode, "film": film}, target, revision,
                                                                 settings.for_episode(settings.load(), episode))))
    elif kind == "sync_words":
        need_jobs()
        result["job"] = submit_film("word-sync", speaker=target, ranges=json.loads(value))
    elif kind == "edit_beat":
        new = beat_value(field, value, chars)
        def update_beat(film):
            beat = _beat(film, target)[2]
            beat[field] = dialogue_lines(new, chars, beat.get("dialogue") or []) if field == "dialogue" else new
        edit(update_beat)
    elif kind == "add_beat":
        beat = _parse_new_beat(value, chars)

        def add(film):
            scid = target.split("_B")[0] if "_B" in target else target.split(":")[0]
            sc = _scene(film, scid)
            beat["id"] = _new_id(film, sc)
            idx = len(sc["beats"])
            if "_B" in target:
                idx = next(k for k, b in enumerate(sc["beats"]) if b["id"] == target) + 1
            elif target.endswith(":start"):
                idx = 0
            sc["beats"].insert(idx, beat)
            result["beat"] = beat["id"]
        edit(add)
    elif kind == "delete_beat":
        def delete(film):
            sc, i, _ = _beat(film, target)
            sc["beats"].pop(i)
            if sc["beats"]:
                sc["beats"][0]["cut"] = True
        edit(delete)
    elif kind == "move_beat":
        def move(film):
            sc, i, b = _beat(film, target)
            sc["beats"].pop(i)
            where, _, other = value.strip().partition(":")
            if where == "start":
                k = 0
            elif where == "end":
                k = len(sc["beats"])
            else:
                k = next(n for n, x in enumerate(sc["beats"]) if x["id"] == other.strip()) + (where == "after")
            sc["beats"].insert(k, b)
            sc["beats"][0]["cut"] = True
        edit(move)
    elif kind == "pick_picture":
        def pick(film):
            b = _beat(film, target)[2]
            kf = b["keyframe"]
            path = _candidate(b, value)
            candidate = next((c for c in [*(kf.get("candidates") or []), *(kf.get("earlier") or [])]
                              if c["file"] == path), {})
            kf["selected"], kf["manual"], kf["approved"], kf["status"] = path, path if candidate.get("manual") else None, True, "approved"
        edit(pick)
    elif kind == "use_picture":
        def use(film):
            b = _beat(film, target)[2]
            path, source = _picture_source(sid, film, value)
            kf = b["keyframe"]
            cands = [*(kf.get("candidates") or []), *(kf.get("earlier") or [])]
            if not any(c.get("file") == path for c in cands):
                kf.setdefault("candidates", []).append({**source, "file": path})
            kf["selected"] = path
            kf["manual"] = path if source.get("manual") else None
            kf["approved"] = True
            kf["status"] = "approved"
        edit(use)
    elif kind == "approve_picture":
        def approve(film):
            kf = _beat(film, target)[2]["keyframe"]
            if not kf.get("selected"):
                raise Invalid(f"beat {target} has no picture to approve")
            kf["approved"] = True
            kf["status"] = "approved"
        edit(approve)
    elif kind == "set_beat_engine":
        engine = beat_value("engine", value, chars)
        edit(lambda film: _beat(film, target)[2].__setitem__("engine", engine))
    elif kind == "pick_clip":
        edit(lambda film: beatfilm.pick_clip(_beat(film, target)[2], value.strip()))
    elif kind == "trim_clip":
        trim = None if value.strip().lower() in ("clear", "none", "auto") else round(float(value), 2)
        def trim_clip(film):
            clip = _beat(film, target)[2].setdefault("clip", {})
            clip["trim_manual"] = trim
            for item in clip.get("history") or []:
                if item.get("file") == clip.get("file"):
                    item["trim_manual"] = trim
                    break
        edit(trim_clip)
    elif kind == "make_animatic":
        need_jobs()
        result["job"] = submit_film("animatic")
    elif kind == "edit_cut":
        proposed = json.loads(value)
        def replace_cut(film):
            episode = store.get_episode(sid, eid)
            film["cut"] = film_cut.validate({**episode, "film": film}, proposed,
                                            settings.for_episode(settings.load(), episode))
        edit(replace_cut)
    elif kind == "place_line":
        index, start = int(field), round(float(value), 3)
        def place(cut):
            line = next((d for d in cut["dialogue"] if d["beat"] == target and d["index"] == index), None)
            if not line:
                raise Invalid("that dialogue line is not on the Film cut")
            line["start"] = start
        save_cut(place)
    elif kind == "set_music":
        file = "" if value.strip().lower() in ("none", "clear") else value.strip()
        save_cut(lambda cut: cut["music"].__setitem__("file", file or None))
        def sync_music(film):
            if file:
                film["music"] = {**(film.get("music") or {}), "file": file}
        edit(sync_music)
    elif kind == "set_music_volume":
        value_ = (value.strip().lower() in ("true", "on")) if field == "duck" else round(float(value), 3)
        save_cut(lambda cut: cut["music"].__setitem__(field, value_))
    elif kind == "add_title":
        title = json.loads(value)
        title.setdefault("id", "film_title_" + uuid.uuid4().hex[:10])
        title.setdefault("start", 0)
        title.setdefault("duration", 2)
        title.setdefault("x", .5); title.setdefault("y", .85); title.setdefault("size", .06)
        title.setdefault("color", "#ffffff"); title.setdefault("box", True)
        save_cut(lambda cut: cut["titles"].append(title))
    elif kind == "make_music":
        if value.strip():
            edit(lambda film: film.__setitem__("music", {**(film.get("music") or {}), "tags": value.strip()[:300]}))
        save_cut(lambda cut: cut["music"].__setitem__("tags", value.strip()[:300]) if value.strip() else None)
        need_jobs()
        result["job"] = submit_film("music")
    elif kind == "edit_scene":
        def scene(film):
            sc = _scene(film, target)
            if field.startswith("wardrobe:"):
                cid = field.split(":", 1)[1]
                for c in sc["cast"]:
                    if c["id"] == cid:
                        c["wardrobe"] = value.strip()[:400]
                        c.pop("costume", None)               # the old costume picture no longer matches
                (film.get("costumes") or {}).pop(cid, None)
            elif field == "positions":
                sc["positions"] = _positions(value, chars)
            else:
                sc[field] = value.strip()[:2000]
        edit(scene)
    elif kind == "pick_set_picture":
        edit(lambda film: _scene(film, target)["plate"].__setitem__("selected", value))
    elif kind == "pick_costume_picture":
        cid = field.removeprefix("costume:")
        def costume_picture(film):
            sc = _scene(film, target)
            person = next(c for c in sc["cast"] if c["id"] == cid)
            person["costume"] = value
            film.setdefault("costumes", {})[cid] = {"wardrobe": person.get("wardrobe") or "", "file": value}
        edit(costume_picture)
    elif kind == "cast_library_character":
        from . import character_library
        try:
            person = character_library.add_to_project(sid, field, value.strip())
        except character_library.LibraryError as exc:
            raise Invalid(str(exc)) from None
        def add_cast(film):
            sc = _scene(film, target)
            if not any(c.get("id") == person["id"] for c in sc["cast"]):
                sc["cast"].append({"id": person["id"], "wardrobe": "", "costume": None})
        edit(add_cast)
        result["character"] = person["id"]
    elif kind in ("lock_character", "unlock_character"):
        from . import elements
        try:
            result["element"] = elements.set_locked(sid, "character", target, kind == "lock_character")
        except (KeyError, ValueError) as exc:
            raise Invalid(str(exc)) from None
    elif kind == "draw_pictures":
        need_jobs()
        result["job"] = submit_film("keyframes")
    elif kind == "make_videos":
        need_jobs()
        result["job"] = submit_film("clips")
    elif kind == "set_director_control":
        enabled = value.strip().lower() in ("true", "on")
        store.update_episode(sid, eid, lambda ep: ep.setdefault("film", {}).__setitem__("director_control", enabled))
        result["director_control"] = enabled
    elif kind == "edit_film":
        def film_field(film):
            if field == "brief":
                film["brief"] = value.strip()[:6000]
            else:
                film["music"] = {"tags": value.strip()[:300]}     # a new mood means a new score
        edit(film_field)
    elif kind == "redraw_beat":
        need_jobs()
        result["job"] = submit_film("keyframes", beat_ids=[target], force=True)
    elif kind == "remake_beat_video":
        need_jobs()
        from . import film_manual
        episode = store.get_episode(sid, eid)
        _, _, beat = _beat(beatfilm.normalize(episode.get("film")), target)
        model = value.strip() or beat.get("engine") or (store.get_style(sid).get("film_video") or "")
        if (value.strip() or model in film_manual.LIP_SYNC_VIDEO or
                model in film_manual.LOCAL_VIDEO - set(beatfilm.FILM_VIDEO_CHOICES) or ":" in model):
            if model.partition(":")[0] in film_manual.OPENART_VIDEO or model == "vivix":
                raise Invalid("Open the shot's take editor and select Generate take to review and approve the OpenArt price.")
            result["job"] = submit_film("manual-video", beat=target, model=model or beatfilm.DEFAULT_FILM_VIDEO)
        else:
            result["job"] = submit_film("clips", beat_ids=[target], force=True)
    elif kind == "redraw_set":
        need_jobs()
        result["job"] = submit_film("plates", scene_id=target)
    elif kind == "redress":
        need_jobs()
        cid = target.split(":")[-1]
        first = []

        def undress(film):
            for sc in film["scenes"]:
                for c in sc["cast"]:
                    if c["id"] == cid:
                        if value.strip():
                            c["wardrobe"] = value.strip()[:400]
                        c.pop("costume", None)
                b = next((b for b in sc["beats"] if cid in (b.get("present") or [])), None)
                if b:
                    first.append(b["id"])
            (film.get("costumes") or {}).pop(cid, None)
        edit(undress)
        result["job"] = submit_film("keyframes", beat_ids=first, force=True) if first else None
    elif kind == "cut_film":
        need_jobs()
        if value.strip():
            edit(lambda film: film.__setitem__("music", {"tags": value.strip()[:300]}))
        result["job"] = submit_film("cut")
    elif kind == "make_film":
        need_jobs()
        result["job"] = submit_film("make")
    elif kind == "plan_film":
        need_jobs()
        result["job"] = submit_film("make", brief=value.strip() or _film(store.get_episode(sid, eid)).get("brief", ""))
    elif kind == "stop_film":
        need_jobs()
        result["job"] = submit_film("stop")
    return result


# ── what the Director sees ─────────────────────────────────────────────

def context(e: dict, sid: str | None = None) -> dict | None:
    film = e.get("film")
    if not film:
        return None
    film = beatfilm.normalize(film)
    scenes = []
    for sc in film["scenes"]:
        beats = []
        for b in sc["beats"]:
            kf = b.get("keyframe") or {}
            cands = [*(kf.get("earlier") or []), *(kf.get("candidates") or [])]
            sel = next((c for c in cands if c.get("file") == kf.get("selected")), {})
            clip = b.get("clip") or {}
            beats.append({
                "id": b["id"], "text": b["text"][:200], "new_shot": b["cut"], "framing": b["framing"],
                "present": b["present"], "start_from": b.get("start_from") or "previous", "end_reference": b.get("end_reference"),
                "frame_prompt": b["frame_prompt"][:400], "motion": b["motion"][:200], "duration": b["duration"],
                "facts": beatfilm.facts_to_text(b.get("facts")),
                "checks": [f"{'yes' if c.get('expect', True) else 'no'}: {c.get('q')}" for c in b.get("checks") or []],
                "picture": kf.get("status") or "none", "manual_picture": bool(kf.get("manual")),
                "engine": b.get("engine") or "project default", "pose_map": bool(b.get("pose_map")),
                "camera3d": b.get("camera"), "camera_plate3d": b.get("plate3d"),
                "picture_number": next((n for n, c in enumerate(cands, 1) if c.get("file") == kf.get("selected")), None),
                "pictures": [{"n": n, "passed": c.get("passed"), "failed": [q[:90] for q in (c.get("failed") or [])][:3]}
                             for n, c in enumerate(cands, 1)][-8:],
                "failed_checks": (sel.get("failed") or [])[:4],
                "director_notes": [n.get("diagnosis", "")[:200] for n in (b.get("director_notes") or [])[-2:]],
                "dialogue": [{"speaker": d.get("speaker"), "line": d.get("line"), "start": d.get("start")}
                             for d in b.get("dialogue") or []],
                "video": ({"file": clip.get("file"), "engine": clip.get("engine"),
                           "locked": bool(clip.get("locked")), "trim_in": clip.get("trim_in_manual"),
                           "selected": clip.get("selected"), "trim": clip.get("trim_manual", clip.get("trim")),
                           "history": [{"file": c.get("file"), "engine": c.get("engine"), "status": c.get("status")}
                                       for c in (clip.get("history") or [])[-8:]]} if clip.get("file") else "none")})
        scenes.append({"id": sc["id"], "title": sc["title"], "set": sc["location"][:300],
                       "set_drawn": bool(sc["plate"].get("selected")), "blocking": sc["blocking"][:400],
                       "positions": sc.get("positions"),
                       "set3d": {k: v for k, v in (sc.get("set3d") or {}).items() if not k.startswith("previous_")},
                       "cast": [{"id": c["id"], "wardrobe": c.get("wardrobe"), "dressed": bool(c.get("costume"))}
                                for c in sc["cast"]], "beats": beats})
    library_photos = []
    if sid:
        library_photos = [{"character": c.get("name") or c.get("id"), "files": (c.get("refs") or [])[:8]}
                          for c in store.list_characters(sid) if c.get("refs")]
        try:
            from . import character_library
            library_photos += [{"character": c.get("name") or c.get("id"), "files": (c.get("refs") or [])[:8]}
                               for c in character_library.list_entries() if c.get("refs")]
        except Exception:
            pass
    cut = film_cut.current(film)
    return {"brief": film["brief"][:3000], "music": film.get("music", {}).get("tags", ""),
            "picture_library": library_photos, "location_library3d": locations3d.list_locations(),
            "dressed": {cid: c.get("wardrobe") for cid, c in (film.get("costumes") or {}).items()},
            "cut": {"revision": cut["revision"], "segments": cut["segments"], "dialogue": cut["dialogue"],
                    "music": cut["music"], "titles": cut["titles"]},
            "status": "no beats yet: use plan_film" if not scenes else "",
            "word_sync_previews": [{k: p.get(k) for k in ("file", "speaker", "ranges", "review")}
                                   for p in (film.get("word_sync_versions") or [])[-3:]],
            "output": film.get("output", {}).get("file"), "scenes": scenes}


def pictures(e: dict, limit: int = 8) -> list[tuple[str, str]]:
    """[(label, absolute path)]: the pictures shown to the Director with a message. Beats that are stuck or failing
    come first (they are what needs directing), then the other chosen pictures in film order, then costumes."""
    film = e.get("film") or {}
    bad, good, extra = [], [], []
    for sc in film.get("scenes") or []:
        for b in sc.get("beats") or []:
            kf = b.get("keyframe") or {}
            if not kf.get("selected"):
                continue
            label = f"beat {b['id']} ({kf.get('status') or 'drawn'}): {b.get('text', '')[:60]}"
            (bad if kf.get("status") in ("stuck", "failing") else good).append((label, kf["selected"]))
        for c in sc.get("cast") or []:
            if c.get("costume"):
                extra.append((f"costume of {c['id']}", c["costume"]))
    out = []
    for label, rel in bad + good + extra:
        path = store.abs_media(rel)
        if os.path.exists(path) and all(p != path for _, p in out):
            out.append((label, path))
        if len(out) >= limit:
            break
    return out
