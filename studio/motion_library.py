"""Motion library: reusable driving clips for Wan Animate (walks, talking gestures, sitting, turns, dances...).

Shared by every project. A shot points at a clip with `motion_preset` (its id); the Studio, the planner and the
Director pick clips by their tags, framing and number of people. Clips come from a locally rendered starter set,
from uploads, or from any good take ("Save to motion library").
"""
import json
import os
import re
import shutil
import threading
import time
import uuid

from . import settings as _settings

FRAMINGS = ("full_body", "medium", "close")
_lock = threading.Lock()


def root() -> str:
    return os.path.join(_settings.DATA_ROOT, "motion_library")


def _index() -> str:
    return os.path.join(root(), "library.json")


def items() -> list[dict]:
    try:
        with open(_index(), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _save(rows: list[dict]) -> None:
    os.makedirs(root(), exist_ok=True)
    tmp = _index() + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2)
    os.replace(tmp, _index())


def get(item_id: str) -> dict | None:
    return next((x for x in items() if x["id"] == item_id), None)


def clean_tags(tags) -> list[str]:
    if isinstance(tags, str):
        tags = re.split(r"[,;]", tags)
    return sorted({re.sub(r"[^a-z0-9 _-]+", "", str(t).strip().lower()) for t in tags or [] if str(t).strip()} - {""})


def add(src_path: str, name: str, tags, framing: str = "full_body", people: int = 1, source: str = "upload",
        description: str = "", item_id: str = "", seconds: float = 0.0, move: bool = False) -> dict:
    """Copy (or move) a clip into the library and list it. Re-adding an id replaces that entry."""
    from . import store
    framing = framing if framing in FRAMINGS else "full_body"
    item_id = re.sub(r"[^a-z0-9_-]+", "_", (item_id or name or "motion").lower()).strip("_")[:48] or "motion"
    with _lock:
        rows = items()
        if any(x["id"] == item_id for x in rows) and source != "starter":
            item_id = f"{item_id}_{uuid.uuid4().hex[:4]}"
        os.makedirs(root(), exist_ok=True)
        dst = os.path.join(root(), f"{item_id}{os.path.splitext(src_path)[1].lower() or '.mp4'}")
        (shutil.move if move else shutil.copy2)(src_path, dst)
        row = {"id": item_id, "name": (name or item_id).strip()[:80], "tags": clean_tags(tags), "framing": framing,
               "people": max(1, min(4, int(people or 1))), "description": (description or "").strip()[:300],
               "file": store.rel(dst), "seconds": round(float(seconds or 0), 2), "source": source,
               "created": time.strftime("%Y-%m-%dT%H:%M:%S")}
        rows = [x for x in rows if x["id"] != item_id] + [row]
        _save(rows)
    return row


def remove(item_id: str) -> bool:
    from . import store
    with _lock:
        rows = items()
        row = next((x for x in rows if x["id"] == item_id), None)
        if not row:
            return False
        try:
            os.remove(store.abs_media(row["file"]))
        except OSError:
            pass
        _save([x for x in rows if x["id"] != item_id])
    return True


def update(item_id: str, **fields) -> dict:
    with _lock:
        rows = items()
        row = next((x for x in rows if x["id"] == item_id), None)
        if not row:
            raise KeyError(item_id)
        if "name" in fields:
            row["name"] = str(fields["name"]).strip()[:80] or row["name"]
        if "tags" in fields:
            row["tags"] = clean_tags(fields["tags"])
        if fields.get("framing") in FRAMINGS:
            row["framing"] = fields["framing"]
        if "people" in fields:
            row["people"] = max(1, min(4, int(fields["people"] or 1)))
        if "description" in fields:
            row["description"] = str(fields["description"]).strip()[:300]
        _save(rows)
    return row


# ── matching a shot to a clip ───────────────────────────────────────────

# words in a shot's action -> library tags
KEYWORDS = {
    "walk": r"\b(walk|walks|walking|stroll|strolls|strides?|paces?|steps? (?:in|out|forward|toward|towards|away))\b",
    "run": r"\b(runs?|running|jogs?|jogging|sprints?|rushes?|hurries)\b",
    "dance": r"\b(dances?|dancing|groove|grooves|sways? to|step-taps?|twirls?|spins?)\b",
    "talk": r"\b(talks?|talking|explains?|explaining|chats?|tells?|argues?|speaks?|says?|discuss(?:es)?)\b",
    "gesture": r"\b(gestures?|gesturing|hands? move|waves? (?:his|her|their) hands|counts? on (?:his|her) fingers)\b",
    "listen": r"\b(listens?|listening|nods?|nodding)\b",
    "sit": r"\b(sits? down|sitting down|takes? a seat|sinks? into)\b",
    "stand": r"\b(stands? up|gets? up|rises? from)\b",
    "turn": r"\b(turns? around|turns? to face|spins? round|looks? back over)\b",
    "wave": r"\b(waves?|waving)\b",
    "point": r"\b(points?|pointing)\b",
    "shrug": r"\b(shrugs?|shrugging)\b",
    "idle": r"\b(stands?|waits?|waiting|leans?|breathes?)\b",
    "hug": r"\b(hugs?|hugging|embraces?|embracing)\b",
    "arms_crossed": r"\b(crosse?s? (?:his|her|their) arms|arms crossed)\b",
}
WIDE = {"wide", "two-shot", "full shot", "long shot"}


def shot_framing(shot: dict) -> str:
    framing = (shot.get("framing") or "").lower()
    if framing in WIDE:
        return "full_body"
    if framing in ("close-up", "extreme close-up", "medium close-up", "insert"):
        return "close"
    return "medium"


