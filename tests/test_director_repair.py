"""Regressions from the 'Lilith — Part I' autopilot run: wrong runtime, copied masters, silent narration."""
from studio import dialogue, jobs, planner, timeline

import shutil
import subprocess


def test_brief_total_runtime_wins_over_the_last_clip_length():
    story = ("LILITH — PART I\n\nFORMAT\nPhotorealistic cinematic mythological drama. Four consecutive vertical 9:16 "
             "clips with exact durations of 20.5, 25.1, 16.3 and 27.9 seconds. Total runtime: 89.8 seconds.\n")
    assert planner.brief_budget(story)["seconds"] == 89.8


def test_brief_list_of_clip_lengths_is_summed_without_a_total():
    story = "FORMAT\nA short film in three clips of 10, 12.5 and 7.5 seconds.\n"
    assert planner.brief_budget(story)["seconds"] == 30.0


def test_single_stated_length_still_works():
    assert planner.brief_budget("A 30-second, 16-shot montage.\n") == {"seconds": 30.0, "shots": 16}


def _shot(i, scene, framing, cast, camera="eye level, static", loc="meadow", tod="day"):
    return {"id": f"S{i}", "order": i, "scene_id": scene, "framing": framing, "camera": camera, "location_id": loc,
            "time_of_day": tod, "characters": [{"id": c} for c in cast], "frame": {}}


def test_reuse_needs_same_angle_and_cast():
    shots = [_shot(0, "A", "wide", ["adam", "lilith"]),
             _shot(1, "A", "full", ["adam", "lilith"], camera="Directly overhead, static"),
             _shot(2, "A", "wide", ["adam", "lilith"]),
             _shot(3, "A", "full", ["lilith"], camera="direct rear view, static")]
    planner.assign_continuity(shots)
    assert [s["start_mode"] for s in shots] == ["new", "new", "reuse", "new"]


def test_punch_in_needs_the_character_in_the_master():
    shots = [_shot(0, "B", "medium wide", ["lilith"]), _shot(1, "B", "close-up", ["adam"]),
             _shot(2, "B", "close-up", ["lilith"])]
    planner.assign_continuity(shots)
    assert shots[1]["start_mode"] == "new"
    assert shots[2]["start_mode"] == "punch_in"


def test_voiceover_owns_no_screen_time_under_a_budget():
    b = {"characters": {"narrator": {"id": "narrator", "name": "Narrator", "voice": {"wpm": 140}}}}
    sh = {"dialogue": [{"speaker": "narrator", "line": "Before Eve, there was Lilith. And Lilith dared to do what "
                                                     "no mortal was meant to do.", "voiceover": True}],
          "action_seconds": 2.6}
    assert planner.compute_duration(dict(sh), b, 10) > 7
    assert planner.compute_duration({**sh, "vo_over_cut": True}, b, 10) == 3.1


def test_face_that_never_resembles_its_character_is_flagged():
    b = {"characters": {"adam": {"id": "adam", "name": "Adam"}}}
    flags = jobs.likeness_missing({"adam": [0.203, 0.278, 0.258]}, b)
    assert flags and flags[0].startswith(jobs.IDENTITY_MISSING)
    assert jobs.likeness_missing({"adam": [0.6, 0.58, 0.61]}, b) == []
    assert jobs.likeness_missing({"adam": [None, None, None]}, b) == []


def test_narration_runs_across_cuts_without_overlapping():
    edit = {"fps": 24, "clips": [{"shot_id": "A", "frames": 48}, {"shot_id": "B", "frames": 24},
                                 {"shot_id": "C", "frames": 72}]}
    lines = [("A", "narrator", {"file": "a.wav", "duration": 4.0}),
             ("B", "narrator", {"file": "b.wav", "duration": 1.0})]
    clips, warnings = dialogue.plan_voiceover_placement(edit, 24, lines)
    assert clips[0]["start_frame"] == round(0.35 * 24)
    assert clips[1]["start_frame"] >= clips[0]["start_frame"] + clips[0]["frames"]
    assert all(not c["guide"] for c in clips) and not warnings


