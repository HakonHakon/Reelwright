"""Deterministic prompt assembly: bible text copied verbatim + shot fields.

The LLM never writes final prompts. Editing a bible entry changes every prompt that uses it.
"""

import math
import re

from . import blocking, expressions, shot_craft, store

CLOSE_FRAMINGS = {"medium close-up", "close-up", "extreme close-up", "insert"}

POSITION_WORDS = {"left": "on the left of the frame", "right": "on the right of the frame",
                  "center": "in the centre of the frame", "background": "in the background",
                  "foreground": "in the foreground"}


def _char_text(c: dict, outfit: str | None, with_trigger: bool, include_appearance: bool = True) -> str:
    outfit_key = outfit or c.get("default_outfit") or "default"
    outfit_desc = (c.get("outfits") or {}).get(outfit_key) or (c.get("outfits") or {}).get("default", "")
    # A default outfit sometimes contains every costume from a long montage. A still prompt needs
    # one outfit only; use the first listed variant until the shot planner assigns a specific one.
    variants = re.search(r"\bWardrobe variants?:\s*(.+)", outfit_desc, re.I)
    if variants:
        prefix = outfit_desc[:variants.start()].strip(" .;,\n")
        chosen = variants.group(1).split(";")[0].strip(" .;,\n")
        outfit_desc = ", ".join(x for x in (prefix, chosen) if x)
    outfit_desc = re.sub(r"\s+throughout\b", "", outfit_desc, flags=re.I)
    appearance = appearance_text(c, outfit_desc) if include_appearance else ""
    parts = []
    if with_trigger and c.get("trigger"):
        parts.append(c["trigger"])
    parts.append(c.get("name", c["id"]))
    desc = ", ".join(p for p in [appearance, outfit_desc.strip()] if p)
    return f"{' '.join(parts)} ({desc})" if desc else " ".join(parts)


_PHOTO_META = re.compile(r"\b(?:background|backdrop|reference (?:photo|image|notes))\b", re.I)
_CLOTHES_SENTENCE = re.compile(
    r"\b(?:wearing|dressed in|paired with|clad in|outfit|wears (?!glasses|spectacles|a beard|a moustache|a mustache))\b|"
    r"^(?:The|Their|His|Her) (?:dress|outfit|shirt|sweater|jumper|jacket|coat|skirt|trousers|pants|jeans|shoes|"
    r"clothes|clothing)\b", re.I)


LOOK_GROUPS = {
    "hair": re.compile(r"\b(hair|bangs|fringe|updo|ponytail|bun|braids?|plait|curls?|blonde?|brunette|redhead|bald)\b", re.I),
    "glasses": re.compile(r"\b(glasses|spectacles|eyewear)\b", re.I),
    "beard": re.compile(r"\b(beard|stubble|moustache|mustache|clean-shaven|clean shaven)\b", re.I),
    "eyes": re.compile(r"\beyes?\b", re.I),
    "skin": re.compile(r"\b(skin|complexion|freckles?|tan|tanned)\b", re.I),
    "build": re.compile(r"\b(build|slender|muscular|stocky|tall|petite)\b", re.I),
}


def look_groups(text: str) -> set[str]:
    return {name for name, rx in LOOK_GROUPS.items() if rx.search(text or "")}


CAMERA_ANGLES = {
    "overhead": (("overhead", "top-down", "top down", "bird's-eye", "birds-eye", "bird’s-eye", "directly above"),
                 "Camera directly overhead, looking straight down at the ground: a top-down view"),
    "rear": (("rear view", "from behind", "back view", "rear three-quarter", "behind her", "behind him"),
             "Seen from behind: we see the back of the person, not the face"),
    "low": (("low angle", "low-angle", "worm's-eye", "upward angle", "looking up"),
            "Low camera angle looking up"),
    "high": (("high angle", "high-angle", "looking down"), "High camera angle looking down"),
    "profile": (("profile",), "Side profile view: the face seen exactly from the side"),
}


def camera_angles(shot: dict) -> set[str]:
    """The angles the shot's camera (and framing) name: overhead, rear, low, high, profile."""
    text = " ".join(str(shot.get(k) or "") for k in ("camera", "framing")).lower()
    return {name for name, (words, _) in CAMERA_ANGLES.items() if any(w in text for w in words)}


def angle_text(shot: dict) -> str:
    """The camera angle as an image model reads it. Only the framing used to reach the prompt, so 'top-down
    overhead' shots came back as eye-level people standing up."""
    return ". ".join(CAMERA_ANGLES[a][1] for a in ("overhead", "rear", "low", "high", "profile")
                     if a in camera_angles(shot))


def brief_look(c: dict) -> str:
    """Visible traits the brief states for this character (dark hair, no glasses...). They win over what the
    reference photo shows; the photo still supplies the face."""
    return (c.get("brief_look") or "").strip(" .;,\n")


def appearance_text(c: dict, outfit_desc: str = "") -> str:
    """The character's appearance as a frame prompt uses it. Appearance written from a photo caption ("The background
    is a neutral, solid gray", "They are wearing a floor-length dress") describes the photo, not the person: the
    background sentence is dropped, and when the shot has an outfit, so are the clothing sentences, which otherwise
    contradict it (Five More Minutes: a floor-length dress and heels in shots that ask for a knit sweater)."""
    appearance = (c.get("appearance") or "").strip()
    # Planner meta-text about what references do is useful to a person editing the bible, not to a renderer.
    appearance = re.split(r"\b(?:His|Her|Their) facial geometry\b", appearance, maxsplit=1, flags=re.I)[0].strip(" .;,\n")
    keep = []
    for sentence in re.split(r"(?<=[.!?])\s+", appearance):
        if _PHOTO_META.search(sentence):
            continue
        if (len((outfit_desc or "").strip()) > 15 and _CLOTHES_SENTENCE.search(sentence.strip())
                and not LOOK_GROUPS["glasses"].search(sentence)):
            # Clothing from the photo caption goes (the outfit replaces it), but "They are wearing round glasses"
            # is the face: dropping it made every frame check fail Adam for glasses nobody had described.
            continue
        keep.append(sentence.strip())
    look = brief_look(c)
    if look:
        # A photo caption saying "light blonde hair in an updo" must not survive next to the brief's "dark hair".
        groups = look_groups(look)
        keep = [x for x in keep if not (look_groups(x) & groups)] + [look]
    return shot_craft.clean(" ".join(x for x in keep if x)).strip(" .;,\n")


def brief_override_text(cast: list[dict]) -> str:
    """One sentence that lets the brief beat the photos where they disagree, for the cast that has brief looks."""
    looks = [(c.get("name") or c["id"], brief_look(c)) for c in cast if brief_look(c)]
    if not looks:
        return ""
    return ("The photos give each person's face, age and skin tone. These details come from the script and override "
            "what the photos show: " + "; ".join(f"{n}: {l}" for n, l in looks) + ".")



def _outfit_of(c: dict, ch: dict | None) -> str:
    outfits = c.get("outfits") or {}
    return outfits.get((ch or {}).get("outfit") or c.get("default_outfit") or "default") or outfits.get("default", "")


def _location_text(loc: dict | None, tod: str | None) -> str:
    if not loc:
        return ""
    description = loc.get("description", "").strip()
    if len(description) > 280:
        boundary = description.rfind(". ", 0, 280)
        description = description[:boundary + 1] if boundary >= 120 else description[:280].rsplit(" ", 1)[0]
    variant = ""
    if tod:
        variant = (loc.get("variants") or {}).get(tod, "") or tod
    bits = [description, variant.strip(), loc.get("palette", "").strip()]
    return ", ".join(b for b in bits if b)


def characters_in(shot: dict, bible: dict) -> list[tuple[dict, dict]]:
    out = []
    for ch in shot.get("characters", []):
        c = store.find_character(bible["characters"], ch.get("id"))
        if c:
            out.append((c, ch))
    return out


