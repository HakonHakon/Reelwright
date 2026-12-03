"""Shot-writing rules learned from failed takes (A Knowing Smile, Lilith, Dangerous Chemistry, 2026-12-03).

- A video prompt is a list of timed beats ("0–2.5 s: she vacuums."), not one paragraph: untimed, the model jumped
  to the last beat after 4 s and cut to new shots.
- One shot carries one or two beats. A shot with more, or with an object passing from one person to another, is
  split into cuts: no current video model hands a prop over reliably (a second vacuum appeared in every take).
- A face first seen at the end of a shot (back to camera, then turns) needs a planned end frame.
- Prompts are linted before money is spent: caption leftovers, length, and mood words that contradict the time
  of day or the characters' look are removed or reported.
"""
from __future__ import annotations

import re

# Lines that instruct the model about the whole shot rather than describing a moment in it.
_CONSTRAINT = re.compile(
    r"^(?:preserve|keep|maintain|no |neither|nobody|don['’]t|do not|never|same (?:people|faces|clothes)|"
    r"the (?:knife|camera) stays|one continuous|exactly)\b", re.I)
_THEN = re.compile(r"(?:,?\s*\b(?:and )?then\b\s*|;\s*then\s+|\bfinally,?\s+|\bafterwards?,?\s+)", re.I)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z@\"“])")

HANDOFF = re.compile(
    r"\b(?:takes|grabs|snatches|seizes|receives|accepts)\b[^.]{0,40}\bfrom (?:her|him|them|@?\w+)\b|"
    r"\b(?:hands|passes|gives|tosses|throws)\b[^.]{0,30}\b(?:to (?:her|him|them|@?\w+)|(?:her|him|them) (?:the|a|his|her))\b",
    re.I)


MOTION = re.compile(r"\b(?:first|then|stops?|turns?|walks?|runs?|jumps?|opens?|takes?|grabs?|leans?|enters?|"
                    r"dances?|moves?|steps?|reaches?|picks?|raises?|lowers?|starts?|begins?|vacuums?|lifts?|"
                    r"drops?|puts?|gives?|hands?|throws?|sits? down|stands? up|gets? up|pivots?|spins?|kneels?|"
                    r"glances?|smiles?|laughs?|nods?|shakes?|waves?|points?|hugs?|kisses?|cries|copies|mirrors?)\b", re.I)
SETUP = re.compile(r"\b(?:at the opening instant|in the (?:opening|first) frame|the shot opens|at the start)\b", re.I)


def opening_and_beats(action: str) -> tuple[list[str], list[str], list[str]]:
    """(opening state, beats in order, shot-wide constraints). Sentences before the first one that moves describe
    where everyone is when the shot starts; they are not timed beats."""
    found, rules = beats(action)
    opening = []
    while found and (SETUP.search(found[0]) or not MOTION.search(found[0])) and len(found) > 1:
        opening.append(found.pop(0))
    return opening, found, rules


def beats(action: str) -> tuple[list[str], list[str]]:
    """(beats in order, shot-wide constraints) from a shot's action text."""
    text = re.sub(r"\s+", " ", str(action or "")).strip()
    if not text:
        return [], []
    out, rules = [], []
    for sentence in _SENTENCE.split(text):
        sentence = sentence.strip()
        if not sentence:
            continue
        if _CONSTRAINT.match(sentence):
            rules.append(sentence)
            continue
        # "She vacuums, then stops, turns toward him and opens her robe" -> beats split on "then"/"finally"
        parts = [p.strip(" ,;") for p in _THEN.split(sentence) if p and p.strip(" ,;")]
        if len(parts) > 1:
            subject = re.match(r"^((?:@[\w-]+|[A-Z][\w-]*)(?: and @?[\w-]+)?)\b", sentence)
            for i, p in enumerate(parts):
                if i and subject and not re.match(r"^(?:@|[A-Z])", p):
                    p = f"{subject.group(1)} {p}"
                out.append(p[0].upper() + p[1:] + ("" if p.endswith((".", "!", "?")) else "."))
        else:
            out.append(sentence)
    return out, rules


def beat_count(action: str) -> int:
    return len(opening_and_beats(action)[1])


def has_handoff(action: str) -> bool:
    return bool(HANDOFF.search(str(action or "")))


def _fmt(t: float) -> str:
    return f"{t:.1f}".rstrip("0").rstrip(".")


