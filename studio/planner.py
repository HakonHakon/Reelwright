"""Story -> bible draft, scenes and shots. The LLM is schema-constrained to bible ids."""

import copy
import math
import re

from . import expressions, llm, prompts, store

EXPRESSION_KEYS = tuple(expressions.EXPRESSIONS)

FRAMINGS = ["extreme wide", "wide", "full", "medium wide", "medium", "medium close-up", "close-up",
            "extreme close-up", "over-the-shoulder", "two-shot", "insert"]
POSITIONS = ["left", "right", "center", "background", "foreground"]
WIDE_FRAMINGS = {"extreme wide", "wide", "full", "medium wide"}
PUNCH_FRAMINGS = {"medium", "medium close-up", "close-up", "extreme close-up", "over-the-shoulder", "two-shot"}


def _ids_schema(ids: list[str]) -> dict:
    return {"type": "string", "enum": ids} if ids else {"type": "string"}


# ── Bible draft ─────────────────────────────────────────────────────────

BIBLE_SCHEMA = {
    "type": "object",
    "properties": {
        "characters": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"},
            "appearance": {"type": "string", "description": "50-80 words of stable physical identity only: age, build, face, hair, skin, eyes. No actions, emotions, poses, camera, props, timestamps or events."},
            "outfit": {"type": "string", "description": "Canonical clothing only. No actions, props, scene order, timestamps or emotions."},
            "voice": {"type": "string", "description": "how they sound"},
        }, "required": ["name", "appearance", "outfit"]}},
        "locations": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"},
            "description": {"type": "string", "description": "40-70 words describing only fixed geography, layout, architecture and landmarks. No people, actions, shots or story events."},
            "time_of_day": {"type": "string", "description": "One short canonical value such as day, night, dawn, dusk, or interior daylight."},
            "ambience": {"type": "string"},
        }, "required": ["name", "description"]}},
    },
    "required": ["characters", "locations"],
}


def draft_bible(s: dict, sid: str, story: str) -> dict:
    existing_c = {c["name"].lower() for c in store.list_characters(sid)}
    existing_l = {l["name"].lower() for l in store.list_locations(sid)}
    data = llm.chat(
        s, "planner",
        "You are a film pre-production assistant. Extract every recurring character and every location "
        "from the story. Write concrete visual descriptions a concept artist could draw from. Keep bible fields "
        "strictly canonical: appearance is identity only, outfit is clothing only, and location description is "
        "fixed geography only. Never copy timeline, action, emotion, camera, blocking, temporary props or events "
        "into a character or location description; those belong only in scene and shot plans. "
        "Do not invent characters. Besides the places the story names, add the in-between places a "
        "character must pass through when the story moves them from one place to another and a real film "
        "would show it (e.g. the lift and lobby of their building, the street outside, the back seat of a car), "
        "but only places implied by the geography of the story.",
        f"STORY:\n{story}", BIBLE_SCHEMA, temperature=0.4)
    added = {"characters": [], "locations": []}
    for c in data.get("characters", []):
        if not c.get("name") or c["name"].lower() in existing_c:
            continue
        ch = store.new_character(c["name"], appearance=c.get("appearance", ""),
                                 outfits={"default": c.get("outfit", "")}, draft=True)
        ch["voice"]["description"] = c.get("voice", "")
        added["characters"].append(store.save_character(sid, ch, bump=False)["id"])
    for l in data.get("locations", []):
        if not l.get("name") or l["name"].lower() in existing_l:
            continue
        tod = prompts.canonical_time(l.get("time_of_day") or "") or "day"
        loc = store.new_location(l["name"], description=l.get("description", ""),
                                 variants={tod: ""}, ambience=l.get("ambience", ""), draft=True)
        added["locations"].append(store.save_location(sid, loc, bump=False)["id"])
    return added


_HAIR_TONES = {
    "blonde": "blonde", "blond": "blonde", "platinum": "blonde", "golden": "blonde",
    "black": "dark", "dark": "dark", "brunette": "dark", "brown": "dark", "chestnut": "dark",
    "red": "red", "ginger": "red", "auburn": "red", "copper": "red",
    "grey": "grey", "gray": "grey", "silver": "grey", "white": "grey",
}
_HAIR = re.compile(r"\b(" + "|".join(_HAIR_TONES) + r")[\w-]*(?:\s+(?!and\b|with\b|or\b)[\w-]+){0,2}?\s+hair\b"
                   r"|\bhair\s+(?:is\s+|that\s+is\s+)?(" + "|".join(_HAIR_TONES) + r")\b", re.I)
_BALD = re.compile(r"\b(bald|shaved head|shaven head)\b", re.I)


def _hair(text: str) -> str:
    if _BALD.search(text or ""):
        return "bald"
    m = _HAIR.search(text or "")
    return _HAIR_TONES[(m.group(1) or m.group(2)).lower()] if m else ""


def appearance_conflict(brief: str, photo: str) -> tuple[str, str] | None:
    """('dark hair', 'blonde hair') when the brief's description and the photo description disagree on hair, the
    trait a vision model reads most reliably. A mismatch usually means the photo went to the wrong character."""
    a, b = _hair(brief), _hair(photo)
    if a and b and a != b:
        label = lambda tone: "bald" if tone == "bald" else f"{tone} hair"
        return label(a), label(b)
    return None


# ── Scene pass ──────────────────────────────────────────────────────────

def _bible_brief(b: dict) -> str:
    lines = ["CHARACTERS (use these ids exactly):"]
    for c in b["characters"].values():
        outfits = ", ".join((c.get("outfits") or {}).keys())
        lines.append(f"- {c['id']}: {c['name']}. {c.get('appearance', '')[:160]} Outfits: {outfits}")
    lines.append("LOCATIONS (use these ids exactly):")
    for l in b["locations"].values():
        variants = ", ".join((l.get("variants") or {}).keys())
        lines.append(f"- {l['id']}: {l['name']}. {l.get('description', '')[:160]} Times: {variants}")
    props = b.get("props") or []
    if props:
        lines.append("PROPS: " + "; ".join(f"{p.get('id')}: {p.get('description', '')}" for p in props))
    return "\n".join(lines)


def _scene_schema(b: dict) -> dict:
    cids, lids = list(b["characters"].keys()), list(b["locations"].keys())
    return {
        "type": "object",
        "properties": {
            "target_runtime_seconds": {"type": "number", "description": "total on-screen length the brief asks for, in seconds; 0 when the brief names none"},
            "target_shot_count": {"type": "integer", "description": "number of shots the brief asks for or lists; 0 when the brief names none"},
            "scenes": {"type": "array", "items": {"type": "object", "properties": {
            "location_id": _ids_schema(lids),
            "time_of_day": {"type": "string"},
            "summary": {"type": "string"},
            "seconds": {"type": "number", "description": "this scene's share of the runtime in seconds (from the brief's timings when given)"},
            "shot_count": {"type": "integer", "description": "shots the brief gives this scene; 0 when it does not say"},
            "characters": {"type": "array", "items": {"type": "object", "properties": {
                "id": _ids_schema(cids), "outfit": {"type": "string"},
                "condition": {"type": "string", "description": "e.g. wet, injured, holding umbrella; empty if none"},
            }, "required": ["id", "outfit"]}},
            "beats": {"type": "array", "items": {"type": "string"}},
            "dialogue": {"type": "array", "items": {"type": "object", "properties": {
                "speaker": _ids_schema(cids), "line": {"type": "string"}}, "required": ["speaker", "line"]}},
        }, "required": ["location_id", "summary", "characters", "beats", "dialogue"]}}},
        "required": ["scenes"],
    }


# ── Runtime budget: the brief's length and shot count are hard limits ───

_MINUTES = re.compile(r"(\d+(?:[.,]\d+)?)\s*[- ]?(?:minutes?|mins?|min)\b", re.I)
_SECONDS = re.compile(r"(\d+(?:[.,]\d+)?)\s*[- ]?(?:seconds?|secs?|sec|s)\b", re.I)
_SHOTS = re.compile(r"(\d{1,3})\s*[- ]?(?:shots?|cuts?)\b", re.I)
_TIMECODE = re.compile(r"(\d{1,2}):(\d{2}(?:[.,]\d+)?)\s*[–—-]\s*(\d{1,2}):(\d{2}(?:[.,]\d+)?)")
BUDGET_TOLERANCE = 0.10


