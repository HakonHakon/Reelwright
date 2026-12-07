"""The Director's full control of the beat film: every action, auto-apply, pictures it is shown."""
import os
import io
import json
import re
import subprocess

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio import beatfilm, director, film_director, jobs, settings, store
from studio.app import app


def test_every_film_control_has_a_director_action():
    source = open(os.path.join(os.path.dirname(__file__), "../studio/static/film.js"), encoding="utf-8").read()
    controls = re.findall(r"<(?:button|input|select|textarea)\b[^>]*>", source, re.S)
    missing = [tag for tag in controls if "data-director-action=" not in tag and "data-ui-only" not in tag]
    assert not missing, "Film controls need a Director action: " + " | ".join(missing)
    declared = set(re.findall(r'data-director-action="([^"]+)"', source))
    dynamic = {action for action in film_director.ACTIONS if f'"{action}"' in " ".join(declared)}
    literal = {value for value in declared if re.fullmatch(r"[a-z_]+", value)}
    assert literal <= set(film_director.ACTIONS)
    assert dynamic <= set(film_director.ACTIONS)


@pytest.fixture
def film(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [])
    sid = store.create_series("Kitchen")["id"]
    for name in ("Maryam", "Hakon"):
        store.save_character(sid, store.new_character(name, appearance=name), bump=False)
    eid = store.create_episode(sid, "Pink")["id"]
    pic = os.path.join(store.ep_dir(sid, eid), "film", "SC1", "b1.png")
    os.makedirs(os.path.dirname(pic), exist_ok=True)
    Image.new("RGB", (8, 8)).save(pic)
    f = beatfilm.normalize({"brief": "b", "scenes": [{
        "title": "K", "location": "kitchen", "cast": [{"id": "maryam", "wardrobe": "hoodie", "costume": store.rel(pic)},
                                                      {"id": "hakon", "wardrobe": "pink"}],
        "beats": [{"text": "alone", "present": ["maryam"]}, {"text": "he enters", "present": ["maryam", "hakon"]},
                  {"text": "she turns", "present": ["maryam", "hakon"]}]}]})
    f["scenes"][0]["beats"][0]["keyframe"] = {"selected": store.rel(pic), "status": "passed",
                                              "candidates": [{"file": store.rel(pic), "passed": True}]}
    f["scenes"][0]["beats"][2]["keyframe"] = {"selected": store.rel(pic), "status": "stuck",
                                              "candidates": [{"file": "series/a.png", "passed": False},
                                                             {"file": store.rel(pic), "passed": False}]}

    def put(ep):
        ep["film"] = f
    store.update_episode(sid, eid, put)
    return sid, eid


def do(sid, eid, kind, target="", field="", value="", submit=None):
    director.check(sid, eid, {"type": kind, "target": target, "field": field, "value": value})

    def add(ep):
        ep.setdefault("director", {})["messages"] = [{"role": "assistant", "content": "", "actions": [
            {"type": kind, "target": target, "field": field, "value": value, "id": "p", "status": "proposed"}]}]
    store.update_episode(sid, eid, add)
    return director.apply(sid, eid, "p", submit_film=submit)


def beats(sid, eid):
    return store.get_episode(sid, eid)["film"]["scenes"][0]["beats"]


def test_beats_can_be_edited_added_moved_and_deleted(film):
    sid, eid = film
    do(sid, eid, "edit_beat", "SC1_B3", "facts", "maryam -> hakon: shocked")
    do(sid, eid, "edit_beat", "SC1_B3", "start_from", "set")
    do(sid, eid, "edit_beat", "SC1_B3", "present", "maryam, hakon")
    do(sid, eid, "edit_beat", "SC1_B3", "cut", "true")
    b3 = beats(sid, eid)[2]
    assert b3["facts"][0]["looks_at"] == "hakon" and b3["start_from"] == "set" and b3["cut"] is True
    r = do(sid, eid, "add_beat", "SC1_B2", "", '{"text": "he flexes", "present": ["hakon"], "duration": 2}')
    ids = [b["id"] for b in beats(sid, eid)]
    assert ids[2] == r["beat"] and beats(sid, eid)[2]["present"] == ["hakon"]
    do(sid, eid, "move_beat", r["beat"], "", "end")
    assert [b["id"] for b in beats(sid, eid)][-1] == r["beat"]
    do(sid, eid, "delete_beat", r["beat"])
    assert len(beats(sid, eid)) == 3
    with pytest.raises(director.Invalid):
        do(sid, eid, "edit_beat", "SC1_B3", "present", "nobody")
    with pytest.raises(director.Invalid):
        do(sid, eid, "move_beat", "SC1_B1", "", "sideways")


