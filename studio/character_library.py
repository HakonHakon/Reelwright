"""Character library: characters kept across projects (studio_data/character_library/<id>/).

Two kinds:
- trained: a character with its own trained models (an image LoRA such as Z-Image, a video LoRA such as Wan 2.2).
  Its identity (name, photos, trigger words, LoRAs) comes from the training and is read-only for the user. The
  Director keeps it complete and current: it fills a missing appearance from the photos and adds outfits and acting
  notes a project needs (`director_update`). Projects get a locked copy.
- user: a character the user saved from a project or made in the library; editable like any character.

A project's copy carries {"library": {"id", "version", "trained"}}. When the library entry changes, every linked
copy is brought up to date (`sync_projects`): identity fields from the library, the project's own outfits kept.
"""
from __future__ import annotations

import copy
import os
import re
import shutil
import time

from . import settings, store

IDENTITY = ("name", "trigger", "refs", "ref_views", "image_lora", "video_lora")   # trained: from training, read-only
# A library character is an actor; in a project it plays a role. The face (photos, trigger words, models, the
# appearance text) is the actor's and stays locked; the role's name, costumes and notes belong to the project.
FACE = ("trigger", "refs", "ref_views", "image_lora", "video_lora", "appearance")
ROLE_FIELDS = ("name", "outfits", "default_outfit", "acting_notes", "never_change", "brief_look", "voice", "frame_source")
DIRECTOR_FIELDS = ("appearance", "brief_look", "outfits", "default_outfit", "acting_notes", "ref_views", "voice")
REQUIRED = ("refs", "trigger", "appearance")


class LibraryError(ValueError):
    pass


def root() -> str:
    return os.path.join(settings.DATA_ROOT, "character_library")


def entry_dir(lid: str) -> str:
    return os.path.join(root(), lid)


def _path(lid: str) -> str:
    return os.path.join(entry_dir(lid), "character.json")


def list_entries() -> list[dict]:
    if not os.path.isdir(root()):
        return []
    out = []
    for lid in sorted(os.listdir(root())):
        entry = get(lid)
        if entry:
            out.append(entry)
    return out


def get(lid: str) -> dict | None:
    if not re.fullmatch(r"[\w-]+", str(lid or "")):
        return None
    return store._read(_path(lid))


def is_trained(entry: dict | None) -> bool:
    return bool(((entry or {}).get("library") or {}).get("trained"))


def missing(entry: dict) -> list[str]:
    """What a library character still lacks before it can draw reliable images."""
    gaps = [f for f in REQUIRED if not entry.get(f)]
    if is_trained(entry) and not ((entry.get("image_lora") or {}).get("name") or (entry.get("video_lora") or {}).get("name")):
        gaps.append("trained model (image or video LoRA)")
    return gaps


def _save(entry: dict, bump: bool = True) -> dict:
    with store._lock:
        cur = get(entry["id"])
        lib = entry.setdefault("library", {})
        lib["version"] = int(((cur or {}).get("library") or {}).get("version", 0)) + (1 if bump or not cur else 0)
        lib["updated"] = time.strftime("%Y-%m-%dT%H:%M:%S")
        entry["missing"] = missing(entry)
        store._write(_path(entry["id"]), entry)
        return entry


def _copy_refs(paths: list[str], dest: str) -> list[str]:
    """Copy reference photos (absolute or studio-relative) into `dest`; returns studio-relative paths."""
    os.makedirs(dest, exist_ok=True)
    out = []
    for p in paths:
        src = p if os.path.isabs(p) else store.abs_media(p)
        if not os.path.exists(src):
            continue
        dst = os.path.join(dest, os.path.basename(src))
        if os.path.abspath(src) != os.path.abspath(dst):
            shutil.copy2(src, dst)
        out.append(store.rel(dst))
    return out


