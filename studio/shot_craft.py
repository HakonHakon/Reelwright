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
    looks = look_words(shot.get("action") or "")
    if looks and cast_has_photos(shot, bible):
        issues.append({"kind": "looks", "fixed": True,
                       "text": f"the shot text describes a face ({', '.join(looks)}); left out: the cast's photos "
                               "decide the look"})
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


def needs_end_frame(shot: dict, names: dict[str, str] | None = None) -> bool:
    """A face that is first seen at the end: the shot opens with someone's back to the camera and later turns to it,
    or someone walks in after the first frame (Pink Kitchen S01_SH03: vivix invented a different, muscular Hakon who
    looked like him 0.18). Without an end frame the video model invents that face."""
    if entering(shot, names or {}):
        return True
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


# ── A character who walks in during the shot ─────────────────────────────────────────────────────────────────────
# Pink Kitchen S01_SH03 (2026-12-04): "Hakon is off-screen ... After one second, Hakon enters through the doorway".
# He was in the shot's cast, so the first frame was drawn with his photos, LoRA and look, and its face check
# expected him: every candidate showed him already standing in the kitchen. A cast member who enters later is left
# out of the first frame entirely and brought in by the video prompt at his entry second.

_OFFSCREEN = (r"(?:off[- ]?screen|off[- ]?camera|out of (?:the )?(?:frame|shot|view)|not (?:yet )?(?:in|inside) (?:the )?"
              r"(?:frame|shot)|not (?:yet )?visible|outside the (?:frame|shot)|beyond the (?:door(?:way)?|entrance))")
_ENTERS = r"(?:enters?|walks? in(?:to)?|comes? in(?:to)?|steps? in(?:to)?|appears?|arrives?|bursts? in)"
ENTRY_MIN_SECONDS = 0.5
_NUMBERS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "half a": 0.5, "a": 1}


def _entry_second(text: str) -> float:
    m = re.search(r"\b(?:after|at|around|about)\s+(?:about\s+)?(\d+(?:\.\d+)?|one|two|three|four|five|half a|a)\s*"
                  r"(?:s\b|sec\b|secs?\b|seconds?\b)", text, re.I)
    if not m:
        return 1.0
    value = m.group(1).lower()
    return float(_NUMBERS.get(value, value))


def entering(shot: dict, names: dict[str, str]) -> dict[str, float]:
    """{character id: second it enters} for cast members not in the first frame. Set explicitly on the cast entry
    ("enters_at": seconds), or read from the action ("X is off-screen ... X enters after one second")."""
    out = {}
    action = str(shot.get("action") or "")
    for ch in shot.get("characters") or []:
        cid = str(ch.get("id") or "")
        if not cid:
            continue
        if ch.get("enters_at") not in (None, ""):
            # The Snore Solution (2026-12-04): the planner wrote enters_at 0 / 0.1 for everyone "present from the
            # start", and both actors vanished from every first frame (no photos, LoRA or look). Under half a second
            # is there from the start.
            try:
                at = float(ch["enters_at"])
            except (TypeError, ValueError):
                at = 0.0
            if at >= ENTRY_MIN_SECONDS:
                out[cid] = at
            continue
        name = re.escape(names.get(cid) or cid)
        if (re.search(rf"\b{name}\b[^.;]{{0,80}}{_OFFSCREEN}", action, re.I)
                and re.search(rf"\b{name}\b[^.;]{{0,40}}\b{_ENTERS}\b", action, re.I)):
            enter = re.search(rf"[^.;]*\b{name}\b[^.;]{{0,40}}\b{_ENTERS}\b[^.;]*", action, re.I)
            out[cid] = _entry_second(enter.group(0) if enter else action)
    return out


_PRONOUN = re.compile(r"\b(?:he|his|him|she|her|hers|they|their|them)\b", re.I)


