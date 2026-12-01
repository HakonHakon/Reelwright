"""Facial expressions a shot can force on each character, in frames and in takes.

Image and video models follow vague emotion words ("sad", "happy") weakly; they follow concrete facial anatomy
(brows, eyelids, mouth corners, tears) much better. Each expression here is written that way, at three strengths,
with the cues of its opposites for the negative prompt. A shot stores it per cast entry:
shot["characters"][i]["expression"] (a key below) and ["expression_strength"] (subtle | clear | intense).
"""
import re

STRENGTHS = ("subtle", "clear", "intense")

EXPRESSIONS = {
    "neutral": {"label": "Neutral", "face": "a calm, neutral face: relaxed brows, relaxed eyelids, lips closed and relaxed",
                "avoid": "smiling, grinning, frowning, crying"},
    "happy": {"label": "Happy", "face": "a happy face: a warm open smile showing teeth, cheeks lifted, crow's-feet "
              "creases at the eyes, eyes bright", "avoid": "frowning, sad face, tears, neutral expression"},
    "soft_smile": {"label": "Soft smile", "face": "a gentle closed-lip smile, mouth corners lifted, eyes soft and "
                   "slightly narrowed with warmth", "avoid": "frowning, sad face, open-mouth laugh"},
    "laughing": {"label": "Laughing", "face": "laughing out loud: mouth wide open in laughter, cheeks pushed up, eyes "
                 "squeezed into crescents, head tipped back slightly", "avoid": "sad face, frowning, closed mouth"},
    "sad": {"label": "Sad", "face": "a sad face: inner ends of the eyebrows raised and drawn together, heavy drooping "
            "eyelids, gaze lowered, corners of the mouth pulled down, chin slightly raised and tense",
            "avoid": "smiling, grinning, happy face, laughing"},
    "crying": {"label": "Crying", "face": "crying: tears running down the cheeks, eyes red and wet, brows pulled up "
               "and together, mouth corners pulled down, lips trembling, face crumpled",
               "avoid": "smiling, grinning, happy face, dry eyes"},
    "angry": {"label": "Angry", "face": "an angry face: eyebrows lowered and pulled together into a hard frown, "
              "glaring eyes, nostrils flared, jaw clenched, lips pressed tight", "avoid": "smiling, grinning, relaxed face"},
    "furious": {"label": "Furious / shouting", "face": "furious and shouting: brows slammed down, eyes wide and "
                "glaring, mouth open wide baring teeth, neck tense, veins standing out",
                "avoid": "smiling, calm face, relaxed face"},
    "surprised": {"label": "Surprised", "face": "a surprised face: eyebrows raised high, eyes wide open showing white "
                  "above the iris, mouth dropped open in an O", "avoid": "neutral face, bored face, squinting"},
    "shocked": {"label": "Shocked", "face": "shocked: eyes wide and staring, eyebrows shot up, jaw dropped, a hand "
                "half raised toward the mouth, face frozen", "avoid": "smiling, calm face, relaxed face"},
    "scared": {"label": "Scared", "face": "a frightened face: eyebrows raised and pulled together, eyes wide with "
               "tension, lips stretched back horizontally, shoulders hunched", "avoid": "smiling, relaxed face, calm face"},
    "worried": {"label": "Worried", "face": "a worried face: brows knitted and tilted up in the middle, eyes searching, "
                "lips pressed together, a tense jaw", "avoid": "smiling, carefree face, laughing"},
    "disgusted": {"label": "Disgusted", "face": "a disgusted face: nose wrinkled, upper lip raised on one side, brows "
                  "lowered, head pulled back slightly", "avoid": "smiling, happy face, neutral face"},
    "thoughtful": {"label": "Thoughtful", "face": "a thoughtful face: eyes looking slightly up and away, one brow a "
                   "little raised, lips pressed together, a hand near the chin", "avoid": "laughing, grinning, shouting"},
    "loving": {"label": "Loving / tender", "face": "a tender, loving face: soft relaxed eyes, a faint warm smile, brows "
               "relaxed, gaze lingering", "avoid": "frowning, angry face, cold stare"},
    "embarrassed": {"label": "Embarrassed", "face": "an embarrassed face: an awkward half smile, cheeks flushed, gaze "
                    "dropping away, shoulders drawn up", "avoid": "confident face, angry face"},
    "determined": {"label": "Determined", "face": "a determined face: brows slightly lowered and level, eyes focused and "
                   "steady, jaw set, lips firmly closed", "avoid": "smiling, crying, scared face"},
    "tired": {"label": "Tired", "face": "a tired face: heavy half-closed eyelids, dark circles, slack mouth, head "
              "slightly drooping", "avoid": "energetic face, wide eyes, big smile"},
    "confused": {"label": "Confused", "face": "a confused face: one eyebrow raised and the other lowered, eyes "
                 "squinting slightly, head tilted, mouth twisted to one side", "avoid": "confident face, big smile"},
    "smug": {"label": "Smug", "face": "a smug face: a one-sided smirk, eyelids lowered, chin raised slightly",
             "avoid": "sad face, scared face, crying"},
}