_SOURCE_TOKEN = re.compile(r"\[(CHAR(?:ACTER)?_?\d+|PROP_?\d+|LOC_?\d+)\]", re.I)
_ENTITY_MENTION = re.compile(r"@([\w-]+)", re.UNICODE)


# ── Fitting a prompt to a provider's length limit (OpenArt: 2,500 characters) ──

_COMPACT = [
    (re.compile(r"New scene\. Each mapped photo is the identity source for that named person: preserve their face, "
                r"age, hair and skin tone\. If appearance text conflicts, follow the photo\. Follow the prompt for "
                r"pose, clothing, setting and action\."),
     "Photos set each person's identity (face, age, hair, skin); the text sets pose, clothing, setting and action."),
    (re.compile(r"Candid story moment, not a portrait pose\. No character looks into the camera lens\. Aim each "
                r"character's eyes and head toward the scene partner, prop, path, or activity described in the moment; "
                r"use a natural body turn that supports that action\."),
     "Candid moment, not posed; nobody looks at the camera; eyes and body follow the action."),
    (re.compile(r"Candid story moment, not a portrait pose\. No character looks into the camera lens\. Aim the "
                r"character's eyes and head toward the off-frame point, prop, path, or activity described in the "
                r"moment; use a natural body turn that supports that action\."),
     "Candid moment, not posed; nobody looks at the camera; eyes and body follow the action."),
    (re.compile(r"Clear paired composition: keep every named character separately visible and unoccluded within the "
                r"requested framing\. Show each character's own stated pose, gesture, and prop use; keep both faces "
                r"readable and their bodies oriented toward the interaction\. Do not turn a character's back to camera "
                r"or hide their action unless the shot explicitly asks for it\."),
     "Every named character visible once, with their own pose, gesture and readable face."),
    (re.compile(r"Show each person once, in the described pose; do not copy reference pose, layout or background\."),
     "Each person once, in a new pose; do not copy the reference photos' pose or background."),
]


def _tidy(text: str) -> str:
    text = re.sub(r"\s+", " ", text or "")
    text = re.sub(r"\s*\.\s*,", ",", text)
    text = re.sub(r",\s*,", ",", text)
    text = re.sub(r"\(\s*,?\s*\)", "", text)
    text = re.sub(r"\(\s*,\s*", "(", text)
    text = re.sub(r"\.\s*\.", ".", text)
    text = re.sub(r";\s*\.", ".", text)
    return text.strip()


def fit_prompt(text: str, limit: int, removable: list | None = None) -> str:
    """Shorten a prompt to `limit` characters, cutting what matters least first: duplicated boilerplate, then each
    of `removable` in order (texts the reference images already carry), then trailing sentences from the end of
    the shot description. The reference mapping at the start and the moment itself are kept as long as possible."""
    text = _tidy(text)
    if len(text) <= limit:
        return text
    for pattern, short in _COMPACT:
        text = pattern.sub(short, text)
    text = _tidy(text)
    for piece in removable or []:              # a text to cut, or (text, shorter replacement)
        if len(text) <= limit:
            return text
        find, short = piece if isinstance(piece, tuple) else (piece, "")
        find = _tidy(find).rstrip(".")
        if len(find) >= 12 and find in text:
            text = _tidy(text.replace(find, short))
    if len(text) <= limit:
        return text
    # Last resort: drop whole sentences from the end (style and extra notes sit there), never the first ones.
    sentences = re.split(r"(?<=[.!?])\s+", text)
    while len(" ".join(sentences)) > limit and len(sentences) > 3:
        sentences.pop()
    text = " ".join(sentences)
    return text if len(text) <= limit else text[:limit - 1].rsplit(" ", 1)[0] + "…"


def _first_sentence(text: str, limit: int = 160) -> str:
    first = re.split(r"(?<=[.!?])\s+", text.strip(), maxsplit=1)[0].rstrip(".")
    return first if len(first) <= limit else first[:limit].rsplit(" ", 1)[0]


def prompt_removables(shot: dict, bible: dict, has_refs: bool, has_plate: bool) -> list:
    """What a cloud frame prompt can lose, least important first, as the exact text image_prompt wrote:
    the room description when the plate image shows the room, the grade, the look, and each character's
    appearance when their photo carries identity."""
    style = bible.get("style") or {}
    loc = (bible.get("locations") or {}).get(shot.get("location_id") or "")
    out = []
    if loc and has_plate:
        full = _location_text(loc, shot.get("time_of_day"))
        if full:
            out.append((full, _first_sentence(loc.get("description", "")) or full[:120]))
    empty = not characters_in(shot, bible)
    names = _names(bible)
    for text, size in ((style.get("grade", ""), 130), (style.get("look", ""), 240)):
        if text:
            out.append(blocking.still_style(_place_only(text, names) if empty else text, size))
    if has_refs:                                         # the photos carry identity; the text only risks conflict
        for c, ch in characters_in(shot, bible):
            appearance = appearance_text(c, _outfit_of(c, ch))
            if appearance:
                out.append(appearance)
    if shot.get("image_prompt_extra"):
        out.append(shot["image_prompt_extra"])
    return [x for x in out if x]


def still_performance_instruction(shot: dict) -> str:
    """Keep generated story frames from defaulting to posed, camera-facing portraits."""
    if not shot.get("characters"):
        return ""
    action = str(shot.get("action") or "")
    action = re.sub(r"(?:\s*\.?\s*)(?:Cast|Characters):\s*[^.\n]+", "", action, flags=re.I)
    action = re.sub(r"(?:\s*\.?\s*)Location:\s*@?[\w-]+", "", action, flags=re.I).strip()
    camera_address = re.search(
        r"\b(?:look(?:s|ing)?\s+(?:directly\s+)?(?:at|into)\s+(?:the\s+)?(?:camera|lens)|"
        r"address(?:es|ing)?\s+(?:the\s+)?camera|speak(?:s|ing)?\s+(?:directly\s+)?to\s+(?:the\s+)?camera|"
        r"direct-to-camera|to\s+camera|selfie|pose\s+for\s+(?:a\s+)?photo)\b",
        action, re.I)
    cast = shot.get("characters") or []
    solo = len(cast) == 1
    base = ("Natural, unposed performance; follow the moment's stated eyeline and expression."
            if camera_address else
            "Candid story moment, not a portrait pose. No character looks into the camera lens. "
            + ("Aim the character's eyes and head toward the off-frame point, prop, path, or activity "
               if solo else "Aim each character's eyes and head toward the scene partner, prop, path, or activity ")
            + "described in the moment; use a natural body turn that supports that action.")
    framing = (shot.get("framing") or "").lower()
    action = str(shot.get("action") or "")
    offscreen = re.search(r"\b(?:off[ -]?screen|voice[- ]over|over[- ]the[- ]shoulder|from behind)\b", action, re.I)
    if len(cast) > 1 and BEHIND.search(action):
        # Pink Kitchen S01_SH03: "Hakon stops close behind her back; Maryam, her back to him, looks shocked".
        # The "apart" rule put him beside her: depth staging needs its own instruction.
        base = ("Candid story moment, not a portrait pose. No character looks into the camera lens. Depth staging: "
                "the person in front stands in the foreground facing the camera and does not look at or turn toward "
                "the person behind; the other person stands directly behind them, one step back, partly hidden by "
                "their body, head and face clearly visible above or just beside their shoulder. Both faces readable; "
                "they are not side by side.")
    elif len(cast) > 1 and framing != "over-the-shoulder" and not offscreen:
        if APART.search(action):
            # "Lilith looks at the lake; Adam stands several paces behind her": turning their bodies toward each
            # other contradicts the staging, and every frame came back as a face-to-face two-shot.
            base = base.replace("toward the scene partner, prop", "toward the prop")   # they do not look at each other
            base += (" Keep every named character separately visible and unoccluded within the requested framing, "
                     "each in their own stated place, pose and direction; they are apart, not facing each other.")
        else:
            base += (" Clear paired composition: keep every named character separately visible and unoccluded "
                     "within the requested framing. Show each character's own stated pose, gesture, and prop use; "
                     "keep both faces readable and their bodies oriented toward the interaction. Do not turn a "
                     "character's back to camera or hide their action unless the shot explicitly asks for it.")
    if only_cast_rule(shot):
        base += " " + only_cast_rule(shot)
    if _SEQUENCE.search(action):
        # "jolts from sleep, sits up and turns" drew the man twice, asleep and sitting (S02_SH01): a still is one instant.
        base += (" One frozen instant at the very start of the moment, before the movement it describes happens; "
                 "each person appears exactly once.")
    return base