def test_pick_picture_scene_and_wardrobe(film):
    sid, eid = film
    do(sid, eid, "pick_picture", "SC1_B3", "", "2")
    kf = beats(sid, eid)[2]["keyframe"]
    assert kf["approved"] and kf["status"] == "approved"
    do(sid, eid, "edit_scene", "SC1", "positions", "maryam: right, hakon: left")
    do(sid, eid, "edit_scene", "SC1", "wardrobe:maryam", "a red dress")
    sc = store.get_episode(sid, eid)["film"]["scenes"][0]
    assert sc["positions"][0] == {"id": "maryam", "side": "right"}
    assert sc["cast"][0]["wardrobe"] == "a red dress" and "costume" not in sc["cast"][0]


def test_cast_and_sets_pictures_library_and_identity_are_director_actions(film):
    sid, eid = film
    sc = store.get_episode(sid, eid)["film"]["scenes"][0]
    pic = sc["cast"][0]["costume"]
    scid = sc["id"]
    def add_candidates(ep):
        f = ep["film"]
        f["scenes"][0]["plate"]["candidates"].append({"file": pic, "passed": True})
        f["scenes"][0]["cast"][0]["costume_candidates"] = [{"file": pic, "passed": True}]
    store.update_episode(sid, eid, add_candidates)
    do(sid, eid, "pick_set_picture", scid, "", pic)
    do(sid, eid, "pick_costume_picture", scid, "costume:maryam", pic)
    do(sid, eid, "lock_character", "maryam")
    assert store.get_character(sid, "maryam")["locked"]
    do(sid, eid, "unlock_character", "maryam")
    assert not store.get_character(sid, "maryam")["locked"]


def test_picture_history_reuse_approval_and_per_beat_engine(film):
    sid, eid = film
    do(sid, eid, "use_picture", "SC1_B2", value="SC1_B1")
    assert beats(sid, eid)[1]["keyframe"]["selected"] == beats(sid, eid)[0]["keyframe"]["selected"]
    assert beats(sid, eid)[1]["keyframe"]["approved"]
    do(sid, eid, "approve_picture", "SC1_B3")
    assert beats(sid, eid)[2]["keyframe"]["status"] == "approved"
    do(sid, eid, "set_beat_engine", "SC1_B1", value="vivix")
    assert beats(sid, eid)[0]["engine"] == "vivix"
    do(sid, eid, "set_beat_engine", "SC1_B1", value="inherit")
    assert beats(sid, eid)[0]["engine"] == ""
    with pytest.raises(director.Invalid, match="video engine"):
        do(sid, eid, "set_beat_engine", "SC1_B1", value="unknown")


def test_clip_history_trim_and_animatic_are_available_to_director(film):
    sid, eid = film
    old = os.path.join(store.ep_dir(sid, eid), "film", "old.mp4")
    current = os.path.join(store.ep_dir(sid, eid), "film", "current.mp4")
    os.makedirs(os.path.dirname(old), exist_ok=True)
    open(old, "wb").write(b"old")
    open(current, "wb").write(b"current")
    old_rel, current_rel = store.rel(old), store.rel(current)
    def add(ep):
        b = ep["film"]["scenes"][0]["beats"][0]
        a, c = {"file": old_rel, "seconds": 3, "engine": "wan"}, {"file": current_rel, "seconds": 4, "engine": "ltx"}
        b["clip"] = {**c, "history": [a, c], "selected": current_rel}
    store.update_episode(sid, eid, add)
    do(sid, eid, "pick_clip", "SC1_B1", value=old_rel)
    do(sid, eid, "trim_clip", "SC1_B1", value="2")
    clip = beats(sid, eid)[0]["clip"]
    assert clip["file"] == old_rel and clip["trim_manual"] == 2
    started = []
    do(sid, eid, "make_animatic", submit=lambda step, **p: started.append((step, p)) or "job")
    assert started == [("animatic", {})]