def create(fields: dict, trained: bool = False, ref_files: list[str] | None = None, source: str = "user") -> dict:
    """A new library entry; `ref_files` are copied into the library."""
    name = str(fields.get("name") or "").strip()
    if not name:
        raise LibraryError("Give the character a name.")
    taken = {e["id"] for e in list_entries()}
    lid = store._unique(store.slug(fields.get("id") or name, "character"), taken)
    entry = store.new_character(name)
    entry.update({k: copy.deepcopy(v) for k, v in fields.items() if k in store.new_character("x") or k in
                  ("brief_look", "ref_views", "outfit_refs", "voice")})
    entry.update(id=lid, name=name, draft=False)
    entry["refs"] = _copy_refs(list(ref_files or fields.get("refs") or []), os.path.join(entry_dir(lid), "refs"))
    old_views = fields.get("ref_views") or {}
    entry["ref_views"] = {new: old_views.get(old) or old_views.get(os.path.basename(old)) or "photo"
                          for new, old in zip(entry["refs"], list(ref_files or fields.get("refs") or []))
                          if old_views.get(old) or old_views.get(os.path.basename(old))}
    entry["library"] = {"trained": bool(trained), "source": source, "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
    return _save(entry)


def update_user(lid: str, changes: dict) -> dict:
    """An edit by the user. Trained characters are read-only."""
    entry = get(lid) or _not_found(lid)
    if is_trained(entry):
        raise LibraryError(f"{entry['name']} is a trained character: its identity comes from its training and cannot "
                           "be edited. Ask the Director to add outfits or notes.")
    keep = {k: entry[k] for k in ("id", "library") if k in entry}
    entry = {**entry, **{k: v for k, v in changes.items() if k not in ("refs", "missing")}, **keep}
    entry = _save(entry)
    sync_projects(lid)
    return entry


def director_update(lid: str, changes: dict) -> dict:
    """What the Director may change on any library character, trained ones included: fill a missing appearance or
    look, add or update outfits (never removes one), acting notes, the default outfit, reference angles it measured.
    Identity from training (photos, triggers, LoRAs, name) is never touched here."""
    entry = get(lid) or _not_found(lid)
    applied = {}
    for field, value in (changes or {}).items():
        if field not in DIRECTOR_FIELDS:
            raise LibraryError(f"The Director cannot change {field} of a library character.")
        if field in ("appearance", "brief_look") and is_trained(entry) and (entry.get(field) or "").strip():
            continue                                   # trained identity text is filled once, not rewritten
        if field == "outfits":
            value = {**(entry.get("outfits") or {}), **{k: v for k, v in (value or {}).items() if str(v).strip()}}
        if field == "ref_views":
            value = {**(entry.get("ref_views") or {}), **{k: v for k, v in (value or {}).items() if k in entry.get("refs", [])}}
        if field == "default_outfit" and value not in {**(entry.get("outfits") or {}), **(changes.get("outfits") or {})}:
            raise LibraryError(f"{entry['name']} has no outfit {value!r}.")
        entry[field] = value
        applied[field] = value
    if applied:
        entry = _save(entry)
        sync_projects(lid)
    return entry


def delete(lid: str) -> None:
    entry = get(lid) or _not_found(lid)
    if is_trained(entry):
        raise LibraryError(f"{entry['name']} is a trained character and stays in the library.")
    shutil.rmtree(entry_dir(lid), ignore_errors=True)


def _not_found(lid):
    raise LibraryError(f"No library character {lid!r}.")


# ── projects ─────────────────────────────────────────────────────────────────────────────────────────────────────

def _project_copy(entry: dict, sid: str, cid: str, current: dict | None, role: str = "") -> dict:
    """The library actor as a project character playing a role: the face (photos, triggers, models, appearance) from
    the library; the role's name, costumes and notes from the project (the actor's wardrobe fills what it lacks)."""
    c = copy.deepcopy(current) if current else store.new_character(role or entry["name"])
    dest = os.path.join(store.char_dir(sid, cid), "refs", "library")
    refs = _copy_refs(entry.get("refs") or [], dest)
    views = {new: (entry.get("ref_views") or {}).get(old) for new, old in zip(refs, entry.get("refs") or [])}
    for field in FACE:
        if field in entry and entry[field] not in (None, "", [], {}):
            c[field] = copy.deepcopy(entry[field])
    c.update(id=cid, refs=refs, ref_views={k: v for k, v in views.items() if v}, draft=False)
    if not current:
        c["name"] = role or entry["name"]
        for field in ("acting_notes", "brief_look"):
            if entry.get(field):
                c[field] = copy.deepcopy(entry[field])
    c["outfits"] = {**(entry.get("outfits") or {}), **((current or {}).get("outfits") or {})}
    if not (current or {}).get("default_outfit"):
        c["default_outfit"] = entry.get("default_outfit") or next(iter(c["outfits"] or {"default": ""}))
    trained = is_trained(entry)
    c["library"] = {"id": entry["id"], "version": entry["library"]["version"], "trained": trained,
                    "actor": entry["name"]}
    c["locked"] = trained or bool((current or {}).get("locked"))
    return c


def add_to_project(sid: str, lid: str, role: str = "", character_id: str = "") -> dict:
    """Cast a library actor in a project, as `role` (the character's name in this film; the actor's name when
    empty). A trained actor's face is locked. Without a new role name, casting the same actor again refreshes the
    existing copy; with one, the actor plays another part. `character_id`: an existing project character the actor
    now plays (its id, shots and costumes stay; its face becomes the actor's)."""
    entry = get(lid) or _not_found(lid)
    role = str(role or "").strip()
    if character_id:
        current = store.get_character(sid, character_id)
        if not current:
            raise LibraryError(f"No character {character_id!r} in this project.")
        c = _project_copy(entry, sid, character_id, current)
        if role:
            c["name"] = role
        c = store.save_character(sid, c, bump=True)
        store.relink_characters(sid)
        clean_shot_looks(sid, character_id)
        return c
    existing = next((c for c in store.list_characters(sid) if (c.get("library") or {}).get("id") == lid
                     and (not role or c.get("name") == role)), None)
    if existing:
        c = _project_copy(entry, sid, existing["id"], existing)
    else:
        taken = {c["id"] for c in store.list_characters(sid)}
        cid = store._unique(store.slug(role or entry["id"], "character"), taken)
        c = _project_copy(entry, sid, cid, None, role)
    c = store.save_character(sid, c, bump=bool(existing))
    store.relink_characters(sid)
    return c


def save_from_project(sid: str, cid: str, name: str = "") -> dict:
    """A project character becomes the user's own library character (editable), and the project copy links to it."""
    c = store.get_character(sid, cid)
    if not c:
        raise LibraryError("Unknown character.")
    if (c.get("library") or {}).get("id") and get(c["library"]["id"]):
        raise LibraryError(f"{c['name']} is already in the library.")
    fields = {k: copy.deepcopy(v) for k, v in c.items() if k not in ("id", "version", "library", "locked", "sheet")}
    fields["name"] = name or c.get("name")
    entry = create(fields, trained=False, ref_files=list(c.get("refs") or []), source=f"project:{sid}")
    c["library"] = {"id": entry["id"], "version": entry["library"]["version"], "trained": False}
    store.save_character(sid, c, bump=False)
    return entry


def linked(lid: str) -> list[tuple[str, dict]]:
    out = []
    for series in store.list_series():
        for c in store.list_characters(series["id"]):
            if (c.get("library") or {}).get("id") == lid:
                out.append((series["id"], c))
    return out


def sync_projects(lid: str) -> list[str]:
    """Bring every project copy of a library character up to its current version. Returns 'series/character'."""
    entry = get(lid)
    if not entry:
        return []
    done = []
    for sid, c in linked(lid):
        if int((c.get("library") or {}).get("version", 0)) >= int(entry["library"]["version"]):
            continue
        store.save_character(sid, _project_copy(entry, sid, c["id"], c), bump=True)
        done.append(f"{sid}/{c['id']}")
    return done


def clean_shot_looks(sid: str, cid: str) -> list[str]:
    """An actor now plays `cid`: shot text written for the role's old look (hair, eye colour, earrings, tattoos)
    would fight the actor's photos, so it is removed from every shot the role is in. Actions, props and costumes
    stay. Returns 'episode/shot' ids changed."""
    from . import shot_craft
    b = store.bible(sid)
    bald = bool(shot_craft.BALD.search(str((b.get("characters") or {}).get(cid, {}).get("appearance") or "")))
    changed = []
    for ep in store.list_episodes(sid):
        eid = ep["id"] if isinstance(ep, dict) else ep

        def apply(e, eid=eid):
            for sh in e.get("shots") or []:
                if not any(c.get("id") == cid for c in sh.get("characters") or []):
                    continue
                for field in ("action", "image_prompt_extra", "motion_prompt_extra"):
                    text = sh.get(field) or ""
                    if shot_craft.look_words(text):
                        sh[field] = shot_craft.strip_looks(text, bald)
                        changed.append(f"{eid}/{sh['id']}")
        store.update_episode(sid, eid, apply)
    return sorted(set(changed))