BEHIND = re.compile(r"\b(?:(?:stops?|stands?|appears?|looms?|waits?|is)\s+(?:close |right |directly |just )?behind|"
                    r"(?:close|right|directly|just) behind (?:her|him|them|@?[A-Z][\w-]*)|"
                    r"(?:with )?(?:her|his|their) back (?:is )?(?:to|toward) (?:him|her|them))\b", re.I)
APART = re.compile(r"\b(?:(?:does not|doesn['’]t|never|without) (?:turn(?:ing)?|look(?:ing)?) (?:to|toward|towards|at) (?:him|her|them)|behind (?:her|him|them)|several paces|paces (?:behind|away)|far apart|apart from|"
                   r"(?:with|has) (?:her|his|their) back to|faces? away|turned away|walks? away|"
                   r"looks? (?:out )?(?:at|across|over|toward) the (?:water|lake|sea|river|horizon|sky|stream))\b", re.I)


def only_cast_rule(shot: dict) -> str:
    """A one-person shot of a conversation came out with the partner in it, whole or as a shoulder in the foreground,
    in five of seven Five More Minutes shots: say plainly that nobody else is in the picture."""
    cast = shot.get("characters") or []
    if not cast or (shot.get("framing") or "").lower() == "over-the-shoulder" or _CROWD.search(str(shot.get("action") or "")):
        return ""
    n = len(cast)
    return (f"Exactly {'one person' if n == 1 else f'{n} people'} in the picture: nobody else, no second figure, no "
            "partial person, shoulder or back of a head in the foreground or background.")


_CROWD = re.compile(r"\b(?:crowd|people|passers?-?by|audience|guests|strangers|onlookers|others|everyone|waiters?|"
                    r"dancers|students|customers|patrons|family|friends|band)\b", re.I)
_SEQUENCE = re.compile(r"\b(?:then|jolts?|wakes?(?: up)?|sits? up|stands? up|gets? up|rises|"
                       r"pushes (?:himself|herself|themselves) up(?:right)?|turns (?:around|away|toward|to)|"
                       r"from \w+ to \w+)\b", re.I)
_QUOTED = re.compile(r"\s*[,:]?\s*(?:[\u201c\u201e\"\u00ab][^\u201d\u201c\"\u00bb]{1,400}[\u201d\"\u00bb])")
_OFF_FRAME = "a point just off frame"


def still_action(shot: dict, bible: dict) -> str:
    """The shot's action as a still prompt can use it. Two things in a planner's action make an image model draw what
    is not in the shot: the spoken line in quotes (drawn as a caption or a speech bubble) and a person who is not in
    the shot's cast ("looks at the Man's eyes offscreen right" drew the man beside her). The quote goes; an absent
    person becomes a direction, "a point just off frame right", which names nobody."""
    action = str(shot.get("action") or "")
    lead, sep, performance = action.partition("Performance and eyelines:")
    if sep and _SEQUENCE.search(lead):
        # "jolts from sleep, pushes himself upright and turns toward the kitchen" drew him twice, asleep on the sofa and
        # standing at the island, in every candidate (S02_SH01). The planner's pose is the first instant; a still that
        # changes state keeps only the place from the action and draws that pose.
        place = re.match(r"\s*((?:At|In|On|Inside|Outside|Before)\b[^,]{0,80}),", lead)
        action = (place.group(1) + ". " if place else "") + "Opening instant: " + performance.strip()
    action = _QUOTED.sub(lambda m: "." if re.search(r"[.!?\u2026]\W*$", m.group(0)) else "", action)
    cast = {str(ch.get("id") or "") for ch in shot.get("characters") or []}
    present = set()
    for cid in cast:
        c = store.find_character(bible.get("characters") or {}, cid)
        if c:
            present.add(str(c.get("id") or cid))
    aliases = set()
    for c in (bible.get("characters") or {}).values():
        if str(c.get("id") or "") in present:
            continue
        for alias in (str(c.get("name") or ""), str(c.get("id") or "")):
            if alias and re.fullmatch(r"[\w -]+", alias, re.UNICODE):
                aliases.add(alias)
    if cast and aliases:
        names = "|".join(sorted((re.escape(a) for a in aliases), key=len, reverse=True))
        person = (rf"@?(?:\bthe\s+|\ba\s+)?(?:(?:seated|sleeping|standing|other|groggy|waiting)\s+)?(?<!\w)(?:{names})(?!\w)"
                  rf"(?:['\u2019]s\s+(?:eyes|face|gaze|chest|shoulders?|direction|back))?")
        tail = (r"(?:[^.;,]{0,40}?\b(?:off[ -]?screen|off[ -]?frame|out of frame|below frame|beyond (?:the )?frame)"
                r"(?:\s+(?:to\s+(?:the\s+)?)?(?:frame\s+)?(left|right))?)?")

        def repl(m):
            return _OFF_FRAME + (f" {m.group(1)}" if m.group(1) else "")
        action = re.sub(person + tail, repl, action, flags=re.I)
        # "toward a point just off frame left offscreen left" / "a point just off frame's eyes" never stay doubled
        action = re.sub(rf"({re.escape(_OFF_FRAME)}(?: left| right)?)(?:\s+(?:just\s+)?(?:off[ -]?screen|off[ -]?frame)"
                        r"(?:\s+(?:left|right))?)+", r"\1", action, flags=re.I)
    if (shot.get("framing") or "").lower() in CLOSE_CROP and cast:
        # A close-up whose pose says "hands open against her thighs" came out waist-up or wider (S01_SH02): leave out
        # the clauses about what a close frame does not show.
        clauses = re.split(r"(?<=[;.])\s+", action)
        action = " ".join(x for x in clauses if not _LOWER_BODY.search(x))
    return _tidy(action)


_LOWER_BODY = re.compile(r"\b(?:thighs?|hips?|legs?|knees?|feet|foot|waist|abdomen|lap)\b", re.I)


def _mention_aliases(shot: dict, bible: dict) -> dict[str, str]:
    """Map @entity ids and single-word names to their canonical project names."""
    aliases = {}
    for kind, entries in (("character", (bible.get("characters") or {}).values()),
                          ("location", (bible.get("locations") or {}).values())):
        for entity in entries:
            name = str(entity.get("name") or entity.get("id") or "")
            entity_id = str(entity.get("id") or "")
            for alias in (entity_id, name):
                if alias and re.fullmatch(r"[\w-]+", alias, re.UNICODE):
                    aliases[alias.casefold()] = name
    return aliases