def test_director_can_edit_cut_place_dialogue_title_and_start_score(film):
    from studio import film_cut
    sid, eid = film
    path = os.path.join(store.ep_dir(sid, eid), "film", "director_cut.mp4")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=160x90:r=24:d=2",
                    "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", path], check=True)
    rel = store.rel(path)
    def add_clip(ep):
        b = ep["film"]["scenes"][0]["beats"][0]
        b["clip"] = {"file": rel, "seconds": 2, "engine": "wan", "history": [{"file": rel, "seconds": 2}],
                     "selected": rel}
        b["dialogue"] = [{"speaker": "maryam", "line": "Hello there."}]
    store.update_episode(sid, eid, add_clip)
    base = film_cut.current(store.get_episode(sid, eid)["film"])
    edited = json.loads(json.dumps(base))
    edited["segments"][0]["out"] = 1.5
    do(sid, eid, "edit_cut", "film", "cut", json.dumps(edited))
    do(sid, eid, "place_line", "SC1_B1", "0", "0.7")
    do(sid, eid, "set_music_volume", "film", "duck", "false")
    do(sid, eid, "add_title", "film", value=json.dumps({"text": "Hello"}))
    started = []
    do(sid, eid, "make_music", "film", value="soft piano", submit=lambda step, **p: started.append((step, p)) or "job")
    cut = store.get_episode(sid, eid)["film"]["cut"]
    assert cut["segments"][0]["out"] == 1.5
    assert cut["dialogue"][0]["start"] == 0.7 and cut["music"]["duck"] is False
    assert cut["titles"][0]["text"] == "Hello" and started == [("music", {})]


def test_director_can_pick_an_earlier_picture_or_character_library_photo(film):
    sid, eid = film
    history = os.path.join(store.ep_dir(sid, eid), "film", "SC1", "earlier.png")
    Image.new("RGB", (8, 8), "green").save(history)
    old = store.rel(history)
    def add_history(ep):
        ep["film"]["scenes"][0]["beats"][2]["keyframe"]["earlier"] = [{"file": old, "passed": True}]
    store.update_episode(sid, eid, add_history)
    do(sid, eid, "pick_picture", "SC1_B3", value="1")
    assert beats(sid, eid)[2]["keyframe"]["selected"] == old

    character = store.get_character(sid, "maryam")
    character["refs"] = [old]
    store.save_character(sid, character, bump=False)
    do(sid, eid, "use_picture", "SC1_B2", value=old)
    assert beats(sid, eid)[1]["keyframe"]["selected"] == old


def test_manual_picture_upload_is_not_approved_until_confirmed(film):
    sid, eid = film
    client = TestClient(app)
    image = io.BytesIO()
    Image.new("RGB", (20, 10), "purple").save(image, format="PNG")
    r = client.post(f"/api/s/{sid}/e/{eid}/film/SC1_B2/picture",
                    files={"file": ("manual.png", image.getvalue(), "image/png")})
    assert r.status_code == 200, r.text
    kf = beats(sid, eid)[1]["keyframe"]
    assert kf["selected"] == kf["manual"] and not kf["approved"] and kf["status"] == "manual"
    assert os.path.isfile(store.abs_media(kf["manual"]))
    r = client.post(f"/api/s/{sid}/e/{eid}/film_edit", json={"beat": "SC1_B2", "approve": True})
    assert r.status_code == 200, r.text
    assert beats(sid, eid)[1]["keyframe"]["approved"]


def test_jobs_start_through_the_server(film):
    sid, eid = film
    started = []
    submit = lambda step, **p: started.append((step, p)) or "job"
    do(sid, eid, "redraw_beat", "SC1_B2", submit=submit)
    do(sid, eid, "redress", "hakon", "", "a tuxedo", submit=submit)
    do(sid, eid, "redraw_set", "SC1", submit=submit)
    do(sid, eid, "cut_film", "film", "", "upbeat comedy", submit=submit)
    do(sid, eid, "stop_film", "film", submit=submit)
    assert started == [("keyframes", {"beat_ids": ["SC1_B2"], "force": True}),
                       ("keyframes", {"beat_ids": ["SC1_B2"], "force": True}),
                       ("plates", {"scene_id": "SC1"}), ("cut", {}), ("stop", {})]
    f = store.get_episode(sid, eid)["film"]
    assert f["scenes"][0]["cast"][1]["wardrobe"] == "a tuxedo" and f["music"] == {"tags": "upbeat comedy"}