def _num(text: str) -> float:
    return float(text.replace(",", "."))


_LISTED_SHOT = re.compile(r"^\s*(?:shot\s*)?\d{1,3}[.):]\s+(\d{1,2}:\d{2}(?:[.,]\d+)?\s*[–—-]\s*\d{1,2}:\d{2}(?:[.,]\d+)?)",
                          re.I | re.M)
_FORMAT_WORDS = re.compile(r"\b(film|video|movie|montage|clip|short|trailer|teaser|reel|runtime|length|duration|"
                           r"long|format|commercial|advert|episode|drama|cut|sequence|story)\b", re.I)


def listed_shots(story: str) -> list[str]:
    """The timecode ranges of a numbered shot plan written in the brief ("3. 00:03.6–00:05.1 — …")."""
    return _LISTED_SHOT.findall(story or "")


_TOTAL_WORDS = re.compile(r"\b(total|overall|in all|altogether|runtime|run time|full length)\b", re.I)
_SECONDS_LIST = re.compile(r"((?:\d+(?:[.,]\d+)?\s*(?:,|and|\+|&)\s*)+\d+(?:[.,]\d+)?)\s*[- ]?(?:seconds?|secs?|sec|s)\b",
                           re.I)


def _stated_total_seconds(lines: list[str]) -> float:
    """The film's total length when the brief states it as a total ('Total runtime: 89.8 seconds') or as a list
    of part lengths ('clips of 20.5, 25.1, 16.3 and 27.9 seconds' → 89.8). Only the last number of such a list is
    next to the word 'seconds', so reading the first match alone took one clip's length as the whole film."""
    for line in lines:
        if _TOTAL_WORDS.search(line):
            m = _MINUTES.search(line)
            if m and 0 < _num(m.group(1)) <= 30 and not _SECONDS.search(line):
                return _num(m.group(1)) * 60
            matches = [_num(x) for x in _SECONDS.findall(line)]
            if matches and 3 <= matches[-1] <= 1800:
                return matches[-1] if len(matches) == 1 else max(matches)
    for line in lines:
        m = _SECONDS_LIST.search(line)
        if m:
            parts = [_num(x) for x in re.findall(r"\d+(?:[.,]\d+)?", m.group(1))]
            if len(parts) >= 2 and 3 <= sum(parts) <= 1800:
                return round(sum(parts), 1)
    return 0.0


def brief_budget(story: str) -> dict:
    """Runtime and shot count the brief states about the film itself (e.g. '30-second, 16-shot montage', 'a 2 min
    film'). Only the head of the brief is read, and only lines that talk about the film's format, so 'she waits
    5 seconds' or 'three shots ring out' inside the story are not taken as the film's length."""
    lines = [line for line in (story or "")[:800].splitlines() if _FORMAT_WORDS.search(line)]
    seconds, shots = _stated_total_seconds(lines), 0
    for line in lines:
        m = _MINUTES.search(line)
        if not seconds and m and 0 < _num(m.group(1)) <= 30:
            seconds = _num(m.group(1)) * 60
        m = _SECONDS.search(line)
        if not seconds and m and 3 <= _num(m.group(1)) <= 1800:
            seconds = _num(m.group(1))
        m = _SHOTS.search(line)
        if not shots and m and 0 < int(m.group(1)) <= 300:
            shots = int(m.group(1))
    # A numbered, timecoded shot plan ("3. 00:03.6–00:05.1 — Hakon close-up") is the strongest statement of all.
    listed = _LISTED_SHOT.findall(story or "")
    if len(listed) >= 2:
        shots = len(listed)
        ends = [int(c) * 60 + _num(d) for _a, _b, c, d in (_TIMECODE.search(x).groups() for x in listed)]
        seconds = seconds or round(max(ends), 1)
    return {"seconds": round(seconds, 1), "shots": shots}


def _timecode_seconds(text: str) -> float:
    """'00:01.2–00:03.6' anywhere in the text → 2.4 seconds (sum of all ranges)."""
    total = 0.0
    for a, b, c, d in _TIMECODE.findall(text or ""):
        span = (int(c) * 60 + _num(d)) - (int(a) * 60 + _num(b))
        if 0 < span < 600:
            total += span
    return round(total, 2)


def allocate_budget(scenes: list[dict], target_seconds: float, target_shots: int) -> None:
    """Give every scene a 'budget' {seconds, shots}. Scene seconds come from the planner or the brief's timecodes,
    rescaled to the target; shot counts are split in proportion (largest remainder, at least one per scene)."""
    if not scenes or (not target_seconds and not target_shots):
        return
    raw = []
    for sc in scenes:
        sec = float(sc.get("seconds") or 0) or _timecode_seconds(" ".join([sc.get("summary", "")] + list(sc.get("beats") or [])))
        raw.append(max(sec, 0.0))
    if not any(raw):
        raw = [1.0] * len(scenes)
    raw = [r or (sum(raw) / max(1, sum(1 for x in raw if x))) for r in raw]
    total = sum(raw)
    secs = [r / total * target_seconds for r in raw] if target_seconds else raw
    given = [int(sc.get("shot_count") or 0) for sc in scenes]
    if target_shots:
        if sum(given) == target_shots and all(given):
            counts = given
        else:
            n = max(target_shots, len(scenes))
            share = [s_ / sum(secs) * n for s_ in secs]
            counts = [max(1, math.floor(x)) for x in share]
            order = sorted(range(len(scenes)), key=lambda i: share[i] - math.floor(share[i]), reverse=True)
            k = 0
            while sum(counts) < n and order:
                counts[order[k % len(order)]] += 1
                k += 1
            while sum(counts) > n and max(counts) > 1:
                counts[counts.index(max(counts))] -= 1
    else:
        counts = [max(1, math.ceil(s_ / 2.5)) for s_ in secs]     # no count given: about one shot per 2.5 s at most
    for sc, s_, k in zip(scenes, secs, counts):
        sc["budget"] = {"seconds": round(s_, 2), "shots": int(k)}


def fit_durations(shots: list[dict], scenes: list[dict], b: dict, max_seconds: float) -> None:
    """Scale each scene's free action time so its shots fill the scene's budgeted seconds. Speech time and
    locked durations are kept; only action_seconds moves, so later re-computes give the same length."""
    budgets = {sc["id"]: (sc.get("budget") or {}).get("seconds") for sc in scenes}
    for scene_id, target in budgets.items():
        if not target:
            continue
        group = [sh for sh in shots if sh.get("scene_id") == scene_id]
        free = [sh for sh in group if not sh.get("duration_locked")]
        if not free:
            continue
        fixed = sum(float(sh.get("duration_s") or 0) for sh in group if sh.get("duration_locked"))
        for sh in free:
            sh["vo_over_cut"] = True
        speech = sum(speech_seconds(sh, b) + 0.5 for sh in free)
        old_action = sum(float(sh.get("action_seconds") or 0) for sh in free)
        room = max(target - fixed - speech, 0.0)
        for sh in free:      # keep the planner's relative pacing: a long beat stays longer than a glance
            sh["min_seconds"] = BUDGET_MIN_SHOT_SECONDS
            weight = (float(sh.get("action_seconds") or 0) / old_action) if old_action > 0 else 1 / len(free)
            sh["action_seconds"] = round(room * weight, 2)
            sh["duration_s"] = compute_duration(sh, b, max_seconds)