def openart_mentions(prompt: str, shot: dict, bible: dict) -> str:
    """Render linked project entities as inline OpenArt-style @mentions in cloud prompts."""
    entities = [character for character, _ in characters_in(shot, bible)]
    location = (bible.get("locations") or {}).get(shot.get("location_id") or "")
    if location:
        entities.append(location)
    aliases = []
    for entity in entities:
        name = str(entity.get("name") or entity.get("id") or "")
        entity_id = str(entity.get("id") or "")
        handle = name if re.fullmatch(r"[\w-]+", name, re.UNICODE) else entity_id
        if not handle:
            continue
        for alias in {name, entity_id}:
            if alias and re.fullmatch(r"[\w -]+", alias, re.UNICODE):
                aliases.append((alias, "@" + handle))
    for alias, tag in sorted(set(aliases), key=lambda item: len(item[0]), reverse=True):
        prompt = re.sub(rf"(?<![\w@]){re.escape(alias)}(?![\w])", lambda _m: tag, prompt, flags=re.I)

    # Older and AI-authored shots may carry the previous trailing metadata format.
    # Remove it before ensuring each mention is attached to the action sentence.
    # Only a bare list of mentions ("Cast: @a, @b."): the motion prompt's own "Characters: @name (looks...)" block
    # is the cast's description, and matching it up to the first full stop cut a character's description in half.
    prompt = re.sub(r"(?:\s*\.?\s*)(?:Cast|Characters):\s*@[\w-]+(?:\s*(?:,|and|&)\s*@[\w-]+)*\s*(?=[.\n]|$)", "",
                    prompt, flags=re.I)
    prompt = re.sub(r"(?:\s*\.?\s*)Location:\s*@?[\w-]+", "", prompt, flags=re.I)

    def inline_prefix(value: str) -> None:
        nonlocal prompt
        if not value:
            return
        for label in ("Moment: ", "Action: ", "Opening instant: "):
            if label in prompt:
                prompt = prompt.replace(label, label + value, 1)
                return
        prompt = value.rstrip() + " " + prompt

    action = str(shot.get("action") or "")
    missing_cast = []
    for character, _ in characters_in(shot, bible):
        name = str(character.get("name") or character.get("id") or "")
        handle = name if re.fullmatch(r"[\w-]+", name, re.UNICODE) else str(character.get("id") or "")
        tag = "@" + handle if handle else ""
        if tag and tag.casefold() not in action.casefold():
            missing_cast.append(tag)
    if missing_cast:
        names = " and ".join(missing_cast)
        if re.match(r"^(?:they|both|the couple|the pair)\b", action, re.I):
            rest = re.sub(r"^(?:they|both|the couple|the pair)\b", "", action, count=1, flags=re.I).lstrip()
            inline_prefix(f"{names} {rest}")
        else:
            inline_prefix(f"{names}: ")

    if location:
        name = str(location.get("name") or location.get("id") or "")
        handle = name if re.fullmatch(r"[\w-]+", name, re.UNICODE) else str(location.get("id") or "")
        tag = "@" + handle if handle else ""
        if tag and tag.casefold() not in action.casefold():
            inline_prefix(f"At {tag}, ")
    return prompt


def _resolve_source_tokens(text: str, shot: dict, bible: dict) -> str:
    """Replace ShotParser handles before prompt text reaches image/video models."""
    if not text:
        return text
    mentions = _mention_aliases(shot, bible)
    text = _ENTITY_MENTION.sub(lambda m: mentions.get(m.group(1).casefold(), m.group(1)), text)
    if not _SOURCE_TOKEN.search(text):
        return text
    aliases = dict(shot.get("source_entity_aliases") or {})
    source = (shot.get("source_analysis") or {}).get("shot") or {}
    observed = " ".join(str(source.get(key) or "") for key in
                        ("action", "subjectBlocking", "composition", "regenerationPrompt"))
    tokens = sorted(set(_SOURCE_TOKEN.findall(observed)), key=lambda token: int(re.search(r"\d+", token).group()))
    char_tokens = [token for token in tokens if token.upper().startswith(("CHAR", "CHARACTER"))]
    prop_tokens = [token for token in tokens if token.upper().startswith("PROP")]
    loc_tokens = [token for token in tokens if token.upper().startswith("LOC")]
    cast = shot.get("characters") or []
    for token, role in zip(char_tokens, cast):
        character = store.find_character(bible.get("characters", {}), role.get("id"))
        if character:
            aliases.setdefault(f"[{token}]", character.get("name") or role.get("id"))
    props = bible.get("props") or []
    for token, prop_id in zip(prop_tokens, shot.get("source_video_props") or []):
        prop = next((item for item in props if isinstance(item, dict) and item.get("id") == prop_id), None)
        if prop:
            aliases.setdefault(f"[{token}]", prop.get("name") or prop_id)
    loc = bible.get("locations", {}).get(shot.get("location_id") or "")
    for token in loc_tokens:
        if loc:
            aliases.setdefault(f"[{token}]", loc.get("name") or shot.get("location_id"))
    for token, value in aliases.items():
        if value:
            text = text.replace(token, str(value))
    return text


_PARTS = r"(?:shoes?|feet|foot|legs?|knees?|hands?|fingers?|fists?|arms?|wrists?|boots?|sneakers?|torso|chest)"
_PARTS_ONLY = re.compile(
    rf"\bonly (?P<what>(?:the |his |her |their |a |an )?(?:[\w'-]+ ){{0,4}}{_PARTS}\b[^.]{{0,40}}?)\s+(?:are |is )?"
    rf"(?:in frame|in the frame|in shot|visible|seen)|\b(?:no|not the|never the) (?:face|head)\b", re.I)
_LOWER_CLOTHES = re.compile(r"\b(trousers|pants|jeans|shorts|skirt|socks?|shoes?|boots?|sneakers?|trainers|"
                            r"leggings|tights|sandals)\b", re.I)
_LOW = re.compile(r"\b(shoes?|feet|foot|legs?|knees?|boots?|sneakers?)\b", re.I)


def body_parts_only(action: str) -> bool:
    """True when a shot's action says only hands, shoes, legs ... are in frame ('Only the shoes and lower legs
    are in frame'), so the character's face must not be described."""
    return bool(_PARTS_ONLY.search(action or ""))


def _insert_lead(action: str) -> str:
    """The first words of an insert prompt name what fills the frame: Z-Image composes from the opening words, and
    "Tight insert shot" alone still drew a whole child in a doorway (Hirad S02_SH01)."""
    m = _PARTS_ONLY.search(action or "")
    what = (m.group("what") or "").strip() if m and m.group("what") else ""
    if not what:
        return "Extreme close-up insert shot, camera right next to the subject"
    level = "at floor level, " if _LOW.search(what) else ""
    return f"Extreme close-up insert shot {level}filling the whole frame with {what}"


def _ensure_image_lora_triggers(prompt: str, shot: dict, bible: dict) -> str:
    """Always pair a selected image LoRA with its trained trigger in image prompts."""
    missing = []
    for character, _ in characters_in(shot, bible):
        if not (character.get("image_lora") or {}).get("name"):
            continue
        token = (character.get("trigger") or "").strip()
        if token and not re.search(rf"(?<!\w){re.escape(token)}(?!\w)", prompt):
            missing.append(token)
    return f"{', '.join(missing)}, {prompt}" if missing else prompt


CLOSE_CROP = {
    "extreme close-up": "Only the face fills the picture; nothing below the chin is visible",
    "close-up": "The camera is close: the head and shoulders fill the picture; hands below the chest, hips, legs and "
                "feet are outside the frame",
    "medium close-up": "Framed from the chest up: the face is large; nothing below the chest is visible",
}


def shot_light(shot: dict) -> str:
    """The scene's own light for this shot ("Dusk, golden-hour romantic fantasy"), when it says more than the
    location's time-of-day key: both scenes of Five More Minutes matched the key "dusk", whose variant text was
    empty, so the golden fantasy and the cool reality were drawn in the same blue dusk."""
    light = str(shot.get("light") or "").strip()
    tod = str(shot.get("time_of_day") or "").strip()
    return "" if not light or light.lower() == tod.lower() else light


