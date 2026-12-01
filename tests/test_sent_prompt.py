"""Each frame candidate records the exact model call (prompt, negative, model, seed) for the Frames tab."""
from studio import settings as settings_mod, workflows


def _s():
    return settings_mod.load()


def test_describe_zimage_records_prompt_model_and_seed():
    s = _s()
    wf = workflows.zimage_image(s, "a woman at a window", 1234, 832, 480, 4, "studio/x")
    d = workflows.describe(wf, "Z-Image")
    assert d["positive"] == "a woman at a window"
    assert d["negative"].startswith("(none: zeroed")
    assert d["models"] == [s["zimage"]["unet"]]
    assert d["settings"]["seed"] == 1234 and d["settings"]["batch"] == 4
    assert d["label"] == "Z-Image"


def test_describe_qwen2511_reads_empty_negative_and_reference_images():
    s = _s()
    wf = workflows.qwen2511_image(s, "draw her from image 1", 7, 832, 480, 2, ["ref_a.png", "ref_b.png"])
    d = workflows.describe(wf)
    assert d["positive"] == "draw her from image 1"
    assert d["negative"] == "(empty)"
    assert d["input_images"] == ["ref_a.png", "ref_b.png"]
    assert d["settings"]["cfg"] == float(s["qwen_2511"]["cfg"])


def test_describe_flux_lists_loras():
    s = _s()
    wf = workflows.flux_image(s, "p", 3, 832, 480, 1, [{"name": "h4k0n.safetensors", "strength": 0.8}])
    d = workflows.describe(wf)
    assert d["loras"] == [{"name": "h4k0n.safetensors", "strength": 0.8}]
    assert d["positive"] == "p"