def shot_tags(shot: dict) -> list[str]:
    text = " ".join(str(shot.get(k) or "") for k in ("action", "motion_prompt_extra"))
    return [tag for tag, rx in KEYWORDS.items() if re.search(rx, text, re.I)]


def match(shot: dict, rows: list[dict] | None = None) -> dict | None:
    """The library clip that best fits a shot's action, people count and framing; None when nothing fits well.
    A tag match is required (an idle clip only matches a shot with no stronger tag)."""
    rows = items() if rows is None else rows
    wanted = shot_tags(shot)
    if not rows or not wanted:
        return None
    strong = [t for t in wanted if t != "idle"] or wanted
    people = max(1, len(shot.get("characters") or []))
    framing = shot_framing(shot)
    best, best_score = None, 0.0
    for row in rows:
        hits = len(set(strong) & set(row.get("tags") or []))
        if not hits:
            continue
        score = hits * 3.0 - abs(int(row.get("people") or 1) - people) * 4.0
        score += 1.0 if row.get("framing") == framing else (0.0 if "close" not in (framing, row.get("framing")) else -1.0)
        if score > best_score:
            best, best_score = row, score
    return best


def brief(rows: list[dict] | None = None) -> list[dict]:
    """The library as the planner and the Director see it."""
    return [{"id": x["id"], "name": x["name"], "tags": x.get("tags") or [], "framing": x.get("framing"),
             "people": x.get("people", 1), "seconds": x.get("seconds")} for x in (items() if rows is None else rows)]


# ── starter set (rendered locally with Wan from neutral figures) ────────

BASES = {
    "solo_full": "Full-body photo of one adult person in plain light-grey t-shirt and dark trousers, standing in the "
                 "middle of an empty bright photo studio with a plain light floor and wall, a simple wooden chair "
                 "beside them, whole body visible from head to feet with space around, facing the camera, even soft light.",
    "solo_medium": "Waist-up photo of one adult person in a plain light-grey t-shirt, standing in an empty bright photo "
                   "studio with a plain light wall, hands visible at waist height, facing the camera, even soft light.",
    "duo_full": "Full-body photo of two adults in plain light-grey and dark-blue t-shirts and dark trousers, standing "
                "facing each other a step apart in an empty bright photo studio with a plain light floor and wall, both "
                "whole bodies visible from head to feet, side view of both, even soft light.",
    "duo_medium": "Waist-up photo of two adults in plain light-grey and dark-blue t-shirts facing each other in an "
                  "empty bright photo studio with a plain light wall, both seen from the side, hands visible, even soft light.",
}

STARTER = [
    # id, name, tags, framing, people, base, motion
    ("walk_toward", "Walk toward camera", "walk", "full_body", 1, "solo_full",
     "The person walks slowly toward the camera with a natural relaxed gait and easy arm swing."),
    ("walk_across", "Walk across, left to right", "walk", "full_body", 1, "solo_full",
     "The person turns and walks across the frame from left to right with a natural gait, seen from the side."),
    ("walk_away", "Walk away", "walk", "full_body", 1, "solo_full",
     "The person turns around and walks away from the camera at a calm pace."),
    ("run_toward", "Jog toward camera", "run", "full_body", 1, "solo_full",
     "The person jogs toward the camera with energetic arm swing and bouncing steps."),
    ("talk_gestures", "Talk with hand gestures", "talk,gesture", "medium", 1, "solo_medium",
     "The person talks animatedly, both hands gesturing naturally to explain something, head moving, shoulders relaxed."),
    ("talk_calm", "Talk calmly", "talk", "medium", 1, "solo_medium",
     "The person speaks calmly with small hand movements at waist height and gentle head movement."),
    ("listen_nod", "Listen and nod", "listen,idle", "medium", 1, "solo_medium",
     "The person listens, nods slowly twice, shifts weight slightly and blinks naturally."),
    ("idle_breathe", "Stand and breathe", "idle", "full_body", 1, "solo_full",
     "The person stands relaxed, breathing, shifting weight from one foot to the other, small natural movements."),
    ("arms_crossed", "Cross arms", "arms_crossed,idle", "medium", 1, "solo_medium",
     "The person slowly crosses their arms, shifts weight and tilts the head slightly."),
    ("sit_down", "Sit down on a chair", "sit", "full_body", 1, "solo_full",
     "The person turns to the wooden chair beside them and sits down on it naturally, settling into the seat."),
    ("turn_around", "Turn around", "turn", "full_body", 1, "solo_full",
     "The person turns around on the spot to look behind them, then turns back to face forward."),
    ("wave", "Wave hello", "wave,gesture", "medium", 1, "solo_medium",
     "The person smiles and waves hello with the right hand, then lowers it."),
    ("point", "Point to the side", "point,gesture", "medium", 1, "solo_medium",
     "The person raises the right arm and points to something off to the side, then lowers the arm."),
    ("shrug", "Shrug", "shrug,gesture", "medium", 1, "solo_medium",
     "The person shrugs both shoulders with open palms, then relaxes."),
    ("dance_groove", "Dance groove", "dance", "full_body", 1, "solo_full",
     "The person dances an upbeat groove: step-touch side to side, bending knees, hips swaying, arms loose and rhythmic."),
    ("duo_dance", "Two people dancing", "dance", "full_body", 2, "duo_full",
     "The two people dance together facing each other, stepping side to side in rhythm, bending knees, smiling."),
    ("duo_talk", "Two people talking", "talk,gesture", "medium", 2, "duo_medium",
     "The two people talk with each other, taking turns gesturing with their hands and nodding."),
    ("duo_hug", "Two people hug", "hug", "full_body", 2, "duo_full",
     "The two people step toward each other and hug warmly, then hold the embrace."),
]
REVERSED = [("stand_up", "Stand up from a chair", "stand", "full_body", 1, "sit_down")]