def test_with_voiceover_uses_recorded_takes_by_text(tmp_path, monkeypatch):
    wav = tmp_path / "n.wav"
    wav.write_bytes(b"x")
    monkeypatch.setattr(dialogue.store, "abs_media", lambda rel: str(tmp_path / rel))
    episode = {"shots": [{"id": "A", "order": 0, "dialogue": [{"speaker": "narrator", "line": "Hello.", "voiceover": True}]},
                         {"id": "B", "order": 1, "dialogue": [{"speaker": "adam", "line": "No."}]}],
               "dialogue_takes": {"k": {"file": "n.wav", "text": "Hello.", "duration": 1.0}}}
    bible = {"characters": {"narrator": {"id": "narrator", "name": "Narrator"}, "adam": {"id": "adam", "name": "Adam"}}}
    monkeypatch.setattr(dialogue.store, "resolve_character_id", lambda chars, name: name if name in chars else None)
    edit = {"fps": 24, "clips": [{"shot_id": "A", "frames": 48}, {"shot_id": "B", "frames": 24}],
            "audio": [{"id": "dlg_000_B", "lane": 0}]}
    out, missing, _ = dialogue.with_voiceover(episode, bible, edit)
    assert not missing
    assert [a["id"] for a in out["audio"]] == ["dlg_000_B", "vo_000_A"]
    assert out["audio"][1]["lane"] == 1


def test_shot_titles_follow_their_shot_on_a_rebuilt_cut():
    edit = {"clips": [{"shot_id": "A", "frames": 24}, {"shot_id": "T", "frames": 24}, {"shot_id": "C", "frames": 48}],
            "titles": [{"id": "mine", "text": "x"}]}
    out = timeline.apply_shot_titles({"shot_titles": [{"shot_id": "T", "text": "LILITH", "shots": 2}]}, edit)
    pinned = [t for t in out["titles"] if t["id"].startswith("shot_title_")]
    assert pinned[0]["start_frame"] == 24 and pinned[0]["frames"] == 72
    assert any(t["id"] == "mine" for t in out["titles"])


import pytest

from studio import movie_director, settings, store