def test_edits_wait_while_a_film_job_runs(film, monkeypatch):
    sid, eid = film
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [
        {"kind": "film", "status": "running", "params": {"sid": sid, "eid": eid}}])
    with pytest.raises(director.Invalid, match="has to stop"):
        do(sid, eid, "edit_beat", "SC1_B1", "text", "x")
    do(sid, eid, "stop_film", "film", submit=lambda step, **p: "job")


def test_director_sees_the_stuck_picture_first(film):
    sid, eid = film
    pics = film_director.pictures(store.get_episode(sid, eid))
    assert pics[0][0].startswith("beat SC1_B3 (stuck)")
    assert len(pics) == 1          # the same file (beat 1, beat 3 and the costume here) is shown once


def test_full_control_applies_the_directors_changes_and_starts_jobs(film, monkeypatch):
    sid, eid = film
    client = TestClient(app)

    def chat(s, sid_, eid_, message, model_ref="", autopilot=False):
        turn = {"role": "assistant", "content": "Restaging beat 3.", "at": 1.0, "choices": [], "actions": [
            director._proposal(sid_, eid_, {"type": "redraw_beat", "target": "SC1_B3", "field": "", "value": "",
                                            "reason": ""}),
            director._proposal(sid_, eid_, {"type": "edit_beat", "target": "SC1_B3", "field": "start_from",
                                            "value": "set", "reason": ""})]}

        def save(ep):
            ep.setdefault("director", {})["messages"] = [turn]
        store.update_episode(sid_, eid_, save)
        return turn
    monkeypatch.setattr(director, "chat", chat)
    monkeypatch.setattr("studio.app.llm.provider", lambda s, role: "ollama")
    started = []
    monkeypatch.setattr(jobs.QUEUE, "submit", lambda kind, title, fn, **p: started.append(p) or
                        type("J", (), {"id": "j", "public": lambda self: {"id": "j"}})())
    r = client.post(f"/api/s/{sid}/e/{eid}/director/chat", json={"message": "fix beat 3"})
    assert r.status_code == 200
    assert [a["status"] for a in r.json()["actions"]] == ["applied", "applied"]
    assert beats(sid, eid)[2]["start_from"] == "set"                  # the edit went in before the redraw job
    assert started and started[0]["beat_ids"] == ["SC1_B3"]
    # With full control off, proposals wait for Apply.
    client.post(f"/api/s/{sid}/e/{eid}/film_edit", json={"director_control": False})
    r = client.post(f"/api/s/{sid}/e/{eid}/director/chat", json={"message": "fix beat 3"})
    assert [a["status"] for a in r.json()["actions"]] == ["proposed", "proposed"]


def test_the_director_stops_a_running_job_applies_its_changes_and_carries_on(film, monkeypatch):
    import studio.app as server
    sid, eid = film
    state = {"jobs": [{"id": "old", "kind": "film", "status": "running", "params": {"sid": sid, "eid": eid}}]}
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: state["jobs"])
    cancelled, started = [], []
    monkeypatch.setattr(jobs.QUEUE, "cancel", lambda jid: cancelled.append(jid) or True)
    monkeypatch.setattr(server, "_film_start", lambda sid_, eid_, step, params, chain=False:
                        started.append((step, chain)) or {"id": "new"})

    def put(ep):
        ep["film"]["running"] = {"job": "old", "step": "make", "params": {}}
        ep.setdefault("director", {})["messages"] = [{"role": "assistant", "content": "", "at": 2.0, "actions": [
            director._proposal(sid, eid, {"type": "edit_beat", "target": "SC1_B3", "field": "start_from",
                                          "value": "set"})]}]
    store.update_episode(sid, eid, put)
    turn = store.get_episode(sid, eid)["director"]["messages"][0]
    assert turn["actions"][0]["status"] == "proposed"          # proposals are valid while a job runs
    turn = server._director_take_control(sid, eid, dict(turn))
    assert cancelled == ["old"] and turn["actions"][0]["status"] == "waiting"
    assert beats(sid, eid)[2].get("start_from") != "set"         # nothing changed under the running job
    state["jobs"] = [{"id": "old", "kind": "film", "status": "cancelled", "params": {"sid": sid, "eid": eid}}]
    server._film_job_ended(sid, eid, type("J", (), {"id": "old", "status": "cancelled"})())
    ep = store.get_episode(sid, eid)
    assert beats(sid, eid)[2]["start_from"] == "set"
    assert started == [("make", True)]                          # production picked up again
    assert "director_queue" not in ep["film"] and "running" not in ep["film"]
    assert ep["director"]["messages"][0]["actions"][0]["status"] == "applied"
    assert "applied 1 change" in ep["director"]["messages"][-1]["content"]


