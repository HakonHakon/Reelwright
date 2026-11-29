"""Takes rendered by Higgsfield through Claude chat: queue, MCP server and hand-back."""
import json
import os
import socket

import pytest

from studio import claude_bridge, mcp_server, media, settings, store


@pytest.fixture
def shot(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, "", ("93.184.216.34", 443))])
    s = store.create_series("Bridge test")
    e = store.create_episode(s["id"], "Pilot")

    def add(ep):
        ep["shots"] = [{"id": "S01_SH01", "order": 0, "takes": {"items": []}, "frame": {}}]
    store.update_episode(s["id"], e["id"], add)
    frame = os.path.join(store.ep_dir(s["id"], e["id"]), "frames", "first.png")
    os.makedirs(os.path.dirname(frame))
    with open(frame, "wb") as f:
        f.write(b"\x89PNG fake")
    return s["id"], e["id"], frame


def _queue(shot, model="seedance_2_5"):
    sid, eid, frame = shot
    return claude_bridge.enqueue(sid, eid, "S01_SH01", frame, "slow push in", 4.2, "9:16", model, "sig1")


def _pending(sid, eid):
    return store.find_shot(store.get_episode(sid, eid), "S01_SH01")["takes"].get("remote_pending", [])


def test_queue_listing_and_claim(shot):
    req = _queue(shot)
    listed = claude_bridge.listing()
    assert [r["request_id"] for r in listed] == [req["id"]]
    assert listed[0]["frame_exists"] and listed[0]["frame_content_type"] == "image/png"
    assert listed[0]["duration_seconds"] == 4 and listed[0]["aspect_ratio"] == "9:16"
    claude_bridge.claim(req["id"])
    assert claude_bridge.listing() == []          # claimed by a chat
    with pytest.raises(claude_bridge.BridgeError):
        claude_bridge.claim(req["id"])           # a second chat can't take it


def test_progress_stages_and_percent(shot):
    req = _queue(shot)
    claude_bridge.claim(req["id"])
    assert _pending(*shot[:2])[0]["stage"] == "preparing"
    claude_bridge.progress(req["id"], "generating", 73)
    r = _pending(*shot[:2])[0]
    assert r["stage"] == "generating" and r["percent"] == 73 and r["status"] == "claimed"
    claude_bridge.note_job(req["id"], "job-9")   # keeps a higher percent, moves to generating
    assert _pending(*shot[:2])[0]["percent"] == 73
    with pytest.raises(claude_bridge.BridgeError):
        claude_bridge.progress(req["id"], "teleporting", 10)
    claude_bridge.fail(req["id"], "boom")
    assert claude_bridge.listing(include_failed=True)[0]["stage"] == "failed"
    claude_bridge.retry(req["id"])
    back = claude_bridge.listing()[0]
    assert back["stage"] == "queued" and back["percent"] == 0


def test_stale_claim_returns_to_queue(shot, monkeypatch):
    req = _queue(shot)
    claude_bridge.claim(req["id"])
    monkeypatch.setattr(claude_bridge, "CLAIM_TIMEOUT_S", -1)
    assert [r["request_id"] for r in claude_bridge.listing()] == [req["id"]]


def test_upload_frame_puts_bytes_to_higgsfield_only(shot, monkeypatch):
    req = _queue(shot)
    sent = {}

    class Ok:
        ok, status_code = True, 200

    def put(url, data, headers, **_):
        sent.update(url=url, body=data.read(), headers=headers)
        return Ok()
    monkeypatch.setattr(claude_bridge.requests, "put", put)
    claude_bridge.upload_frame(req["id"], "https://upload.higgsfield.ai/u/x.png?sig=1")
    assert sent["body"] == b"\x89PNG fake" and sent["headers"]["Content-Type"] == "image/png"
    for bad in ("http://upload.higgsfield.ai/x", "https://evil.example/x", "https://127.0.0.1/x"):
        with pytest.raises(claude_bridge.BridgeError):
            claude_bridge.upload_frame(req["id"], bad)