def plan_check(budget: dict, shots: list[dict]) -> dict:
    """How the plan compares with what the brief asked for; 'ok' is False when it runs long or has too many shots."""
    seconds, count = runtime_seconds(shots), len(shots)
    target_s, target_n = float(budget.get("seconds") or 0), int(budget.get("shots") or 0)
    problems = []
    if target_s and seconds > target_s * (1 + BUDGET_TOLERANCE):
        problems.append(f"runs {seconds:.1f}s, the brief asks for {target_s:.0f}s")
    if target_n and count > math.ceil(target_n * (1 + BUDGET_TOLERANCE)):
        problems.append(f"has {count} shots, the brief asks for {target_n}")
    return {"target_seconds": target_s, "target_shots": target_n, "planned_seconds": seconds,
            "planned_shots": count, "ok": not problems,
            "message": ("Plan matches the brief: " if not problems else "Plan is off the brief: ")
            + (", ".join(problems) if problems else f"{count} shots, {seconds:.1f}s.")}


TRANSITION_RULES = (
    "Geography: when a character leaves one location and appears in a different one, end the earlier scene "
    "with a clear exit beat (they cross to the door, leave) and open the later scene with an arrival or travel beat."
)


BUDGET_RULES = (
    "Runtime: if the brief states a total length or a number of shots, report them in target_runtime_seconds "
    "and target_shot_count, and give every scene its seconds and shot_count so the scenes add up to exactly those "
    "totals (use the brief's own timings when it gives them). These are hard limits: never add scenes, moments or "
    "travel the brief does not ask for; one montage moment is one scene. "
)


def plan_scenes(s: dict, b: dict, story: str, reference_mode: bool = False) -> tuple[list[dict], dict]:
    """Scenes plus the runtime/shot targets the planner read from the brief ({seconds, shots}, 0 = none)."""
    if not b["locations"]:
        raise ValueError("Add at least one location to the bible first (or use 'Draft bible from story').")
    data = llm.chat(
        s, "planner",
        "You break stories into film scenes. A new scene starts when the location or time changes. "
        "Copy dialogue word for word from the story. Use only the given character and location ids. " + BUDGET_RULES +
        ("This is source-video reconstruction. Use only actions, people, places and dialogue explicitly supported "
         "by the timestamped observations. Do not invent entrances, exits, travel, transition scenes, reactions, "
         "props or dialogue. Preserve the source cut order, including abrupt cuts. Mark uncertain details in notes. "
         if reference_mode else "") +
        "Beats are short visual actions in story order; include every visual moment of the story "
        "(arrivals, reveals, weather and light changes), each as its own beat, with any line spoken at that moment. "
        + ("" if reference_mode else TRANSITION_RULES),
        f"{_bible_brief(b)}\n\nSTORY:\n{story}", _scene_schema(b), temperature=0.5)
    scenes = []
    for i, sc in enumerate(data.get("scenes", []), 1):
        sc["id"] = f"S{i:02d}"
        store.normalize_cast(b["characters"], sc)
        scenes.append(sc)
    if not scenes:
        raise ValueError("The planner returned no scenes. Try a longer story or another model.")
    try:
        targets = {"seconds": max(0.0, float(data.get("target_runtime_seconds") or 0)),
                   "shots": max(0, int(data.get("target_shot_count") or 0))}
    except (TypeError, ValueError):
        targets = {"seconds": 0.0, "shots": 0}
    return scenes, targets


# ── Bridge pass: how did they get there? ────────────────────────────────

TIME_JUMP = re.compile(r"\b(later|next (day|morning|night|week)|the following|meanwhile|flashback|years? (ago|later)|"
                       r"weeks? later|days? later|hours? later|that (morning|evening|night)|elsewhere)\b", re.I)


MOVES = ["through one door or a few steps", "a real journey", "an intentional time jump"]
_GENERIC_PLACE_WORDS = {"interior", "exterior", "inside", "outside", "room", "street", "road", "house", "home",
                        "the", "and", "night", "day", "front", "back"}


def _place_words(loc: dict | None) -> set[str]:
    text = f"{(loc or {}).get('id', '')} {(loc or {}).get('name', '')}".lower()
    return {w.removesuffix("s") for w in re.findall(r"[a-z]{4,}", text)} - _GENERIC_PLACE_WORDS


def _same_place(b: dict, la: str, lb: str) -> bool:
    """'Maryam's Bakery' and 'Bakery Exterior' are two sides of one door."""
    return bool(_place_words(b["locations"].get(la)) & _place_words(b["locations"].get(lb)))


def _bridge_schema(lids: list[str]) -> dict:
    return {"type": "object", "properties": {
        "move": {"type": "string", "enum": MOVES, "description": "decide this first"},
        "location_id": {"type": "string", "enum": lids + ["new"]},
        "new_location_name": {"type": "string", "description": "only when location_id is 'new'"},
        "new_location_description": {"type": "string", "description": "40-70 words, only when location_id is 'new'"},
        "time_of_day": {"type": "string"},
        "summary": {"type": "string"},
        "beats": {"type": "array", "items": {"type": "string"}, "description": "1-3 short visual beats"},
    }, "required": ["move", "location_id", "summary", "beats"]}


def find_gaps(scenes: list[dict], b: dict | None = None) -> list[tuple[int, list[str]]]:
    """Indexes i where scene i -> i+1 moves a carried-over character to another place without a marked time jump."""
    bible, gaps = b, []
    for i in range(len(scenes) - 1):
        a, b = scenes[i], scenes[i + 1]
        if not a.get("location_id") or a.get("location_id") == b.get("location_id") or b.get("transition"):
            continue
        if bible and _same_place(bible, a["location_id"], b.get("location_id", "")):
            continue
        carried = [c["id"] for c in b.get("characters", []) if c["id"] in {x["id"] for x in a.get("characters", [])}]
        if not carried:
            continue
        opening = " ".join([b.get("summary", "")] + (b.get("beats") or [])[:1])
        if TIME_JUMP.search(opening) or TIME_JUMP.search(b.get("time_of_day", "")):
            continue
        gaps.append((i, carried))
    return gaps


def bridge_scenes(s: dict, sid: str, b: dict, scenes: list[dict], log=print) -> list[dict]:
    """Insert short transition scenes where a character jumps between distant places with nothing in between."""
    out, added = list(scenes), 0
    for i, carried in find_gaps(scenes, b):
        a, nxt = scenes[i], scenes[i + 1]
        names = ", ".join(b["characters"].get(c, {}).get("name", c) for c in carried)
        data = llm.chat(
            s, "planner",
            "You are a script supervisor checking geography between two scenes of a film. The audience must "
            "understand how a character got from one place to the next. First classify the move. Examples: "
            "a street outside a shop -> inside that shop = through one door or a few steps; inside a shop -> its own "
            "pavement = through one door or a few steps; a room -> the corridor outside it = through one door or a few "
            "steps; the top floor of a tower -> a street across the city = a real journey; home -> office = a real "
            "journey; a scene that opens 'the next morning' = an intentional time jump. Only for a real journey, write "
            "1-3 visual beats of the part the two scenes leave out (the first beat starts right after the last beat "
            "of FROM; the last beat ends right before the first beat of TO; never repeat or anticipate their beats). "
            "All beats happen in the ONE location you choose (it is what gets drawn): if the journey passes several "
            "places, pick the one that tells it best, e.g. the building's lobby or entrance when leaving matters, "
            "the street when the walk matters. Make the beats purposeful: show the character's state of mind or "
            "plant something the story pays off later; never routine filler. Do not contradict the two scenes "
            "(outfit, weather, props, who is present). No dialogue. Prefer an existing location; use 'new' only for "
            "a place the character must pass through that the bible lacks (a lift, a lobby, a building entrance).",
            f"{_bible_brief(b)}\n\nCHARACTER(S) MOVING: {names}\n"
            f"FROM scene {a['id']} at {a.get('location_id')} ({a.get('time_of_day', '')}): {a.get('summary', '')}\n"
            f"  Last beats: {(a.get('beats') or [])[-2:]}\n"
            f"TO scene {nxt['id']} at {nxt.get('location_id')} ({nxt.get('time_of_day', '')}): {nxt.get('summary', '')}\n"
            f"  First beats: {(nxt.get('beats') or [])[:2]}",
            _bridge_schema(list(b["locations"].keys())), temperature=0.5)
        beats = [x for x in (data.get("beats") or []) if str(x).strip()][:3]
        if data.get("move") != "a real journey" or not beats:
            continue
        lid = data.get("location_id")
        if lid == "new" or lid not in b["locations"]:
            name = (data.get("new_location_name") or "").strip()
            if not name:
                continue
            existing = next((l for l in b["locations"].values()
                             if l["name"].lower() == name.lower() or l["id"] == store.slug(name, "location")), None)
            if existing:
                lid = existing["id"]
            else:
                tod = prompts.canonical_time(data.get("time_of_day") or a.get("time_of_day") or "") or "day"
                loc = store.new_location(name, description=data.get("new_location_description", ""),
                                         variants={tod: ""}, draft=True)
                saved = store.save_location(sid, loc, bump=False)
                lid = saved["id"]
                b["locations"][lid] = saved
                log(f"  new draft location for the bridge: {name}")
        cast = [dict(c) for c in nxt.get("characters", []) if c["id"] in carried]
        out.insert(i + 1 + added, {
            "location_id": lid, "time_of_day": data.get("time_of_day") or a.get("time_of_day", ""),
            "summary": data.get("summary", ""), "characters": cast, "beats": beats, "dialogue": [],
            "transition": True})
        added += 1
        log(f"  bridge after {a['id']}: {data.get('summary', '')[:70]}")
    for k, sc in enumerate(out, 1):
        sc["id"] = f"S{k:02d}"
    return out