def _drop_mentions(text: str, names: list[str]) -> str:
    """Remove the sentences and clauses that mention anyone in `names` (and a following "He/She appears ..." line)."""
    if not text or not names:
        return text
    who = re.compile(r"\b(?:" + "|".join(re.escape(n) for n in names) + r")\b", re.I)
    kept, dropped_last = [], False
    for sentence in re.split(r"(?<=[.!?])\s+", str(text).strip()):
        clauses = [c for c in re.split(r"\s*;\s*", sentence) if c.strip()]
        keep, gone = [], False
        for clause in clauses:
            # after a dropped clause, "no part of his body ..." still talks about the person who is not there
            if who.search(clause) or (gone and _PRONOUN.search(clause) and not re.match(r"^[A-Z@]", clause)):
                gone = True
                continue
            keep.append(clause)
        if (not keep or (dropped_last and re.match(rf"^(?:he|she|they)\b[^.]*\b{_ENTERS}\b", sentence, re.I))):
            dropped_last = True
            continue
        dropped_last = len(keep) < len(clauses)
        s = "; ".join(keep)
        kept.append(s if s.endswith((".", "!", "?")) else s + ".")
    return " ".join(kept)


def opening_shot(shot: dict, names: dict[str, str]) -> dict:
    """The shot as its first frame sees it: cast members who enter later are not in it (no prompt text, photos,
    LoRA or face check), and the action and frame notes no longer mention them. Unchanged when nobody enters."""
    if shot.get("_opening"):
        return shot
    later = entering(shot, names)
    if not later:
        return shot
    out = dict(shot)
    out["characters"] = [ch for ch in shot.get("characters") or [] if str(ch.get("id") or "") not in later]
    mentioned = [n for cid in later for n in {cid, names.get(cid) or cid}]
    out["action"] = (entrance_parts(shot, names)[0] or _drop_mentions(shot.get("action") or "", mentioned)
                     or shot.get("action") or "")
    out["image_prompt_extra"] = _drop_mentions(shot.get("image_prompt_extra") or "", mentioned)
    out["_opening"] = True
    out["_entering"] = later
    return out


def entrance_lines(shot: dict, names: dict[str, str]) -> list[str]:
    """Video-prompt lines for cast members who walk in during the shot."""
    return [f"{names.get(cid) or cid} is not in the frame at the start: the opening shows only who the first frame "
            f"shows, and {names.get(cid) or cid} walks into the frame at about {sec:g} s, then continues the action."
            for cid, sec in sorted(entering(shot, names).items(), key=lambda kv: kv[1])]


def entrance_parts(shot: dict, names: dict[str, str]) -> tuple[str, list[str]]:
    """(opening before anyone walks in, [everything from the entrance on]) for a shot someone walks into. What
    happens after the entrance ("she freezes, shocked, her back to him") belongs after the entry second, never in
    the opening (Pink Kitchen S01_SH03)."""
    later = entering(shot, names)
    if not later:
        return "", []
    who = re.compile(r"\b(?:" + "|".join(re.escape(names.get(c) or c) for c in later) + r")\b", re.I)
    clauses = [c.strip() for sentence in re.split(r"(?<=[.!?])\s+", str(shot.get("action") or "").strip())
               for c in re.split(r"\s*;\s*", sentence) if c.strip()]
    at = next((i for i, c in enumerate(clauses) if who.search(c) and re.search(rf"\b{_ENTERS}\b", c, re.I)
               and not re.search(_OFFSCREEN, c, re.I)), len(clauses))
    before = " ".join(c if c.endswith((".", "!", "?")) else c + "." for c in clauses[:at])
    opening = _drop_mentions(before, [n for c in later for n in {c, names.get(c) or c}])
    rest = []
    for clause in clauses[at:]:
        clause = re.sub(r"^(?:after|at|around|about)\s+[^,]{1,30}?(?:s|secs?|seconds?)\s*,\s*", "", clause, flags=re.I)
        if clause:
            clause = clause[0].upper() + clause[1:]
            rest.append(clause if clause.endswith((".", "!", "?")) else clause + ".")
    return opening, rest


def entrance_action(shot: dict, names: dict[str, str], seconds: float) -> str:
    """Timed action for a shot someone walks into: the opening (without them) until their entry second, then their
    entrance and what follows. Empty when nobody enters. Even splits put "after one second, he enters" at 4.5 s."""
    later = entering(shot, names)
    if not later:
        return ""
    opening, rest = entrance_parts(shot, names)
    first = min(later.values())
    end = float(seconds or 0)
    lines = [f"0–{_fmt(first)} s: {opening} " + " ".join(f"{names.get(c) or c} is not in the frame yet."
                                                        for c in later)]
    lines.append(f"{_fmt(first)}–{_fmt(end) if end > first else 'end'} s: " + " ".join(rest))
    return "\n".join(lines)


