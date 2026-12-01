"""Frame prompts for Director-planned shots (measured on Five More Minutes, 2026-12-01): one-person shots drew the
offscreen partner, spoken lines were drawn as captions, close-ups came out medium-wide, and two scenes at the same
location time lost their different light."""
from studio import planner, prompts


def _bible():
    man = {"id": "man", "name": "Man", "appearance": "The individual has a bald head, wears glasses, and has a light "
           "beard. They are dressed in a ribbed, zip-up sweater. The background is a neutral, solid gray.",
           "outfits": {"default": "Ribbed zip-up sweater with matching pants"}, "default_outfit": "default"}
    woman = {"id": "woman", "name": "Woman", "appearance": "The person has wavy blonde hair in a messy bun. They are "
             "wearing a floor-length knit dress. The dress has long sleeves. The background is a neutral color.",
             "outfits": {"default": "Off-shoulder white knit sweater"}, "default_outfit": "default"}
    loc = {"id": "penthouse", "name": "Penthouse", "description": "A modern penthouse.", "variants": {"dusk": ""}}
    return {"characters": {"man": man, "woman": woman}, "locations": {"penthouse": loc},
            "style": {"look": "Cinematic realism.", "grade": "Warm highlights."}}


def _shot(**kw):
    sh = planner.new_shot(id="S01_SH02", location_id="penthouse", time_of_day="dusk", framing="close-up",
                          characters=[{"id": "woman", "position": "left", "outfit": "default"}])
    sh.update(kw)
    return sh


def test_absent_partner_becomes_a_direction():
    sh = _shot(action="At @penthouse, @woman softly says, “I was wrong.” Performance and eyelines: Woman faces "
                      "Torso angled right toward the Man and looks at The Man's eyes offscreen right.")
    text = prompts.still_action(sh, _bible())
    assert "Man" not in text.replace("Woman", "")
    assert "a point just off frame right" in text
    assert "I was wrong" not in text and "says. Performance" in text


def test_present_partner_is_kept():
    sh = _shot(framing="two-shot", characters=[{"id": "woman", "position": "left"}, {"id": "man", "position": "right"}],
               action="@woman rests her palms on @man's chest and looks at the Man's eyes.")
    assert "the Man's eyes" in prompts.still_action(sh, _bible())


def test_solo_prompt_says_nobody_else_and_no_captions():
    sh = _shot(action="@woman looks toward the man off-frame.", dialogue=[{"speaker": "woman", "line": "I was wrong."}])
    p = prompts.image_prompt(sh, _bible())
    assert "Exactly one person in the picture" in p
    assert "speech bubbles" in p
    assert "the man" not in p.lower().replace("woman", "")
    assert p.count("feet are outside the frame") == 2 and p.count("Exactly one person") == 2   # both repeated last
    assert p.rstrip(".").endswith("in the foreground or background")


def test_scene_light_reaches_the_frame():
    scene = {"location_id": "penthouse", "time_of_day": "Dusk, golden-hour romantic fantasy"}
    b = _bible()
    assert planner.scene_light(b, scene) == "Dusk, golden-hour romantic fantasy"
    assert planner.scene_light(b, {"location_id": "penthouse", "time_of_day": "dusk"}) == ""
    p = prompts.image_prompt(_shot(light="Dusk, golden-hour romantic fantasy", action="@woman stands still."), b)
    assert "Light: Dusk, golden-hour romantic fantasy" in p


def test_photo_caption_clothes_and_background_dropped():
    text = prompts.appearance_text(_bible()["characters"]["woman"], "Off-shoulder white knit sweater")
    assert text == "The person has wavy blonde hair in a messy bun"
    man = prompts.appearance_text(_bible()["characters"]["man"], "Ribbed zip-up sweater with matching pants")
    assert "wears glasses" in man and "background" not in man and "dressed" not in man


def test_close_up_drops_lower_body_pose():
    sh = _shot(action="@woman holds still. Performance and eyelines: Woman: Stands with hands open against her "
                      "thighs.; Woman faces right and looks at a point just off frame right.")
    text = prompts.still_action(sh, _bible())
    assert "thighs" not in text and "looks at a point just off frame right" in text


def test_state_change_is_drawn_at_its_start():
    sh = _shot(framing="medium", characters=[{"id": "man", "position": "left"}],
               action="@man jolts from sleep on the sofa, pushes himself upright and turns toward the kitchen.")
    assert "very start of the moment" in prompts.still_performance_instruction(sh)


def test_state_change_still_keeps_only_the_opening_pose():
    sh = _shot(framing="medium", characters=[{"id": "man", "position": "left"}],
               action="At @penthouse, @man jolts from sleep, pushes himself upright and turns toward the kitchen. "
                      "Performance and eyelines: Man: Reclined on the sofa, eyes closed.")
    text = prompts.still_action(sh, _bible())
    assert "kitchen" not in text and "Reclined on the sofa, eyes closed" in text and text.startswith("At @penthouse")
