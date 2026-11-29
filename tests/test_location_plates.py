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
    assert prompt.startswith("An establishing photograph of an empty film location")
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


def test_outdoor_places_are_photographed_outside_and_no_label_invites_lettering():
    route = {"id": "countryside_walking_route", "name": "Countryside Walking Route",
             "description": "An outdoor pedestrian route through countryside.", "variants": {"day": ""}}
    prompt = prompts.location_plate_prompt(route, "day", BIBLE)
    assert "outdoors" in prompt and "not through a door" in prompt
    assert "walls, floor" not in prompt and "LOCATION REFERENCE" not in prompt and not any(
        w.isupper() and len(w) > 3 for w in prompt.split())                 # no shouted label to paint on a sign
    assert prompts.place_kind({"name": "Restaurant Entrance"}) == ""
    assert prompts.place_kind({"name": "Cocktail Lounge"}) == "indoor"


def test_letterbox_bars_are_trimmed_and_dark_scenes_are_kept(tmp_path):
    from PIL import Image, ImageDraw
    from studio import media
    boxed = Image.new("RGB", (400, 240), "black")
    ImageDraw.Draw(boxed).rectangle([0, 30, 399, 209], fill=(120, 100, 80))
    boxed.save(tmp_path / "boxed.png")
    assert media.trim_letterbox(str(tmp_path / "boxed.png"))
    out = Image.open(tmp_path / "boxed.png")
    assert out.size == (400, 240) and max(out.convert("L").getpixel((200, 2)), out.convert("L").getpixel((200, 237))) > 60
    night = Image.new("RGB", (400, 240), (8, 8, 10))
    ImageDraw.Draw(night).ellipse([180, 100, 220, 140], fill=(250, 220, 150))     # a lamp in a dark street
    night.save(tmp_path / "night.png")
    assert not media.trim_letterbox(str(tmp_path / "night.png"))


def test_long_openart_prompts_are_fitted_keeping_the_moment():
    bible = {**BIBLE, "locations": {"hall": {"id": "hall", "name": "Grand Hall", "variants": {"night": "Warm chandeliers."},
                                               "description": ("A spacious formal room with a high ceiling. " * 6).strip()}},
             "characters": {"maryam": {"id": "maryam", "name": "Maryam", "appearance": "fair skin, blonde hair " * 10,
                                       "outfits": {"default": "black dress"}}}}
    shot = {"id": "S05_SH01", "framing": "full", "location_id": "hall", "time_of_day": "night",
            "characters": [{"id": "maryam", "outfit": "default"}],
            "action": "Maryam spins once under the chandeliers and laughs. " + "She keeps dancing. " * 90}
    prompt = "Image 1 is @Maryam. Image 2 is the room; keep this location. " + prompts.image_prompt(shot, bible)
    assert len(prompt) > 2500
    fitted = prompts.fit_prompt(prompt, 2500, prompts.prompt_removables(shot, bible, True, True))
    assert len(fitted) <= 2500 and fitted.startswith("Image 1 is @Maryam") and "spins once" in fitted
    assert "blonde hair blonde" not in fitted                       # the photo carries identity; text went first
    short = "Image 1 is @Maryam. She smiles."
    assert prompts.fit_prompt(short, 2500, prompts.prompt_removables(shot, bible, True, True)) == short


def test_punch_in_frames_the_face_at_the_project_aspect():
    from studio import jobs, media
    box, scale = media.face_punch_box((1296, 2304), (987, 589, 150, 257), "close-up", 768, 1344)
    x0, y0, x1, y1 = box
    assert x0 <= 987 and x1 >= 987 + 150 and y0 <= 589 and y1 >= 589 + 257        # the whole face is in the crop
    assert abs((x1 - x0) / (y1 - y0) - 768 / 1344) < 0.01 and 1.5 < scale < 2.5
    assert media.face_punch_box((1296, 2304), (0, 0, 10, 10), "two-shot", 768, 1344) is None
    s = {"image": {"width": 1344, "height": 768}}
    assert jobs.frame_size(s, {}, {"style": {"aspect": "9:16"}}) == {"width": 768, "height": 1344}
    assert jobs.frame_size(s, {"image": {"width": 1, "height": 1}}, {"style": {"aspect": "9:16"}}) == s["image"]
