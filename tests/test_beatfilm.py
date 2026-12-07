"""Beat film: beats become checked keyframes, video only moves between approved pictures (engines mocked)."""
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio import beatfilm, jobs, settings, store
from studio.app import app


def _beat(text, cut=False, duration=0.0, present=("maryam",), checks=()):
    return {"text": text, "cut": cut, "framing": "wide", "frame_prompt": text, "motion": text + " moves",
            "duration": duration, "present": list(present), "checks": [{"q": q, "expect": e} for q, e in checks]}


@pytest.fixture
def project(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Kitchen")["id"]
    for name in ("Maryam", "Hakon"):
        c = store.new_character(name, appearance=f"{name} look")
        ref = os.path.join(store.char_dir(sid, c["id"]), "refs", "full_body.png")
        os.makedirs(os.path.dirname(ref), exist_ok=True)
        Image.new("RGB", (8, 8)).save(ref)
        c["refs"] = [store.rel(ref)]
        store.save_character(sid, c, bump=False)
    eid = store.create_episode(sid, "Pink Kitchen")["id"]
    film = beatfilm.normalize({"brief": "b", "scenes": [{
        "title": "Kitchen", "location": "a kitchen with a doorway on the left", "blocking": "she is right",
        "cast": [{"id": "maryam", "wardrobe": "grey hoodie"}, {"id": "hakon", "wardrobe": "pink"}],
        "beats": [_beat("alone", cut=True, duration=3, checks=[("Is she sipping?", True)]),
                  _beat("he is in the door", duration=2, present=("maryam", "hakon")),
                  _beat("she looks at him", present=("maryam", "hakon"), checks=[("Is she looking at him?", True)]),
                  _beat("close-up", cut=True, duration=1.6)]}]})
    film["scenes"][0]["beats"][1]["new_in_frame"] = ["hakon"]
    film["scenes"][0]["beats"][2]["facts"] = [{"who": "maryam", "looks_at": "hakon", "feeling": "shocked"}]

    def apply(ep):
        ep["film"] = film
    store.update_episode(sid, eid, apply)
    return sid, eid


class Job:
    def __init__(self):
        self.log, self.progress = [], [0, 0]

    def say(self, m):
        self.log.append(m)

    def check(self):
        pass


@pytest.fixture
def engines(monkeypatch, tmp_path):
    """Fake GPU: pictures are tiny PNGs named by call; the vision model answers from `answers`."""
    calls = {"edit": [], "clips": [], "vision": []}
    answers = {"fail_first_round": set(), "always_fail": set()}

    def write(dest_dir, stem, n):
        os.makedirs(dest_dir, exist_ok=True)
        out = []
        for i in range(n):
            p = os.path.join(dest_dir, f"{stem}_{i}.png")
            Image.new("RGB", (8, 8)).save(p)
            out.append(p)
        return out

    monkeypatch.setattr(beatfilm, "gen_plate", lambda s, prompt, seed, size, n, d, stem: write(d, stem, n))

    def gen_edit(s, prompt, images, seed, size, n, d, stem):
        calls["edit"].append({"stem": stem, "images": list(images), "prompt": prompt})
        return write(d, stem, n)
    monkeypatch.setattr(beatfilm, "gen_edit", gen_edit)

    def vision(s, image, checks):
        calls["vision"].append((os.path.basename(image), [c["q"] for c in checks]))
        name = os.path.basename(image)
        bad = any(name.startswith(b) and ("a0r0_" in name or b in answers["always_fail"]) for b in answers["fail_first_round"])
        return [(not c.get("expect", True)) if bad else c.get("expect", True) for c in checks]
    monkeypatch.setattr(beatfilm, "vision", vision)
    monkeypatch.setattr(beatfilm, "checker_ref", lambda s: "ollama:test")
    monkeypatch.setattr(beatfilm, "likeness", lambda cx, path, present: {})    # judge with the (fake) local model
    monkeypatch.setattr(beatfilm, "free_gpu", lambda s: None)
    monkeypatch.setattr(beatfilm, "unload_vision", lambda s: None)

    def render_clip(s, prompt, first, last, seconds, size, seed, dest, loras=None):
        calls["clips"].append({"first": first, "last": last, "seconds": seconds, "dest": dest})
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        open(dest, "wb").write(b"mp4")
        return dest
    monkeypatch.setattr(beatfilm, "render_clip", render_clip)
    from studio import film_video
    monkeypatch.setattr(film_video, "render_clip", lambda s, prompt, first, last, seconds, seed, dest, out_size, voice=None:
                        render_clip(s, prompt, first, last, seconds, out_size, seed, dest))
    monkeypatch.setattr(beatfilm, "duration_of", lambda p: 2.0)

    def frame_at(video, t, dest):
        Image.new("RGB", (8, 8)).save(dest)
        return dest
    monkeypatch.setattr(beatfilm, "frame_at", frame_at)
    return calls, answers


def test_clip_plan_moves_between_keyframes_and_holds_only_when_asked(project):
    sid, eid = project
    sc = store.get_episode(sid, eid)["film"]["scenes"][0]
    plan = beatfilm.clip_plan(sc)
    assert [(p["beat"], p["mode"], p["to"]) for p in plan] == [
        ("SC1_B1", "flf", "SC1_B2"), ("SC1_B2", "flf", "SC1_B3"), ("SC1_B4", "hold", None)]


def test_keyframes_chain_edits_and_check_every_picture(project, engines):
    sid, eid = project
    calls, _ = engines
    beatfilm.job_keyframes(Job(), sid, eid)
    film = store.get_episode(sid, eid)["film"]
    beats = film["scenes"][0]["beats"]
    assert film["scenes"][0]["plate"]["selected"]
    assert all(b["keyframe"]["status"] == "passed" for b in beats)
    assert all(b["pose_map"] and os.path.isfile(store.abs_media(b["pose_map"])) for b in beats)
    # First each cast member is dressed once (from their photos), then: beat 1 = empty set + her costume picture;
    # beat 2 = beat 1's picture + his costume (he enters); beat 3 = beat 2's picture only; the close-up of her alone
    # (a new shot that leaves him out) = the empty set + her costume, so he cannot carry over into it.
    costumes = {c["id"]: store.abs_media(c["costume"]) for c in film["scenes"][0]["cast"]}
    assert [c["stem"].split("_r")[0] for c in calls["edit"][:2]] == ["costume_maryam", "costume_hakon"]
    edits = calls["edit"][2:]
    assert all(c["images"][-1].endswith("_pose.png") and "OpenPose" in c["prompt"] for c in edits)   # staging map last
    imgs = [c["images"][:-1] for c in edits]
    plate = store.abs_media(film["scenes"][0]["plate"]["selected"])
    assert imgs[0] == [plate, costumes["maryam"]]
    assert imgs[1] == [store.abs_media(beats[0]["keyframe"]["selected"]), costumes["hakon"]]
    assert imgs[2] == [store.abs_media(beats[1]["keyframe"]["selected"])]
    assert imgs[3] == [plate, costumes["maryam"]]
    # Every picture is asked the beat's own checks plus the automatic count and text checks.
    asked = [qs for name, qs in calls["vision"] if name.startswith("SC1_B3")]
    assert asked and "Is she looking at him?" in asked[0] and any("exactly 2 people" in q for q in asked[0])
    assert "Maryam look" in calls["edit"][2]["prompt"] and "grey hoodie" in calls["edit"][2]["prompt"]


def test_a_failing_batch_stops_and_the_director_restages_before_drawing_again(project, engines, monkeypatch):
    sid, eid = project
    calls, answers = engines
    answers["fail_first_round"].add("SC1_B3")
    restaged = []
    monkeypatch.setattr(beatfilm, "_director_llm", lambda s, user, images: restaged.append(user) or {
        "diagnosis": "Her body faces the camera.", "frame_prompt": "She turns round to face him.", "facts": [],
        "start_from": "previous", "give_up": False, "question": ""})
    job = Job()
    beatfilm.job_keyframes(job, sid, eid)
    kf = store.get_episode(sid, eid)["film"]["scenes"][0]["beats"][2]["keyframe"]
    b3 = [c["stem"] for c in calls["edit"] if c["stem"].startswith("SC1_B3")]
    assert [x.split("_")[2] for x in b3] == ["a0r0", "a1r0"]            # one batch, the Director, one batch
    assert len(restaged) == 1 and kf["status"] == "passed" and "a1r0_" in kf["selected"]
    assert any("failed: Are Maryam and Hakon placed so that Maryam can actually see Hakon" in m for m in job.log)


def test_clips_use_both_approved_pictures_and_cut_drops_the_shared_frame(project, engines, monkeypatch):
    sid, eid = project
    calls, _ = engines
    beatfilm.job_keyframes(Job(), sid, eid)
    beatfilm.job_clips(Job(), sid, eid)
    film = store.get_episode(sid, eid)["film"]
    b = film["scenes"][0]["beats"]
    assert [bool(c["last"]) for c in calls["clips"]] == [True, True, False]
    assert calls["clips"][0]["last"] == store.abs_media(b[1]["keyframe"]["selected"])
    assert all(clip["clip"]["history"][-1]["file"] == clip["clip"]["file"]
               and clip["clip"]["selected"] == clip["clip"]["file"] for clip in b if clip["clip"].get("file"))
    segs = beatfilm.segments(film)
    assert [s["beat"] for s in segs] == ["SC1_B1", "SC1_B2", "SC1_B4"]
    assert segs[0]["start"] == 0 and segs[1]["start"] > 0 and segs[2]["start"] == 0
    # Older clips have two picture paths in `from`; adding engine routing must keep those clips.
    def legacy_clip_keys(ep):
        for beat in ep["film"]["scenes"][0]["beats"]:
            if beat["clip"].get("from"):
                beat["clip"]["from"] = beat["clip"]["from"][:2]
    store.update_episode(sid, eid, legacy_clip_keys)
    calls["clips"].clear()
    beatfilm.job_clips(Job(), sid, eid)
    assert calls["clips"] == []


def test_video_jobs_use_per_beat_engine_overrides(project, engines):
    sid, eid = project
    calls, _ = engines
    beatfilm.job_keyframes(Job(), sid, eid)
    def set_engines(ep):
        beats = ep["film"]["scenes"][0]["beats"]
        beats[0]["engine"], beats[1]["engine"] = "wan", "ltx"
    store.update_episode(sid, eid, set_engines)
    beatfilm.job_clips(Job(), sid, eid)
    destinations = [os.path.basename(c["dest"]) for c in calls["clips"]]
    assert "SC1_B1_clip_wan_" in destinations[0]
    assert "SC1_B2_clip_ltx_" in destinations[1]


def test_hold_clips_are_trimmed_where_the_picture_drifts():
    assert beatfilm.trim_point([(0.5, True), (0.9, True), (1.3, False), (1.7, True)]) == 0.9
    assert beatfilm.trim_point([(0.5, False)]) == 0.8
    assert beatfilm.trim_point([(0.5, True), (0.9, True)]) is None


def test_redrawing_a_beat_redraws_the_rest_of_its_scene(project):
    sid, eid = project
    film = store.get_episode(sid, eid)["film"]
    assert beatfilm.dependents(film, ["SC1_B2"]) == ["SC1_B2", "SC1_B3", "SC1_B4"]


def test_film_edit_validates_and_picks_pictures(project, engines):
    sid, eid = project
    beatfilm.job_keyframes(Job(), sid, eid)
    client = TestClient(app)
    url = f"/api/s/{sid}/e/{eid}/film_edit"
    r = client.post(url, json={"beat": "SC1_B3", "set": {"checks": [{"q": "Is she shocked?", "expect": True}],
                                                         "duration": 1.5}})
    assert r.status_code == 200
    b = beatfilm.find_beat(store.get_episode(sid, eid)["film"], "SC1_B3")[2]
    assert b["checks"] == [{"q": "Is she shocked?", "expect": True}] and b["duration"] == 1.5
    assert client.post(url, json={"beat": "SC1_B3", "set": {"present": ["nobody"]}}).status_code == 400
    assert client.post(url, json={"beat": "SC1_B3", "set": {"cut": "yes"}}).status_code == 400
    assert client.post(url, json={"beat": "SC1_B3", "select": "series/other.png"}).status_code == 400
    other = b["keyframe"]["candidates"][-1]["file"]
    assert client.post(url, json={"beat": "SC1_B3", "select": other}).status_code == 200
    kf = beatfilm.find_beat(store.get_episode(sid, eid)["film"], "SC1_B3")[2]["keyframe"]
    assert kf["selected"] == other and kf["approved"]


def test_video_history_pick_and_trim_are_used_by_cut(project, monkeypatch):
    sid, eid = project
    paths = []
    for name in ("old.mp4", "new.mp4"):
        path = os.path.join(store.ep_dir(sid, eid), "film", name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        open(path, "wb").write(b"clip")
        paths.append(store.rel(path))
    first = {"file": paths[0], "seconds": 4, "engine": "wan", "trim": None, "status": "check"}
    second = {"file": paths[1], "seconds": 5, "engine": "ltx", "trim": None, "status": "passed"}
    def add(ep):
        b = ep["film"]["scenes"][0]["beats"][0]
        b["clip"] = {**second, "history": [first, second], "selected": paths[1]}
    store.update_episode(sid, eid, add)
    monkeypatch.setattr(beatfilm, "duration_of", lambda _: 5.0)
    client = TestClient(app)
    url = f"/api/s/{sid}/e/{eid}/film_edit"
    response = client.post(url, json={"beat": "SC1_B1", "pick_clip": paths[0]})
    assert response.status_code == 200, response.text
    response = client.post(url, json={"beat": "SC1_B1", "trim_clip": 2.25})
    assert response.status_code == 200, response.text
    film = store.get_episode(sid, eid)["film"]
    clip = film["scenes"][0]["beats"][0]["clip"]
    assert clip["file"] == paths[0] and clip["engine"] == "wan" and clip["trim_manual"] == 2.25
    segment = next(s for s in beatfilm.segments(film) if s["beat"] == "SC1_B1")
    assert segment["file"] == paths[0] and segment["end"] == 2.25
    assert client.post(url, json={"beat": "SC1_B1", "trim_clip": 6}).status_code == 400


def test_stills_animatic_is_rendered_from_approved_pictures(project):
    sid, eid = project
    path = os.path.join(store.ep_dir(sid, eid), "film", "SC1", "approved.png")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Image.new("RGB", (64, 64), "navy").save(path)
    rel = store.rel(path)
    def approve(ep):
        beat = ep["film"]["scenes"][0]["beats"][0]
        beat["keyframe"].update({"selected": rel, "approved": True, "status": "approved"})
        ep["film"]["scenes"] = [ep["film"]["scenes"][0]]
        ep["film"]["scenes"][0]["beats"] = [beat]
        beat["duration"] = 0.5
    store.update_episode(sid, eid, approve)
    beatfilm.job_animatic(Job(), sid, eid)
    film = store.get_episode(sid, eid)["film"]
    output = film["animatic"]["file"]
    assert os.path.isfile(store.abs_media(output))
    assert 0.45 <= beatfilm.duration_of(store.abs_media(output)) <= 0.8


def test_stills_animatic_stops_on_unapproved_picture(project):
    sid, eid = project
    with pytest.raises(ValueError, match="must pass its checks or be approved"):
        beatfilm.job_animatic(Job(), sid, eid)


def test_film_steps_queue_jobs_and_refuse_a_second_one(project, monkeypatch):
    sid, eid = project
    client = TestClient(app)
    submitted = []
    monkeypatch.setattr(jobs.QUEUE, "submit", lambda kind, title, fn, **p: submitted.append((kind, fn, p))
                        or type("J", (), {"id": "x", "public": lambda self: {"id": "x"}})())
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [])
    r = client.post(f"/api/s/{sid}/e/{eid}/film/keyframes", json={"beat_ids": ["SC1_B2"], "force": True})
    assert r.status_code == 200
    assert submitted[0][0] == "film" and submitted[0][2]["beat_ids"] == ["SC1_B2"]
    assert client.post(f"/api/s/{sid}/e/{eid}/film/nope", json={}).status_code == 404
    monkeypatch.setattr(jobs.QUEUE, "list", lambda: [
        {"kind": "film", "status": "running", "params": {"sid": sid, "eid": eid}}])
    assert client.post(f"/api/s/{sid}/e/{eid}/film/clips", json={}).status_code == 409


def test_director_fixes_a_beat_and_redraws_it(project, monkeypatch):
    from studio import director
    sid, eid = project
    started = []
    actions = [{"type": "edit_beat", "target": "SC1_B3", "field": "checks",
                "value": "yes: Are her eyes looking toward the LEFT edge of the frame, away from the camera?"},
               {"type": "redraw_beat", "target": "SC1_B3", "field": "", "value": ""}]
    for a in actions:
        director.check(sid, eid, a)
    with pytest.raises(director.Invalid):
        director.check(sid, eid, {"type": "edit_beat", "target": "SC9_B1", "field": "text", "value": "x"})
    with pytest.raises(director.Invalid):
        director.check(sid, eid, {"type": "edit_beat", "target": "SC1_B3", "field": "checks", "value": "look left"})

    def store_actions(ep):
        ep.setdefault("director", {})["messages"] = [{"role": "assistant", "content": "",
                                                      "actions": [{**a, "id": f"p{i}", "status": "proposed"}
                                                                  for i, a in enumerate(actions)]}]
    store.update_episode(sid, eid, store_actions)
    director.apply(sid, eid, "p0")
    b = beatfilm.find_beat(store.get_episode(sid, eid)["film"], "SC1_B3")[2]
    assert b["checks"] == [{"q": "Are her eyes looking toward the LEFT edge of the frame, away from the camera?",
                            "expect": True}]
    director.apply(sid, eid, "p1", submit_film=lambda step, **p: started.append((step, p)) or "job")
    assert started == [("keyframes", {"beat_ids": ["SC1_B3"], "force": True})]
    ctx = director.context(sid, eid)
    assert '"SC1_B3"' in ctx and "failed_checks" in ctx


def test_gaze_and_feelings_become_fixed_eye_checks():
    names = {"maryam": "Maryam", "hakon": "Hakon"}
    sc = {"positions": [{"id": "maryam", "side": "right"}, {"id": "hakon", "side": "left"}]}
    wide = {"present": ["maryam", "hakon"], "frame_prompt": "she turns",
            "facts": [{"who": "maryam", "looks_at": "hakon", "feeling": "shocked"},
                      {"who": "hakon", "looks_at": "maryam", "feeling": "proud"}]}
    qs = [c["q"] for c in beatfilm.all_checks(wide, names, sc)]
    assert "Are Maryam's eyes looking at Hakon (not at the camera, not elsewhere)?" in qs
    assert any("Maryam's face look eyes wide open and mouth open" in q for q in qs)
    assert beatfilm.EYE_CONTACT_Q in qs
    close = {"present": ["maryam"], "frame_prompt": "close-up", "facts": [{"who": "maryam", "looks_at": "hakon"}]}
    assert any("turned toward the LEFT side of the picture (where Hakon is)" in c["q"]
               for c in beatfilm.all_checks(close, names, sc))
    selfie = {"present": ["maryam"], "frame_prompt": "x", "facts": [{"who": "maryam", "looks_at": "camera"}]}
    assert beatfilm.EYE_CONTACT_Q not in [c["q"] for c in beatfilm.all_checks(selfie, names, sc)]
    assert beatfilm.text_to_facts("maryam -> hakon: shocked @ by the counter\nhakon -> -: proud") == [
        {"who": "maryam", "looks_at": "hakon", "feeling": "shocked", "where": "by the counter"},
        {"who": "hakon", "looks_at": "", "feeling": "proud", "where": ""}]
    door = {"present": ["hakon"], "frame_prompt": "", "facts": [{"who": "hakon", "where": "in the doorway on the LEFT"}]}
    assert "Is Hakon in the doorway on the LEFT?" in [c["q"] for c in beatfilm.all_checks(door, names, sc)]


def test_cloud_checker_judges_all_candidates_in_one_call(monkeypatch):
    calls = []

    def chat(s, role, system, user, schema, images=None, temperature=0.6):
        calls.append(images)
        return {"images": [{"n": n, "answers": [n != 2, False]} for n in range(1, len(images) + 1)]}
    monkeypatch.setattr(beatfilm, "checker_ref", lambda s: "codex:gpt")
    monkeypatch.setattr(beatfilm.llm, "chat", chat)
    checks = [{"q": "Are her eyes on him?", "expect": True}, {"q": "Any text?", "expect": False}]
    out = beatfilm.check_many({}, [(f"/x/{i}.png", checks) for i in range(4)])
    assert len(calls) == 1 and len(calls[0]) == 4
    assert out[1] == [False, False] and out[0] == [True, False]


def test_every_person_gets_a_costume_check():
    names = {"maryam": "Maryam", "hakon": "Hakon"}
    sc = {"cast": [{"id": "maryam", "wardrobe": "white T-shirt and jeans"}, {"id": "hakon", "wardrobe": "pink sports bra"}]}
    qs = [c["q"] for c in beatfilm.all_checks({"present": ["hakon"], "frame_prompt": ""}, names, sc)]
    assert any(q.startswith("Is Hakon wearing pink sports bra") for q in qs)
    assert not any("Maryam wearing" in q for q in qs)


def test_a_face_that_drifts_from_the_actor_fails(monkeypatch):
    monkeypatch.setattr(beatfilm, "likeness", lambda cx, path, present: {"hakon": 0.12, "maryam": 0.61})
    cx = type("Cx", (), {"names": {"hakon": "Hakon", "maryam": "Maryam"}})()
    cand = beatfilm._apply_likeness(cx, {"passed": True, "score": 1.0, "failed": []}, "x.png", ["hakon", "maryam"])
    assert not cand["passed"] and cand["failed"] == ["Face: Hakon does not look like the actor (0.12)"]


def test_retries_repair_the_closest_picture(project, engines, monkeypatch):
    sid, eid = project
    calls, answers = engines
    real_cfg = beatfilm.cfg
    monkeypatch.setattr(beatfilm, "cfg", lambda s: {**real_cfg(s), "rounds": 3})   # repair tries, when configured
    answers["fail_first_round"].add("SC1_B3")
    prompt = ("Keep her hairstyle, clothing, framing and lighting. Move only her eyes toward Hakon at screen LEFT.")
    def verify(settings, role, system, user, schema, **kwargs):
        assert role == "vision"
        assert "Verify reported" in system and "vision_check_evidence" in user
        assert "a0r0_" in kwargs["images"][0]
        return {"prompt": prompt}
    monkeypatch.setattr(beatfilm.llm, "chat", verify)
    beatfilm.job_keyframes(Job(), sid, eid)
    b3 = [c for c in calls["edit"] if c["stem"].startswith("SC1_B3")]
    assert len(b3) == 2 and "a0r0_" in b3[1]["images"][0]
    assert b3[1]["prompt"] == f"Edit the supplied image. {prompt}"


def test_authored_edit_prompt_keeps_its_exact_crop():
    text = ("Edit the supplied image. Keep her identity, hair, shirt, room and lighting. Turn her chest toward screen LEFT, "
            "near shoulder forward. Both eyes remain visible. Top edge just above her bun. Bottom edge at her natural waist.")
    beat = {"frame_prompt": text, "cut": True, "framing": "medium close-up", "present": ["maryam"],
            "facts": [{"who": "maryam", "facing": "right"}]}
    assert beatfilm.keyframe_prompt({}, beat, {}, {"maryam": "blue jeans"}, False) == text


def test_project_style_picks_the_picture_model(project):
    sid, _ = project
    client = TestClient(app)
    assert client.put(f"/api/s/{sid}/style", json={"film_images": "nope"}).status_code == 400
    assert client.put(f"/api/s/{sid}/style", json={"film_images": "local"}).status_code == 200
    s = beatfilm.with_project_images({}, store.get_style(sid))
    assert s["film"]["image_engine"] == "local" and beatfilm.image_engine(s) == "local"
    s = beatfilm.with_project_images({}, {"film_images": "agnes:agnes-image-2.1-flash"})
    assert s["film"]["agnes_model"] == "agnes-image-2.1-flash"


def test_looking_at_someone_behind_you_means_turning_around():
    names = {"maryam": "Maryam", "hakon": "Hakon"}
    turned = {"present": ["maryam", "hakon"], "frame_prompt": "",
              "facts": [{"who": "maryam", "looks_at": "hakon", "facing": "away", "feeling": "shocked"}]}
    qs = [c["q"] for c in beatfilm.all_checks(turned, names, {})]
    assert any(q.startswith("Has Maryam turned away from the camera") for q in qs)
    assert any("Maryam has turned around and we see Maryam's back or side" in q for q in qs)
    assert not any(q.startswith("Are Maryam's eyes") for q in qs)          # her eyes cannot be seen from behind
    reverse = {"present": ["maryam"], "frame_prompt": "", "facts": [{"who": "maryam", "looks_at": "hakon", "facing": "camera"}]}
    assert any("just past the camera" in c["q"] for c in beatfilm.all_checks(reverse, names, {}))


def test_a_failing_beat_goes_to_the_director_then_production_stops(project, engines, monkeypatch):
    sid, eid = project
    calls, answers = engines
    answers["fail_first_round"].add("SC1_B3")
    answers["always_fail"].add("SC1_B3")
    asked = []

    def director(s, user, images):
        asked.append(user)
        return {"diagnosis": "She faces the camera; he is behind her.", "frame_prompt": "She has turned round.",
                "facts": [{"who": "maryam", "looks_at": "hakon", "feeling": "shocked", "where": "", "facing": "away"}],
                "start_from": "set", "give_up": len(asked) > 1, "question": "Should she drop the mug?"}
    monkeypatch.setattr(beatfilm, "_director_llm", director)
    with pytest.raises(beatfilm.BeatStuck) as stop:
        beatfilm.job_keyframes(Job(), sid, eid)
    assert "Stopped at beat SC1_B3" in str(stop.value) and "Should she drop the mug?" in str(stop.value)
    ep = store.get_episode(sid, eid)
    b3, b4 = ep["film"]["scenes"][0]["beats"][2:4]
    assert b3["keyframe"]["status"] == "stuck" and b3["start_from"] == "set" and b3["frame_prompt"] == "She has turned round."
    assert not b4["keyframe"].get("selected")                       # nothing after the stuck beat was drawn
    assert any("kept failing" in (m.get("content") or "") for m in ep["director"]["messages"])
    # The restaged beat is drawn from the empty set (not the previous picture).
    restaged = [c for c in calls["edit"] if c["stem"].startswith("SC1_B3_a1r0")][0]
    assert "plate" in restaged["images"][0]


def test_replanning_keeps_the_costumes_and_the_director_can_start_the_film(project, monkeypatch):
    from studio import director
    sid, eid = project

    def dress(ep):
        ep["film"]["scenes"][0]["cast"][1]["costume"] = "series/x/costume_hakon.png"
        ep["film"]["scenes"] = []                     # beats removed; the costume stays in the bank
        ep["film"]["costumes"] = {"hakon": {"wardrobe": "pink sports bra", "file": "series/x/costume_hakon.png"}}
    store.update_episode(sid, eid, dress)
    seen = {}

    def chat(s, role, system, user, schema, **kw):
        seen["user"] = user
        return {"scenes": [{"title": "K", "location": "kitchen", "blocking": "", "positions": [],
                            "cast": [{"id": "hakon", "wardrobe": "a tuxedo"}],
                            "beats": [{"text": "he poses", "cut": True, "framing": "wide", "present": ["hakon"],
                                       "frame_prompt": "x", "motion": "y", "duration": 2, "facts": [], "checks": []}]}]}
    monkeypatch.setattr(beatfilm.llm, "chat", chat)
    monkeypatch.setattr(beatfilm.llm, "describe", lambda s, r: "test")
    started = []
    director.check(sid, eid, {"type": "plan_film", "target": "film", "field": "", "value": "Hakon poses."})

    def store_action(ep):
        ep.setdefault("director", {})["messages"] = [{"role": "assistant", "content": "", "actions": [
            {"type": "plan_film", "target": "film", "field": "", "value": "Hakon poses.", "id": "p0", "status": "proposed"}]}]
    store.update_episode(sid, eid, store_action)
    director.apply(sid, eid, "p0", submit_film=lambda step, **p: started.append((step, p)) or "job")
    assert started == [("make", {"brief": "Hakon poses."})]
    beatfilm.job_plan(Job(), sid, eid, "Hakon poses.")
    cast = store.get_episode(sid, eid)["film"]["scenes"][0]["cast"][0]
    assert "ALREADY DRESSED, wardrobe exactly: pink sports bra" in seen["user"]
    assert cast == {"id": "hakon", "wardrobe": "pink sports bra", "costume": "series/x/costume_hakon.png"}


def test_keyframes_end_with_a_storyboard_page(project, engines):
    sid, eid = project
    beatfilm.job_keyframes(Job(), sid, eid)
    film = store.get_episode(sid, eid)["film"]
    page = store.abs_media(film["storyboard"])
    with Image.open(page) as im:
        assert im.width > 1000 and im.height > 400          # four panels across, one row of beats plus the title


def test_geometry_fixes_impossible_looks_and_splits_big_turns():
    sc = {"positions": [{"id": "maryam", "side": "left"}, {"id": "hakon", "side": "right"}], "beats": [
        {"text": "unaware", "cut": True, "duration": 2, "present": ["maryam", "hakon"],
         "facts": [{"who": "maryam", "facing": "camera"}, {"who": "hakon", "looks_at": "maryam", "facing": "right"}]},
        {"text": "she has turned round", "cut": False, "duration": 1.5, "present": ["maryam", "hakon"],
         "facts": [{"who": "maryam", "looks_at": "hakon", "facing": "away"}, {"who": "hakon", "looks_at": "maryam"}]}]}
    beatfilm.fix_geometry(sc)
    assert sc["beats"][0]["facts"][1]["facing"] == "left"         # Hakon looks at Maryam on his left
    beatfilm.add_turns(sc)
    assert len(sc["beats"]) == 3 and sc["beats"][1]["text"].startswith("Turning")
    mid = {f["who"]: f for f in sc["beats"][1]["facts"]}
    assert mid["maryam"]["facing"] == "right" and sc["beats"][0]["duration"] == sc["beats"][1]["duration"] == 1.0
    names = {"maryam": "Maryam", "hakon": "Hakon"}
    talk = {"present": ["maryam", "hakon"], "frame_prompt": "", "facts": [
        {"who": "maryam", "looks_at": "hakon", "facing": "right"}, {"who": "hakon", "looks_at": "maryam", "facing": "left"}]}
    assert any("into each other's eyes" in c["q"] for c in beatfilm.all_checks(talk, names, sc))


def test_vivix_clips_spend_within_the_credit_budget(project, engines, monkeypatch):
    from studio import film_video
    sid, eid = project
    calls, _ = engines
    beatfilm.job_keyframes(Job(), sid, eid)
    store.save_style(sid, {**store.get_style(sid), "film_video": "vivix", "aspect": "9:16"})
    made = []

    def vivix(job, s, prompt, first, last, seconds, dest, out_size):
        made.append((bool(last), out_size))
        open(dest, "wb").write(b"mp4")
        return 3.6 if last else seconds
    monkeypatch.setattr(film_video, "render_vivix", vivix)
    monkeypatch.setattr(film_video, "vivix_quote", lambda aspect: 25)
    monkeypatch.setattr(beatfilm, "CREDIT_BUDGET", 60)                # room for two clips, the film needs three
    with pytest.raises(beatfilm.OverBudget, match="budget of 60 credits"):
        beatfilm.job_clips(Job(), sid, eid)
    film = store.get_episode(sid, eid)["film"]
    assert len(made) == 2 and made[0] == (True, (720, 1280)) and film["credits_spent"] == 50
    assert calls["clips"] == []                                        # nothing went to the local engines


def test_video_prompts_say_who_looks_at_whom():
    names = {"maryam": "Maryam", "hakon": "Hakon"}
    b = {"present": ["maryam", "hakon"], "motion": "She turns.", "facts": [{"who": "maryam", "looks_at": ""}]}
    nb = {"present": ["maryam", "hakon"], "facts": [{"who": "maryam", "looks_at": "hakon"}, {"who": "hakon", "looks_at": "maryam"}]}
    p = beatfilm.clip_prompt(b, {"look": "film"}, names, nb)
    assert "Maryam and Hakon look straight into each other's eyes" in p and "Nobody looks into the camera" in p


def test_a_clip_whose_face_drifts_is_made_once_more(project, engines, monkeypatch):
    sid, eid = project
    calls, _ = engines
    beatfilm.job_keyframes(Job(), sid, eid)
    verdicts = iter([{"ok": False, "sims": {"maryam": 0.2}, "worst": "Maryam 0.20"}] + [{"ok": True, "sims": {}, "worst": ""}] * 9)
    monkeypatch.setattr(beatfilm, "_clip_faces", lambda cx, path, b, nb: next(verdicts))
    monkeypatch.setattr(beatfilm, "_clip_clean", lambda cx, path: {"ok": True, "at": None})
    job = Job()
    beatfilm.job_clips(job, sid, eid)
    assert len(calls["clips"]) == 4                                   # three clips, the first one twice
    assert any("a face drifts from the actor" in m for m in job.log)