_INTENSITY = {"subtle": "slightly, in a restrained way: ", "clear": "", "intense": "very strongly and unmistakably: "}

# free text (blocking notes, planner emotion words) -> key
_WORDS = [
    ("crying", r"\b(cry|cries|crying|tears?|tearful|weep|sob)"),
    ("laughing", r"\b(laugh|laughs|laughing|giggl|cracks? up)"),
    ("furious", r"\b(furious|rage|enraged|livid|(?:shout|yell|scream)(?:s|ing)? at)"),
    ("angry", r"\b(angry|anger|annoyed|irritat|glare|scowl|mad\b)"),
    ("shocked", r"\b(shock|stunned|horrified|aghast)"),
    ("surprised", r"\b(surpris|astonish|amazed|startled|wide-eyed)"),
    ("scared", r"\b(scared|afraid|fear|frighten|terrif|panic)"),
    ("worried", r"\b(worr|anxious|nervous|uneasy|concern)"),
    ("disgusted", r"\b(disgust|revuls|grossed)"),
    ("sad", r"\b(sad|sorrow|grief|griev|heartbroken|melanchol|downcast|depress|hopeless|gloom)"),
    ("loving", r"\b(loving|tender|affection|adoring|in love|longing)"),
    ("embarrassed", r"\b(embarrass|sheepish|blush|awkward|shy)"),
    ("smug", r"\b(smug|smirk|cocky)"),
    ("determined", r"\b(determin|resolute|focused|steely|grim)"),
    ("tired", r"\b(tired|exhausted|weary|sleepy|drained)"),
    ("confused", r"\b(confus|puzzl|baffl|bewilder)"),
    ("thoughtful", r"\b(thoughtful|pensive|contemplat|ponder|wistful)"),
    ("happy", r"\b(happy|joy|delight|grin|beam|cheerful|thrilled|excited|elated)"),
    ("soft_smile", r"\b(smil|warm|amused|content|playful)"),
    ("neutral", r"\b(neutral|blank|calm|composed|serious|deadpan)"),
]


def resolve(text: str) -> str:
    """The expression key a free-text emotion ("tearful, quiet") points to, or "" when none fits."""
    t = (text or "").strip().lower()
    if t in EXPRESSIONS:
        return t
    return next((key for key, rx in _WORDS if re.search(rx, t)), "")


def for_cast(entry: dict, fallback_text: str = "") -> tuple[str, str]:
    """(key, strength) set on a shot's cast entry, else derived from free text; ("", "") when unknown."""
    key = entry.get("expression") if entry.get("expression") in EXPRESSIONS else resolve(fallback_text)
    strength = entry.get("expression_strength") if entry.get("expression_strength") in STRENGTHS else "clear"
    return (key, strength) if key else ("", "")


def describe(name: str, key: str, strength: str = "clear") -> str:
    e = EXPRESSIONS.get(key)
    if not e:
        return ""
    return f"{name}'s face {_INTENSITY.get(strength, '')}{e['face']}"


def avoid(key: str) -> str:
    return (EXPRESSIONS.get(key) or {}).get("avoid", "")


def forced(shot: dict) -> list[tuple[dict, str, str]]:
    """[(cast entry, key, strength)] for cast entries with an explicitly chosen expression."""
    return [(ch, ch["expression"], ch.get("expression_strength") if ch.get("expression_strength") in STRENGTHS else "clear")
            for ch in shot.get("characters") or [] if ch.get("expression") in EXPRESSIONS]


def options() -> list[dict]:
    return [{"id": k, "label": v["label"]} for k, v in EXPRESSIONS.items()]