def opening_shot(shot: dict, bible: dict) -> dict:
    """The shot as its first frame sees it: cast members who walk in later are left out (shot_craft.opening_shot)."""
    names = {cid: c.get("name") or cid for cid, c in (bible.get("characters") or {}).items()}
    return shot_craft.opening_shot(shot, names)


def entrance_lines(shot: dict, bible: dict) -> list[str]:
    names = {cid: c.get("name") or cid for cid, c in (bible.get("characters") or {}).items()}
    return shot_craft.entrance_lines(shot, names)


def without_looks(shot: dict, bible: dict) -> dict:
    """The shot with face, hair, eye and body-mark description removed from its text when the cast has photos or a
    LoRA: those decide the look, and text describing someone else's face fought them (The Snore Solution)."""
    if not shot_craft.cast_has_photos(shot, bible):
        return shot
    fields = ("action", "image_prompt_extra", "motion_prompt_extra")
    if not any(shot_craft.look_words(shot.get(f) or "") for f in fields):
        return shot
    bald = shot_craft.cast_is_bald(shot, bible)
    return {**shot, **{f: shot_craft.strip_looks(shot.get(f) or "", bald) for f in fields if shot.get(f)}}


def image_prompt(shot: dict, bible: dict, composition: bool = False,
                 reference_ids: set[str] | None = None) -> str:
    """First-frame prompt: a still moment, composition first."""
    shot = opening_shot(shot, bible)
    shot = without_looks(shot, bible)
    reference_ids = set() if composition else set(reference_ids or ())
    empty = not characters_in(shot, bible)
    if shot.get("first_frame") is not None:
        prompt = blocking.image_prompt(shot, bible, composition=composition, reference_ids=reference_ids)
        performance = still_performance_instruction(shot)
        if performance:
            prompt = f"{prompt} {performance}"
        if empty:
            prompt = f"{prompt.rstrip()} {EMPTY_SHOT_RULE}"
        return _ensure_image_lora_triggers(_resolve_source_tokens(prompt, shot, bible), shot, bible)
    if shot.get("image_prompt_override"):
        prompt = shot["image_prompt_override"]
        performance = still_performance_instruction(shot)
        if performance:
            prompt = f"{prompt.rstrip()} {performance}"
        return _ensure_image_lora_triggers(_resolve_source_tokens(prompt, shot, bible), shot, bible)
    style = bible["style"]
    loc = bible["locations"].get(shot.get("location_id") or "")
    framing = (shot.get("framing") or "").lower()
    close = framing in CLOSE_FRAMINGS
    parts_only = close and body_parts_only(shot.get("action", ""))
    chars = []
    for c, ch in characters_in(shot, bible):
        pos = "" if close else POSITION_WORDS.get((ch.get("position") or "").lower(), ch.get("position") or "")
        if parts_only:      # naming the person or describing the face makes Z-Image draw the whole person
            outfit = (c.get("outfits") or {}).get(ch.get("outfit") or c.get("default_outfit") or "default", "")
            if _LOW.search(shot.get("action", "")):      # a hoodie or backpack brings the torso back into frame
                outfit = ", ".join(x.strip() for x in outfit.split(",") if _LOWER_CLOTHES.search(x))
            if outfit:      # after the crop, so trousers and shoes match the other shots without re-adding a body
                chars.append(f"Clothes, only where the frame shows them: {outfit}")
            continue
        include_identity = (c.get("id") not in reference_ids or bool(c.get("identity_from_reference"))
                            or bool(brief_look(c)))
        chars.append(f"{_char_text(c, ch.get('outfit'), True, include_identity)}{' ' + pos if pos else ''}")
    # Close shots: framing + subject first, and only the light/palette of the location.
    # A full room description makes Flux pull the camera back to a wide shot.
    if shot.get("setting_override"):
        # The Director's frame review replaced the location text for this shot (it named landmarks the shot must
        # not show, e.g. a pebbled bank in a sky-only cutaway).
        setting = shot["setting_override"]
    elif loc and close:
        variant = (loc.get("variants") or {}).get(shot.get("time_of_day") or "", "")
        setting = ", ".join(x for x in [variant, loc.get("palette", "")] if x)
    else:
        setting = _location_text(loc, shot.get("time_of_day")) if loc else ""
    light = shot_light(shot)
    crop = ("The frame is cropped tight to what the moment names; the rest of the person is cut off by the frame "
            "edge: no face, no head, no upper body in the picture") if parts_only else ""
    if not parts_only and chars and framing in CLOSE_CROP:
        # The planner's pose names hands on thighs and feet on the floor; repeated last, the crop keeps it close.
        crop = CLOSE_CROP[framing]
    moment = still_action(shot, bible)
    lines = [
        _insert_lead(shot.get("action", "")) if parts_only else
        (f"{framing.capitalize()} shot" if framing else ""),
        "" if parts_only else angle_text(shot),
        # The light right after the framing: placed after the room, "golden-hour" lost to "dusk" and a twilight grade.
        f"Light: {light}" if light else "",
        f"Moment: {moment}" if close and moment else "",
        still_performance_instruction(shot),
        crop,
        "; ".join(chars),
        f"Setting: {setting}" if setting else "",
        "" if close else (f"Moment: {moment}" if moment else ""),
        expression_text(shot, bible),
        "No written words, captions, subtitles or speech bubbles anywhere in the picture" if shot.get("dialogue") else "",
        # An insert drops the shot's extra notes and the look: their wardrobe, cast and "kid performances"
        # wording makes Z-Image draw the whole child again (measured on Hirad S02_SH01). The grade stays.
        "" if parts_only else shot.get("image_prompt_extra", ""),
        # Nobody in the shot: the project look often describes the leads ("flowing white fabric, direct eye
        # contact") and would put a person into a landscape or an object insert, so only its place-safe clauses go in.
        "" if parts_only else (blocking.still_style(_place_only(style.get("look", ""), _names(bible)), 240) if empty
                               else blocking.still_style(style.get("look", ""), 240)),
        blocking.still_style(_place_only(style.get("grade", ""), _names(bible)) if empty else style.get("grade", ""), 130),
        crop,               # repeated last: the shot's extra notes (wardrobe, cast) pull the whole figure back in
        # Repeated last as well: a room "within speaking distance" of the kitchen still put someone at the island.
        only_cast_rule(shot) if chars and not parts_only else "",
        EMPTY_SHOT_RULE if empty and not parts_only else "",
    ]
    prompt = ". ".join(l.strip().rstrip(".") for l in lines if l and l.strip()) + "."
    prompt = _ensure_image_lora_triggers(_resolve_source_tokens(prompt, shot, bible), shot, bible)
    return prompt


# ── Facial expressions ──────────────────────────────────────────────────

def expression_text(shot: dict, bible: dict) -> str:
    """Concrete facial description for every cast member with a chosen expression (see expressions.py)."""
    out = []
    for c, ch in characters_in(shot, bible):
        key, strength = expressions.for_cast(ch)
        if key:
            out.append(expressions.describe(c.get("name") or c["id"], key, strength))
    return ". ".join(out)


def expression_negative(shot: dict) -> str:
    """Cues of the opposite expressions, for the negative prompt of shots with a forced expression."""
    return ", ".join(dict.fromkeys(x.strip() for _, key, _ in expressions.forced(shot)
                                   for x in expressions.avoid(key).split(",") if x.strip()))


# ── Camera vs action ────────────────────────────────────────────────────
# Planners (and pasted shot lists) often leave camera "static" and write the move into the action ("He walks alone.
# Slow dramatic tracking."). The video model then gets "camera: static" AND "tracking" and does neither well.

