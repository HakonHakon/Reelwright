"""Elements: the characters, outfits and locations an episode is built from, as reusable, lockable references.

Consistency comes from images, not text. An element is *ready* when the image models have an approved reference
for it: a photo or approved sheet view for a character (and an outfit reference for every outfit the episode uses,
when the project has outfit references at all), an approved plate for every location/time the episode uses.
A *locked* element cannot have its identity (photos, appearance, outfits, plates) changed until it is unlocked;
the Director and the API both respect that.
"""
from __future__ import annotations

import os

from . import store

CHARACTER_IDENTITY = ("name", "appearance", "outfits", "refs", "ref_views", "sheet", "outfit_refs", "image_lora", "trigger")
REF_VIEWS = ("photo", "front", "three_quarter", "profile", "full_body")     # "photo": angle not stated
LOCATION_IDENTITY = ("name", "description", "variants", "plates", "palette")
KINDS = ("character", "location")


class Locked(ValueError):
    pass


def _exists(rel: str | None) -> bool:
    return bool(rel) and os.path.exists(store.abs_media(rel))


def character_refs(c: dict) -> list[str]:
    """Approved identity images: uploaded photos and sheet views approved into the references."""
    return [r for r in c.get("refs") or [] if _exists(r)]


SMALL_FACE_FRAMINGS = {"extreme wide", "wide", "full", "medium wide"}


FIX_FRAMING = "medium"


def identity_risks(shot: dict, bible: dict) -> list[dict]:
    """Why a frame of this shot will probably not look like the cast, said before any credits are spent:
    [{"text", "fix"}], where fix is what "Fix and continue" does ({"type": "framing", "shot_id", "to"} or
    {"type": "angles", "character"}) or None when only the user can fix it.
    Measured on Dangerous Chemistry S01_SH01: with one front photo per person, a medium-wide two-shot in profile
    came out unrecognisable on GPT Image 2.5, Kling 3 Omni and Nano Banana 2 alike."""
    risks = []
    cast = [store.find_character(bible["characters"], ch.get("id")) for ch in shot.get("characters") or []]
    cast = [c for c in cast if c]
    for c in cast:
        refs = character_refs(c)
        if not refs:
            risks.append({"text": f"{c.get('name')} has no reference photo, so the model invents the face",
                          "fix": None})
        elif not ({ref_view(c, r) for r in refs} & {"three_quarter", "profile"}):
            risks.append({"text": f"{c.get('name')} has no three-quarter or profile reference; faces turned away from "
                                  "the camera will not match",
                          "fix": None if c.get("locked") else {"type": "angles", "character": c["id"],
                                 "label": f"draw {c.get('name')}'s three-quarter and profile views from the photo "
                                          "(local, free) and use the ones that match"}})
    framing = (shot.get("framing") or "").lower()
    if cast and framing in SMALL_FACE_FRAMINGS:
        risks.append({"text": f"{framing} framing makes faces small, where no model keeps a likeness",
                      "fix": {"type": "framing", "shot_id": shot.get("id"), "to": FIX_FRAMING,
                              "label": f"make {shot.get('id')} a {FIX_FRAMING} shot"}})
    return risks


def ref_view(c: dict, rel: str) -> str:
    """The angle a reference shows: set on the reference, else its sheet view, else 'photo' (not stated)."""
    view = (c.get("ref_views") or {}).get(rel)
    if view:
        return view
    return next((x.get("view") for x in c.get("sheet") or [] if x.get("file") == rel and x.get("view")), "photo")


def usage(episode: dict) -> tuple[dict, dict]:
    """({character id: {"outfits": set, "shots": [ids]}}, {location id: {"times": set, "shots": [ids]}})."""
    chars, locs = {}, {}
    for sh in episode.get("shots") or []:
        for ch in sh.get("characters") or []:
            row = chars.setdefault(ch.get("id"), {"outfits": set(), "shots": []})
            row["outfits"].add(ch.get("outfit") or "default")
            row["shots"].append(sh["id"])
        if sh.get("location_id"):
            row = locs.setdefault(sh["location_id"], {"times": set(), "shots": []})
            row["times"].add(sh.get("time_of_day") or "")
            row["shots"].append(sh["id"])
    return chars, locs


