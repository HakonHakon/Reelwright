"""Forced facial expressions reach frame prompts, video prompts and the negative prompt."""
from studio import expressions, prompts, workflows, settings

B = {"style": {"look": "film"}, "locations": {}, "characters": {
    "m": {"id": "m", "name": "Maryam", "appearance": "blonde", "outfits": {"default": "top"}}}}


def test_free_text_resolves_to_concrete_faces():
    assert expressions.resolve("tearful, quiet") == "crying"
    assert expressions.resolve("heavy, low") == ""
    assert expressions.resolve("thrilled, shouting with joy") == "happy"
    d = expressions.describe("Maryam", "sad", "intense")
    assert d.startswith("Maryam's face very strongly") and "corners of the mouth pulled down" in d


def test_forced_expression_in_wan_prompt_negative_and_lipsync_prompt():
    sh = {"characters": [{"id": "m", "expression": "sad", "expression_strength": "intense"}], "action": "She walks."}
    p = prompts.motion_prompt(sh, B, "wan")
    assert "Maryam's face very strongly" in p and "The expression holds through the whole shot" in p
    neg = prompts.expression_negative(sh)
    assert "smiling" in neg
    wf = workflows.wan_i2v(settings.load(), p, "a.png", 81, 1, negative_extra=neg)
    assert "smiling" in wf["9"]["inputs"]["text"]
    assert "Maryam's face" in prompts.infinitetalk_prompt(sh, B)
    assert prompts.expression_negative({"characters": [{"id": "m"}]}) == ""
