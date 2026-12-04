"""Shot-writing rules: timed beats, one or two actions per shot, a planned end frame, and prompts checked before money
is spent. Cases taken from A Knowing Smile S01_SH01 (2026-12-03), which took seven paid takes to get right."""
from studio import planner, shot_craft as sc

SMILE = ("At the opening instant in @living_room, @woman_in_robe stands barefoot in the left foreground, back toward "
         "the camera, holding the vacuum wand in her right hand with its head on the rug. @man_in_pajamas reclines "
         "behind her on the beige sectional, holding his phone. She first vacuums the rug, then stops, turns toward "
         "him and opens her cream robe so he can see inside while her body conceals the reveal from the camera. He "
         "reacts with fright, jumps to his feet, puts his phone down and takes the vacuum wand from her. He leans "
         "forward and eagerly vacuums around the coffee table while she watches. Finally, she turns three-quarter "
         "frontal toward the camera and holds her robe edges apart, revealing a black nightdress and a sheathed knife. "
         "She gives the viewer a knowing smile as he continues cleaning. Neither character speaks or sings.")


def test_actions_become_timed_beats_after_the_opening_state():
    opening, beats, rules = sc.opening_and_beats(SMILE)
    assert len(opening) == 2 and opening[0].startswith("At the opening instant")
    assert beats[0] == "She first vacuums the rug." and beats[1].startswith("She stops, turns toward him")
    assert rules == ["Neither character speaks or sings."]
    timed = sc.timed_action(SMILE, 15).splitlines()
    assert timed[0].startswith("Start: At the opening instant")
    stamps = [line.split(" s:")[0] for line in timed[1:-1]]
    assert stamps[0].startswith("0–") and stamps[-1].endswith("–15")
    starts = [float(x.split("–")[0]) for x in stamps]
    ends = [float(x.split("–")[1]) for x in stamps]
    assert starts == sorted(starts) and all(e - s >= 1.0 for s, e in zip(starts, ends))   # each beat gets time
    assert sc.timed_action("She waves.", 5) == "She waves."                               # one beat: untouched


def test_a_hand_over_and_many_actions_split_the_shot():
    shot = {"id": "S01_SH01", "action": SMILE, "duration_s": 15.1, "characters": [{"id": "a"}],
            "frame": {"candidates": [], "selected": None, "locked": False},
            "takes": {"items": [], "selected": None, "locked": False}, "first_frame": {"subjects": []},
            "motion_prompt_override": "old", "end_frame": "x.png"}
    assert sc.has_handoff(SMILE) and sc.needs_split(shot)
    pieces = planner.split_shot_by_beats(shot)
    assert [p["id"] for p in pieces][:2] == ["S01_SH01", "S01_SH01_2"] and 2 <= len(pieces) <= 4
    assert pieces[0]["action"].startswith("At the opening instant") and "first_frame" in pieces[0]
    assert "first_frame" not in pieces[1] and all("motion_prompt_override" not in p for p in pieces)
    assert any("takes the vacuum wand from her" in p["action"] for p in pieces)
    assert abs(sum(p["duration_s"] for p in pieces) - 15.1) < 1.0
    assert not sc.needs_split({**shot, "long_take": True}) and not sc.needs_split({**shot, "duration_s": 4})


def test_a_face_first_seen_at_the_end_needs_an_end_frame():
    assert sc.needs_end_frame({"action": SMILE})
    assert sc.final_moment({"action": SMILE}).startswith("She gives the viewer a knowing smile")
    assert not sc.needs_end_frame({"action": "She faces the camera and smiles."})
    assert not sc.needs_end_frame({"action": "He walks away with his back to the camera."})


def test_lint_fixes_what_it_can_and_reports_the_rest():
    bible = {"characters": {"w": {"name": "W", "refs": ["chars/w/Grounded_3D_Woman_in_Left_Profile.png"]}},
             "style": {}}
    shot = {"time_of_day": "afternoon", "characters": [{"id": "w"}], "action": SMILE, "duration_s": 15}
    prompt = ("@w (The individual appears to be an adult, likely in their 20s or 30s. Brown hair). Stylized 3D comedy "
              "with expressive cartoon faces. Soft afternoon window light and warm practical fairy-light glow.")
    kinds = {i["kind"]: i["fixed"] for i in sc.lint(prompt, shot, bible)}
    assert kinds == {"caption": True, "light": True, "style": True, "beats": False, "handoff": False}
    fixed = sc.fix(prompt, shot, bible)
    assert "individual appears" not in fixed and "fairy" not in fixed and "cartoon faces" not in fixed
    assert "Brown hair" in fixed and fixed.endswith("Soft afternoon window light.")
    assert sc.fix("A quiet room at night.", {"time_of_day": "night"}, {"characters": {}, "style": {}}) == \
        "A quiet room at night."                                                             # night shot: kept