def test_a_stopped_film_job_makes_the_director_ask_how_to_proceed(film, monkeypatch):
    import studio.app as server
    sid, eid = film
    monkeypatch.setattr(server.threading, "Thread", lambda target, daemon: type("T", (), {"start": lambda self: target()})())
    monkeypatch.setattr(director.llm, "chat", lambda *a, **k: {
        "reply": "Her body still faces the camera, so she cannot see him.",
        "choices": [{"label": "Turn her round", "value": "Set SC1_B3 to start from the empty set with Maryam facing "
                     "away, redraw it and continue.", "description": "A full restaging."}]})

    def running(ep):
        ep["film"]["running"] = {"job": "old", "step": "make", "params": {}}
    store.update_episode(sid, eid, running)
    server._film_job_ended(sid, eid, type("J", (), {"id": "old", "status": "error",
                                                    "error": "Stopped at beat SC1_B3 (she turns): no picture passed"})())
    last = store.get_episode(sid, eid)["director"]["messages"][-1]
    assert last["content"].startswith("Her body still faces the camera") and "How should I proceed?" in last["content"]
    assert last["choices"][0]["label"] == "Turn her round"
    # Without a reachable model there are still useful buttons.
    monkeypatch.setattr(director.llm, "chat", lambda *a, **k: (_ for _ in ()).throw(director.llm.LLMError("down")))
    turn = director.suggest_after_failure({}, sid, eid, "Stopped at beat SC1_B3 (she turns): no picture passed")
    assert [c["label"] for c in turn["choices"]][:2] == ["Restage it and retry", "Draw it from the empty set"]
    assert "SC1_B3" in turn["choices"][0]["value"]


def test_manual_take_uses_exact_model_and_keeps_saved_cut(film, monkeypatch):
    from studio import film_manual, media

    sid, eid = film
    client = TestClient(app)
    episode = store.get_episode(sid, eid)
    beat = episode["film"]["scenes"][0]["beats"][0]
    bid = beat["id"]
    store.update_episode(sid, eid, lambda ep: ep["film"].update(cut={"revision": 11, "segments": []}))
    assert client.post(f"/api/s/{sid}/e/{eid}/film_edit", json={
        "beat": bid, "set": {"duration": 2, "end_reference": "hold"}
    }).status_code == 200
    renders = []
    monkeypatch.setattr(film_manual, "_local_video",
                        lambda cx, engine, *args: renders.append((engine, args[-1])))
    monkeypatch.setattr(media, "probe", lambda *_: {"duration": 2.1, "width": 256})
    from studio import app as app_module
    def submit(kind, title, fn, **params):
        job = jobs.Job(kind, title, fn, params)
        fn(job, **params)
        return job.public()
    monkeypatch.setattr(app_module, "_submit", submit)

    base = f"/api/s/{sid}/e/{eid}/film/manual-video"
    body = {"beat": bid, "model": "minimax_local"}
    assert client.post(base + "/quote", json=body).json() == {"required": False}
    response = client.post(base, json=body)
    assert response.status_code == 200, response.text
    saved = store.get_episode(sid, eid)["film"]
    _, _, saved_beat = beatfilm.find_beat(saved, bid)
    assert [engine for engine, _ in renders] == ["minimax_local"]
    assert saved_beat["clip"]["history"][-1]["engine"] == "minimax_local"
    assert saved["cut"] == {"revision": 11, "segments": []}