# ── Shot pass ───────────────────────────────────────────────────────────

def _shot_schema(b: dict, scene: dict) -> dict:
    cids = [c["id"] for c in scene.get("characters", [])] or list(b["characters"].keys())
    return {
        "type": "object",
        "properties": {"shots": {"type": "array", "items": {"type": "object", "properties": {
            "framing": {"type": "string", "enum": FRAMINGS},
            "camera": {"type": "string", "description": "camera angle and ALL camera movement, e.g. 'eye level, slow tracking alongside', 'slow push-in', 'static'. A moving subject (walk, run, dance) usually gets a tracking or follow move. Never write camera moves in action"},
            "characters": {"type": "array", "items": {"type": "object", "properties": {
                "id": _ids_schema(cids), "position": {"type": "string", "enum": POSITIONS},
                "enters_at": {"type": "number", "description": "only for someone NOT in the first frame: the second they walk into the shot, at least 0.5 (e.g. 1). Leave it out entirely for everyone visible from the start; never 0"}},
                "required": ["id", "position"]}},
            "sings": {"type": "boolean", "description": "music videos only: true when a performer on screen sings or mouths this shot's part of the song, face large and toward camera. False for walking, dancing, b-roll and reaction shots"},
            "action": {"type": "string", "description": "one main visible action, with the body movement concrete (direction, pace, rhythm, e.g. 'walks slowly toward camera, shoulders hunched, heavy steps'); no camera moves here; include linked @character and @location mentions inline in the action; do not append Cast:/Location: metadata; do not use camera-facing portrait posing as a default; never describe a person's face, hair, eye colour, beard, earrings, tattoos or body build (the cast's photos decide the look; a brief's description of someone's face is for casting, not for shots); say what they do, hold and wear; someone who walks into the shot after it starts (arrives, enters through a door) is in this shot's characters with enters_at = the second they appear; the first frame is drawn without them, the action says where they are at the start ('X is off-screen beyond the doorway') and then 'After N seconds, X enters through ... and walks toward ...'; the shot gets an end frame showing them, so the video ends on their real face"},
            "performances": {"type": "array", "description": "one explicit physical pose, body orientation and eyeline for every character in this shot's cast", "items": {
                "type": "object", "properties": {
                    "character": _ids_schema(cids),
                    "pose": {"type": "string", "description": "specific visible stance, arm/hand position, gesture and prop interaction for this character at the shot's first instant (its first frame)"},
                    "facing": {"type": "string", "description": "where the torso and head are physically turned, in relation to the other people, prop, or movement"},
                    "gaze_target": {"type": "string", "description": "a person IN this shot, a prop, a path, or a direction off frame ('a point just off frame left') the eyes focus on; never name a person who is not in this shot; use camera only when the story explicitly calls for direct address, a selfie, or a photo"},
                    "expression": {"type": "string", "enum": list(EXPRESSION_KEYS), "description": "the face this character shows in this moment"},
                    "expression_strength": {"type": "string", "enum": ["subtle", "clear", "intense"]}},
                "required": ["character", "pose", "facing", "gaze_target", "expression"]}},
            "dialogue": {"type": "array", "items": {"type": "object", "properties": {
                "speaker": _ids_schema(cids), "line": {"type": "string"},
                "emotion": {"type": "string", "description": "acting direction for the voice, 3-8 words, e.g. thrilled, shouting with joy"},
                "voiceover": {"type": "boolean", "description": "true for narration or inner voice heard over the picture: no one on screen moves their lips, even if the narrator is the person we see"}}, "required": ["speaker", "line"]}},
            "sound": {"type": "string"},
            "action_seconds": {"type": "number", "description": "seconds of action besides speech, 1-6"},
            "continuous_with_previous": {"type": "boolean"},
        }, "required": ["framing", "camera", "characters", "action", "performances", "dialogue", "action_seconds"]}}},
        "required": ["shots"],
    }


def _neighbour_brief(prev: dict | None, nxt: dict | None) -> str:
    def where(sc):
        return f"{sc.get('location_id')} ({sc.get('time_of_day', '')})"
    out = []
    if prev:
        beats = prev.get("beats") or []
        out.append(f"PREVIOUS SCENE {prev.get('id', '')} at {where(prev)}: {prev.get('summary', '')}"
                   + (f" Its last beat: {beats[-1]}" if beats else ""))
    if nxt:
        beats = nxt.get("beats") or []
        out.append(f"NEXT SCENE {nxt.get('id', '')} at {where(nxt)}: {nxt.get('summary', '')}"
                   + (f" Its first beat: {beats[0]}" if beats else ""))
    return ("\n" + "\n".join(out)) if out else ""


SHOT_CONTINUITY_RULES = (
    " Continuity across scenes: if the previous scene was somewhere else and a character continues from it, "
    "the first shots must show them arriving or entering (through the door, out of the car, walking up), unless "
    "the scene is an intentional time jump. If the next scene is somewhere else, the last shot must give a clean "
    "exit: the character leaves frame, goes through a door, or turns away and walks off, so the cut to the next "
    "place makes sense. Keep props and condition continuous across the cut (a jacket put on stays on, rain-soaked "
    "stays soaked). A transition scene is usually 1-3 shots: a wide or tracking shot of the character moving "
    "through the space, with sound carrying the mood."
)

ENGINE_RULES = (
    " How the shots get rendered (plan for it): a shot where a visible face speaks a line, or a performer sings the "
    "song (sings=true), goes to a lip-sync model that animates a talking or singing face and barely moves the body, "
    "so keep those shots medium to close, the face large and toward camera, the body mostly still. Every other shot "
    "(walking, running, dancing, gestures, b-roll) goes to a motion model that moves bodies well but cannot move lips "
    "to a voice. So never put on-screen dialogue on a walking, running or dancing shot: make narration over movement "
    "a voice-over line (voiceover=true), or cut to a closer still shot for the spoken line. One continuous movement "
    "per shot, 3-6 seconds: a dance or walk longer than 8 seconds is split into separate cuts of about 5 seconds, "
    "so describe its beats in order, one sentence each. Camera moves go only in camera, never in action."
)


def _budget_brief(scene: dict) -> str:
    budget = scene.get("budget") or {}
    if not budget.get("shots"):
        return ""
    k, secs = int(budget["shots"]), float(budget.get("seconds") or 0)
    exact = "exactly" if scene.get("shot_count") else "at most"
    return (f"\nBUDGET (hard limit from the brief): write {exact} {k} shot{'s' if k != 1 else ''}"
            + (f" for about {secs:.1f} seconds on screen in total; set action_seconds so the shots add up to that"
               if secs else "")
            + ". Merge beats into fewer shots rather than exceeding it.")