def test_the_director_can_split_a_shot(tmp_path, monkeypatch):
    from studio import director, settings, store
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Home")["id"]
    store.save_character(sid, store.new_character("Woman"), bump=False)
    eid = store.create_episode(sid, "One")["id"]
    store.update_episode(sid, eid, lambda ep: ep.update(shots=[
        planner.new_shot(id="S01_SH01", scene_id="S01", order=0, duration_s=15.1, action=SMILE,
                         characters=[{"id": "woman", "outfit": "default"}]),
        planner.new_shot(id="S01_SH02", scene_id="S01", order=1, action="She smiles.",
                         characters=[{"id": "woman", "outfit": "default"}])]))
    action = {"type": "split_shot", "target": "S01_SH01", "field": "", "value": "", "reason": "hand-over"}
    assert director.check(sid, eid, action).startswith("Split S01_SH01 into")
    monkeypatch.setattr(director.llm, "chat", lambda *a, **k: {"in_scope": True, "reply": "ok", "actions": [action]})
    turn = director.chat({}, sid, eid, "split the first shot")
    director.apply(sid, eid, turn["actions"][0]["id"])
    ids = [sh["id"] for sh in store.get_episode(sid, eid)["shots"]]
    assert ids[0] == "S01_SH01" and ids[1] == "S01_SH01_2" and ids[-1] == "S01_SH02"
    import pytest
    with pytest.raises(director.Invalid):
        director.check(sid, eid, {**action, "target": "S01_SH02"})          # one action: nothing to split


def test_a_reference_beat_sheet_becomes_a_timed_prompt():
    from studio import video_brief
    sheet = {"duration": 10.0, "camera": "static medium-wide", "props": "one vacuum", "opening": "She stands.",
             "beats": [{"start": 0, "end": 4, "action": "She vacuums."}, {"start": 4, "end": 10, "action": "He takes over."}]}
    text = video_brief.beats_prompt(sheet, 15)
    assert "One continuous 15-second shot" in text and "no object is ever duplicated" in text
    assert "0–6 s: She vacuums." in text and "6–15 s: He takes over." in text


def test_character_who_walks_in_is_not_in_the_first_frame():
    names = {"hakon": "Hakon", "maryam": "Maryam"}
    shot = {"characters": [{"id": "hakon"}, {"id": "maryam"}], "duration_s": 8,
            "action": "Maryam stands alone in the kitchen holding her mug, visibly shocked; Hakon is off-screen beyond "
                      "the entrance for the first second. After one second, Hakon enters through the doorway and "
                      "walks toward Maryam.",
            "image_prompt_extra": "Maryam alone. The doorway is empty. Hakon is entirely off-screen; no part of his "
                                  "body is visible. He appears only in the video."}
    assert sc.entering(shot, names) == {"hakon": 1.0}
    opening = sc.opening_shot(shot, names)
    assert [c["id"] for c in opening["characters"]] == ["maryam"]
    assert "Hakon" not in opening["action"] and "his" not in opening["image_prompt_extra"]
    assert "doorway is empty" in opening["image_prompt_extra"]
    timed = sc.entrance_action(shot, names, 8)
    assert timed.startswith("0–1 s: Maryam") and "1–8 s: Hakon enters through the doorway" in timed
    # explicit entry time on the cast entry; nobody entering leaves the shot untouched
    assert sc.entering({"characters": [{"id": "hakon", "enters_at": 2.5}]}, names) == {"hakon": 2.5}
    plain = {"characters": [{"id": "hakon"}], "action": "Hakon walks to the window."}
    assert sc.opening_shot(plain, names) is plain


def test_shot_someone_walks_into_gets_an_end_frame():
    names = {"hakon": "Hakon", "maryam": "Maryam"}
    shot = {"characters": [{"id": "hakon"}, {"id": "maryam"}],
            "action": "Maryam waits; Hakon is off-screen. After one second, Hakon enters and walks toward Maryam."}
    assert sc.needs_end_frame(shot, names)
    assert not sc.needs_end_frame({"characters": [{"id": "maryam"}], "action": "Maryam waits."}, names)


def test_what_follows_an_entrance_stays_after_it():
    names = {"hakon": "Hakon", "maryam": "Maryam"}
    shot = {"characters": [{"id": "hakon"}, {"id": "maryam"}],
            "action": "Maryam stands holding her mug; Hakon is off-screen beyond the doorway. After one second, Hakon "
                      "enters behind Maryam. Maryam, with her back to him, freezes and looks shocked."}
    timed = sc.entrance_action(shot, names, 8)
    assert "shocked" not in timed.split("\n")[0] and "shocked" in timed.split("\n")[1]
    assert "shocked" not in sc.opening_shot(shot, names)["action"]


def test_entry_time_zero_means_there_from_the_start():
    names = {"man": "Man", "woman": "Woman"}
    shot = {"characters": [{"id": "man", "enters_at": 0.0}, {"id": "woman", "enters_at": 0.1}],
            "action": "The woman fits the duct over the man's face."}
    assert sc.entering(shot, names) == {}
    assert sc.opening_shot(shot, names) is shot


def test_shot_text_does_not_describe_faces():
    text = ("She lowers her hand past his temple to reveal the strap above his hoop earring. He shifts his visible "
            "blue eye toward her, his tattooed forearm beside his charcoal T-shirt, the strap beside his swept hair.")
    assert sc.look_words(text) == ["blue eye", "hoop earring", "swept hair", "tattooed forearm"]
    clean = sc.strip_looks(text, bald=True)
    assert sc.look_words(clean) == []
    assert "charcoal T-shirt" in clean and "beside his head" in clean and "above his ear" in clean