@pytest.fixture
def film(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Lilith", production_type="movie")["id"]
    store.save_character(sid, store.new_character("Lilith", appearance="dark hair"), bump=False)
    store.save_character(sid, store.new_character("Adam", appearance="short dark hair"), bump=False)
    store.save_location(sid, store.new_location("Lake", variants={"dusk": ""}), bump=False)
    eid = store.create_episode(sid, "Part I")["id"]

    def build(ep):
        ep["story"] = "FORMAT\nTwo clips of 6 and 4 seconds. Total runtime: 10 seconds.\n"
        ep["scenes"] = [{"id": "S01", "seconds": 10, "shot_count": 3, "summary": "lake"}]
        cast = lambda *ids: [{"id": i, "position": "center", "outfit": "default"} for i in ids]
        ep["shots"] = [
            planner.new_shot(id="A", scene_id="S01", order=0, location_id="lake", time_of_day="dusk",
                             framing="medium wide", characters=cast("lilith")),
            planner.new_shot(id="B", scene_id="S01", order=1, location_id="lake", time_of_day="dusk",
                             framing="close-up", characters=cast("adam")),
            planner.new_shot(id="C", scene_id="S01", order=2, location_id="lake", time_of_day="dusk",
                             framing="medium wide", characters=cast("lilith"), action_seconds=3),
        ]
        ep["shots"][0].update(start_mode="new", duration_s=1.0)
        ep["shots"][1].update(start_mode="punch_in", duration_s=1.0)
        ep["shots"][2].update(start_mode="reuse", duration_s=4.0)
        for sh, secs in zip(ep["shots"], (1.0, 1.0, 4.0)):
            sh["frame"] = {"candidates": [{"file": f"{sh['id']}.png", "check": {"matches": True, "score": 9}}],
                           "selected": 0, "locked": True}
            sh["takes"] = {"items": [{"file": f"{sh['id']}.mp4", "seconds": secs, "flags": [],
                                      "likeness": {}}], "selected": 0, "locked": True}
        ep["gates"] = {"shots": True, "frames": True, "takes": True}
        ep["outputs"] = {"final": "old.mp4"}
        ep["movie_director"] = {"mode": "complete", "autopilot_enabled": True, "plan_revision": 3}
    store.update_episode(sid, eid, build)
    return sid, eid


def test_repair_refits_runtime_and_reopens_only_wrong_shots(film):
    sid, eid = film
    report = movie_director.repair_from_brief(sid, eid, {"shots": {"C": {"note": "no wings yet"}}}, 10.0)
    ep = store.get_episode(sid, eid)
    shots = {s["id"]: s for s in ep["shots"]}
    assert ep["plan_check"]["target_seconds"] == 10.0
    assert abs(report["runtime"] - 10.0) < 1.0
    assert "B" in report["reframe"] and shots["B"]["start_mode"] == "new"       # Adam is not in Lilith's master
    assert "A" not in report["reframe"]
    assert shots["B"]["frame"]["candidates"] == [] and shots["B"]["frame"]["candidates_archived"]
    assert "Director correction: no wings yet" in shots["C"]["image_prompt_extra"]
    assert set(report["retake"]) >= {"B", "C"}
    assert shots["C"]["takes"]["items_archived"][0]["file"] == "C.mp4"
    state = ep["movie_director"]
    assert state["mode"] == "run" and state["assembly_decision"] == "rebuild" and state["plan_revision"] == 4
    assert ep["outputs"].get("final") is None and ep["outputs"]["previous_final"] == "old.mp4"
    assert ep["gates"]["frames"] is False and ep["gates"]["takes"] is False


# ── Brief looks beat the photo ──

from studio import prompts


LILITH = {"id": "lilith", "name": "Lilith",
          "appearance": "The individual has light blonde hair styled in a loose updo with bangs framing the face. "
                        "The face is oval-shaped. The skin tone is fair.",
          "brief_look": "dark hair, center-parted and tied low", "outfits": {"default": "ivory gown"}}


def test_brief_look_replaces_the_photo_hair_in_prompts():
    text = prompts.appearance_text(LILITH, "ivory gown")
    assert "blonde" not in text and "dark hair, center-parted and tied low" in text and "oval-shaped" in text
    assert "override" in prompts.brief_override_text([LILITH]) and "dark hair" in prompts.brief_override_text([LILITH])


def test_sheet_prompt_changes_only_what_the_brief_states():
    view, prompt, _size = prompts.qwen_sheet_prompts(LILITH, 1)[0]
    assert "dark hair, center-parted and tied low" in prompt
    assert "identical face" in prompt and ", hair," not in prompt


def test_brief_looks_by_rule_reads_the_character_paragraph():
    story = ("CHARACTERS\n\nLilith wears a floor-length ivory one-shoulder linen gown. Her dark hair is center-parted "
             "and tied low until it comes loose during the transformation.\n\nAdam wears ivory linen.")
    looks = planner._looks_by_rule(story, {"lilith": LILITH, "adam": {"name": "Adam"}})
    assert "dark hair" in looks["lilith"] and "adam" not in looks


# ── Camera angle reaches the image model; frame doctor ──

def test_overhead_angle_is_in_the_image_prompt():
    sh = {"camera": "top-down overhead, static", "framing": "full"}
    assert "overhead" in prompts.angle_text(sh).lower()
    assert prompts.angle_text({"camera": "eye level, static"}) == ""


def _tone_track(path, pattern):
    """pattern: [(seconds, on)] → a wav with a 440 Hz tone where on."""
    parts = []
    for i, (secs, on) in enumerate(pattern):
        src = f"sine=frequency=440:duration={secs}" if on else f"anullsrc=r=16000:cl=mono:d={secs}"
        parts += ["-f", "lavfi", "-i", src]
    n = len(pattern)
    filt = "".join(f"[{i}:a]aresample=16000,aformat=channel_layouts=mono[a{i}];" for i in range(n)) + \
        "".join(f"[a{i}]" for i in range(n)) + f"concat=n={n}:v=0:a=1[out]"
    subprocess.run(["ffmpeg", "-y", "-v", "error", *parts, "-filter_complex", filt, "-map", "[out]", str(path)],
                   check=True)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_revoice_places_new_lines_where_the_old_voice_speaks(tmp_path, monkeypatch):
    take = tmp_path / "take.wav"
    _tone_track(take, [(0.5, False), (1.0, True), (0.6, False), (0.8, True), (0.6, False)])
    segs = dialogue.speech_segments("ffmpeg", str(take), 0, 3.5)
    assert len(segs) == 2 and abs(segs[0][0] - 0.5) < 0.1 and abs(segs[1][0] - 2.1) < 0.1
    new1, new2 = tmp_path / "n1.wav", tmp_path / "n2.wav"
    _tone_track(new1, [(1.1, True)])
    _tone_track(new2, [(0.8, True)])
    monkeypatch.setattr(dialogue.store, "abs_media", lambda rel: str(tmp_path / rel))
    monkeypatch.setattr(dialogue.store, "rel", lambda p: str(p).replace(str(tmp_path) + "/", ""))
    edit = {"fps": 24, "clips": [{"shot_id": "X", "frames": 24, "source": "other.wav", "source_in": 0},
                                 {"shot_id": "S", "frames": 84, "source": "take.wav", "source_in": 0}],
            "audio": [{"id": "dlg_000_S", "lane": 0}, {"id": "vo_000_X", "lane": 1}]}
    lines = [("S", "adam", {"file": "n1.wav", "duration": 1.1}, {}),
             ("S", "lilith", {"file": "n2.wav", "duration": 0.8}, {})]
    clips, mute, warnings = dialogue.plan_revoice(edit, 24, lines, "ffmpeg", str(tmp_path))
    assert mute == {"S"} and not warnings
    assert abs(clips[0]["start_frame"] - round((1.0 + 0.5) * 24)) <= 3        # shot S starts at 1 s
    assert abs(clips[1]["start_frame"] - round((1.0 + 2.1) * 24)) <= 3
    assert clips[0]["file"].endswith("_fit.wav")                              # 1.1 s squeezed onto a 1.0 s line
    out = dialogue.with_revoice(edit, clips, mute)
    assert [bool(c.get("muted")) for c in out["clips"]] == [False, True]
    assert {a["id"] for a in out["audio"]} == {"vo_000_X", clips[0]["id"], clips[1]["id"]}


def test_frame_doctor_uses_vision_to_observe_and_planner_to_reason(monkeypatch):
    calls = []

    def fake_chat(s, role, system, user, schema, **kw):
        calls.append(role)
        if role == "vision":
            return {"people": [{"hair": "dark", "clothing": "black dress", "body_position": "standing",
                                "facing": "lake", "extras": ""}], "camera_angle": "eye level", "light": "dusk",
                    "setting": "lake", "text_in_image": "none"}
        assert "black dress" in user and "ivory gown" in user
        return {"cause": "reference_image", "explanation": "x", "prompt_fix": "Lilith wears the ivory gown.",
                "remove_phrases": [], "new_start": False, "camera": "", "light": "", "action": ""}
    monkeypatch.setattr(jobs.llm, "chat", fake_chat)
    b = {"characters": {"lilith": LILITH}, "locations": {}, "style": {}}
    shot = {"id": "A", "camera": "eye level", "characters": [{"id": "lilith", "outfit": "default"}],
            "image_prompt_extra": "Director correction: Lilith wears the ivory gown"}
    d = jobs.diagnose_frame({}, "x.png", shot, b, {"source": "qwen_2511", "prompt": "p", "check": {"issues": ["dress"]}})
    assert calls == ["vision", "planner"] and d["prompt_fix"].startswith("Lilith wears")


def test_frame_review_picks_the_strongest_installed_model(monkeypatch):
    monkeypatch.setattr(jobs.llm, "installed", lambda host: ["qwen2.5vl:7b", "qwen3:14b", "qwen3.6:27b"])
    assert jobs.frame_review_model({"ollama_host": "h"}) == "ollama:qwen3.6:27b"
    assert jobs.frame_review_model({"ollama_host": "h", "frame_review_model": "claude"}) == "claude"
    monkeypatch.setattr(jobs.llm, "installed", lambda host: ["qwen2.5vl:7b"])
    assert jobs.frame_review_model({"ollama_host": "h"}) == ""


def test_identity_only_check_gets_a_composition_check_and_keeps_face_findings():
    ident = {"kind": "identity", "matches": True, "score": 10, "looks_at_camera": None, "critical": [],
             "identity_similarity": {"lilith": 0.6}}
    assert jobs.identity_only(ident) and jobs.best_candidate([{"check": ident}]) is None
    comp = jobs.merge_identity({"matches": True, "score": 8, "looks_at_camera": False, "issues": []}, ident)
    assert comp["kind"] == "composition" and comp["identity_similarity"] == {"lilith": 0.6}
    assert jobs.best_candidate([{"check": comp}]) == 0
    bad = jobs.merge_identity({"matches": True, "score": 8, "looks_at_camera": False, "issues": []},
                              {**ident, "critical": ["detector: Lilith appears 2 times"]})
    assert bad["matches"] is False


def test_repair_rechecks_frames_approved_on_a_face_check(film):
    sid, eid = film

    def mark(ep):
        ep["shots"][0]["frame"]["candidates"][0]["check"] = {"kind": "identity", "matches": True, "score": 10}
    store.update_episode(sid, eid, mark)
    report = movie_director.repair_from_brief(sid, eid, {}, 10.0)
    a = store.find_shot(store.get_episode(sid, eid), "A")
    assert "A" in report["recheck"] and "A" not in report["reframe"]
    assert a["frame"]["candidates"] and a["frame"]["locked"] is False and a["frame"]["selected"] is None


def test_unlabelled_face_checks_are_recognised():
    old = {"matches": True, "score": 10, "looks_at_camera": None, "camera_gaze_allowed": False,
           "issues": ["(minor) camera gaze not checked"]}
    assert jobs.identity_only(old)
    assert not jobs.identity_only({"matches": True, "looks_at_camera": False, "issues": []})


def test_glasses_survive_the_clothing_filter():
    adam = {"id": "adam", "name": "Adam", "appearance": "Short dark wavy hair. They are wearing round glasses with "
            "thin frames. They are wearing a light-colored draped garment."}
    text = prompts.appearance_text(adam, "An ivory one-shoulder draped linen garment. Barefoot.")
    assert "round glasses" in text and "light-colored draped garment" not in text


def test_wide_shots_lead_with_the_full_body_look_view(tmp_path, monkeypatch):
    for v in ("front", "full_body"):
        (tmp_path / f"{v}.png").write_bytes(b"x")
    monkeypatch.setattr(jobs.store, "abs_media", lambda rel: str(tmp_path / rel))
    c = {**LILITH, "sheet": [{"file": "front.png", "view": "front", "brief_look": LILITH["brief_look"], "likeness": 0.7},
                             {"file": "full_body.png", "view": "full_body", "brief_look": LILITH["brief_look"],
                              "likeness": 0.6}]}
    assert jobs.brief_look_refs(c, "wide")[0] == "full_body.png"
    assert jobs.brief_look_refs(c, "close-up")[0] == "front.png"


def test_repair_can_reset_piled_up_corrections(film):
    sid, eid = film
    store.update_episode(sid, eid, lambda ep: ep["shots"][0].update(
        image_prompt_extra="keep me\nDirector correction: (minor) camera gaze not checked\nFrame fix: old"))
    movie_director.repair_from_brief(sid, eid, {"shots": {"A": {"reset_notes": True, "note": "ivory gown"}}}, 10.0)
    extra = store.find_shot(store.get_episode(sid, eid), "A")["image_prompt_extra"]
    assert extra.splitlines() == ["keep me", "Director correction: ivory gown"]


def test_unconfirmed_check_findings_do_not_fail_a_frame(monkeypatch):
    answers = {"Lilith is wearing a dark dress": False, "Two Liliths are visible": True}
    monkeypatch.setattr(jobs.llm, "chat", lambda s, role, system, user, schema, **kw:
                        {"true": next(v for k, v in answers.items() if k in user), "evidence": ""})
    ok = jobs.confirm_issues({}, "x.png", {"matches": False, "score": 2, "looks_at_camera": False,
                                           "issues": ["Lilith is wearing a dark dress"]})
    assert ok["matches"] is True and ok["score"] >= 7 and ok["unconfirmed"]
    bad = jobs.confirm_issues({}, "x.png", {"matches": False, "score": 2, "issues": ["Lilith is wearing a dark dress",
                                                                                   "Two Liliths are visible"]})
    assert bad["matches"] is False and bad["issues"] == ["Two Liliths are visible"]


def test_repair_can_recheck_existing_candidates(film):
    sid, eid = film
    store.update_episode(sid, eid, lambda ep: ep["shots"][0]["frame"]["candidates"][0].update(
        check={"kind": "composition", "matches": False, "score": 2}))
    report = movie_director.repair_from_brief(sid, eid, {"shots": {"A": {"recheck": True}}}, 10.0)
    a = store.find_shot(store.get_episode(sid, eid), "A")
    assert "A" in report["recheck"] and "A" not in report["reframe"]
    assert a["frame"]["candidates"][0]["check"] is None and a["frame"]["locked"] is False


def test_approving_a_frame_takes_the_current_fingerprint(film):
    sid, eid = film
    from studio import app as app_module
    store.update_episode(sid, eid, lambda ep: ep["shots"][0].update(image_prompt_extra="edited after drawing"))
    store.update_episode(sid, eid, lambda ep: ep["shots"][0]["frame"].update(locked=False, bible_sig="old"))
    store.update_episode(sid, eid, lambda ep: ep.setdefault("gates", {}).update(shots=True, frames=False))
    app_module.shot_frame(sid, eid, "A", {"lock": True})
    ep = store.get_episode(sid, eid)
    a = store.find_shot(ep, "A")
    assert a["frame"]["bible_sig"] == store.bible_signature(store.bible(sid), a)
    assert (app_module._movie_frame_pending(sid, eid, ep) or {}).get("id") != "A"


def test_solid_frame_passes_the_best_candidate_rule():
    cand = {"check": {"kind": "composition", "matches": True, "score": 10, "looks_at_camera": False, "issues": []}}
    assert jobs.best_candidate([cand]) == 0


def test_replan_archives_the_plan_and_resets_the_director(film):
    sid, eid = film
    store.update_episode(sid, eid, lambda ep: ep.update(timeline={"clips": [1]}, director={"messages": [{"x": 1}]}))
    summary = movie_director.archive_for_replan(sid, eid, autopilot=True, elevenlabs_voices=True)
    ep = store.get_episode(sid, eid)
    assert summary["shots"] == 3 and ep["shots"] == [] and ep["scenes"] == []
    assert ep["archive"][-1]["shots"][0]["id"] == "A" and ep["archive"][-1]["timeline"] == {"clips": [1]}
    assert ep["outputs"] == {"previous_final": "old.mp4"} and ep["gates"]["shots"] is False
    md = ep["movie_director"]
    assert md["mode"] == "run" and md["autopilot_enabled"] and md["elevenlabs_voices"] and md["plan_revision"] == 1
    assert ep["assistant"]["status"] == "queued"


def test_movie_frames_must_look_like_the_photos(monkeypatch):
    b = {"characters": {"lilith": {**LILITH, "refs": ["p.png"]}}, "locations": {}, "style": {}}
    shot = {"characters": [{"id": "lilith"}]}
    monkeypatch.setattr(jobs, "_character_refs", lambda sh, bb: [(bb["characters"]["lilith"], "p.png")])
    ok = jobs.movie_likeness({"matches": True, "score": 8, "identity_similarity": {"lilith": 0.6}}, "x", shot, b)
    assert ok["matches"] is True
    bad = jobs.movie_likeness({"matches": True, "score": 8, "identity_similarity": {"lilith": 0.31}}, "x", shot, b)
    assert bad["matches"] is False and "reference photo" in bad["issues"][-1]
    monkeypatch.setattr(jobs, "_identity_check", lambda p, sh, bb: {"kind": "identity", "matches": True,
                        "identity_similarity": {"lilith": 0.2}, "critical": []})
    text_only = jobs.movie_likeness({"matches": True, "score": 9, "issues": []}, "x", shot, b)
    assert text_only["matches"] is False


def test_low_likeness_look_views_are_not_used_as_references(tmp_path, monkeypatch):
    for v in ("front", "profile"):
        (tmp_path / f"{v}.png").write_bytes(b"x")
    monkeypatch.setattr(jobs.store, "abs_media", lambda rel: str(tmp_path / rel))
    c = {**LILITH, "sheet": [{"file": "front.png", "view": "front", "brief_look": LILITH["brief_look"], "likeness": 0.75},
                             {"file": "profile.png", "view": "profile", "brief_look": LILITH["brief_look"],
                              "likeness": 0.46}]}
    assert jobs.brief_look_refs(c, "close-up") == ["front.png"]


def test_replan_keeps_the_current_character_references(film):
    sid, eid = film
    store.update_episode(sid, eid, lambda ep: ep.setdefault("assistant", {}).update(
        reference_files=["old_blonde.webp"], reference_roles={"old_blonde.webp": "character:Lilith"}))
    movie_director.archive_for_replan(sid, eid)
    a = store.get_episode(sid, eid)["assistant"]
    assert a["reference_files"] == [] and a["reference_files_archived"] == ["old_blonde.webp"]


def test_user_refs_that_show_the_look_win_over_the_look_sheet(tmp_path, monkeypatch):
    monkeypatch.setattr(jobs.os.path, "exists", lambda p: True)
    c = {"brief_look": "Dark hair, tied low.", "refs_show_brief_look": True,
         "refs": ["r/front.png", "r/full.png"], "ref_views": {"r/front.png": "front", "r/full.png": "full_body"},
         "sheet": [{"file": "s/front_003.png", "view": "front", "brief_look": "Dark hair, tied low.", "likeness": 0.9}]}
    assert jobs.brief_look_refs(c) == ["r/front.png", "r/full.png"]
    assert jobs.brief_look_refs(c, "wide") == ["r/full.png", "r/front.png"]


def test_two_shot_gives_each_person_their_largest_face(monkeypatch):
    lilith = {"id": "lilith", "name": "Lilith", "brief_look": "Dark hair.", "refs_show_brief_look": True,
              "refs": ["l/full.png", "l/front.png"], "ref_views": {"l/full.png": "full_body", "l/front.png": "front"}}
    adam = {"id": "adam", "name": "Adam", "refs": ["a/front.png"]}
    sizes = {"l/full.png": 40, "l/front.png": 400, "a/front.png": 380}
    monkeypatch.setattr(jobs.os.path, "exists", lambda p: True)
    monkeypatch.setattr(jobs, "_face_size", lambda r: sizes.get(r, 0))
    monkeypatch.setattr(jobs, "_framed_ref", lambda rel, framing: rel)
    monkeypatch.setattr(jobs.prompts, "characters_in", lambda sh, b: [(lilith, {}), (adam, {})])
    got = jobs._qwen2511_refs({"framing": "wide", "action": "They stand by the lake."}, {})
    assert [r for _, r in got] == ["l/front.png", "a/front.png"]


def test_doctor_excludes_places_the_review_saw_but_the_shot_lacks():
    shot = {"setting_override": "A pebbled bank beside a still lake with pale cliffs.",
            "action": "Lilith stands at the water's edge.", "characters": []}
    issues = ["The setting appears to be a beach with a palm tree and ocean in the background.",
              "Lilith is standing on a paved path."]
    ex = jobs.wrong_place_exclusions(shot, issues)
    assert {"no palm trees", "not a beach", "no ocean or sea", "no paving"} <= set(ex)
    rules = jobs.frame_diagnosis_rules(shot, {"source": "qwen_2511", "check": {"issues": issues}})
    assert "no palm trees" in rules["prompt_fix"]
    assert jobs.wrong_place_exclusions(shot, ["Lilith stands by the lake."]) == []


def test_doctor_keeps_places_the_location_has():
    bible = {"locations": {"shore": {"name": "Eden Beach", "description": "A sandy beach under palm trees."}}}
    shot = {"location_id": "shore", "action": "Lilith walks."}
    assert jobs.wrong_place_exclusions(shot, ["A beach with palm trees and sand."], bible) == []


def test_clear_frames_keeps_plan_and_undoes_doctor(film):
    sid, eid = film
    def setup(ep):
        sh = ep["shots"][0]
        sh["action_history"] = ["Lilith stands at the lake."]
        sh["action"] = "Rewritten by the doctor."
        sh["setting_override"] = "Pebbled lakeshore."
        sh["image_prompt_extra"] = "Keep this.\nFrame fix: Adam on the left."
        sh["frame_diagnoses"] = [{"cause": "prompt_conflict"}]
        sh["frame_source"] = "qwen_2511"
        sh["frame"] = {"candidates": [{"file": "c1.png"}], "selected": 0, "locked": True}
    store.update_episode(sid, eid, setup)
    before = store.get_episode(sid, eid)["shots"]
    n_shots, n_cands = len(before), sum(len((x.get("frame") or {}).get("candidates") or []) for x in before)
    rep = movie_director.clear_frames(sid, eid)
    ep = store.get_episode(sid, eid)
    sh = ep["shots"][0]
    assert len(ep["shots"]) == n_shots and rep["archived_candidates"] == n_cands
    assert sh["action"] == "Lilith stands at the lake." and "setting_override" not in sh
    assert sh["image_prompt_extra"] == "Keep this." and sh["frame_source"] == ""
    assert sh["frame"]["candidates"] == [] and sh["frame"]["candidates_archived"][-1] == {"file": "c1.png"}
    assert sh["frame"]["locked"] is False and ep["movie_director"]["paused"] is True


def test_apart_staging_drops_face_each_other_rule():
    apart = {"characters": [{"id": "a"}, {"id": "b"}], "framing": "wide",
             "action": "Lilith looks at the lake; Adam stands several paces behind her."}
    together = {"characters": [{"id": "a"}, {"id": "b"}], "framing": "wide", "action": "They embrace."}
    assert "they are apart" in prompts.still_performance_instruction(apart)
    assert "oriented toward the interaction" not in prompts.still_performance_instruction(apart)
    assert "oriented toward the interaction" in prompts.still_performance_instruction(together)


def test_wide_two_shot_drawn_medium_goes_to_composition_first():
    shot = {"framing": "wide", "characters": [{"id": "a"}, {"id": "b"}], "action": "They stand by the lake."}
    cand = {"source": "qwen_2511", "check": {"issues": ["Camera angle is not wide; it is a medium shot."]}}
    assert jobs.frame_diagnosis_rules(shot, cand)["frame_source"] == "qwen_refs"


def test_face_detail_assigns_faces_by_position_and_crops_inside():
    from studio import face_detail
    faces = [{"box": [600, 100, 40, 40]}, {"box": [100, 120, 30, 30]}, {"box": [300, 500, 8, 8]}]
    people = [{"id": "lilith", "position": "right"}, {"id": "adam", "position": "left"}]
    pairs = face_detail.assign(faces, people)
    assert {(f["box"][0], p["id"]) for f, p in pairs} == {(100, "adam"), (600, "lilith")}
    solo = face_detail.assign(faces, [{"id": "lilith", "position": ""}])
    assert solo[0][0]["box"][0] == 600
    left, top, right, bottom = face_detail.crop_box([5, 5, 40, 40], 768, 1344)
    assert left == 0 and top == 0 and right - left == bottom - top == 96
    assert face_detail.crop_box([740, 1300, 40, 40], 768, 1344)[2] == 768


def test_face_detail_mask_fades_out_before_crop_edge():
    from studio import face_detail
    m = face_detail.blend_mask(200, [60, 60, 80, 80], (0, 0, 200, 200))
    assert m.getpixel((100, 100)) > 200
    assert max(m.getpixel((x, 0)) for x in range(200)) == 0 and max(m.getpixel((0, y)) for y in range(200)) == 0


def test_frame_doctor_only_adds_a_prompt_note_never_rewrites_the_plan():
    shot = {"action": "Lilith stands at the lake.", "camera": "static", "light": "blue dusk", "start_mode": "punch_in",
            "frame_from": "S01_SH01", "frame_source": "", "image_prompt_extra": "Keep.\nFrame fix: old"}
    changed = jobs.apply_frame_diagnosis(shot, {"cause": "prompt_conflict", "prompt_fix": "Lilith faces the water.",
        "action": "rewritten", "camera": "overhead", "light": "noon", "setting": "beach", "frame_source": "qwen_refs",
        "solid_frame": True, "new_start": True, "remove_phrases": ["at the lake"]})
    assert changed == ["prompt"]
    assert shot["image_prompt_extra"] == "Keep.\nFrame fix: Lilith faces the water."
    assert (shot["action"], shot["camera"], shot["light"], shot["start_mode"], shot["frame_from"], shot["frame_source"]) \
        == ("Lilith stands at the lake.", "static", "blue dusk", "punch_in", "S01_SH01", "")
    assert "setting_override" not in shot and "solid_frame" not in shot


def test_locked_frame_stays_approved_even_when_stale(film):
    sid, eid = film
    def setup(ep):
        sh = ep["shots"][0]
        sh["frame"] = {"candidates": [{"file": "c1.png", "check": {"matches": False}}], "selected": 0,
                       "locked": True, "bible_sig": "outdated"}
    store.update_episode(sid, eid, setup)
    state = movie_director.refresh(sid, eid)
    first = store.get_episode(sid, eid)["shots"][0]["id"]
    assert state["shots"][first]["frame"] == "approved"


def test_invalidate_keeps_frames_for_take_only_changes():
    ep = {"shots": [{"id": "A", "frame": {"locked": True}, "takes": {"locked": True}},
                    {"id": "B", "frame": {"locked": True}, "takes": {"locked": True}}], "movie_director": {}}
    movie_director.invalidate_plan(ep, ["A", "B"], ["B"])
    a, b = ep["shots"]
    assert a["frame"]["locked"] is True and a["takes"]["locked"] is False
    assert b["frame"]["locked"] is False and b["takes"]["locked"] is False


def test_drop_auto_notes_keeps_user_notes():
    shot = {"image_prompt_extra": "User note\nFrame fix: over the shoulder\nDirector correction: x",
            "motion_prompt_extra": "Director correction: y\nSlow", "frame_diagnoses": [{"cause": "c"}]}
    movie_director.drop_auto_notes(shot)
    assert shot["image_prompt_extra"] == "User note" and shot["motion_prompt_extra"] == "Slow"
    assert "frame_diagnoses" not in shot