def plan_shots(s: dict, b: dict, scene: dict, prev: dict | None = None, nxt: dict | None = None,
               reference_mode: bool = False) -> list[dict]:
    rules = (
        "Rules: one main action per shot; at most two speaking characters in frame; "
        "for every character listed in a shot, provide exactly one performance entry with a concrete physical pose, "
        "body/head facing and a specific gaze target. Describe each person's own stance, arm and hand positions, "
        "gesture and prop interaction so the image model can show what each one is doing. In a multi-person action, "
        "state every person's action separately and keep each visible action readable. Choose the scene partner during "
        "an interaction, the prop during a prop action, or "
        "the path or focal point during movement. No one looks into the camera unless the story explicitly asks "
        "for direct address, a selfie or a photo; never leave eyelines implied or use generic 'looks forward'. "
        "The action text must also state the visible beat in present tense, not merely summarize intention. "
        "Name only people who are IN this shot (its characters list) in its action, pose, facing and gaze_target: "
        "the image model draws every person the text names, so a listener outside the frame is a direction, e.g. "
        "'looks at a point just off frame right', never 'looks at the Man offscreen'. Never quote the spoken line "
        "in action (it is drawn as a caption); it belongs only in dialogue. Each pose is the shot's FIRST instant "
        "(its first frame): a shot that changes state (waking, standing up, turning) poses the starting state and "
        "lets action describe the change, and gives a neutral expression when the face changes during the shot. "
        "In a close-up describe only what the frame shows (face, shoulders, a raised hand), not legs or feet. "
        "Include each cast member and the assigned location as inline @mentions at the point they appear in the action. "
        "Never append a trailing Cast: or Location: list. "
        "split long dialogue across shots so no shot has more than about 20 words; "
        "open the scene with a wider shot; keep each character on the same side of frame within the scene; "
        "set continuous_with_previous only when the action flows across the cut. "
        "Every dialogue line of the scene must appear exactly once across the shots, word for word, "
        "and must sit in the shot that shows the moment it is spoken: a line said in reaction to something "
        "goes in the shot AFTER that something is visible (e.g. a greeting to an animal only after the animal "
        "has arrived on screen). Cover every beat with at least one shot, in story order, including visual "
        "moments without dialogue (weather changes, a reveal, a wide establishing view). Give every line an acting "
        "direction in 'emotion' (how it is said: e.g. 'frightened, calling from far away', 'shy but proud'). Name concrete props "
        "consistently with the story (a paper boat stays a paper boat)." +
        (" Source-video reconstruction: every action and cast member must be supported by observations for this "
         "exact time range. Do not add establishing coverage, reaction shots, exits, entrances, travel, props or "
         "movements absent from the source. Preserve abrupt cuts and shot order. Never let details from other "
         "timestamps leak into this shot. " if reference_mode else "") +
        ("" if reference_mode else SHOT_CONTINUITY_RULES) + ENGINE_RULES
    )
    user = (f"{_bible_brief(b)}\n\nSCENE {scene['id']} at {scene.get('location_id')} ({scene.get('time_of_day', '')}):\n"
            f"Summary: {scene.get('summary', '')}\nCharacters: {scene.get('characters')}\n"
            f"Beats: {scene.get('beats')}\nDialogue: {scene.get('dialogue')}"
            + (f"\nThis is a transition scene." if scene.get("transition") else "")
            + _neighbour_brief(prev, nxt) + _budget_brief(scene)
            + (f"\nDIRECTOR NOTE for this scene (follow it): {scene['director_note']}" if scene.get("director_note") else ""))
    system = "You are a film director writing a shot list. " + rules
    data = llm.chat(s, "planner", system, user, _shot_schema(b, scene), temperature=0.6)
    cap = int((scene.get("budget") or {}).get("shots") or 0)
    if cap and len(data.get("shots") or []) > cap:      # one corrective pass; merge instead of dropping beats
        data = llm.chat(s, "planner", system,
                        user + f"\nYour previous answer had {len(data['shots'])} shots. Return at most {cap}, "
                               "merging beats; keep every dialogue line.",
                        _shot_schema(b, scene), temperature=0.4)
    outfits = {c["id"]: c.get("outfit") for c in scene.get("characters", [])}
    shots = []
    for i, sh in enumerate(data.get("shots", []), 1):
        store.normalize_cast(b["characters"], sh)
        for ch in sh.get("characters", []):
            ch["outfit"] = _match_outfit(b, ch["id"], outfits.get(ch["id"]))
            if float(ch.get("enters_at") or 0) < 0.5:     # 0 = there from the start, not a late entrance
                ch.pop("enters_at", None)
        for perf in sh.get("performances") or []:     # the face each character shows is forced in frame and take
            entry = next((ch for ch in sh.get("characters", []) if ch.get("id") == perf.get("character")), None)
            if entry is not None and perf.get("expression") in EXPRESSION_KEYS and perf["expression"] != "neutral":
                entry["expression"] = perf["expression"]
                entry["expression_strength"] = perf.get("expression_strength") if perf.get("expression_strength") in (
                    "subtle", "clear", "intense") else "clear"
        action = _shot_action_with_performance(sh, b, scene)
        shots.append(new_shot(
            scene_id=scene["id"], id=f"{scene['id']}_SH{i:02d}",
            location_id=scene.get("location_id"), time_of_day=_match_tod(b, scene), light=scene_light(b, scene),
            framing=sh.get("framing", "medium"), camera=sh.get("camera", ""),
            characters=sh.get("characters", []), action=action,
            dialogue=[d for d in sh.get("dialogue", []) if d.get("line", "").strip()],
            sound=sh.get("sound", ""), action_seconds=float(sh.get("action_seconds") or 2),
            **({"sings": bool(sh["sings"])} if "sings" in sh else {}),
            # A chained shot never gets its own reference-built frame (it starts from the previous take's last
            # frame), so identity drifts with every link. The planner only records the hint; chaining stays a
            # deliberate choice in the shot list.
            flows_from_previous=bool(sh.get("continuous_with_previous")) and i > 1, start_mode="new"))
    return shots


def _shot_action_with_performance(sh: dict, bible: dict, scene: dict | None = None) -> str:
    """Persist model-produced eyelines in the action text consumed by every image backend."""
    cast = sh.get("characters") or []
    if not cast:
        return str(sh.get("action") or "")
    directions = {str(item.get("character")): item for item in (sh.get("performances") or [])
                  if isinstance(item, dict) and item.get("character")}
    names = {str(cid): str(character.get("name") or cid)
             for cid, character in (bible.get("characters") or {}).items()}
    action = str(sh.get("action") or "").strip()
    scene = scene or {}
    source_cue = " ".join([
        str(scene.get("summary") or ""),
        " ".join(str(beat) for beat in (scene.get("beats") or [])),
        " ".join(str(line.get("line") or "") for line in (scene.get("dialogue") or []) if isinstance(line, dict)),
    ]).lower()
    camera_allowed = bool(re.search(
        r"\b(?:look(?:s|ing)?\s+(?:directly\s+)?(?:at|into)\s+(?:the\s+)?(?:camera|lens)|"
        r"address(?:es|ing)?\s+(?:the\s+)?camera|speak(?:s|ing)?\s+(?:directly\s+)?to\s+(?:the\s+)?camera|"
        r"direct-to-camera|selfie|pose\s+for\s+(?:a\s+)?photo)\b", source_cue))
    interaction = bool(re.search(r"\b(look|gaze|watch|face|kiss|speak|talk|argue|confront|approach|embrace|hold hands)\w*\b", action, re.I))
    moving = bool(re.search(r"\b(walk|run|enter|leave|exit|cross|move|approach|turn away|head toward)\w*\b", action, re.I))
    directions_out = []
    for i, role in enumerate(cast):
        cid = str(role.get("id") or "")
        name = names.get(cid, cid or "The character")
        other = next((names.get(str(r.get("id") or ""), str(r.get("id") or ""))
                      for r in cast if str(r.get("id") or "") != cid), "")
        data = directions.get(cid, {})
        facing = str(data.get("facing") or "").strip()
        target = str(data.get("gaze_target") or "").strip()
        if not target or (re.search(r"\b(camera|lens|viewer)\b", target, re.I) and not camera_allowed):
            target = other if other and interaction and not moving else (
                "the path ahead" if moving else "the focal point of the action")
        if not facing or (re.search(r"\b(camera|lens)\b", facing, re.I) and not camera_allowed):
            facing = f"in a natural three-quarter turn toward {target}"
        # Resolve character ids in the generated direction to the names shown in the prompt.
        for other_id, other_name in names.items():
            if other_id != cid:
                target = re.sub(rf"(?<!\w){re.escape(other_id)}(?!\w)", other_name, target, flags=re.I)
                facing = re.sub(rf"(?<!\w){re.escape(other_id)}(?!\w)", other_name, facing, flags=re.I)
        pose = str(data.get("pose") or "").strip()
        pose_text = f"{name}: {pose}; " if pose else ""
        directions_out.append(f"{pose_text}{name} faces {facing} and looks at {target}")
    if not directions_out:
        return action
    instruction = "Performance and eyelines: " + "; ".join(directions_out) + "."
    return f"{action} {instruction}".strip()


