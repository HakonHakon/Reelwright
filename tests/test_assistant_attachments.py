import io
import json
import wave

from fastapi.testclient import TestClient
from PIL import Image

from studio import assistant, jobs, planner, settings, store
from studio.app import app


def make_client(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    return TestClient(app, client=("127.0.0.1", 43210))


def jpeg():
    buf = io.BytesIO(); Image.new("RGB", (32, 48), (40, 80, 120)).save(buf, format="JPEG"); return buf.getvalue()


def wav():
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setnchannels(1); out.setsampwidth(2); out.setframerate(8000); out.writeframes(b"\0\0" * 8000)
    return buf.getvalue()


def test_chat_describes_every_attachment_and_returns_only_valid_roles(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    captured = {}

    def fake_chat(s, role, system, user, schema, **kwargs):
        captured.update(user=user, schema=schema)
        return {"in_scope": True, "reply": "Got your song and photos.", "story_draft": "Mira sings on a rooftop.",
                "project_name": "Rooftop", "episode_title": "Dawn", "ready_to_build": True,
                "attachment_roles": [{"name": "song.mp3", "role": "music"},
                                     {"name": "mira.jpg", "role": "character:Mira"},
                                     {"name": "ghost.png", "role": "music"},          # not attached: dropped
                                     {"name": "roof.jpg", "role": "launch rockets"}]}  # invalid role: dropped
    monkeypatch.setattr("studio.app.llm.chat", fake_chat)
    response = client.post("/api/assistant/chat", json={
        "messages": [{"role": "user", "content": "Use my song and these photos for a music video."}],
        "attachments": [{"name": "song.mp3", "kind": "audio", "size": 4_000_000},
                        {"name": "mira.jpg", "kind": "image", "size": 200_000},
                        {"name": "roof.jpg", "kind": "image", "size": 300_000}],
    })
    assert response.status_code == 200, response.text
    assert "song.mp3 (audio" in captured["user"] and "mira.jpg (image" in captured["user"]
    assert "attachment_roles" in captured["schema"]["properties"]
    # Every attachment gets exactly one role; a file the model skipped or mislabelled falls back to "other".
    assert response.json()["attachment_roles"] == [{"name": "song.mp3", "role": "music"},
                                                   {"name": "mira.jpg", "role": "character:Mira"},
                                                   {"name": "roof.jpg", "role": "other"}]


def test_chat_rejects_bad_attachment_metadata(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    response = client.post("/api/assistant/chat", json={
        "messages": [{"role": "user", "content": "hi"}],
        "attachments": [{"name": "x.exe", "kind": "program", "size": 1}],
    })
    assert response.status_code == 400


def test_clean_roles_keeps_known_names_and_roles():
    roles = assistant.clean_roles([{"name": "a.jpg", "role": "location"}, {"name": "a.jpg", "role": "music"},
                                   {"name": "b.wav", "role": "character:"}, {"name": "c.mp4", "role": "source_video"}],
                                  ["a.jpg", "b.wav", "c.mp4"])
    assert roles == [{"name": "a.jpg", "role": "location"}, {"name": "c.mp4", "role": "source_video"},
                     {"name": "b.wav", "role": "other"}]


def test_create_accepts_free_attachments_and_routes_them_by_role(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)
    queued = {}

    class FakeJob:
        def public(self):
            return {"id": "job", "status": "queued"}

    monkeypatch.setattr(jobs.QUEUE, "submit", lambda kind, title, fn, **params: queued.update(kind=kind, params=params) or FakeJob())
    monkeypatch.setattr("studio.app.media.probe", lambda *a, **k: {"has_audio": True, "duration": 3.0,
                                                                    "video_duration": 0, "width": 0, "height": 0, "fps": 0})
    response = client.post("/api/assistant/create", data={
        "story": "Mira and Sam sing on a rooftop at dawn.",
        "attachment_roles": json.dumps([{"name": "mira.jpg", "role": "character:Mira"},
                                        {"name": "sam.jpg", "role": "character:Sam"},
                                        {"name": "roof.jpg", "role": "location"},
                                        {"name": "song.wav", "role": "music"}]),
    }, files=[("attachments", ("mira.jpg", jpeg(), "image/jpeg")),
              ("attachments", ("sam.jpg", jpeg(), "image/jpeg")),
              ("attachments", ("roof.jpg", jpeg(), "image/jpeg")),
              ("attachments", ("song.wav", wav(), "audio/wav"))])
    assert response.status_code == 200, response.text
    sid, eid = response.json()["series"]["id"], response.json()["episode"]["id"]
    ep = store.get_episode(sid, eid)
    assert ep["music"]["file"].endswith(".wav")
    info = ep["assistant"]
    assert len(info["reference_files"]) == 2                       # character photos become references
    assert sorted(info["reference_roles"].values()) == ["character:Mira", "character:Sam"]
    assert len(info["other_files"]) == 1 and info["other_files"][0]["role"] == "location"
    assert queued["kind"] == "assistant"


def test_create_without_roles_uses_file_type(monkeypatch, tmp_path):
    client = make_client(monkeypatch, tmp_path)

    class FakeJob:
        def public(self):
            return {"id": "job", "status": "queued"}

    monkeypatch.setattr(jobs.QUEUE, "submit", lambda *a, **k: FakeJob())
    monkeypatch.setattr("studio.app.media.probe", lambda *a, **k: {"has_audio": True, "duration": 3.0,
                                                                    "video_duration": 0, "width": 0, "height": 0, "fps": 0})
    response = client.post("/api/assistant/create", data={"story": "A walk in the rain."},
                           files=[("attachments", ("me.jpg", jpeg(), "image/jpeg")),
                                  ("attachments", ("track.wav", wav(), "audio/wav"))])
    assert response.status_code == 200, response.text
    ep = store.get_episode(response.json()["series"]["id"], response.json()["episode"]["id"])
    assert ep["music"]["file"].endswith(".wav") and len(ep["assistant"]["reference_files"]) == 1


def test_build_attaches_each_photo_to_the_named_character(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    sid = store.create_series("Film")["id"]
    eid = store.create_episode(sid, "Pilot")["id"]
    up = tmp_path / "series" / sid / "episodes" / eid / "uploads"; up.mkdir(parents=True)
    (up / "a.jpg").write_bytes(b"a"); (up / "b.jpg").write_bytes(b"b")
    ra, rb = store.rel(str(up / "a.jpg")), store.rel(str(up / "b.jpg"))
    store.update_episode(sid, eid, lambda e: e.update(story="Mira and Sam sing.", assistant={
        "reference_files": [ra, rb], "reference_roles": {ra: "character:Mira", rb: "character:sam"}}))
    mira = store.save_character(sid, store.new_character("Mira", appearance="singer"), bump=False)
    sam = store.save_character(sid, store.new_character("Sam", appearance="drummer"), bump=False)
    monkeypatch.setattr(jobs, "_ctx", lambda: (settings.load(), None))
    monkeypatch.setattr(jobs.llm, "with_choice", lambda s, role, choice: s)
    monkeypatch.setattr(jobs.llm, "provider", lambda s, role: "ollama")
    monkeypatch.setattr(jobs.llm, "prepare", lambda *a, **k: None)
    monkeypatch.setattr(jobs.llm, "chat", lambda *a, **k: {"look": "x", "grade": "x", "negative": "x", "aspect": "9:16",
                                                           "music_policy": "x", "reference_notes": ""})
    monkeypatch.setattr(planner, "draft_bible", lambda *a, **k: {"characters": [mira["id"], sam["id"]], "locations": []})
    monkeypatch.setattr(planner, "plan_episode", lambda *a, **k: (
        [{"id": "S01", "summary": "x"}],
        [planner.new_shot(id="S01_SH01", scene_id="S01", characters=[{"id": mira["id"], "position": "center", "outfit": "default"}],
                          duration_s=4, duration_locked=True)], {"ok": True, "message": ""}))
    jobs.job_assistant_build(jobs.Job("assistant", "Build", None, {}), sid, eid, video_engine="infinitetalk")
    assert len(store.get_character(sid, mira["id"])["refs"]) == 1
    assert len(store.get_character(sid, sam["id"])["refs"]) == 1