def test_audio_is_listed_and_uploaded_for_lip_sync(shot, monkeypatch):
    sid, eid, frame = shot
    audio = os.path.join(os.path.dirname(frame), "window.wav")
    with open(audio, "wb") as f:
        f.write(b"RIFFfake")
    req = claude_bridge.enqueue(sid, eid, "S01_SH01", frame, "sing", 4, "9:16", "seedance_2_5", "s",
                                audio=audio, mode="omni_reference")
    assert req["audio_role"] == "audio_references" and req["mode"] == "omni_reference"
    listed = claude_bridge.listing()[0]
    assert listed["audio_filename"] == "window.wav" and listed["audio_content_type"] == "audio/wav"
    assert listed["audio_exists"] and listed["mode"] == "omni_reference"
    sent = {}

    class Ok:
        ok, status_code = True, 200

    def put(url, data, headers, **_):
        sent.update(url=url, body=data.read())
        return Ok()
    monkeypatch.setattr(claude_bridge.requests, "put", put)
    claude_bridge.upload_audio(req["id"], "https://upload.higgsfield.ai/a/x.wav?sig=1")
    assert sent["body"] == b"RIFFfake" and "upload.higgsfield.ai" in sent["url"]
    # a take with no audio refuses the audio upload
    plain = claude_bridge.enqueue(sid, eid, "S01_SH01", frame, "p", 4, "9:16", "seedance_2_5", "s")
    with pytest.raises(claude_bridge.BridgeError, match="no driving audio"):
        claude_bridge.upload_audio(plain["id"], "https://upload.higgsfield.ai/a/y.wav")


def test_private_address_is_refused(shot, monkeypatch):
    req = _queue(shot)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(None, None, None, "", ("10.0.0.5", 443))])
    with pytest.raises(claude_bridge.BridgeError, match="private"):
        claude_bridge.upload_frame(req["id"], "https://upload.higgsfield.ai/x")


def test_complete_downloads_and_adds_take(shot, monkeypatch):
    sid, eid, _ = shot
    req = _queue(shot)
    claude_bridge.note_job(req["id"], "job-123")

    class Stream:
        ok, status_code = True, 200
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def iter_content(self, _n): yield b"video-bytes"
    monkeypatch.setattr(claude_bridge.requests, "get", lambda *a, **k: Stream())
    monkeypatch.setattr(media, "probe", lambda *_: {"duration": 5.0, "fps": 24.0})
    monkeypatch.setattr(media, "qc_video", lambda *_: [])
    out = claude_bridge.complete({"ffprobe": "ffprobe"}, req["id"], "https://d8j0ntlcm91z4.cloudfront.net/v.mp4")
    takes = store.find_shot(store.get_episode(sid, eid), "S01_SH01")["takes"]
    assert "remote_pending" not in takes
    item = takes["items"][0]
    assert item["engine"] == "higgsfield_claude" and item["remote_job_id"] == "job-123"
    assert item["frames"] == 120 and item["first_frame"] == req["first_frame"]
    assert os.path.isfile(store.abs_media(item["file"])) and out["shot"] == "S01_SH01"


def test_complete_refuses_foreign_hosts_and_keeps_request(shot):
    sid, eid, _ = shot
    req = _queue(shot)
    with pytest.raises(claude_bridge.BridgeError):
        claude_bridge.complete({"ffprobe": "ffprobe"}, req["id"], "https://example.com/v.mp4")
    assert len(_pending(sid, eid)) == 1


def test_fail_retry_cancel(shot):
    sid, eid, _ = shot
    req = _queue(shot)
    claude_bridge.fail(req["id"], "unlimited allowance not available")
    assert claude_bridge.listing() == []
    assert claude_bridge.listing(include_failed=True)[0]["error"].startswith("unlimited")
    claude_bridge.retry(req["id"])
    assert claude_bridge.listing()[0]["status"] == "queued"
    claude_bridge.cancel(req["id"])
    assert _pending(sid, eid) == []
    with pytest.raises(claude_bridge.BridgeError):
        claude_bridge.cancel(req["id"])


