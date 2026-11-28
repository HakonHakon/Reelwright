"""Map ShotParser's local video analysis into Reelwright's episode and bible model."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

from . import planner, store


def _text(value) -> str:
    return value if isinstance(value, str) else ""


def _seconds(value) -> float:
    if not isinstance(value, str):
        return 0.0
    match = re.fullmatch(r"(?:(\d+):)?(\d{2})\.(\d{3})", value)
    if not match:
        return 0.0
    return int(match.group(1) or 0) * 60 + int(match.group(2)) + int(match.group(3)) / 1000


def _registry(registry: dict, key: str) -> list[tuple[str, str]]:
    value = registry.get(key, {}) if isinstance(registry, dict) else {}
    return [(str(k), v) for k, v in value.items() if isinstance(v, str)] if isinstance(value, dict) else []


def _short_unique(label: str, used: set[str], fallback: str) -> str:
    label = " ".join(label.split()).strip(" -·") or fallback
    label = " ".join(label.split()[:4])[:36].strip()
    base = label
    index = 2
    while label.casefold() in used:
        label = f"{base} {index}"
        index += 1
    used.add(label.casefold())
    return label


def _character_label(source_id: str, description: str, index: int) -> str:
    named = source_id.strip("[] ")
    if not re.fullmatch(r"(?:CHAR|CHARACTER)_?\d+", named, re.I):
        return " ".join(named.replace("_", " ").split()[:3]).title()
    text = description.lower()
    roles = ("sales associate", "store clerk", "cashier", "shop assistant", "police officer", "flight attendant",
             "delivery driver", "waiter", "server", "chef", "teacher", "doctor", "nurse", "customer", "singer", "dancer")
    role = next((item for item in roles if item in text), "")
    modifier = ""
    if re.search(r"\b(blonde|blond)\b", text):
        modifier = "Blonde"
    elif re.search(r"\b(red-haired|red hair|ginger)\b", text):
        modifier = "Red-haired"
    elif re.search(r"\b(beard|bearded)\b", text):
        modifier = "Bearded"
    elif re.search(r"\b(dark|black)\b.{0,24}\bhair\b", text):
        modifier = "Dark-haired"
    elif re.search(r"\b(brown)\b.{0,24}\bhair\b", text):
        modifier = "Brown-haired"
    if role:
        return " ".join(part.title() for part in (modifier + " " + role).split())
    kind = next((word for word in ("woman", "man", "girl", "boy", "child", "person") if re.search(rf"\b{word}\b", text)), "character")
    age = next((word for word in ("young", "elderly", "older", "middle-aged") if re.search(rf"\b{word}\b", text)), "")
    if not modifier:
        modifier = age.title()
    if modifier or kind != "character":
        return " ".join(part.title() for part in (modifier + " " + kind).split())
    # Keep labels useful when the registry only provides a visual description.
    words = [word for word in re.findall(r"[a-z]+", text)
             if word not in {"the", "a", "an", "and", "with", "wearing", "holding", "standing", "sitting", "person", "character"}]
    return " ".join(word.title() for word in words[:2]) or f"Character {index}"


def _location_label(description: str, index: int) -> str:
    text = description.lower()
    labels = (
        ("living room", "Living Room"), ("dining room", "Dining Room"), ("hotel lobby", "Hotel Lobby"),
        ("classroom", "Classroom"), ("bedroom", "Bedroom"), ("bathroom", "Bathroom"), ("kitchen", "Kitchen"),
        ("boutique", "Boutique"), ("shop", "Shop"), ("store", "Store"), ("cafe", "Cafe"), ("café", "Cafe"),
        ("restaurant", "Restaurant"), ("office", "Office"), ("hallway", "Hallway"), ("corridor", "Corridor"),
        ("street", "Street"), ("sidewalk", "Sidewalk"), ("park", "Park"), ("garden", "Garden"),
        ("beach", "Beach"), ("forest", "Forest"), ("hospital", "Hospital"), ("studio", "Studio"),
        ("warehouse", "Warehouse"), ("train station", "Train Station"), ("airport", "Airport"),
        ("car interior", "Car Interior"), ("living area", "Living Area"), ("bed", "Bedroom"),
    )
    found = next((label for phrase, label in labels if phrase in text), "")
    if found:
        return found
    words = [word for word in re.findall(r"[a-z]+", text)
             if word not in {"the", "a", "an", "and", "with", "inside", "outside", "where", "there", "scene", "location", "appears"}]
    return " ".join(word.title() for word in words[:2]) or f"Location {index}"


def _prop_label(description: str, index: int) -> str:
    text = description.lower()
    objects = (
        "credit card", "payment terminal", "card terminal", "frying pan", "countertop", "marble counter",
        "refrigerator", "display panel", "receipt", "egg", "terminal", "pan", "phone", "laptop",
        "suitcase", "backpack", "handbag", "wallet", "microphone", "camera", "umbrella", "steering wheel",
        "bottle", "glass", "mug", "cup", "plate", "bowl", "knife", "fork", "spoon", "book", "chair",
        "sofa", "couch", "table", "desk", "bed", "lamp", "shelf", "door", "window", "car", "flower",
    )
    found = next((name for name in objects if re.search(rf"\b{re.escape(name)}\b", text)), "")
    if found:
        return found.title()
    lead = re.split(r"\b(?:held|carried|placed|sitting|lying|on|in|with|featuring|containing|showing|that|which)\b", text, maxsplit=1)[0]
    words = [word for word in re.findall(r"[a-z]+", lead)
             if word not in {"a", "an", "the", "of", "and", "specific", "distinctive", "object", "prop"}]
    return words[-1].title() if words else f"Prop {index}"


def _episode_label(analysis: dict, locations: list[tuple[str, str]], filename: str) -> str:
    shots = [shot for shot in analysis.get("shots", []) if isinstance(shot, dict)]
    location_id = _shot_location(shots[0], locations) if shots else ""
    location = next((description for key, description in locations if key == location_id), "")
    location_name = _location_label(location, 1) if location else ""
    text = " ".join(_text(shot.get("action")) for shot in shots[:3]).lower()
    actions = (("cook", "Cooking"), ("fry", "Cooking"), ("pay", "Checkout"), ("payment", "Checkout"),
               ("dance", "Dance"), ("sing", "Performance"), ("perform", "Performance"), ("fight", "Fight"),
               ("run", "Running"), ("walk away", "Departure"), ("walks away", "Departure"),
               ("talk", "Conversation"), ("kiss", "Romance"), ("hug", "Reunion"), ("eat", "Meal"))
    action = next((label for keyword, label in actions if keyword in text), "")
    if location_name and action:
        return f"{location_name} · {action}"
    if location_name:
        return f"{location_name} Scene"
    if action:
        return action
    first_action = _text(shots[0].get("action")) if shots else ""
    words = [word for word in re.findall(r"[A-Za-z]+", re.sub(r"\[[^]]+\]", "", first_action))
             if word.lower() not in {"the", "a", "an", "and", "with", "from", "into", "then", "while", "this", "that", "she", "he", "they", "his", "her", "character", "person", "camera"}]
    if words:
        return " ".join(word.title() for word in words[:3])
    # Use a human-readable filename only when it is not an upload hash.
    stem = Path(filename).stem
    if not re.fullmatch(r"[0-9a-f]{20,}", stem, re.I):
        words = [word for word in re.findall(r"[A-Za-z]+", stem.replace("_", " ").replace("-", " "))
                 if word.lower() not in {"video", "final", "export", "render", "clip", "upload", "analysis"}]
        if words:
            return " ".join(word.title() for word in words[:3])
    return "Analyzed Episode"


def _framing(value: str) -> str:
    text = value.lower().replace("shot", "").strip()
    aliases = {
        "extreme closeup": "extreme close-up", "closeup": "close-up",
        "medium closeup": "medium close-up", "medium close up": "medium close-up",
        "wide shot": "wide", "establishing": "wide", "long": "wide",
        "full shot": "full", "two shot": "two-shot", "insert shot": "insert",
    }
    text = aliases.get(text, text)
    return text if text in planner.FRAMINGS else "medium"


def _shot_location(shot: dict, locations: list[tuple[str, str]]) -> str:
    observed = " ".join(_text(shot.get(key)) for key in ("composition", "regenerationPrompt", "subjectBlocking", "action"))
    return next((source_id for source_id, _ in locations if source_id in observed), locations[0][0] if locations else "")


def import_analysis(sid: str, analysis: dict, filename: str, source_file: str) -> dict:
    """Create a new episode, draft bible assets, scenes and detailed source-backed shots."""
    if not isinstance(analysis, dict) or not isinstance(analysis.get("shots"), list) or not analysis["shots"]:
        raise ValueError("ShotParser returned no shots to import.")
    if not store.get_series(sid):
        raise KeyError(sid)

    registry = analysis.get("globalEntityRegistry") or {}
    char_defs = _registry(registry, "CHARACTERS")
    location_defs = _registry(registry, "LOCATIONS")
    prop_defs = _registry(registry, "PROPS")
    title = _episode_label(analysis, location_defs, filename)
    existing_episodes = {item.get("title", "").casefold() for item in store.list_episodes(sid)}
    title = _short_unique(title, existing_episodes, "Episode")
    char_ids: dict[str, str] = {}
    location_ids: dict[str, str] = {}
    prop_ids: dict[str, str] = {}
    created_char_dirs: list[str] = []
    created_location_dirs: list[str] = []
    episode = None
    old_props = store.get_props(sid)
    new_props = list(old_props)
    used_character_names = {item.get("name", "").casefold() for item in store.list_characters(sid)}
    used_location_names = {item.get("name", "").casefold() for item in store.list_locations(sid)}
    used_prop_names = {item.get("name", "").casefold() for item in new_props if isinstance(item, dict)}

    try:
        for source_id, description in char_defs:
            number = re.search(r"\d+", source_id)
            name = _short_unique(_character_label(source_id, description, int(number.group(0)) if number else len(char_ids) + 1),
                                 used_character_names, "Character")
            character = store.new_character(name, appearance=description, draft=True)
            character["id"] = ""
            saved = store.save_character(sid, character, bump=False)
            char_ids[source_id] = saved["id"]
            created_char_dirs.append(store.char_dir(sid, saved["id"]))

        for source_id, description in location_defs:
            number = re.search(r"\d+", source_id)
            name = _short_unique(_location_label(description, int(number.group(0)) if number else len(location_ids) + 1),
                                 used_location_names, "Location")
            location = store.new_location(name, description=description, draft=True)
            location["id"] = ""
            saved = store.save_location(sid, location, bump=False)
            location_ids[source_id] = saved["id"]
            created_location_dirs.append(store.loc_dir(sid, saved["id"]))

        used_prop_ids = {item.get("id") for item in new_props if isinstance(item, dict)}
        for source_id, description in prop_defs:
            number = re.search(r"\d+", source_id)
            name = _short_unique(_prop_label(description, int(number.group(0)) if number else len(prop_ids) + 1),
                                 used_prop_names, "Prop")
            base = store.slug(name, "prop")
            prop_id, suffix = base, 2
            while prop_id in used_prop_ids:
                prop_id = f"{base}_{suffix}"; suffix += 1
            used_prop_ids.add(prop_id)
            prop_ids[source_id] = prop_id
            new_props.append({"id": prop_id, "name": name, "description": description, "draft": True})

        source_shots = analysis["shots"]
        groups: list[dict] = []
        for raw in source_shots:
            if not isinstance(raw, dict):
                continue
            source_location = _shot_location(raw, location_defs)
            if not groups or groups[-1]["source_location"] != source_location:
                groups.append({"source_location": source_location, "shots": []})
            groups[-1]["shots"].append(raw)
        if not groups:
            raise ValueError("ShotParser returned malformed shot data.")

        episode = store.create_episode(sid, title)
        episode_id = episode["id"]
        source_dir = Path(store.ep_dir(sid, episode_id)) / "uploads"
        source_dir.mkdir(parents=True, exist_ok=True)
        source_dest = source_dir / Path(filename or "source_video.mp4").name
        source_dest = source_dest.with_name("shotparser_source" + source_dest.suffix.lower())
        shutil.copy2(source_file, source_dest)
        video = analysis.get("video") if isinstance(analysis.get("video"), dict) else {}
        source_rel = store.rel(str(source_dest))
        scene_list, shot_list = [], []
        transcript = analysis.get("transcript") if isinstance(analysis.get("transcript"), list) else []

        for scene_index, group in enumerate(groups, 1):
            scene_id = f"S{scene_index:02d}"
            source_location = group["source_location"]
            location_id = location_ids.get(source_location, "")
            scene_shots = group["shots"]
            source_text = " ".join(" ".join(_text(raw.get(k)) for k in ("action", "subjectBlocking", "composition", "regenerationPrompt")) for raw in scene_shots)
            scene_characters = [source for source in char_defs if source[0] in source_text]
            loc_description = dict(location_defs).get(source_location, "")
            scene_dialogue = []
            beats = []

            for order, raw in enumerate(scene_shots):
                start_s, end_s = _seconds(raw.get("startTime")), _seconds(raw.get("endTime"))
                matched_transcript = [segment for segment in transcript if isinstance(segment, dict)
                                      and start_s <= (float(segment.get("startSeconds", 0) or 0)
                                                       + float(segment.get("endSeconds", 0) or 0)) / 2 < end_s]
                raw_dialogue = _text(raw.get("dialogue"))
                if matched_transcript:
                    lines = [{"speaker": "", "line": _text(segment.get("text")).strip()}
                             for segment in matched_transcript if _text(segment.get("text")).strip()]
                elif raw_dialogue.strip() and raw_dialogue.strip().lower() != "none":
                    lines = [{"speaker": "", "line": raw_dialogue.strip()}]
                else:
                    lines = []
                if len(scene_characters) == 1:
                    for line in lines:
                        line["speaker"] = char_ids[scene_characters[0][0]]
                scene_dialogue.extend(lines)
                action = _text(raw.get("action")) or _text(raw.get("composition"))
                if action:
                    beats.append(action)
                cast = []
                raw_text = " ".join(_text(raw.get(k)) for k in ("action", "subjectBlocking", "composition", "regenerationPrompt"))
                for char_index, (source_id, _) in enumerate(char_defs):
                    if source_id in raw_text and source_id in char_ids:
                        cast.append({"id": char_ids[source_id], "position": planner.POSITIONS[min(char_index, len(planner.POSITIONS) - 1)], "outfit": "default"})
                dialogue_text = "; ".join(line["line"] for line in lines)
                if dialogue_text:
                    beats.append(f"Dialogue: {dialogue_text}")
                camera = ", ".join(part for part in (_text(raw.get("angle")), _text(raw.get("movement")),
                    _text(raw.get("lens")), _text(raw.get("focus"))) if part)
                props_in_shot = [prop_ids[source] for source, _ in prop_defs if source in raw_text and source in prop_ids]
                detail_lines = [
                    f"Source time: {_text(raw.get('startTime'))}–{_text(raw.get('endTime'))}",
                    f"Cut: {_text(raw.get('cut'))}", f"Shot type: {_text(raw.get('shotType'))}",
                    f"Subject blocking: {_text(raw.get('subjectBlocking'))}", f"Composition: {_text(raw.get('composition'))}",
                    f"Focus: {_text(raw.get('focus'))}", f"Lighting: {_text(raw.get('lighting'))}",
                    f"Color palette: {_text(raw.get('colorPalette'))}", f"Graphics overlays: {_text(raw.get('graphicsOverlays'))}",
                    f"SFX: {_text(raw.get('sfx'))}", f"Regeneration prompt: {_text(raw.get('regenerationPrompt'))}",
                ]
                duration = max(0.1, end_s - start_s)
                shot = planner.new_shot(
                    id=f"{scene_id}_SH{len(shot_list) + 1:02d}", scene_id=scene_id,
                    location_id=location_id, time_of_day="day", framing=_framing(_text(raw.get("shotType"))),
                    camera=camera, characters=cast, action=action, dialogue=lines,
                    sound=_text(raw.get("sfx")), action_seconds=duration, duration_s=duration,
                    duration_locked=True, start_mode="new", screen_text=_text(raw.get("graphicsOverlays")),
                    notes="\n".join(line for line in detail_lines if line.split(": ", 1)[-1].strip()),
                    source_analysis={"shot": raw, "transcript": matched_transcript,
                                     "dialogue": dialogue_text or raw_dialogue},
                    source_video_props=props_in_shot,
                )
                shot["source_entity_aliases"] = {
                    **{f"[{source}]": store.get_character(sid, char_ids[source])["name"]
                       for source, _ in char_defs if source in char_ids},
                    **{f"[{source}]": next((item["name"] for item in new_props if item.get("id") == prop_ids.get(source)), source)
                       for source, _ in prop_defs if source in prop_ids},
                    **({f"[{source_location}]": (store.get_location(sid, location_id) or {}).get("name", _location_label(loc_description, 1))}
                       if source_location and loc_description and location_id else {}),
                }
                shot_list.append(shot)

            scene_list.append({"id": scene_id, "location_id": location_id, "time_of_day": "day",
                               "summary": loc_description or (beats[0] if beats else f"Scene {scene_index}"),
                               "characters": [{"id": char_ids[source], "outfit": "default"} for source, _ in scene_characters],
                               "beats": beats, "dialogue": scene_dialogue})

        episode["story"] = analysis.get("regenerationPrompt") or f"Reconstruction of {filename}"
        episode["scenes"] = scene_list
        episode["shots"] = shot_list
        episode["source_video_analysis"] = {
            "source": source_rel,
            "filename": filename,
            "video": video,
            "format_version": analysis.get("formatVersion", ""),
            "global_entity_registry": registry,
            "transcript": transcript,
            "regeneration_prompt": analysis.get("regenerationPrompt", ""),
        }
        store.save_props(sid, new_props)
        store.save_episode(sid, episode)
        return episode
    except Exception:
        store.save_props(sid, old_props)
        for path in created_char_dirs + created_location_dirs:
            if Path(path).is_dir():
                store.archive_dir(path)
        if episode and Path(store.ep_dir(sid, episode["id"])).is_dir():
            store.archive_dir(store.ep_dir(sid, episode["id"]))
        raise
