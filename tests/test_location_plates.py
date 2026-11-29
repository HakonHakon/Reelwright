"""Location plates are an empty set: no characters, story, editing or other places' light leak into the prompt."""
from studio import prompts

BIBLE = {
    "characters": {"maryam": {"id": "maryam", "name": "Maryam"}, "hakon": {"id": "hakon", "name": "Hakon Afzal"}},
    "locations": {},
    "style": {
        "look": ("Premium photorealistic romantic-action thriller; exact 30-second, 16-shot montage with supplied "
                 "boundaries preserved. Natural skin texture, elegant practical lighting, shallow depth of field, "
                 "85mm-style portraits and realistic movement. Preserve Hakon and Maryam's reference facial geometry. "
                 "Anonymous guests stay softly blurred."),
        "grade": ("Cool blue-gray apartment shadows transition to warm amber interiors and golden countryside daylight. "
                  "Refined contrast, natural skin tones, soft highlight roll-off, subtle film grain."),
    },
}
LOC = {"id": "entrance", "name": "Apartment Building Entrance",
       "description": ("A small communal entrance at the foot of the stairs, with a plain outer door opening onto the "
                       "street. The space gives the couple a brief moment of privacy before they step outside. "
                       "The precise floor material and lighting fixtures are unspecified."),
       "variants": {"dusk, between the apartment's daylight and dinner at night": ""}}


def test_plate_prompt_is_an_empty_place_with_hard_rules():
    prompt = prompts.location_plate_prompt(LOC, "dusk, between the apartment's daylight and dinner at night", BIBLE)
    assert prompt.startswith("This is a LOCATION REFERENCE PLATE")
    for leak in ("Maryam", "Hakon", "couple", "montage", "16-shot", "portrait", "guests", "skin", "dinner",
                 "countryside", "shallow depth", "unspecified", "floor material"):
        assert leak.lower() not in prompt.lower(), leak
    for kept in ("communal entrance", "plain outer door", "Time of day: dusk", "elegant practical lighting",
                 "Refined contrast", "film grain", "not a collage", "empty of people"):
        assert kept in prompt, kept


def test_canonical_time_takes_the_time_word_from_a_sentence():
    assert prompts.canonical_time("dusk, between the apartment's daylight and dinner at night") == "dusk"
    assert prompts.canonical_time("Interior daylight") == "interior daylight"
    assert prompts.canonical_time("") == ""


def test_shot_without_characters_keeps_the_leads_out():
    bible = {**BIBLE, "style": {"look": "Mythic short. Flowing white fabric, direct eye contact. Soft film grain.",
                                "grade": "Golden warmth"},
             "locations": {"lake": {"id": "lake", "name": "Lake", "description": "A still lake beneath cliffs.",
                                    "variants": {"dawn": ""}}}}
    shot = {"id": "S06_SH01", "framing": "wide", "characters": [], "location_id": "lake", "time_of_day": "dawn",
            "action": "The still lake reflects the sky."}
    prompt = prompts.image_prompt(shot, bible)
    assert "eye contact" not in prompt and "Soft film grain" in prompt and prompt.endswith(prompts.EMPTY_SHOT_RULE)
