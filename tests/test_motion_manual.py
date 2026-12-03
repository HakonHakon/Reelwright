"""Motion written by hand: the preview shows what the render sends, and the Director's notes stay out."""
from fastapi.testclient import TestClient

from studio import app as app_mod, planner, prompts, settings, store
from studio.app import app


def setup(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Eden")["id"]
    store.save_character(sid, store.new_character("Adam"), bump=False)
    store.save_location(sid, store.new_location("Garden", variants={"day": ""}), bump=False)
    eid = store.create_episode(sid, "One")["id"]
    store.update_episode(sid, eid, lambda ep: ep.update(shots=[planner.new_shot(
        id="S01_SH01", scene_id="S01", location_id="garden", time_of_day="day", engine="wan", duration_s=4,
        action="Adam turns his head.", characters=[{"id": "adam", "outfit": "default"}],
        motion_prompt_extra="Director correction: identity drift: Adam 0.39 at the start, 0.17 later\n"
                            "Director correction: ends far from the first frame (drift)")]))
    return sid, eid


def test_check_findings_never_reach_the_video_prompt():
    shot = {"motion_prompt_extra": "Director correction: identity drift: Adam 0.39 at the start, 0.17 later; "
                                   "ends far from the first frame (drift)\nslow push in\n"
                                   "Director correction: keep his eyes on her"}
    assert prompts.motion_notes(shot) == "slow push in\nDirector correction: keep his eyes on her"


def test_a_hand_edit_is_the_users_and_the_preview_follows_it(tmp_path, monkeypatch):
    sid, eid = setup(tmp_path, monkeypatch)
    client = TestClient(app, client=("127.0.0.1", 43210))
    shots = client.get(f"/api/s/{sid}/e/{eid}").json()["shots"]
    assert "identity drift" not in shots[0]["_motion_prompt"]
    edited = {**shots[0], "action": "Adam sits up slowly."}
    preview = client.post(f"/api/s/{sid}/e/{eid}/shots/preview", json=edited).json()["motion_prompt"]
    assert "Adam sits up slowly" in preview                       # before saving
    saved = client.put(f"/api/s/{sid}/e/{eid}/shots", json=[edited]).json()["shots"][0]
    assert saved["motion_manual"] and "Director correction" not in saved["motion_prompt_extra"]
    app_mod._movie_note_retry(sid, eid, "take", "S01_SH01", "motion_prompt_extra", "identity drift: Adam")
    assert store.find_shot(store.get_episode(sid, eid), "S01_SH01")["motion_prompt_extra"] == ""


def test_a_chained_wan_shot_previews_each_segment(tmp_path, monkeypatch):
    sid, eid = setup(tmp_path, monkeypatch)
    s = settings.load()
    shot = {**store.get_episode(sid, eid)["shots"][0], "duration_s": 9,
            "action": "Adam stands. He walks to the tree. He touches the bark. He smiles."}
    assert prompts.wan_segment_count(shot, s) == 2
    preview = app_mod._motion_preview(shot, store.bible(sid), s, "wan")
    assert preview.startswith("Segment 1/2: ") and "\n\nSegment 2/2: " in preview
    assert app_mod._motion_preview({**shot, "duration_s": 4}, store.bible(sid), s, "wan").startswith("Segment") is False


def test_a_take_records_the_move_that_drove_it(monkeypatch):
    from studio import jobs, motion_library
    monkeypatch.setattr(motion_library, "get", lambda i: {"id": i, "file": "x.mp4"} if i in ("point", "talk_calm") else None)
    assert jobs.motion_used({"motion_preset": "point"}) == "preset:point"
    assert jobs.motion_used({"motion_preset": "gone"}) == ""
    assert jobs.motion_used({"reference": {"start_s": 1.5}}) == "source"


def test_a_take_request_changes_only_that_take(tmp_path, monkeypatch):
    """'Tell the Director' on one take: only that shot's fields change, its frame stays, nothing else is started."""
    from studio import director, movie_director
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Eden")["id"]
    store.save_series(sid, {**store.get_series(sid), "production_type": "movie"}) if hasattr(store, "save_series") else None
    monkeypatch.setattr(movie_director, "is_movie", lambda s: True)
    store.save_character(sid, store.new_character("Lilith"), bump=False)
    store.save_location(sid, store.new_location("Lake", variants={"day": ""}), bump=False)
    eid = store.create_episode(sid, "One")["id"]
    store.update_episode(sid, eid, lambda ep: ep.update(scenes=[{"id": "S01", "location_id": "lake"}], shots=[
        planner.new_shot(id=f"S01_SH0{i}", scene_id="S01", order=i, location_id="lake", engine="wan",
                         characters=[{"id": "lilith", "outfit": "default"}]) for i in (1, 2)]))
    monkeypatch.setattr(director.llm, "chat", lambda *a, **k: {"in_scope": True, "reply": "Her back to camera.", "actions": [
        {"type": "edit_shot", "target": "S01_SH01", "field": "camera", "value": "Rear view", "reason": "r"},
        {"type": "edit_shot", "target": "S01_SH02", "field": "framing", "value": "wide", "reason": "r"},
        {"type": "replan_scene", "target": "S01", "reason": "r"}]})
    submitted, advanced = [], []
    monkeypatch.setattr(app_mod, "_submit", lambda kind, title, fn, **p: submitted.append((kind, p)) or {"id": "j"})
    monkeypatch.setattr(app_mod, "advance_movie_workflow", lambda *a: advanced.append(a))
    monkeypatch.setattr(app_mod.cloud, "resolve_text", lambda *a, **k: ("local",))
    turn = app_mod.director_chat(sid, eid, None, {"message": "For movie shot S01_SH01, the video take needs this change: no face"})
    e = store.get_episode(sid, eid)
    assert store.find_shot(e, "S01_SH01")["camera"] == "Rear view"
    assert store.find_shot(e, "S01_SH02")["framing"] != "wide"                      # other shot untouched
    assert [a["status"] for a in turn["actions"]] == ["applied", "skipped", "skipped"]
    assert submitted == [("takes", {"sid": sid, "eid": eid, "shot_ids": ["S01_SH01"], "takes": 1, "force": True,
                                    "engine_override": "", "model_override": "", "openart_approval": None})]
    assert not advanced and e["movie_director"]["paused"]
    assert "S01_SH01" not in (e["movie_director"].get("frame_review_from") or {})


def test_fitted_voice_clips_become_episode_media(tmp_path, monkeypatch):
    """The Director's voice step saved a cut whose fitted clips the episode did not list: 'Choose media'."""
    from studio import jobs
    sid, eid = setup(tmp_path, monkeypatch)
    folder = jobs._ep_path(sid, eid, "dialogue")
    fit = store.rel(folder) + "/line_S01_SH01_fit.wav"
    jobs._register_audio(sid, eid, {"audio": [{"file": fit}, {"file": "elsewhere/x.wav"}]}, folder)
    assert store.get_episode(sid, eid)["audio_assets"] == [fit]


def test_the_director_retries_a_failed_free_step_once_on_its_own(tmp_path, monkeypatch):
    from studio import movie_director
    sid, eid = setup(tmp_path, monkeypatch)
    said = []
    monkeypatch.setattr(movie_director, "chat_event", lambda s, e, text, **k: said.append(text))
    failure = {"job_id": "j1", "status": "error", "kind": "audio", "message": "Choose media from this episode"}
    assert app_mod._movie_auto_recover(sid, eid, failure) is True
    assert store.get_episode(sid, eid)["movie_director"]["recovery"] is None and "once more" in said[0]
    assert app_mod._movie_auto_recover(sid, eid, {**failure, "job_id": "j2"}) is False      # same failure again: ask
    assert app_mod._movie_auto_recover(sid, eid, {**failure, "status": "cancelled", "message": "x"}) is False


def test_editing_one_shot_of_an_approved_film_reopens_only_that_shot(tmp_path, monkeypatch):
    from studio import movie_director
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Eden")["id"]
    monkeypatch.setattr(movie_director, "is_movie", lambda s: True)
    monkeypatch.setattr(store, "get_series", lambda s: {"id": s, "production_type": "movie"})
    store.save_character(sid, store.new_character("Lilith"), bump=False)
    store.save_location(sid, store.new_location("Lake", variants={"day": ""}), bump=False)
    eid = store.create_episode(sid, "One")["id"]

    def approved(ep):
        ep["scenes"] = [{"id": "S01", "location_id": "lake"}]
        ep["shots"] = [planner.new_shot(id=f"S01_SH0{i}", scene_id="S01", order=i, location_id="lake", engine="wan",
                                        action="She waits.", characters=[{"id": "lilith", "outfit": "default"}])
                       for i in (1, 2)]
        for sh in ep["shots"]:
            sh["frame"].update(candidates=[{"file": "f.png"}], selected=0, locked=True)
            sh["takes"].update(items=[{"file": "t.mp4"}], selected=0, locked=True)
        ep["gates"] = {"shots": True, "frames": True, "animatic": True, "takes": True}
        ep["movie_director"] = {**movie_director._initial(ep), "mode": "run", "paused": False}
    store.update_episode(sid, eid, approved)
    client = TestClient(app, client=("127.0.0.1", 43210))
    client.put(f"/api/s/{sid}/e/{eid}/shots", json=client.get(f"/api/s/{sid}/e/{eid}").json()["shots"])  # studio form
    store.update_episode(sid, eid, lambda ep: [ep.update(gates=dict.fromkeys(ep["gates"], True))] +
                         [sh[k].update(locked=True) for sh in ep["shots"] for k in ("frame", "takes")]
                         + [ep["movie_director"].update(change_review=None, pending_question=None)])
    shots = client.get(f"/api/s/{sid}/e/{eid}").json()["shots"]
    shots[0]["action"] = "She turns her back to us and faces the lake."
    assert client.put(f"/api/s/{sid}/e/{eid}/shots", json=shots).status_code == 200
    e = store.get_episode(sid, eid)
    assert all(e["gates"].values())                                         # nothing to approve again
    one, two = store.find_shot(e, "S01_SH01"), store.find_shot(e, "S01_SH02")
    assert not one["frame"]["locked"] and not one["takes"]["locked"]
    assert two["frame"]["locked"] and two["takes"]["locked"], e["movie_director"].get("change_review")
    review = e["movie_director"]["change_review"]
    assert review["shots"] == ["S01_SH01"] and review["frames"] == ["S01_SH01"] and "action" in review["changes"][0]
    state = app_mod.advance_movie_workflow(sid, eid)
    question = state["pending_question"]
    assert question["kind"] == "change_review" and [c["id"] for c in question["choices"]] == ["approve_changes", "hold_changes"]
    asked = store.get_episode(sid, eid)["director"]["messages"][-1]["content"]
    assert "S01_SH01" in asked and "keeps its approved" in asked


def test_an_openart_take_can_end_on_the_shots_last_frame(monkeypatch):
    from studio import openart_mcp
    monkeypatch.setattr(openart_mcp, "_schema_for", lambda m, mode="image2video": (
        {"prompt": {}, "startFrame": {}, "endFrame": {}, "duration": {"type": "integer"}}, {}))
    monkeypatch.setattr(openart_mcp, "_config_params", lambda props, s, a: {"duration": s})
    params = openart_mcp.generation_params("vivix-w1", "p", {"url": "a"}, 15, "9:16", end_frame={"url": "z"})
    assert params["startFrame"] == {"url": "a"} and params["endFrame"] == {"url": "z"}
    monkeypatch.setattr(openart_mcp, "_schema_for", lambda m, mode="image2video": ({"prompt": {}, "startFrame": {}}, {}))
    assert "endFrame" not in openart_mcp.generation_params("other", "p", {"url": "a"}, 5, "9:16", end_frame={"url": "z"})
