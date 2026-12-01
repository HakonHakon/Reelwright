"""Body motion: camera moves kept out of the action, chained segments get their own beats, Wan's motion pass and RIFE."""
import copy

from studio import prompts, settings, workflows


def test_camera_move_written_in_action_replaces_static_camera():
    sh = prompts.staged({"camera": "static", "action": "He walks alone through the empty street, head down. Slow dramatic tracking."})
    assert sh["camera"] == "Slow dramatic tracking"
    assert sh["action"] == "He walks alone through the empty street, head down."
    sh = prompts.staged({"camera": "static, eye level", "action": "He runs. Fast tracking camera, motion blur."})
    assert sh["camera"] == "eye level, Fast tracking camera, motion blur" and sh["action"] == "He runs."
    still = {"camera": "static", "action": "He sits rigid as the clock hands spin."}
    assert prompts.staged(still) is still
    moving = {"camera": "slow push-in", "action": "He walks. Slow tracking."}
    assert prompts.staged(moving) is moving        # a real camera move is never replaced


def test_timecodes_are_dropped():
    sh = prompts.staged({"camera": "00:00–00:16. Eye-level two-shot.", "action": "00:00–00:16. Maryam enters."})
    assert sh["camera"] == "Eye-level two-shot." and sh["action"] == "Maryam enters."


def test_wan_prompt_has_no_static_tracking_contradiction():
    b = {"style": {"look": "film"}, "locations": {}, "characters": {}}
    p = prompts.motion_prompt({"camera": "static", "action": "He walks away. Slow tracking."}, b, "wan")
    assert "Camera: Slow tracking" in p and "static" not in p


def test_chained_segments_play_the_beats_in_order():
    action = "She steps in. She taps twice. She spins. She bows."
    assert prompts.segment_action(action, 0, 2) == "She steps in. She taps twice."
    second = prompts.segment_action(action, 1, 2)
    assert second.endswith("She spins. She bows.") and "already under way" in second
    assert prompts.segment_action("She dances.", 0, 1) == "She dances."
    assert "She dances." in prompts.segment_action("She dances.", 2, 3)


def test_wan_motion_pass_without_speed_lora_then_lightning():
    s = copy.deepcopy(settings.DEFAULTS)
    wf = workflows.wan_i2v(s, "p", "a.png", 81, 7, [{"name": "x_high_noise.safetensors", "strength": 0.8}],
                           interp_model="rife_v4.26.safetensors")
    samplers = sorted((n for n in wf.values() if n["class_type"] == "KSamplerAdvanced"),
                      key=lambda n: n["inputs"]["start_at_step"])
    assert [(n["inputs"]["start_at_step"], n["inputs"]["end_at_step"]) for n in samplers] == [(0, 2), (2, 3), (3, 10000)]
    assert samplers[0]["inputs"]["cfg"] == s["wan"]["motion_cfg"] > 1 and samplers[1]["inputs"]["cfg"] == 1.0
    assert all(n["inputs"]["steps"] == 6 for n in samplers)
    # the motion pass model chain carries the character LoRA (scaled) but not the lightning LoRA
    lora = {k: n for k, n in wf.items() if n["class_type"] == "LoraLoaderModelOnly"}
    motion_model = wf[wf[samplers[0]["inputs"]["model"][0]]["inputs"]["model"][0]]
    assert motion_model["inputs"]["lora_name"] == "x_high_noise.safetensors"
    assert motion_model["inputs"]["strength_model"] == round(0.8 * s["wan"]["high_lora_scale"], 3)
    assert any(n["inputs"]["lora_name"] == s["wan"]["high_lightning"] for n in lora.values())
    assert wf["26"]["class_type"] == "FrameInterpolate" and wf["23"]["inputs"]["fps"] == 32.0
    assert workflows.wan_output_fps(s, "rife_v4.26.safetensors") == 32 and workflows.wan_output_fps(s, None) == 16


def test_wan_old_two_sampler_mode_still_works():
    s = copy.deepcopy(settings.DEFAULTS)
    s["wan"].update(steps=4, motion_steps=0, high_steps_end=2)
    wf = workflows.wan_i2v(s, "p", "a.png", 81, 7)
    samplers = [n for n in wf.values() if n["class_type"] == "KSamplerAdvanced"]
    assert len(samplers) == 2 and "26" not in wf and wf["23"]["inputs"]["fps"] == 16.0


def test_wan_prompt_names_people_without_repainting_their_clothes():
    b = {"style": {"look": "film"}, "locations": {}, "characters": {
        "m": {"id": "m", "name": "Maryam", "appearance": "blonde bun", "outfits": {"default": "white knit sweater"},
              "video_lora": {"name": "m_high_noise.safetensors", "trigger": "m4ry4m"}}}}
    p = prompts.motion_prompt({"characters": [{"id": "m", "position": "left"}], "action": "She dances."}, b, "wan")
    assert "m4ry4m, Maryam on the left of the frame" in p and "sweater" not in p and "blonde" not in p


def test_long_movement_shot_becomes_cuts_with_the_beats_in_order():
    from studio import planner
    dance = planner.new_shot(id="S01_SH03", scene_id="S01", order=0, duration_s=16.0, duration_locked=True,
                             camera="static", characters=[{"id": "m"}],
                             action="00:16–00:32. She steps in. She taps twice. She spins. She bows. Slow tracking.")
    talk = planner.new_shot(id="S01_SH04", scene_id="S01", order=1, duration_s=12.0, characters=[{"id": "m"}],
                            dialogue=[{"speaker": "m", "line": "Hi there"}])
    short = planner.new_shot(id="S01_SH05", scene_id="S01", order=2, duration_s=6.0, characters=[{"id": "m"}])
    out = planner.split_motion_shots([dance, talk, short])
    assert [s["id"] for s in out] == ["S01_SH03", "S01_SH03_2", "S01_SH03_3", "S01_SH04", "S01_SH05"]
    assert [s["order"] for s in out] == [0, 1, 2, 3, 4]
    pieces = out[:3]
    assert abs(sum(s["duration_s"] for s in pieces) - 16.0) < 0.05
    assert all(s["camera"] == "Slow tracking" and s["start_mode"] == "new" for s in pieces)
    assert " ".join(s["action"] for s in pieces) == "She steps in. She taps twice. She spins. She bows."
    assert pieces[1]["split_from"] == "S01_SH03" and pieces[1]["frame"]["candidates"] == []
