"""Convert legacy per-shot episode data to the Film beat model with a restorable backup."""
from __future__ import annotations

import copy
import datetime
import os
import shutil

from . import beatfilm, store


class MigrationError(ValueError):
    pass


def _selected(items, selected):
    if isinstance(selected, int) and 0 <= selected < len(items):
        return items[selected]
    if isinstance(selected, str):
        return next((item for item in items if item.get("file") == selected), None)
    return None


def convert(episode: dict) -> dict:
    """Return the new Film data. Legacy episode fields remain untouched by this pure conversion."""
    shots = episode.get("shots") or []
    if not shots:
        raise MigrationError("This episode has no shots to convert")
    grouped: dict[str, list[dict]] = {}
    for shot in sorted(shots, key=lambda x: (x.get("order", 0), x.get("id", ""))):
        sid = str(shot.get("scene_id") or "SC1")
        grouped.setdefault(sid, []).append(shot)
    old_scenes = {str(x.get("id")): x for x in (episode.get("scenes") or []) if isinstance(x, dict)}
    scenes = []
    for index, (scene_id, members) in enumerate(grouped.items(), 1):
        old = old_scenes.get(scene_id, {})
        cast, positions = {}, {}
        for shot in members:
            for person in shot.get("characters") or []:
                if not isinstance(person, dict) or not person.get("id"):
                    continue
                cid = str(person["id"])
                cast.setdefault(cid, {"id": cid, "wardrobe": str(person.get("outfit") or "")})
                if person.get("position") in ("left", "center", "right"):
                    positions[cid] = person["position"]
        location_id = next((s.get("location_id") for s in members if s.get("location_id")), old.get("location_id", ""))
        location = store.get_location(str(episode.get("series_id") or ""), str(location_id)) if episode.get("series_id") else None
        beats = []
        for shot in members:
            frame = shot.get("frame") or {}
            candidates = frame.get("candidates") or []
            chosen = _selected(candidates, frame.get("selected"))
            picture = (chosen or {}).get("file") or shot.get("first_frame") or shot.get("end_frame")
            take_data = shot.get("takes") or {}
            takes = take_data.get("items") or []
            selected_take = _selected(takes, take_data.get("selected"))
            clip = {}
            if selected_take and selected_take.get("file"):
                history = [{k: copy.deepcopy(v) for k, v in take.items() if k != "selected"}
                           for take in takes if take.get("file")]
                clip = {**copy.deepcopy(selected_take), "history": history, "locked": bool(take_data.get("locked")),
                        "selected": selected_take["file"], "engine": selected_take.get("engine") or shot.get("engine") or ""}
                path = store.abs_media(selected_take["file"])
                if os.path.isfile(path):
                    actual = beatfilm.duration_of(path)
                    if actual > 0:
                        clip["seconds"] = actual
                        for item in clip["history"]:
                            if item.get("file") == selected_take["file"]:
                                item["seconds"] = actual
                        trim_in, trim_end = take_data.get("trim_in"), take_data.get("trim_out")
                        if (type(trim_in) in (int, float) or trim_in is None) and (type(trim_end) in (int, float) or trim_end is None):
                            start, end = trim_in or 0, actual - (trim_end or 0)
                            if 0 <= start < end <= actual and (trim_in or trim_end):
                                clip.update(trim_in_manual=start, trim_manual=end)
                                next(item for item in history if item["file"] == clip["file"]).update(
                                    trim_in_manual=start, trim_manual=end)
            keyframe = {"candidates": [], "earlier": [], "selected": None, "approved": False, "status": ""}
            if picture:
                item = {"file": picture, "manual": True, "passed": True, "failed": [], "approved": True}
                keyframe.update({"candidates": [item], "selected": picture, "manual": picture,
                                 "approved": True, "status": "approved"})
            dialogue = []
            for line in shot.get("dialogue") or []:
                if isinstance(line, dict):
                    speaker = line.get("speaker") or line.get("character_id") or ""
                    text = line.get("line") or line.get("text") or ""
                    if speaker and text:
                        saved = {"speaker": speaker, "line": text}
                        start = line.get("start")
                        if type(start) in (int, float) and 0 <= start <= 5:
                            saved["start"] = start
                        if isinstance(line.get("emotion"), str):
                            saved["emotion"] = line["emotion"]
                        dialogue.append(saved)
            beats.append({"id": shot.get("id") or f"{scene_id}_B{len(beats)+1}",
                          "text": str(shot.get("action") or shot.get("text") or ""),
                          "framing": str(shot.get("framing") or "wide"),
                          "present": [c["id"] for c in shot.get("characters") or [] if isinstance(c, dict) and c.get("id")],
                          "dialogue": dialogue, "duration": shot.get("duration_s") or 0,
                          "cut": True, "keyframe": keyframe, "clip": clip})
        scenes.append({"id": scene_id or f"SC{index}", "title": str(old.get("title") or location_id or f"Scene {index}"),
                       "location": str(location.get("name") if location else location_id or old.get("location") or ""),
                       "blocking": str(old.get("summary") or ""), "positions": [{"id": cid, "side": side} for cid, side in positions.items()],
                       "cast": list(cast.values()), "plate": {"candidates": [], "earlier": [], "selected": None}, "beats": beats})
    return beatfilm.normalize({"version": 1, "brief": str(episode.get("story") or ""), "scenes": scenes,
                               "migration": {"source": "legacy_shots", "shot_count": len(shots)}})


def migrate(sid: str, eid: str) -> dict:
    episode = store.get_episode(sid, eid)
    if not episode:
        raise MigrationError("Episode not found")
    if episode.get("film") and (episode["film"].get("scenes") or episode["film"].get("migration")):
        raise MigrationError("This episode already has a Film plan")
    if not episode.get("shots"):
        raise MigrationError("This episode has no shots to convert")
    path = os.path.join(store.ep_dir(sid, eid), "episode.json")
    stamp = datetime.datetime.now().strftime("%H%M")
    backup = path + f".bak_film_{stamp}"
    suffix = 1
    while os.path.exists(backup):
        backup = path + f".bak_film_{stamp}_{suffix}"
        suffix += 1
    shutil.copy2(path, backup)
    film = convert({**episode, "series_id": sid})
    # Every original episode field is retained under legacy as well as in place for old editor compatibility.
    def apply(current):
        current["legacy"] = {k: copy.deepcopy(v) for k, v in current.items()
                              if k not in ("film", "legacy")}
        current["film"] = film
        current["film"]["migration"].update({"backup": os.path.basename(backup), "converted_at": store.now()})
    try:
        store.update_episode(sid, eid, apply)
    except Exception:
        # The backup is intentionally retained if an interrupted write needs recovery.
        raise
    return {"film": store.get_episode(sid, eid)["film"], "backup": backup}