def test_manual_paid_take_requires_exact_one_use_quote(film, monkeypatch):
    from studio import app as app_module
    from studio import openart

    sid, eid = film
    client = TestClient(app)
    beat = store.get_episode(sid, eid)["film"]["scenes"][0]["beats"][0]
    bid = beat["id"]
    assert client.post(f"/api/s/{sid}/e/{eid}/film_edit", json={
        "beat": bid, "set": {"duration": 2, "end_reference": "hold"}
    }).status_code == 200
    monkeypatch.setattr(openart, "status", lambda: {"installed": True, "connected": True})
    monkeypatch.setattr(openart, "video_models", lambda: [{"id": "model-a"}, {"id": "model-b"}])
    monkeypatch.setattr(openart, "model_quote", lambda model: {"credits_per_generation": 17})
    monkeypatch.setattr(openart, "account", lambda: {"credits": 3000})
    jobs_submitted = []
    def submit(kind, title, fn, **params):
        jobs_submitted.append(params)
        return {"id": "mock"}
    monkeypatch.setattr(app_module, "_submit", submit)
    base = f"/api/s/{sid}/e/{eid}/film/manual-video"
    request = {"beat": bid, "model": "openart:model-a"}
    assert client.post(base, json=request).status_code == 400
    assert not jobs_submitted
    quote = client.post(base + "/quote", json=request).json()
    assert quote["total_credits"] == 17
    request["quote_id"] = quote["quote_id"]
    assert client.post(base, json={**request, "model": "openart:model-b"}).status_code == 400
    assert client.post(base, json=request).status_code == 200
    assert client.post(base, json=request).status_code == 400
    assert len(jobs_submitted) == 1
    assert jobs_submitted[0]["request"]["model"] == "model-a"


def test_manual_set_image_only_updates_the_selected_scene(film, monkeypatch):
    from studio import app as app_module
    sid, eid = film
    current = store.get_episode(sid, eid)["film"]
    scene = current["scenes"][0]
    picture = scene["beats"][0]["keyframe"]["selected"]
    selected = []
    def render(cx, source, prompt, refs, seed, count, folder, stem, operation):
        selected.append((source, operation, count))
        return [store.abs_media(picture)]
    monkeypatch.setattr(beatfilm, "render_model_images", render)
    def submit(kind, title, fn, **params):
        job = jobs.Job(kind, title, fn, params)
        fn(job, **params)
        return job.public()
    monkeypatch.setattr(app_module, "_submit", submit)
    response = TestClient(app).post(f"/api/s/{sid}/e/{eid}/film/manual-image",
                                   json={"scene": scene["id"], "source": "flux2_klein"})
    assert response.status_code == 200, response.text
    assert selected == [("flux2_klein", f"set:{scene['id']}", 1)]
    saved = store.get_episode(sid, eid)["film"]["scenes"][0]
    assert saved["plate"]["candidates"][-1]["source"] == "flux2_klein"
    assert saved["beats"] == scene["beats"]


@pytest.mark.parametrize("model", ["infinitetalk", "ltx_lipsync"])
def test_manual_lipsync_can_use_cut_soundtrack_without_dialogue(film, monkeypatch, model):
    from studio import app as app_module
    from studio import beatfilm, film_word_sync, media, providers

    sid, eid = film
    episode = store.get_episode(sid, eid)
    beat = episode["film"]["scenes"][0]["beats"][0]
    bid = beat["id"]
    client = TestClient(app)
    assert client.post(f"/api/s/{sid}/e/{eid}/film_edit", json={
        "beat": bid, "set": {"duration": 2, "present": ["maryam"], "dialogue": []}
    }).status_code == 200
    store.update_episode(sid, eid, lambda ep: ep["film"].update(
        cut={"revision": 11, "segments": [], "music": {"file": "track.wav"}}))
    monkeypatch.setattr(providers, "engine_problem", lambda *_: "")
    monkeypatch.setattr(media, "probe", lambda *args: {"duration": 20 if args[-1].endswith(".wav") else 2,
                                                      "width": 256, "has_audio": True})
    renders = []
    monkeypatch.setattr(film_word_sync, "render_song_video",
                        lambda cx, cfg, beat, track, start, seconds, engine, dest:
                        renders.append((track, start, seconds, engine)))

    def submit(kind, title, fn, **params):
        job = jobs.Job(kind, title, fn, params)
        fn(job, **params)
        return job.public()

    monkeypatch.setattr(app_module, "_submit", submit)
    url = f"/api/s/{sid}/e/{eid}/film/manual-video"
    body = {"beat": bid, "model": model, "audio_source": "soundtrack", "audio_start": 3.5}
    assert client.post(url + "/quote", json={**body, "audio_source": "dialogue"}).status_code == 400
    assert client.post(url + "/quote", json=body).json() == {"required": False}
    response = client.post(url, json=body)
    assert response.status_code == 200, response.text
    assert renders == [("track.wav", 3.5, 2, model)]
    saved = store.get_episode(sid, eid)["film"]
    take = beatfilm.find_beat(saved, bid)[2]["clip"]
    assert take["engine"] == model and take["song"]["source_in"] == 3.5
    assert saved["cut"]["segments"] == []