def _match_outfit(b, cid, outfit_text):
    c = store.find_character(b["characters"], cid)
    if not c:
        return "default"
    keys = list((c.get("outfits") or {"default": ""}).keys())
    t = (outfit_text or "").lower()
    for k in keys:
        if k.lower() in t or t in k.lower():
            return k
    return c.get("default_outfit") or keys[0]


def _match_tod(b, scene):
    loc = b["locations"].get(scene.get("location_id") or "")
    t = (scene.get("time_of_day") or "").lower()
    if not loc:
        return t
    for k in (loc.get("variants") or {}):
        if k.lower() in t or t in k.lower():
            return k
    return next(iter(loc.get("variants") or {"day": ""}), t)


def scene_light(b, scene) -> str:
    """The scene's own time-of-day text when it says more than the location variant the shot is matched to
    ("Dusk, golden-hour romantic fantasy" vs "dusk"): the frame prompt draws this light, so two scenes at the same
    variant keep their different moods."""
    t = str(scene.get("time_of_day") or "").strip()
    return t if t and t.lower() != _match_tod(b, scene).lower() else ""


def new_shot(**fields) -> dict:
    shot = {
        "id": "", "scene_id": "", "order": 0, "location_id": "", "time_of_day": "", "light": "",
        "framing": "medium", "camera": "", "characters": [], "action": "", "dialogue": [],
        "sound": "", "action_seconds": 2.0, "duration_s": 0.0, "duration_locked": False,
        "start_mode": "new", "frame_source": "", "engine": "", "end_frame": "",
        "image_prompt_extra": "", "motion_prompt_extra": "",
        "image_prompt_override": "", "motion_prompt_override": "",
        "first_frame": None, "screen_text": "",
        "frame": {"candidates": [], "selected": None, "locked": False, "bible_sig": ""},
        "takes": {"items": [], "selected": None, "locked": False, "trim_in": 0.0, "trim_out": 0.0},
        "notes": "",
    }
    shot.update(fields)
    return shot


# ── Durations ───────────────────────────────────────────────────────────

MIN_SHOT_SECONDS = 2.0
BUDGET_MIN_SHOT_SECONDS = 1.0      # a brief that times its cuts (1.2 s close-ups) may go below the usual floor


def speech_seconds(shot: dict, b: dict) -> float:
    """Seconds of screen time the shot's lines need. Voice-over in a film whose brief sets the runtime is laid over
    the cut and may run across the next shots ('narrator across the opening cuts'), so it owns no screen time of
    its own there (shot['vo_over_cut']); otherwise one narration line stretched a 3 s close-up to 8 s."""
    from . import providers
    speech = 0.0
    for d in shot.get("dialogue", []) or []:
        if shot.get("vo_over_cut") and providers.is_voiceover(shot, d):
            continue
        c = store.find_character(b["characters"], d.get("speaker"))
        wpm = float(((c or {}).get("voice") or {}).get("wpm") or 140)
        words = len(re.findall(r"\w+", d.get("line", "")))
        speech += words / wpm * 60.0 + 0.3
    return speech


def compute_duration(shot: dict, b: dict, max_seconds: float) -> float:
    if shot.get("duration_locked") and shot.get("duration_s"):
        return float(shot["duration_s"])
    total = speech_seconds(shot, b) + float(shot.get("action_seconds") or 0) + 0.5
    floor = float(shot.get("min_seconds") or MIN_SHOT_SECONDS)
    return round(min(max(total, floor), max_seconds), 1)


MOTION_SHOT_MAX_SECONDS = 8.0     # longer body movement is split into cuts (Wan chains degrade after ~8 s)
MOTION_SHOT_TARGET_SECONDS = 5.0


def split_motion_shots(shots: list[dict], max_seconds: float = MOTION_SHOT_MAX_SECONDS,
                       target_seconds: float = MOTION_SHOT_TARGET_SECONDS) -> list[dict]:
    """A long shot without on-screen speech or singing (a dance, a walk) becomes several cuts of about 5 s, each
    with its part of the action in order and its own first frame. One long motion take is rendered as chained
    pieces, and faces, light and even the room drift a little at every hand-over; a cut resets all of that.
    Lip-sync shots are left alone. Returns the new list (the split shots keep the original's order)."""
    from . import prompts, providers
    out = []
    for sh in shots:
        d = float(sh.get("duration_s") or 0)
        if (d <= max_seconds or not sh.get("characters") or providers.on_screen_speech(sh) or providers.shot_sings(sh)
                or sh.get("cutaway")):
            out.append(sh)
            continue
        k = max(2, math.ceil(d / target_seconds - 0.2))
        staged = prompts.staged(sh)
        parts = [x for x in re.split(r"(?<=[.!?])\s+", staged.get("action") or "") if x.strip()]
        for i in range(k):
            if len(parts) >= k:
                action = " ".join(parts[round(i * len(parts) / k):round((i + 1) * len(parts) / k)])
            else:
                action = staged.get("action") or ""
                if i:
                    action = "Continuing the same movement: " + action
            piece = copy.deepcopy(sh)
            piece.update(id=sh["id"] if i == 0 or not sh.get("id") else f"{sh['id']}_{i + 1}", action=action,
                         camera=staged.get("camera", ""), duration_s=round(d / k, 2),
                         action_seconds=round(d / k - 0.5, 2), start_mode="new",
                         flows_from_previous=bool(i) or sh.get("flows_from_previous", False),
                         frame={"candidates": [], "selected": None, "locked": False, "bible_sig": ""},
                         takes={"items": [], "selected": None, "locked": False, "trim_in": 0.0, "trim_out": 0.0},
                         split_from=sh.get("id") or "")
            if i:
                piece.pop("first_frame", None)       # blocking describes the opening moment of the original only
            out.append(piece)
    for n, sh in enumerate(out):
        sh["order"] = n
    return out


def split_shot_by_beats(sh: dict) -> list[dict]:
    """One shot cut into pieces of at most two actions, a hand-over ending a piece (shot_craft.split_points). The
    first piece keeps the shot's id and opening blocking; the others get ids <id>_2, <id>_3 ... and draw their own
    first frame. Duration is shared by each piece's share of the action. A shot that needs no split comes back
    unchanged in a one-item list."""
    from . import shot_craft
    pieces = shot_craft.split_points(sh)
    if len(pieces) < 2:
        return [sh]
    d = float(sh.get("duration_s") or 0) or 5.0
    words = [max(4, len(p.split())) for p in pieces]
    out = []
    for i, action in enumerate(pieces):
        piece = copy.deepcopy(sh)
        seconds = max(2.0, round(d * words[i] / sum(words), 1))
        piece.update(id=sh["id"] if i == 0 or not sh.get("id") else f"{sh['id']}_{i + 1}", action=action,
                     duration_s=seconds, duration_locked=True, action_seconds=max(1.5, round(seconds - 0.5, 1)),
                     start_mode="new", flows_from_previous=bool(i) or sh.get("flows_from_previous", False),
                     frame={"candidates": [], "selected": None, "locked": False, "bible_sig": ""},
                     takes={"items": [], "selected": None, "locked": False, "trim_in": 0.0, "trim_out": 0.0},
                     split_from=sh.get("id") or "")
        for key in ("motion_prompt_override", "end_frame", "motion_manual"):
            piece.pop(key, None)                     # written for the whole shot; each cut gets its own
        if i:
            piece.pop("first_frame", None)          # the blocking describes the opening moment of the original only
        out.append(piece)
    return out