TIMECODE = re.compile(r"^\s*\d{1,2}:\d{2}(?:[.,]\d+)?\s*[\u2013\u2014-]\s*\d{1,2}:\d{2}(?:[.,]\d+)?\s*[.:]?\s*")
CAMERA_MOVE = re.compile(
    r"\b(?:tracking|track(?:s|ing)? (?:with|alongside|behind)|push(?:es)?[- ]in|pull(?:s)?[- ](?:back|out)|dolly|dollies|"
    r"pans?\b|panning|tilts? (?:up|down)|crane|handheld|orbit(?:s|ing)?|zoom(?:s|ing)? (?:in|out)|follow(?:s|ing)? (?:shot|camera)|"
    r"camera (?:follows|tracks|moves|glides|circles|drifts|rises|pushes|pulls))", re.I)
STATIC_CAMERA = {"", "static", "static camera", "locked", "locked-off", "locked off", "fixed", "still", "tripod"}
STATIC_WORDS = re.compile(r"^\s*(?:static|locked(?:[- ]off)?|fixed|still|tripod)(?: camera| shot)?\b", re.I)


def _sentences(text: str) -> list[str]:
    return [x.strip() for x in re.split(r"(?<=[.!?])\s+", text.strip()) if x.strip()]


def staged(shot: dict) -> dict:
    """The shot with its camera move in `camera` and not contradicted: a camera move written into the action is moved
    to the camera when the camera says static (or nothing); timecodes ("00:00-00:16.") are dropped from both."""
    camera = TIMECODE.sub("", shot.get("camera") or "").strip()
    action = TIMECODE.sub("", shot.get("action") or "").strip()
    static = STATIC_WORDS.match(camera) or camera.lower().strip(" .") in STATIC_CAMERA
    if static and not CAMERA_MOVE.search(camera):
        moves = [x for x in _sentences(action) if CAMERA_MOVE.search(x) and len(x.split()) <= 12]
        if moves:
            rest = STATIC_WORDS.sub("", camera).strip(" ,.;")      # "static, eye level" keeps "eye level"
            camera = ", ".join(x for x in (rest, " ".join(m.rstrip(".") for m in moves)) if x)
            action = " ".join(x for x in _sentences(action) if x not in moves)
    if camera == (shot.get("camera") or "") and action == (shot.get("action") or ""):
        return shot
    return {**shot, "camera": camera, "action": action}


def segment_action(action: str, index: int, count: int) -> str:
    """The part of a long action one chained segment plays. Every segment used to get the whole choreography, so each
    one started it over from its first beat; now the beats are spread over the segments in order, and later segments
    are told the movement is already under way."""
    if count <= 1:
        return action
    parts = _sentences(action)
    if len(parts) >= count:
        lo, hi = round(index * len(parts) / count), round((index + 1) * len(parts) / count)
        action = " ".join(parts[lo:hi])
    if index:
        action = "The movement is already under way and continues smoothly with the same rhythm and direction. " + action
    return action


QC_FINDING = re.compile(r"^(?:identity (?:drift|missing)|ends far from the first frame|length [\d.]+s, expected|"
                        r"the model cut to a new shot|model-made cut)\b", re.I)


def motion_notes(shot: dict) -> str:
    """The shot's motion notes as a video model reads them. The Director files failed take checks as notes
    ("Director correction: identity drift: Adam 0.39 at the start, 0.17 later"): numbers a video model cannot act
    on, which buried the user's own wording in the prompt preview. Lines made only of check findings are left out."""
    keep = []
    for line in str(shot.get("motion_prompt_extra") or "").splitlines():
        body = re.sub(r"^\s*Director correction:\s*", "", line).strip()
        parts = [x.strip() for x in body.split(";") if x.strip()]
        if parts and all(QC_FINDING.match(x) for x in parts):
            continue
        if line.strip():
            keep.append(line.strip())
    return "\n".join(keep)


def wan_segment_count(shot: dict, settings: dict) -> int:
    """How many chained clips a Wan take of this shot is rendered from (1 = one clip), as jobs.job_takes decides."""
    w = settings.get("wan") or {}
    clip = float(w.get("max_seconds") or 5)
    duration = float(shot.get("duration_s") or 3)
    total = min(duration, float(w.get("chain_max_seconds", 20))) if w.get("chain") else min(duration, clip)
    if total <= min(duration, clip) + 0.5:
        return 1
    seg = min(clip, float(w.get("chain_segment_seconds") or clip))
    return max(1, math.ceil(total / seg - 0.15))


def motion_prompt(shot: dict, bible: dict, engine: str = "ltx", segment: tuple[int, int] | None = None) -> str:
    """Video prompt. LTX gets dialogue and sound; Wan gets a short silent action prompt. `segment` = (index, count)
    for one piece of a chained Wan take."""
    if shot.get("motion_prompt_override"):
        return _resolve_source_tokens(shot["motion_prompt_override"], shot, bible)
    shot = staged(without_looks(shot, bible))
    if segment:
        shot = {**shot, "action": segment_action(shot.get("action") or "", *segment)}
    style = bible["style"]
    loc = bible["locations"].get(shot.get("location_id") or "")
    chars = [_char_text(c, ch.get("outfit"), False) for c, ch in characters_in(shot, bible)]
    # Timed beats ("0–2 s: she vacuums."), not one paragraph: untimed, models jumped to the last beat and cut.
    # Not for dialogue shots (their timing follows the voice) or a chained segment (it already holds its own part).
    action = shot.get("action") or ""
    if not segment and not shot.get("dialogue") and engine not in ("ltx_lipsync", "infinitetalk"):
        names = {cid: c.get("name") or cid for cid, c in (bible.get("characters") or {}).items()}
        action = (shot_craft.entrance_action(shot, names, float(shot.get("duration_s") or 0))
                  or shot_craft.timed_action(action, float(shot.get("duration_s") or 0)))
    if not segment or segment[0] == 0:
        action = " ".join([action, *entrance_lines(shot, bible)]).strip()
    if engine == "wan":
        # a character's video LoRA (applied to Wan renders) answers to its trigger word, e.g. "s4m"
        # Image-to-video: the first frame already shows faces and clothes. Repeating the bible's appearance/outfit
        # text made Wan (once its motion pass runs at a real CFG) repaint the wardrobe from the text mid-shot, so
        # each person is only named, placed and given their LoRA trigger.
        chars = []
        for c, ch in characters_in(shot, bible):
            where = POSITION_WORDS.get((ch.get("position") or "").lower(), "")
            text = " ".join(x for x in (c.get("name") or c["id"], where) if x)
            chars.append(f"{_video_trigger(c)}, {text}" if _video_trigger(c) else text)
        camera = (shot.get("camera") or "").strip()
        # Long dance takes drifted wider and wider; unless the shot asks for a move, hold the distance.
        hold = "" if CAMERA_MOVE.search(camera) else "The camera keeps the same distance and framing; the people stay the same size in frame"
        face = expression_text(shot, bible)
        lines = [style.get("look", ""), "; ".join(chars), face, action,
                 f"Camera: {camera}" if camera else "", hold,
                 motion_notes(shot),
                 f"The expression holds through the whole shot: {face}" if face else ""]
        return shot_craft.fix(_resolve_source_tokens(". ".join(l.strip().rstrip(".") for l in lines if l and l.strip()) + ".",
                                                     shot, bible), shot, bible)

    camera = (shot.get("camera") or "").strip() or "static camera"
    framing = (shot.get("framing") or "").lower()
    # The first frame already carries the room; repeating the full description makes LTX
    # re-compose the shot (a close-up drifts into a wide). Keep only light for close/derived shots.
    from_frame = shot.get("start_mode") in ("chain", "reuse", "punch_in") or framing in CLOSE_FRAMINGS
    if loc and from_frame:
        variant = (loc.get("variants") or {}).get(shot.get("time_of_day") or "", "")
        setting = variant
    else:
        setting = _location_text(loc, shot.get("time_of_day")) if loc else ""
    hold = "" if any(w in camera.lower() for w in ("push", "pull", "pan", "tilt", "track", "dolly", "handheld", "follow", "zoom", "orbit")) \
        else "The camera holds this exact framing and composition from the first frame, no reframing"
    lines = [
        f"{framing} shot, {camera}".strip(", "),
        hold,
        "Characters: " + "; ".join(chars) if chars else "",
        ("The same person stays on screen the whole shot; age, face, hair and clothing do not change"
         if chars else ""),
        ("Action:\n" + action if "\n" in action else f"Action: {action}") if action else "",
        expression_text(shot, bible),
        f"Light: {setting}" if from_frame and setting else (f"Setting: {setting}" if setting else ""),
        f"Light: {shot_light(shot)}" if shot_light(shot) else "",
        style.get("look", ""),
    ]
    for d in shot.get("dialogue", []) or []:
        c = store.find_character(bible["characters"], d.get("speaker"))
        who = c["name"] if c else d.get("speaker", "")
        voice = f" ({c['voice'].get('description')})" if c and (c.get("voice") or {}).get("description") else ""
        lines.append(f'{who} says{voice}: "{d.get("line", "").strip()}"')
    sound = ", ".join(x for x in [shot.get("sound", ""), (loc or {}).get("ambience", "")] if x)
    if sound:
        lines.append(f"Sound: {sound}")
    lines.append(motion_notes(shot))
    text = shot_craft.fix(_resolve_source_tokens(". ".join(l.strip().rstrip(".") for l in lines if l and l.strip()) + ".",
                                                 shot, bible), shot, bible)
    if len(text) > shot_craft.PROMPT_SOFT_LIMIT and setting and not from_frame and loc:
        # Too long: the first frame already shows the room, so the full room description goes first (only its light
        # stays); a long prompt dilutes the action and camera instructions.
        short = (loc.get("variants") or {}).get(shot.get("time_of_day") or "", "") or loc.get("palette", "")
        text = shot_craft.fix(text.replace(f"Setting: {setting}", f"Light: {short}" if short else ""), shot, bible)
    return text