def timed_action(action: str, seconds: float) -> str:
    """The action as timed beats: each beat gets a share of the shot proportional to its length in words."""
    opening, found, rules = opening_and_beats(action)
    if len(found) < 2 or not seconds or seconds < 3:
        return str(action or "")
    weights = [max(4, len(b.split())) for b in found]
    floor = min(1.5, seconds / len(found))                 # every beat gets time to happen
    spare, total = seconds - floor * len(found), float(sum(weights))
    t, lines = 0.0, ([f"Start: {' '.join(opening)}"] if opening else [])
    for i, (b, w) in enumerate(zip(found, weights)):
        end = float(seconds) if i == len(found) - 1 else round((t + floor + spare * w / total) * 2) / 2
        end = min(max(end, t + 0.5), seconds - 0.5 * (len(found) - 1 - i))
        lines.append(f"{_fmt(t)}–{_fmt(end)} s: {b}")
        t = end
    return "\n".join(lines + rules)


# ── lint ─────────────────────────────────────────────────────────────────────────────────────────────────────────

CAPTION_LEFTOVER = re.compile(
    r"(?:\bThe (?:individual|person|subject) (?:appears|seems|is likely)[^.;]*[.;]?|"
    r"\b(?:likely|probably|appears to be) in (?:their|his|her) \d0s(?: or \d0s)?\b[^.;]*[.;]?|"
    r"\bMapping to the uploaded identity references remains unconfirmed\.?|"
    r"\bThe text does not specify[^.;]*[.;]?|"
    r"\b(?:Her|His|Their) facial identity and body proportions follow the confirmed uploaded portraits[^.;]*[.;]?)",
    re.I)

_NIGHT = (r"fairy[- ]lights?(?: glow)?|candle ?light|moonlight|moonlit|at night|night[- ]time|"
          r"nocturnal|dusk|twilight|after dark|starry")
NIGHT_WORDS = re.compile(rf"\b(?:{_NIGHT})\b", re.I)
_GLOW_ADJ = r"(?:warm|soft|practical|gentle|twinkling|glowing|golden|cool|dim|faint|string|amber)"
NIGHT_PHRASE = re.compile(rf"(?:(?:,\s*|\s+(?:and|with)\s+)(?:{_GLOW_ADJ}\s+){{0,3}}|\s+)?\b(?:{_NIGHT})\b(?:\s+glow)?",
                          re.I)
DAY_TIMES = ("morning", "day", "daytime", "noon", "midday", "afternoon")
CARTOON_WORDS = re.compile(r"\b(?:expressive cartoon faces?|cartoon(?:ish)? faces?|big[- ]eyed|chibi|anime[- ]style faces?)\b", re.I)
REALISTIC_LOOK = re.compile(r"\b(?:semi[- ]realistic|photoreal\w*|realistic|grounded 3D|lifelike)\b", re.I)

PROMPT_SOFT_LIMIT = 1600