def split_beat_shots(shots: list[dict], log=print) -> list[dict]:
    """Planning pass: every shot shot_craft.needs_split flags (more than two actions, or a hand-over) becomes cuts."""
    from . import shot_craft
    out, n = [], 0
    for sh in shots:
        if shot_craft.needs_split(sh):
            pieces = split_shot_by_beats(sh)
            n += len(pieces) > 1
            out.extend(pieces)
        else:
            out.append(sh)
    for i, sh in enumerate(out):
        sh["order"] = i
    if n:
        log(f"  {n} shot(s) with more than two actions or a hand-over split into cuts ({len(shots)} -> {len(out)} shots)")
    return out


def assign_motion_presets(shots: list[dict], log=print) -> int:
    """Give each body-movement shot (no on-screen speech, no singing) the motion-library clip that fits its action,
    so it renders with Wan Animate following a real movement. Shots that already have one keep it."""
    from . import motion_library, providers
    rows = motion_library.items()
    n = 0
    for sh in shots:
        if (sh.get("motion_preset") or sh.get("motion_ref") or not sh.get("characters")
                or providers.on_screen_speech(sh) or providers.shot_sings(sh)):
            continue
        row = motion_library.match(sh, rows)
        if row:
            sh["motion_preset"] = row["id"]
            n += 1
    if n:
        log(f"  motion library: {n} shot(s) follow a library move (Wan Animate)")
    return n


def plan_episode(s: dict, sid: str, story: str, log=print, reference_mode: bool = False) -> tuple[list, list, dict]:
    """(scenes, shots, check): check compares the plan with the runtime / shot count the brief asks for."""
    b = store.bible(sid)
    log("Scene pass...")
    scenes, read = plan_scenes(s, b, story, reference_mode=reference_mode)
    stated = brief_budget(story)            # explicit numbers in the brief win over the model's reading
    budget = {"seconds": stated["seconds"] or read["seconds"], "shots": stated["shots"] or read["shots"]}
    log(f"  {len(scenes)} scenes")
    if budget["seconds"] or budget["shots"]:
        log(f"  budget from the brief: {budget['seconds'] or '?'}s, {budget['shots'] or 'any number of'} shots")
        allocate_budget(scenes, budget["seconds"], budget["shots"])
    elif s.get("plan_bridges", True) and not reference_mode:
        # Bridge scenes add travel the brief did not ask for, so they are only offered without a stated budget.
        log("Bridge pass (how characters get from place to place)...")
        scenes = bridge_scenes(s, sid, b, scenes, log)
    shots = []
    for i, sc in enumerate(scenes):
        log(f"Shot pass for {sc['id']} ({sc.get('summary', '')[:60]})...")
        sc_shots = plan_shots(s, b, sc, scenes[i - 1] if i else None, scenes[i + 1] if i + 1 < len(scenes) else None,
                              reference_mode=reference_mode)
        log(f"  {len(sc_shots)} shots")
        shots.extend(sc_shots)
    for sh in shots:
        sh["duration_s"] = compute_duration(sh, b, s["ltx"]["max_seconds"])
    if budget["seconds"]:
        fit_durations(shots, scenes, b, s["ltx"]["max_seconds"])
    check = plan_check(budget, shots)
    log(("✓ " if check["ok"] else "⚠ ") + check["message"])
    if not reference_mode and not budget["shots"]:       # a shot count stated in the brief is a hard limit
        before = len(shots)
        shots = split_motion_shots(shots)
        shots = split_beat_shots(shots, log)
        if len(shots) > before:
            log(f"  split long movement shots into cuts of about {MOTION_SHOT_TARGET_SECONDS:.0f}s: "
                f"{before} -> {len(shots)} shots (same runtime)")
    if not reference_mode:
        assign_motion_presets(shots, log)
    return scenes, shots, check


def add_entity_mentions(shots: list[dict], sid: str) -> list[dict]:
    """Place linked @entity tokens inline in each generated shot action."""
    bible = store.bible(sid)
    token_re = re.compile(r"(?<![\w@])@([\w-]+)", re.UNICODE)
    for shot in shots:
        cast_entities, all_entities = [], []
        for cast in shot.get("characters") or []:
            entity = bible["characters"].get(cast.get("id") or "")
            if entity:
                cast_entities.append(entity)
                all_entities.append(entity)
        location = bible["locations"].get(shot.get("location_id") or "")
        if location:
            all_entities.append(location)

        def token_for(entity):
            name, entity_id = str(entity.get("name") or ""), str(entity.get("id") or "")
            return name if name and re.fullmatch(r"[\w-]+", name, re.UNICODE) else entity_id

        action = str(shot.get("action") or "").strip()
        action = re.sub(r"(?:\s*\.?\s*)(?:Cast|Characters):\s*[^.\n]+", "", action, flags=re.I).strip()
        action = re.sub(r"(?:\s*\.?\s*)Location:\s*@?[\w-]+", "", action, flags=re.I).strip()
        cast_prefix = " and ".join("@" + token_for(entity) for entity in cast_entities if token_for(entity))
        if cast_prefix:
            while action.startswith(cast_prefix + ": "):
                action = action[len(cast_prefix) + 2:].lstrip()
        location_token = token_for(location) if location else ""
        if location_token:
            while re.match(rf"^At @{re.escape(location_token)},\s*", action, re.I):
                action = re.sub(rf"^At @{re.escape(location_token)},\s*", "", action, count=1, flags=re.I)

        existing = {match.group(1).casefold() for match in token_re.finditer(action)}
        missing_cast, missing_location = [], False
        for entity in sorted(all_entities, key=lambda item: len(str(item.get("name") or "")), reverse=True):
            token = token_for(entity)
            if not token or token.casefold() in existing:
                continue
            aliases = sorted({str(entity.get("name") or ""), str(entity.get("id") or "")} - {""},
                             key=len, reverse=True)
            found = False
            for alias in aliases:
                match = re.search(rf"(?<![\w@]){re.escape(alias)}(?![\w])", action, re.I | re.UNICODE)
                if match:
                    action = action[:match.start()] + "@" + token + action[match.end():]
                    existing.add(token.casefold())
                    found = True
                    break
            if not found:
                if location and entity.get("id") == location.get("id"):
                    missing_location = True
                elif cast_entities:
                    missing_cast.append("@" + token)
        if missing_cast:
            cast_names = " and ".join(dict.fromkeys(missing_cast))
            plural_start = re.match(r"^(?:they|both|the couple|the pair)\b", action, re.I)
            if plural_start:
                action = cast_names + action[plural_start.end():]
            else:
                action = f"{cast_names}: {action}" if action else cast_names
        if missing_location:
            action = f"At @{location_token}, {action[:1].lower() + action[1:] if action else 'the scene begins'}"
        shot["action"] = action
    return shots


def replan_scene(s: dict, sid: str, scene: dict, scenes: list[dict] | None = None) -> list[dict]:
    b = store.bible(sid)
    scenes = scenes or []
    i = next((k for k, sc in enumerate(scenes) if sc.get("id") == scene.get("id")), None)
    prev = scenes[i - 1] if i else None
    nxt = scenes[i + 1] if i is not None and i + 1 < len(scenes) else None
    shots = plan_shots(s, b, scene, prev, nxt)
    for sh in shots:
        sh["duration_s"] = compute_duration(sh, b, s["ltx"]["max_seconds"])
    return shots


def runtime_seconds(shots: list[dict]) -> float:
    return round(sum(float(sh.get("duration_s") or 0) for sh in shots), 1)


