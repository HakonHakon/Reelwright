import io
import wave

from fastapi.testclient import TestClient
from PIL import Image

from studio import chatgpt_plan, jobs, planner, settings, store
from studio.app import app


def make_client(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    return TestClient(app, client=("127.0.0.1", 43210))


def test_assistant_chat_returns_story_draft_without_sending_file_bytes(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    captured = {}

    def fake_chat(s, role, system, user, schema, **kwargs):
        captured.update(role=role, user=user, schema=schema)
        return {"in_scope": True, "reply": "Looks ready.", "story_draft": "A short story.", "project_name": "Short",
                "episode_title": "Pilot", "ready_to_build": True}

    monkeypatch.setattr("studio.app.llm.chat", fake_chat)
    response = client.post("/api/assistant/chat", json={
        "messages": [{"role": "user", "content": "Make a short film about a lost key."}],
        "has_music": True,
        "reference_count": 2,
    })
    assert response.status_code == 200
    assert response.json()["ready_to_build"] is True
    assert captured["role"] == "planner"
    assert "soundtrack upload" in captured["user"] and "2 reference photo" in captured["user"]


def test_assistant_chat_requires_plan_scope_for_chatgpt_model(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    monkeypatch.setattr(chatgpt_plan, "status", lambda: {"status": "connected", "sharing": False})
    response = client.post("/api/assistant/chat", json={
        "messages": [{"role": "user", "content": "Create a music video"}],
        "model_ref": "chatgpt_plan:gpt-6.1-sol",
    })
    assert response.status_code == 400
    assert "approve plan usage" in response.json()["detail"]


def test_chatgpt_sign_in_is_local_only_and_status_is_safe(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    started = {}
    monkeypatch.setattr(chatgpt_plan, "begin_sign_in", lambda **kw: started.update(kw) or {
        "attempt_id": "attempt", "status": "pending", "authorization_url": "https://auth.openai.com/test",
    })
    response = client.post("/api/chatgpt/connect")
    assert response.status_code == 200
    assert response.json() == {"attempt_id": "attempt", "status": "pending",
                               "authorization_url": "https://auth.openai.com/test"}
    assert started == {"launch_browser": False, "profile_id": "", "new_profile": False}
    assert client.get("/api/chatgpt/status").status_code == 200


def test_chatgpt_sign_in_rejects_remote_requests(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    from fastapi.testclient import TestClient
    remote = TestClient(app, client=("192.168.1.55", 43210))
    response = remote.post("/api/chatgpt/connect")
    assert response.status_code == 403


def test_assistant_create_requires_chatgpt_plan_consent_before_creating_project(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    monkeypatch.setattr(chatgpt_plan, "status", lambda: {"status": "connected", "sharing": False})
    response = client.post("/api/assistant/create", data={
        "story": "A musician walks through the rain.",
        "model_ref": "chatgpt_plan:gpt-6.1-sol",
    })
    assert response.status_code == 400
    assert client.get("/api/series").json() == []


def test_assistant_chat_runs_chatgpt_only_inside_assistant_permission(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    calls = []
    monkeypatch.setattr(chatgpt_plan, "status", lambda: {"status": "connected", "sharing": True})
    monkeypatch.setattr("studio.app.llm.chat", lambda *args, **kwargs: calls.append(chatgpt_plan._assistant_plan_use.get())
                        or {"reply": "Ready", "story_draft": "Draft", "project_name": "Film",
                            "episode_title": "Pilot", "ready_to_build": True})
    response = client.post("/api/assistant/chat", json={
        "messages": [{"role": "user", "content": "Create a music video"}],
        "model_ref": "chatgpt_plan:gpt-6.1-sol",
    })
    assert response.status_code == 200
    assert calls == [True]
    assert chatgpt_plan._assistant_plan_use.get() is False


def test_assistant_create_saves_uploads_and_queues_build(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    queued = {}

    class FakeJob:
        id = "assistant-job"
        status = "queued"

        def public(self):
            return {"id": self.id, "status": self.status}

    def submit(kind, title, fn, **params):
        queued.update(kind=kind, title=title, fn=fn, params=params)
        return FakeJob()

    monkeypatch.setattr(jobs.QUEUE, "submit", submit)
    monkeypatch.setattr("studio.app.media.probe", lambda *args, **kwargs: {
        "has_audio": True, "duration": 3.0, "video_duration": 3.0, "width": 0, "height": 0, "fps": 0,
    })
    image = io.BytesIO()
    Image.new("RGB", (32, 48), color=(40, 80, 120)).save(image, format="JPEG")
    audio = io.BytesIO()
    with wave.open(audio, "wb") as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(8000); out.writeframes(b"\0\0" * 8000)

    response = client.post("/api/assistant/create", data={
        "project_name": "Music Video",
        "episode_title": "First Cut",
        "story": "A performer walks through a rain-lit city and finds confidence in the chorus.",
        "video_engine": "infinitetalk",
        "loop_music": "true",
    }, files=[
        ("music", ("song.wav", audio.getvalue(), "audio/wav")),
        ("references", ("performer.jpg", image.getvalue(), "image/jpeg")),
    ])
    assert response.status_code == 200, response.text
    payload = response.json()
    sid, eid = payload["series"]["id"], payload["episode"]["id"]
    episode = store.get_episode(sid, eid)
    assert episode["story"].startswith("A performer")
    assert episode["music"]["file"].endswith("assistant_music.wav")
    assert episode["assistant"]["reference_files"]
    assert queued["kind"] == "assistant"
    assert queued["params"]["sid"] == sid and queued["params"]["eid"] == eid
    assert "reference_files" not in queued["params"]
    assert queued["params"]["film_mode"] is True
    assert queued["params"]["generate_frames"] is False
    assert queued["params"]["generate_sheets"] is False


def test_assistant_build_creates_film_beats_and_attaches_reference_photos_without_rendering(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Film")["id"]
    episode = store.create_episode(sid, "Pilot")
    ref_dir = tmp_path / "series" / sid / "episodes" / episode["id"] / "uploads"
    ref_dir.mkdir(parents=True)
    ref_path = ref_dir / "performer.jpg"
    ref_path.write_bytes(b"reference")
    ref_rel = store.rel(str(ref_path))
    store.update_episode(sid, episode["id"], lambda e: e.update(story="A performer finds confidence in the chorus."))
    char = store.new_character("Lead Performer", appearance="Bald performer with dark eyebrows and stubble.")
    saved_char = store.save_character(sid, char, bump=False)
    loc = store.new_location("Studio", description="A concrete music studio.")
    saved_loc = store.save_location(sid, loc, bump=False)

    monkeypatch.setattr(jobs, "_ctx", lambda: (settings.load(), None))
    monkeypatch.setattr(jobs.llm, "with_choice", lambda s, role, choice: s)
    monkeypatch.setattr(jobs.llm, "provider", lambda s, role: "ollama")
    monkeypatch.setattr(jobs.llm, "prepare", lambda *args, **kwargs: None)
    monkeypatch.setattr(jobs.llm, "chat", lambda *args, **kwargs: {
        "look": "Grounded cinematic hip-hop film stills.",
        "grade": "Cool shadow with warm practical highlights.",
        "negative": "No text, logo or watermark.",
        "aspect": "9:16",
        "music_policy": "Use the uploaded song as the sole soundtrack.",
    })
    monkeypatch.setattr(planner, "draft_bible", lambda *args, **kwargs: {"characters": [saved_char["id"]], "locations": [saved_loc["id"]]})
    monkeypatch.setattr("studio.beatfilm.plan", lambda *args, **kwargs: {
        "brief": args[1], "scenes": [{"id": "SC1", "title": "Studio", "beats": [
            {"id": "SC1_B1", "text": "Performer sings in the studio.", "duration": 4}
        ]}]
    })
    monkeypatch.setattr(jobs, "job_frames", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not render")))
    monkeypatch.setattr(jobs, "job_character_sheet", lambda *args, **kwargs: (_ for _ in ()).throw(AssertionError("must not render")))
    job = jobs.Job("assistant", "Build", None, {})
    jobs.job_assistant_build(job, sid, episode["id"], reference_files=[ref_rel], film_mode=True,
                             generate_frames=True, generate_sheets=True)
    built = store.get_episode(sid, episode["id"])
    character = store.get_character(sid, saved_char["id"])
    assert built["film"]["scenes"][0]["beats"][0]["id"] == "SC1_B1"
    assert built["film"]["director_control"] is True
    assert built.get("shots") == []
    assert character["refs"] and character["refs"][0].endswith(".jpg")
    assert built["assistant"]["status"] == "planned"