# ── A face described in shot text ────────────────────────────────────────────────────────────────────────────────
# The Snore Solution (2026-12-04): the brief described "swept brown hair, hoop earrings, blue eyes, floral tattoos"
# for the Man; Hakon (bald, glasses) was then cast in the role and every frame fought between his photos and the
# text. Faces, hair, eyes and body marks belong to the cast's photos; shot text only says what people do and wear.

_COLOUR = r"(?:blue|green|brown|hazel|grey|gray|dark|light|black|amber|violet)"
_HAIR_ADJ = (r"(?:swept(?:-back)?|slicked(?:-back)?|curly|wavy|straight|messy|tousled|long|short|cropped|brown|blond|"
             r"blonde|black|red|ginger|auburn|chestnut|dark|light|grey|gray|silver|golden|thick|floppy)")
_LOOK_SUBS = [
    # "his visible blue eye" -> "his visible eye"
    (re.compile(rf"\b{_COLOUR}(?=\s+eyes?\b)\s+", re.I), ""),
    # "tattooed forearm" / "freckled arm" -> "forearm" / "arm"
    (re.compile(r"\b(?:tattooed|tattoo-covered|inked|freckled)\s+(?=(?:fore)?arms?\b|hands?\b|shoulders?\b|neck\b)", re.I), ""),
    # "above his hoop earring" -> "above his ear"
    (re.compile(r"\b(?:small\s+)?(?:hoop|stud|gold|silver)?\s*earrings?\b", re.I), "ear"),
    # "beside his swept hair" -> "beside his hair"; for a bald actor -> "beside his head" (below)
    (re.compile(rf"\b(?:{_HAIR_ADJ}[\s,]+)+(?=hair\b)", re.I), ""),
    # "with dense floral tattoos over both forearms" / "full short beard" clauses
    (re.compile(r",?\s*(?:with\s+)?(?:dense\s+|small\s+|floral\s+)*tattoos?\b[^,.;]*", re.I), ""),
]
_LOOK_FIND = re.compile(
    rf"\b{_COLOUR}\s+eyes?\b|\b(?:tattooed|tattoo-covered|inked|freckled)\s+\w+|\b(?:hoop|stud)\s+earrings?\b|"
    rf"\b{_HAIR_ADJ}(?:[\s,]+{_HAIR_ADJ})*\s+hair\b|\btattoos?\b", re.I)
BALD = re.compile(r"\b(?:bald|shaved head|shaven head|closely shaved head|no hair)\b", re.I)


def look_words(text: str) -> list[str]:
    """Phrases in shot text that describe a face, hair or body marks (the cast's photos decide those)."""
    return sorted({m.group(0).strip().lower() for m in _LOOK_FIND.finditer(str(text or ""))})


def strip_looks(text: str, bald: bool = False) -> str:
    """Shot text without face/hair/eye/body-mark description; actions, props and clothes stay."""
    out = str(text or "")
    for pattern, repl in _LOOK_SUBS:
        out = pattern.sub(repl, out)
    if bald:
        out = re.sub(r"\b(his|her|their)\s+hair\b", r"\1 head", out, flags=re.I)
    out = re.sub(r"\bhis ear(?=\s+ear\b)", "his", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"\s+([,.;])", r"\1", out)
    return out.strip()


def cast_is_bald(shot: dict, bible: dict) -> bool:
    chars = bible.get("characters") or {}
    return any(BALD.search(str((chars.get(c.get("id")) or {}).get("appearance") or ""))
               for c in shot.get("characters") or [])


def cast_has_photos(shot: dict, bible: dict) -> bool:
    chars = bible.get("characters") or {}
    return any((chars.get(c.get("id")) or {}).get("refs") or ((chars.get(c.get("id")) or {}).get("image_lora") or {}).get("name")
               for c in shot.get("characters") or [])