def estimate_render_seconds(shots: list[dict], spf: dict, takes: int, default_spf: float = 2.5) -> float:
    total = 0.0
    for sh in shots:
        eng = sh.get("engine") or "ltx"
        frames = math.ceil(float(sh.get("duration_s") or 0) * 24)
        total += frames * float(spf.get(eng) or default_spf) * takes
    return total



def chain_ok(prev: dict | None, shot: dict) -> bool:
    """A chained shot starts from the previous take's last frame: only valid when that shot is in the same scene
    and the same place (a chain across a location change would carry the old room into the new one)."""
    return bool(prev) and prev.get("scene_id") == shot.get("scene_id") and \
        (prev.get("location_id") or "") == (shot.get("location_id") or "")


def assign_continuity(shots: list[dict]) -> list[dict]:
    """Film-coverage continuity: one master per scene, closer shots punched in from it,
    returns to the master angle reuse it, continuous action chains. Locked shots are left alone."""
    master_of: dict[str, dict] = {}
    prev = None
    for sh in sorted(shots, key=lambda x: x.get("order", 0)):
        before, prev = prev, sh
        if sh.get("frame", {}).get("locked"):
            continue
        scene = sh.get("scene_id") or ""
        framing = (sh.get("framing") or "").lower()
        has_chars = bool(sh.get("characters"))
        master = master_of.get(scene)
        if master is None:
            sh["start_mode"] = "new"
            if has_chars:                       # an establishing shot without people can't be a master to
                master_of[scene] = sh           # punch in on: the first shot WITH characters is (as frames expect)
            continue
        if sh.get("start_mode") == "chain":
            if chain_ok(before, sh):
                continue                        # a chain the user chose, inside one scene and place
            sh["start_mode"] = "new"
        if not has_chars:
            sh["start_mode"] = "new"            # inserts / cutaways
        elif framing in WIDE_FRAMINGS and can_reuse_master(master, sh):
            sh["start_mode"] = "reuse"          # back to the master angle
        elif framing in PUNCH_FRAMINGS and can_punch_from_master(master, sh):
            sh["start_mode"] = "punch_in"       # coverage cut from the master
        else:
            sh["start_mode"] = "new"
    return shots


def camera_angle(shot: dict) -> set[str]:
    return prompts.camera_angles(shot)


def _cast(shot: dict) -> set[str]:
    return {str(c.get("id") or "") for c in shot.get("characters") or [] if c.get("id")}


def can_reuse_master(master: dict, shot: dict) -> bool:
    """'reuse' copies the master's first frame as it is, so it is only right when the shot shows the same people
    in the same place from the same angle. An overhead roll in the flowers, a rear view of the wings or a different
    cast after a standing master would otherwise open on the master's picture and never become what was planned."""
    return (bool(master) and _cast(master) == _cast(shot)
            and (master.get("location_id") or "") == (shot.get("location_id") or "")
            and (master.get("time_of_day") or "") == (shot.get("time_of_day") or "")
            and camera_angle(master) == camera_angle(shot))


def can_punch_from_master(master: dict, shot: dict) -> bool:
    """A punch-in crops the master, so everyone in the closer shot must be in the master, in the same place and
    from the same side; a close-up of Adam cropped from a master that only shows Lilith gives Lilith."""
    angle_s, angle_m = camera_angle(shot), camera_angle(master)
    return (bool(master) and _cast(shot) <= _cast(master)
            and (master.get("location_id") or "") == (shot.get("location_id") or "")
            and (master.get("time_of_day") or "") == (shot.get("time_of_day") or "")
            and not ({"overhead", "rear"} & (angle_s ^ angle_m)))


# ── Setting text for image prompts ───────────────────────────────────────

_TEXTY = re.compile(r"\b(letter(ing|s)?|signs?|signage|menu|chalkboard|poster|logo|label|written|words?|neon)\b", re.I)


def setting_text(b, loc, time_of_day):
    """The place for an image prompt: description without its name (models paint names onto windows) or any
    clause that invites writing, plus the time-of-day variant and the palette."""
    parts = [x.strip() for x in re.split(r"[,;:]", loc.get("description", "")) if x.strip() and not _TEXTY.search(x)]
    variants = loc.get("variants") or {}
    t = (time_of_day or "").strip().lower()
    variant = variants.get(t) or next((v for k, v in variants.items() if k and (k in t or t in k)), "") if t else ""
    if not variant:      # a time the bible has no plate for (e.g. dawn): say the time itself, never another time's light
        variant = t or next(iter(variants.values()), "")
    out = ", ".join(parts).rstrip(".")
    if variant:
        out += f". Time and light: {variant}"
    if loc.get("palette"):
        out += f". Palette: {loc['palette']}"
    return out




# ── Character looks the brief states (they beat the reference photo) ─────

_LOOK_WORDS = re.compile(r"\b(hair|bangs|fringe|ponytail|braids?|beard|stubble|moustache|mustache|glasses|spectacles|"
                         r"eyes|freckles|skin|scar|tattoo|bald|clean-shaven)\b", re.I)


def _looks_by_rule(story: str, characters: dict) -> dict[str, str]:
    """Fallback: in a paragraph that starts with a character's name, the sentences about hair, eyes, glasses..."""
    out = {}
    for para in re.split(r"\n\s*\n", story or ""):
        para = para.strip()
        for cid, c in characters.items():
            name = (c.get("name") or "").strip()
            if not name or not re.match(rf"{re.escape(name)}\b", para, re.I):
                continue
            hits = [x.strip() for x in re.split(r"(?<=[.!?])\s+", para) if _LOOK_WORDS.search(x)
                    and not re.search(r"\b(wears?|wearing|gown|garment|dress|linen)\b", x, re.I)]
            if hits:
                out[cid] = " ".join(hits)[:300]
    return out


def brief_character_looks(s: dict, story: str, bible: dict, log=print) -> dict[str, str]:
    """{character id: visible traits the brief states} (hair colour and style, facial hair, glasses, eyes, marks).
    Clothing is left out (outfits carry it) and so is anything the brief does not say."""
    chars = {cid: c for cid, c in (bible.get("characters") or {}).items() if cid != "narrator"}
    if not chars or not (story or "").strip():
        return {}
    schema = {"type": "object", "properties": {"characters": {"type": "array", "items": {"type": "object",
              "properties": {"id": {"type": "string", "enum": list(chars)}, "look": {"type": "string"}},
              "required": ["id", "look"]}}}, "required": ["characters"]}
    try:
        data = llm.chat(s, "planner",
            "You read a film brief and list, for each character, only the visible physical traits the brief states "
            "explicitly about how that person looks: hair colour, length and style, facial hair, glasses (or none), "
            "eye colour, skin marks, build. Copy the brief's facts in a short phrase. Leave out clothing, props, "
            "acting, voice and anything the brief does not say; changes that happen later in the story (hair "
            "coming loose during a scene) are not the base look. Use an empty string when the brief states nothing.",
            "CHARACTERS: " + ", ".join(f"{cid} = {c.get('name')}" for cid, c in chars.items()) + "\n\nBRIEF:\n"
            + story[:12000], schema, temperature=0.1)
        looks = {row["id"]: str(row.get("look") or "").strip()[:300] for row in data.get("characters") or []
                 if row.get("id") in chars and str(row.get("look") or "").strip()}
    except Exception as exc:
        log(f"  brief looks: model unavailable ({type(exc).__name__}); reading them by rule")
        looks = {}
    for cid, look in _looks_by_rule(story, chars).items():
        looks.setdefault(cid, look)
    return looks


def apply_brief_looks(sid: str, looks: dict[str, str]) -> list[str]:
    """Store each brief look on its character; returns the ids whose look changed (their sheets and frames need
    redrawing)."""
    changed = []
    for cid, look in looks.items():
        c = store.get_character(sid, cid)
        if not c or (c.get("brief_look") or "") == look:
            continue
        c["brief_look"] = look
        store.save_character(sid, c, bump=True)
        changed.append(cid)
    return changed