def _character_row(c: dict, used: dict) -> dict:
    refs = character_refs(c)
    outfit_refs = {k: v for k, v in (c.get("outfit_refs") or {}).items() if _exists(v)}
    issues = []
    if not refs:
        issues.append("no approved photo or sheet view: image models will invent the face")
    elif len(refs) == 1:
        issues.append("only 1 reference photo: add three-quarter and profile views so faces hold at other angles")
    elif not ({ref_view(c, r) for r in refs} & {"three_quarter", "profile"}):
        issues.append("no three-quarter or profile reference: faces turned from the camera will drift")
    if outfit_refs:    # the project uses outfit references, so every outfit on screen should have one
        missing = sorted(o for o in used["outfits"] if o not in outfit_refs and o != (c.get("default_outfit") or "default"))
        if missing:
            issues.append("no outfit reference for " + ", ".join(missing))
    if c.get("draft"):
        issues.append("still a draft from the planner: review the description")
    return {"kind": "character", "id": c["id"], "name": c.get("name") or c["id"], "locked": bool(c.get("locked")),
            "refs": len(refs), "views": sorted({ref_view(c, r) for r in refs}),
            "thumb": refs[0] if refs else "", "outfits": sorted(used["outfits"]),
            "shots": len(used["shots"]), "issues": issues, "ready": not issues}


def _location_row(loc: dict, used: dict) -> dict:
    plates = {k: v for k, v in (loc.get("plates") or {}).items() if _exists(v)}
    times = sorted(t for t in used["times"] if t)
    issues = []
    native = {}
    thumbnail = ""
    if loc.get("set3d"):
        from . import locations3d
        binding = loc["set3d"]
        try:
            saved = locations3d.load_version(binding["location_id"], binding["version"])
            native = {time: light for time, light in (binding.get("light_by_time") or {}).items()
                      if light in saved["spec"].get("light_presets", [])}
            preview = saved["folder"] / "previews/REF_MATCH.png"
            if preview.is_file():
                thumbnail = store.rel(str(preview))
        except (OSError, ValueError, KeyError):
            issues.append("saved 3D set is missing or changed: select an approved version")
    missing = [t for t in times if t not in plates and t not in native]
    if not plates and not native:
        issues.append("no approved plate: every shot redraws the place")
    elif missing:
        issues.append("no plate for " + ", ".join(missing) + " (another time's plate is used)")
    if loc.get("draft"):
        issues.append("still a draft from the planner: review the description")
    return {"kind": "location", "id": loc["id"], "name": loc.get("name") or loc["id"], "locked": bool(loc.get("locked")),
            "plates": len(set(plates) | set(native)), "thumb": next(iter(plates.values()), thumbnail), "times": times,
            "set3d": loc.get("set3d") if native else None,
            "shots": len(used["shots"]), "issues": issues, "ready": not issues}


def episode_elements(sid: str, eid: str) -> dict:
    """Readiness of every element the episode's shots use, plus elements the shots name but the bible lacks."""
    episode = store.get_episode(sid, eid)
    if not episode:
        raise KeyError(eid)
    b = store.bible(sid)
    used_chars, used_locs = usage(episode)
    rows, unknown = [], []
    for cid, used in used_chars.items():
        c = store.find_character(b["characters"], cid)
        if c:
            rows.append(_character_row(c, used))
        else:
            unknown.append(f"character {cid}")
    for lid, used in used_locs.items():
        loc = b["locations"].get(lid)
        if loc:
            rows.append(_location_row(loc, used))
        else:
            unknown.append(f"location {lid}")
    ready = sum(1 for r in rows if r["ready"])
    return {"elements": rows, "unknown": unknown, "ready": ready, "total": len(rows),
            "ok": ready == len(rows) and not unknown}


def _get(sid: str, kind: str, element_id: str) -> dict:
    if kind not in KINDS:
        raise ValueError("Element kind must be character or location.")
    entity = store.get_character(sid, element_id) if kind == "character" else store.get_location(sid, element_id)
    if not entity:
        raise KeyError(f"{kind} {element_id}")
    return entity


def set_locked(sid: str, kind: str, element_id: str, locked: bool) -> dict:
    entity = _get(sid, kind, element_id)
    if not locked and (entity.get("library") or {}).get("trained"):
        raise Locked(f"{entity.get('name')} is a trained library character and stays locked.")
    entity["locked"] = bool(locked)
    if locked:
        entity["draft"] = False            # locking is the review: a locked element is no longer a planner draft
    save = store.save_character if kind == "character" else store.save_location
    return save(sid, entity, bump=False)   # locking changes no identity, so frames are not marked stale


def guard_identity(kind: str, current: dict, proposed: dict | None = None, what: str = "") -> None:
    """Raise Locked when a locked element's identity would change. proposed=None means any identity change
    (an upload, a new reference, an approval) is about to happen."""
    if not current.get("locked"):
        return
    name = current.get("name") or current.get("id")
    if proposed is None:
        raise Locked(f"{name} is locked. Unlock it before {what or 'changing its references'}.")
    if proposed.get("locked") is False:
        return                              # the same request unlocks it
    fields = CHARACTER_IDENTITY if kind == "character" else LOCATION_IDENTITY
    changed = [f for f in fields if f in proposed and proposed[f] != current.get(f)]
    if changed:
        raise Locked(f"{name} is locked; unlock it to change {', '.join(changed)}.")