def clean(prompt: str) -> str:
    """Remove text that describes reference photos instead of directing the shot."""
    text = CAPTION_LEFTOVER.sub("", str(prompt or ""))
    text = re.sub(r"\(\s*[,;.]?\s*", "(", text)
    text = re.sub(r"\s+([,.;)])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


def character_look(bible: dict, shot: dict) -> str:
    chars = bible.get("characters") or {}
    text = " ".join(" ".join(str(c.get(k) or "") for k in ("appearance", "brief_look", "style", "name"))
                    + " " + " ".join(str(r).rsplit("/", 1)[-1] for r in c.get("refs") or [])
                    for c in (chars.get(x.get("id")) or {} for x in shot.get("characters") or []))
    return re.sub(r"[_-]+", " ", text)          # photo file names: "Grounded_3D_Woman_in_Left_Profile.png"


def lint(prompt: str, shot: dict, bible: dict, limit: int = PROMPT_SOFT_LIMIT) -> list[dict]:
    """Problems a prompt has before it is spent on: [{"kind", "text", "fixed"}]. `fixed` ones are removed by
    fix(); the others need a person or the Director (e.g. too many beats: split the shot)."""
    issues, text = [], str(prompt or "")
    if CAPTION_LEFTOVER.search(text):
        issues.append({"kind": "caption", "fixed": True,
                       "text": "photo-caption leftovers (\"The individual appears...\") removed"})
    tod = str(shot.get("time_of_day") or "").lower()
    if any(t in tod for t in DAY_TIMES) and NIGHT_WORDS.search(text):
        words = sorted({m.group(0).lower() for m in NIGHT_WORDS.finditer(text)})
        issues.append({"kind": "light", "fixed": True,
                       "text": f"night words ({', '.join(words)}) in a {tod} shot removed: they turned day into dusk"})
    if CARTOON_WORDS.search(text) and REALISTIC_LOOK.search(character_look(bible, shot) + " " +
                                                             str((bible.get("style") or {}).get("look") or "")):
        issues.append({"kind": "style", "fixed": True,
                       "text": "cartoon-face words removed: the characters are designed semi-realistic"})
    if len(text) > limit:
        issues.append({"kind": "length", "fixed": False,
                       "text": f"prompt is {len(text)} characters; past ~{limit} the key instructions get diluted"})
    n = beat_count(shot.get("action") or "")
    if n > 3 and not shot.get("long_take"):
        issues.append({"kind": "beats", "fixed": False,
                       "text": f"{n} actions in one shot; video models skip or cut. Split it (Director: split shot)"})
    if has_handoff(shot.get("action") or "") and not shot.get("long_take"):
        issues.append({"kind": "handoff", "fixed": False,
                       "text": "an object passes between people; models duplicate it. Cut on the hand-over"})
    return issues


def fix(prompt: str, shot: dict, bible: dict) -> str:
    """The prompt with every automatically fixable lint issue removed."""
    text = clean(prompt)
    tod = str(shot.get("time_of_day") or "").lower()
    if any(t in tod for t in DAY_TIMES):
        # the whole phrase goes: "... window light and warm practical fairy-light glow." -> "... window light."
        text = NIGHT_PHRASE.sub("", text)
    if REALISTIC_LOOK.search(character_look(bible, shot) + " " + str((bible.get("style") or {}).get("look") or "")):
        text = CARTOON_WORDS.sub("natural faces", text)
    text = re.sub(r"\b(?:and|with)\s*([,.;])", r"\1", text)
    text = re.sub(r"\.\s*\.(?=\s|$)", ".", text)
    text = re.sub(r"(^|[.!?]\s+)[,;]\s*", r"\1", text)          # a sentence that now starts with a comma
    # (no re-capitalising: lower-case trigger words like 'm4ry4m' must stay exactly as written)
    text = re.sub(r",\s*,", ",", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return text.strip()


# ── splitting ────────────────────────────────────────────────────────────────────────────────────────────────────

def needs_split(shot: dict, min_seconds: float = 6.0) -> bool:
    """A shot to cut in pieces: more than two beats, or a hand-over, in a shot long enough to hold two cuts."""
    if shot.get("long_take") or float(shot.get("duration_s") or 0) < min_seconds:
        return False
    action = shot.get("action") or ""
    return beat_count(action) > 2 or has_handoff(action)


def split_points(shot: dict, max_pieces: int = 4) -> list[str]:
    """The shot's action grouped into at most `max_pieces` cuts of whole beats; a hand-over ends a cut, so the
    next cut starts with the object already in the other person's hands."""
    opening, found, rules = opening_and_beats(shot.get("action") or "")
    if len(found) < 2:
        return [shot.get("action") or ""]
    rules = [r for r in rules if not re.search(r"\bone continuous\b|\baction order\b", r, re.I)]
    groups, current = [], []
    for b in found:
        current.append(b)
        if has_handoff(b) or len(current) >= 2:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    while len(groups) > max_pieces:               # merge the two shortest neighbours
        i = min(range(len(groups) - 1), key=lambda k: len(" ".join(groups[k] + groups[k + 1])))
        groups[i:i + 2] = [groups[i] + groups[i + 1]]
    tail = (" " + " ".join(rules)) if rules else ""
    pieces = [" ".join(g) + tail for g in groups]
    if opening:
        pieces[0] = " ".join(opening) + " " + pieces[0]
    return pieces


# ── end frames ───────────────────────────────────────────────────────────────────────────────────────────────────

BACK_TO_CAMERA = re.compile(r"\b(?:back (?:to|toward|towards) (?:the )?camera|from behind|rear view|"
                            r"facing away|faces? away|back square to the camera|her back to us|his back to us)\b", re.I)
TURNS_TO_CAMERA = re.compile(r"\b(?:turns?(?: around)?(?: to face| toward| towards| three-quarter frontal toward)? "
                             r"(?:the )?(?:camera|viewer|lens|us)|faces? the camera|looks? (?:in)?to the (?:camera|lens)|"
                             r"gives the viewer)\b", re.I)


def needs_end_frame(shot: dict) -> bool:
    """A face that is first seen at the end: the shot opens with someone's back to the camera and later turns to it.
    Without an end frame the video model invents that face."""
    action = str(shot.get("action") or "")
    plan = shot.get("first_frame") or {}
    opening_back = BACK_TO_CAMERA.search(action) or any(
        BACK_TO_CAMERA.search(str(s.get("facing") or "")) or "back" in str(s.get("facing") or "").lower()
        for s in plan.get("subjects") or [])
    return bool(opening_back and TURNS_TO_CAMERA.search(action))


def final_moment(shot: dict) -> str:
    """The last beat of the action: what the end frame shows."""
    _, found, _ = opening_and_beats(shot.get("action") or "")
    return found[-1] if found else str(shot.get("action") or "")