def test_bad_model_is_refused(shot):
    with pytest.raises(claude_bridge.BridgeError):
        _queue(shot, model="../../etc")


def test_mcp_server_protocol(monkeypatch):
    init = mcp_server.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                              "params": {"protocolVersion": "2025-06-18"}})
    assert init["result"]["protocolVersion"] == "2025-06-18"
    assert "use_unlim" in init["result"]["instructions"]
    assert mcp_server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    assert "render EVERY queued take" in init["result"]["instructions"]
    names = {t["name"] for t in mcp_server.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]}
    assert {"list_pending_takes", "upload_take_frame", "upload_take_audio", "report_take_progress",
            "complete_take", "fail_take"} <= names

    calls = []

    def studio(method, path, body=None):
        calls.append((method, path, body))
        if path.startswith("/api/claude-bridge/takes?") or path == "/api/claude-bridge/takes":
            return []
        raise RuntimeError("No queued take hfc_x.")
    monkeypatch.setattr(mcp_server, "_call_studio", studio)
    listed = mcp_server.handle({"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                                "params": {"name": "list_pending_takes", "arguments": {}}})
    assert json.loads(listed["result"]["content"][0]["text"])["count"] == 0
    failed = mcp_server.handle({"jsonrpc": "2.0", "id": 4, "method": "tools/call",
                                "params": {"name": "complete_take",
                                           "arguments": {"request_id": "hfc_x/../y", "video_url": "https://x"}}})
    assert failed["result"]["isError"] and "hfc_x%2F..%2Fy" in calls[-1][1]


def test_bridge_endpoints_are_loopback_only(shot, monkeypatch):
    from fastapi.testclient import TestClient
    from studio import app as app_mod
    req = _queue(shot)
    client = TestClient(app_mod.app)
    assert client.get("/api/claude-bridge/takes").json()[0]["request_id"] == req["id"]
    remote = TestClient(app_mod.app, client=("203.0.113.9", 5000))
    assert remote.post(f"/api/claude-bridge/takes/{req['id']}/claim").status_code == 403
    assert client.post(f"/api/claude-bridge/takes/{req['id']}/claim").status_code == 200
    assert client.post(f"/api/claude-bridge/takes/{req['id']}/progress",
                       json={"stage": "generating", "percent": 50}).json()["percent"] == 50
    assert client.post("/api/claude-bridge/takes/hfc_nope/fail", json={"error": "x"}).status_code == 400


def test_takes_job_queues_for_claude_without_comfy(shot, monkeypatch):
    from studio import jobs
    sid, eid, frame = shot

    class NoComfy:
        def upload(self, *a):
            raise AssertionError("ComfyUI must not be used")
        free = upload
    monkeypatch.setattr(jobs, "_ctx", lambda: (settings.load(), NoComfy()))
    monkeypatch.setattr(jobs, "_gpu_prepare", lambda *a: (_ for _ in ()).throw(AssertionError("no GPU")))
    monkeypatch.setattr(jobs, "_first_frame_for", lambda *a: frame)
    monkeypatch.setattr(jobs.store, "bible", lambda _sid: {"style": {}, "characters": {}, "locations": {}, "props": []})
    monkeypatch.setattr(jobs.store, "bible_signature", lambda *a: "sig")
    monkeypatch.setattr(jobs.prompts, "motion_prompt", lambda *a: "slow push in")
    jobs.job_takes(jobs.Job("takes", "t", None, {}), sid, eid, takes=2,
                   engine_override="higgsfield_claude", model_override="kling3_0")
    pending = _pending(sid, eid)
    assert [p["model"] for p in pending] == ["kling3_0", "kling3_0"]
    assert all(p["status"] == "queued" and p["prompt"] == "slow push in" for p in pending)
    # "Render shots without takes" leaves shots that are already waiting alone.
    jobs.job_takes(jobs.Job("takes", "t", None, {}), sid, eid, engine_override="higgsfield_claude")
    assert len(_pending(sid, eid)) == 2
