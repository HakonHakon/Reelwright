"""Production hardening: job history survives restarts, interrupted OpenArt videos are collected, health check."""
import json

import pytest
from fastapi.testclient import TestClient

from studio import jobs, openart_mcp, planner, settings, store
from studio.app import app


@pytest.fixture
def root(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    return tmp_path


def test_jobs_are_written_to_disk_and_unfinished_ones_read_back_as_interrupted(root):
    queue = jobs.Queue()
    job = queue.submit("plan", "Plan episode", lambda job: job.say("hello from the job"))
    for _ in range(200):
        if job.status == "done":
            break
        import time; time.sleep(0.01)
    assert job.status == "done" and "hello from the job" in open(job.log_path).read()
    history = json.loads((root / "jobs" / "history.json").read_text())
    assert history[-1]["id"] == job.id and history[-1]["status"] == "done"
    # a previous server run that died mid-job
    history.append({**history[-1], "id": "old1", "status": "running", "title": "Takes"})
    (root / "jobs" / "history.json").write_text(json.dumps(history))
    restarted = jobs.Queue()
    rows = {r["id"]: r for r in restarted.list()}
    assert rows["old1"]["status"] == "interrupted" and "stopped" in rows["old1"]["error"]
    assert rows[job.id]["status"] == "done"


def test_paid_openart_video_is_collected_without_a_new_generation(root, monkeypatch):
    sid = store.create_series("Chemistry")["id"]
    eid = store.create_episode(sid, "Pilot")["id"]

    def shots(ep):
        sh = planner.new_shot(id="S01_SH01", scene_id="S01")
        sh["takes"]["openart_pending"] = {"history_id": "hist-7", "model": "kling-3-omni", "mode": "element2video",
                                          "seconds": 5, "references": ["a.png"]}
        ep["shots"] = [sh]
    store.update_episode(sid, eid, shots)
    out = root / "clip.mp4"
    out.write_bytes(b"x")
    calls = []
    monkeypatch.setattr(openart_mcp, "generate",
                        lambda job, first, prompt, model, seconds, aspect, out_dir, **kw: calls.append(kw) or (str(out), 3.0, model))
    monkeypatch.setattr(jobs.media, "probe", lambda ffprobe, path: {"duration": 5.0, "fps": 24})
    monkeypatch.setattr(jobs.media, "qc_video", lambda *a: [])
    monkeypatch.setattr(jobs, "_ctx", lambda: (settings.load(), None))
    assert jobs.openart_pending(store.get_episode(sid, eid))[0]["history_id"] == "hist-7"
    jobs.job_resume_openart(jobs.Job("takes", "Collect", None, {}), sid, eid)
    assert calls == [{"mode": "element2video", "resume_history_id": "hist-7"}]
    takes = store.find_shot(store.get_episode(sid, eid), "S01_SH01")["takes"]
    assert "openart_pending" not in takes and takes["items"][0]["resumed"] and takes["items"][0]["mode"] == "element2video"


def test_health_reports_storage_and_unfinished_openart_work(root, monkeypatch):
    monkeypatch.setattr("studio.app.comfy_mod.Comfy.alive", lambda self: False)
    monkeypatch.setattr(openart_mcp, "status", lambda: {"connected": True})
    client = TestClient(app, client=("127.0.0.1", 43210))
    data = client.get("/api/health").json()
    assert data["ok"] and data["checks"]["storage"]["ok"] and data["checks"]["comfy"]["ok"] is False
    assert data["checks"]["openart_pending"] == {"ok": True, "count": 0, "episodes": []}