def image_loras(shot: dict, bible: dict, second_scale: float) -> list[dict]:
    """Character image LoRAs in frame order; extra characters are scaled down to limit bleed."""
    loras = []
    for i, (c, _) in enumerate(characters_in(shot, bible)):
        lora = c.get("image_lora") or {}
        if lora.get("name"):
            strength = float(lora.get("strength", 0.9)) * (1.0 if i == 0 else second_scale)
            loras.append({"name": lora["name"], "strength": round(strength, 3),
                          "model_family": lora.get("model_family", "flux1")})
    return loras


def _video_trigger(c: dict) -> str:
    lora = c.get("video_lora") or {}
    return (lora.get("trigger") or "").strip() if lora.get("name") else ""


def video_loras(shot: dict, bible: dict) -> list[dict]:
    loras = []
    for c, _ in characters_in(shot, bible):
        lora = c.get("video_lora") or {}
        if lora.get("name"):
            loras.append({"name": lora["name"], "strength": float(lora.get("strength", 0.8))})
    return loras


def frame_source(shot: dict, bible: dict) -> str:
    """Shot override > first character's setting > series default."""
    if shot.get("frame_source"):
        return shot["frame_source"]
    for c, _ in characters_in(shot, bible):
        if c.get("frame_source"):
            return c["frame_source"]
        if (c.get("image_lora") or {}).get("name"):     # a trained LoRA beats photos: keep Flux for those characters
            src = bible["style"].get("default_frame_source") or "flux_lora"
            return "flux_lora" if src in ("qwen_2511", "qwen_refs") else src
    src = bible["style"].get("default_frame_source") or "flux_lora"
    # Shots without any LoRA character gain nothing from Flux; Z-Image is faster.
    return "zimage" if src == "flux_lora" and not image_loras(shot, bible, 1.0) else src


def speaker_voice(shot: dict, bible: dict) -> str | None:
    """Voice sample of the first speaker in the shot (LTX reference audio)."""
    for d in shot.get("dialogue", []) or []:
        c = store.find_character(bible["characters"], d.get("speaker"))
        if c and (c.get("voice") or {}).get("file"):
            return c["voice"]["file"]
    return None


def character_sheet_prompts(c: dict, bible: dict) -> list[tuple[str, str]]:
    style = bible["style"]
    who = _char_text(c, None, True)
    base = f"{style.get('look', '')}. {who}. Plain neutral studio background, soft even light. {style.get('grade', '')}"
    return [
        ("front", f"Front view portrait, looking at camera. {base}"),
        ("three_quarter", f"Three-quarter view, head and shoulders. {base}"),
        ("full_body", f"Full body, standing, front view, whole outfit visible. {base}"),
        ("profile", f"Side profile view, head and shoulders. {base}"),
    ]


def qwen_sheet_prompts(c: dict, photos: int = 1) -> list[tuple[str, str, tuple[int, int]]]:
    """(view, Qwen Edit prompt, (width, height)) for a sheet redrawn from the character's photos (images 1..n)."""
    name = c.get("name") or "the person"
    images = "Image 1 is" if photos <= 1 else f"Images 1-{photos} are all photos of"
    look = brief_look(c)
    if look:
        groups = look_groups(look)
        same = ", ".join(x for x, g in (("identical face", ""), ("facial features", ""), ("hair", "hair"),
                                        ("skin tone", "skin"), ("age", ""), ("body build", "build"))
                         if not g or g not in groups)
        keep = (f"{images} {name}. Show this exact same person: {same}. Change only what the script states, "
                f"exactly: {look}. A new photograph, not a copy of "
                f"{'image 1' if photos <= 1 else 'any input image'}: plain light grey "
                "studio background, soft even light, neutral relaxed expression, photorealistic, sharp focus.")
    else:
        keep = (f"{images} {name}. Show this exact same person: identical face, facial "
                "features, hair, skin tone, age and body build. A new photograph, not a copy of "
                f"{'image 1' if photos <= 1 else 'any input image'}: plain light grey "
                "studio background, soft even light, neutral relaxed expression, photorealistic, sharp focus.")
    head, full = (1024, 1024), (832, 1216)
    return [
        ("front", f"{keep} Front view, head and shoulders, facing the camera, looking into the lens.", head),
        ("three_quarter", f"{keep} Three-quarter view: head and body turned 45 degrees to the left, head and "
                          "shoulders.", head),
        ("profile", f"{keep} Side profile: head turned 90 degrees to the left, we see one side of the face, "
                    "head and shoulders.", head),
        ("full_body", f"{keep} Full body from head to feet, standing upright, front view, arms relaxed, the "
                      "whole outfit visible.", full),
    ]


# ── Location plates: an empty set, photographed once, reused as the background reference of every shot ──

TIMES = ("golden hour", "blue hour", "interior daylight", "interior night", "dawn", "sunrise", "morning", "midday",
         "noon", "afternoon", "day", "sunset", "dusk", "evening", "twilight", "night", "midnight")
_PEOPLE = re.compile(r"\b(people|person|persons|man|men|woman|women|boy|girl|child|children|kids?|couple|pair|crowd|"
                     r"guests?|patrons?|diners?|staff|waiters?|figures?|silhouettes?|faces?|facial|portraits?|skin|"
                     r"he|she|they|them|their|his|her|lovers?|lead|leads|actors?|cast|character|characters|someone|"
                     r"anyone|identity|ethnicity|age|ages|hair|glasses|eyes)\b", re.I)
_EDITING = re.compile(r"\b(shots?|montage|cut|cuts|edit|editing|sequence|scenes?|timeline|seconds?|timestamps?|"
                      r"transition|transitions|boundaries|"
                      r"continuity|story|moment|before|after|then|walks?|step|steps outside|kiss|dinner|party|date|"
                      r"performances?|staging|eye contact|dialogue|narration|narrator|voice-?over|interpretation|"
                      r"legend|myth|transformation|progress(?:es|ion)?|climax)\b",
                      re.I)
_META = re.compile(r"\b(unspecified|not specified|not established|is established|no named|undefined|unknown|"
                   r"changing locations|across locations|supports a|establish(?:es|ed)? no|are established|"
                   r"does not specify|is not specified|precise)\b", re.I)
_PLATE_CONFLICT = re.compile(r"\b(shallow depth|depth of field|bokeh|blurred|blur|movement|motion|portraits?|tracking|"
                             r"handheld|push[- ]in|\d+mm|lens|close-?ups?)\b", re.I)
# Plain lower-case wording on purpose: a capitalised label such as "LOCATION REFERENCE PLATE" gets painted onto
# signs (it did, on a restaurant entrance).
PLATE_RULES = (
    "An establishing photograph of an empty film location, taken by a production designer to record the place "
    "itself: eye level, wide, deep focus, so its layout and every fixed feature are readable. "
    "The place is completely empty of people: no person, figure, face, body, silhouette, shadow of a person, "
    "reflection of a person, crowd or mannequin anywhere. One single continuous photograph filling the whole frame "
    "edge to edge: no black bars, letterbox or borders, not a collage, grid, storyboard, contact sheet, split screen "
    "or film strip, no inset pictures. No text anywhere: no captions, numbers, timestamps, words or letters on signs, "
    "logos or watermarks."
)
_OUTDOOR = re.compile(r"\b(exterior|outdoors?|outside|street|square|plaza|route|road|path|trail|countryside|field|"
                      r"meadow|forest|woods|beach|shore|park|garden|courtyard|fjord|lake|river|stream|mountain|"
                      r"hill|village|market|rooftop|bridge|harbou?r|desert|valley|cliff)s?\b", re.I)
_INDOOR = re.compile(r"\b(interior|indoors?|inside|room|hall|lounge|restaurant|apartment|corridor|kitchen|bar|"
                     r"lobby|office|bedroom|bathroom|studio|shop|store|cafe|diner|church|warehouse|cellar)s?\b", re.I)


def place_kind(loc: dict, variant: str = "") -> str:
    """'outdoor', 'indoor' or '' from the location's name first (it is the planner's label), then its text.
    An entrance, doorway or gate can be shot from either side, so it gets no hint."""
    if re.search(r"\b(entrance|entry|doorway|gate|threshold)\b", loc.get("name", "") + " " + loc.get("id", "").replace("_", " "), re.I):
        return ""
    for text in (loc.get("name", "") + " " + loc.get("id", "").replace("_", " "), loc.get("description", "") + " " + variant):
        out, ind = len(_OUTDOOR.findall(text)), len(_INDOOR.findall(text))
        if out != ind:
            return "outdoor" if out > ind else "indoor"
    return ""


def canonical_time(text: str) -> str:
    """'dusk, between the apartment's daylight and dinner at night' -> 'dusk' (the first time-of-day word in it)."""
    t = (text or "").lower()
    hits = [(t.find(w), w) for w in TIMES if re.search(rf"\b{re.escape(w)}\b", t)]
    return min(hits)[1] if hits else (t.split(",")[0].strip()[:40] if t else "")


def _place_only(text: str, names: list[str]) -> str:
    """Keep only the clauses of a description that describe the place: none naming a character, a person, an
    editing term or a story event (those make an image model draw people or a storyboard)."""
    name_re = re.compile(r"\b(" + "|".join(re.escape(n) for n in names if n) + r")\b", re.I) if any(names) else None
    sentences = []
    for sentence in re.split(r"(?<=[.;])\s+", text or ""):
        sentence = sentence.strip().rstrip(".;")
        # A sentence about editing, transitions between places or what the plan leaves open is not about how
        # this place looks: drop it whole (its clauses would leak, e.g. another location's daylight).
        if not sentence or _EDITING.search(sentence) or _META.search(sentence):
            continue
        clauses = [c.strip() for c in re.split(r",\s+|;\s+", sentence)
                   if c.strip() and not _PEOPLE.search(c) and not _PLATE_CONFLICT.search(c)
                   and not (name_re and name_re.search(c))]
        if clauses:
            sentences.append(", ".join(clauses))
    return ". ".join(sentences)


EMPTY_SHOT_RULE = ("Nobody is in this shot: no person, figure, face, body or silhouette anywhere in the frame; "
                   "one single photograph, not a collage.")


def _names(bible: dict) -> list[str]:
    chars = (bible.get("characters") or {}).values()
    return [str(c.get("name") or "") for c in chars] + [str(c.get("name") or "").split()[0] for c in chars if c.get("name")]


def location_plate_prompt(loc: dict, variant: str, bible: dict) -> str:
    style = bible["style"]
    names = _names(bible)
    place = _place_only(loc.get("description", ""), names)
    time_key = canonical_time(variant)
    light = _place_only((loc.get("variants") or {}).get(variant, ""), names)
    look = _place_only(style.get("look", ""), names)
    grade = _place_only(style.get("grade", ""), names)
    kind = place_kind(loc, variant)
    parts = [PLATE_RULES,
             {"outdoor": "This place is outdoors: photograph it outside under the open sky, not through a door, window "
                         "or corridor.",
              "indoor": "This place is an interior: photograph the room from inside."}.get(kind, ""),
             f"The place: {place}." if place else "",
             f"Time of day: {time_key}" + (f"; {light}" if light else "") + "." if time_key or light else "",
             f"Palette: {loc['palette']}." if loc.get("palette") else "",
             f"Photographic treatment: {look}." if look else "",
             f"Colour: {grade}." if grade else "",
             "Remember: an empty place, nobody in it, one single full-frame photograph, no text."]
    return " ".join(p for p in parts if p)


def infinitetalk_sing_prompt(shot: dict, bible: dict) -> str:
    """InfiniteTalk driven by the song's isolated vocals: the face sings along with its window of the song."""
    shot = staged(shot)
    return (f"{shot.get('framing', '')} shot, camera: {shot.get('camera') or 'static'}. {shot.get('action', '')} "
            "The person facing the camera sings along with the song, lips following the sung words, and keeps "
            "the lips closed in the pauses. Same place, same light, same face and clothes as the first frame. "
            "Natural, heartfelt singing, natural blinking. Photorealistic, cinematic.")


def infinitetalk_prompt(shot: dict, bible: dict) -> str:
    """What the shot shows; the mouth comes from the audio, so no dialogue words (quoted words get painted as text)."""
    shot = staged(shot)
    cast = characters_in(shot, bible)
    turns = []
    for character, _ in cast:
        name = character.get("name") or character["id"]
        if any(d.get("speaker") == character["id"] and (d.get("line") or "").strip()
               and not (d.get("voiceover") or shot.get("voiceover")) for d in shot.get("dialogue") or []):
            turns.append(name)
    if turns:
        mouth_direction = (f"The audible dialogue contains turns from {', '.join(turns)}. Each character speaks only "
                           "when their own voice is audible, moving their lips in sync with that turn. The other "
                           "character listens silently with lips closed. Never have both speak at once. ")
    elif cast:
        mouth_direction = "No character speaks; everyone keeps their lips closed. "
    else:
        mouth_direction = "No visible character speaks. "
    face = expression_text(shot, bible)
    prompt = (f"{shot.get('framing', '')} shot, camera: {shot.get('camera') or 'static'}. {shot.get('action', '')} "
              + (face + ". " if face else "") + mouth_direction + "Same place, same light, same faces and clothes as the first frame. "
              + ("Clear, committed facial acting that holds this expression, natural " if face else "Restrained, natural acting, natural ")
              + "blinking. Photorealistic, cinematic.")
    return _resolve_source_tokens(prompt, shot, bible)


