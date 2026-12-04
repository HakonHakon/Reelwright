"""Agnes AI: one API key for cloud images (img:agnes:...) and the "agnes" video engine. All HTTP is mocked."""
import base64
import io
import json
import os

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio import agnes, cloud, jobs, planner, providers, settings, store
from studio.app import app

KEY = "ak-test-SECRET1234567890"


def png(w=320, h=180, color=(200, 30, 30)):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), color).save(buf, "PNG")
    return buf.getvalue()


class Resp:
    def __init__(self, data=None, status=200, content=b""):
        self._data, self.status_code, self.ok = data, status, status < 400
        self.text = json.dumps(data) if data is not None else ""
        self.content = content

    def json(self):
        if self._data is None:
            raise ValueError("no json")
        return self._data

    def raise_for_status(self):
        if not self.ok:
            raise RuntimeError(self.status_code)

    def iter_content(self, _size):
        yield self.content

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Job:
    def __init__(self):
        self.lines = []

    def check(self):
        pass

    def say(self, line):
        self.lines.append(line)


@pytest.fixture
def s(monkeypatch):
    monkeypatch.delenv("AGNES_API_KEY", raising=False)
    cloud.set_key("agnes", KEY)
    cfg = settings._deep_merge(settings.DEFAULTS, {"agnes": {"poll_seconds": 1}})
    return cfg


@pytest.fixture
def http(monkeypatch):
    log, replies = [], []

    def request(method, url, headers=None, timeout=None, **kw):
        log.append({"method": method, "url": url, "headers": headers, **kw})
        return replies.pop(0)

    def get(url, **kw):
        log.append({"method": "GET", "url": url, **kw})
        return replies.pop(0)
    monkeypatch.setattr(agnes.requests, "request", request)
    monkeypatch.setattr(agnes.requests, "get", get)
    monkeypatch.setattr(agnes.time, "sleep", lambda *_: None)
    return log, replies


def test_agnes_connection_is_offered_even_after_the_user_saved_their_own_list():
    saved = {"ai_connections": [{"id": "codex", "name": "Codex", "type": "codex", "base_url": "http://localhost/codex",
                                 "api_key_env": "", "text_model": "x", "image_model": "", "max_refs": 0,
                                 "extra_models": "", "enabled": True}]}
    conns = cloud.connections(settings._deep_merge(settings.DEFAULTS, saved))
    agnes_conn = next(c for c in conns if c["id"] == "agnes")
    assert agnes_conn["type"] == "agnes" and agnes_conn["base_url"] == "https://apihub.agnes-ai.com/v1"
    assert agnes_conn["api_key_env"] == "AGNES_API_KEY"
    # validated like every other connection, so the AI models page can save it back unchanged
    assert cloud.validate_connections([agnes_conn])[0]["type"] == "agnes"


def test_image_choices_list_the_three_free_agnes_models_once_a_key_is_saved(s):
    image = [c for c in cloud.choices(s, [])["image"] if c["conn"] == "agnes"]
    assert [c["source"] for c in image] == ["img:agnes:agnes-image-2.5-flash", "img:agnes:agnes-image-2.1-flash",
                                            "img:agnes:agnes-image-2.0-flash"]
    assert all(c["ready"] for c in image)


def test_image_request_shape_refs_as_data_uris_and_project_size(s, http, tmp_path):
    log, replies = http
    ref = tmp_path / "ref.png"
    ref.write_bytes(png())
    replies += [Resp({"data": [{"url": "https://cdn.agnes/out.png"}]}), Resp(content=png(1312, 736))]
    out = cloud.generate_images(s, "img:agnes:agnes-image-2.1-flash", "a red room", 1, 1280, 720, [str(ref)])
    post = log[0]
    assert post["method"] == "POST" and post["url"] == "https://apihub.agnes-ai.com/v1/images/generations"
    assert post["headers"] == {"Authorization": f"Bearer {KEY}"}
    body = post["json"]
    assert body["model"] == "agnes-image-2.1-flash" and body["size"] == "1K" and body["ratio"] == "16:9"
    assert body["extra_body"]["response_format"] == "url"
    assert body["extra_body"]["image"][0].startswith("data:image/jpeg;base64,")
    assert "response_format" not in body          # the docs say it must not sit at the top level
    assert Image.open(io.BytesIO(out[0])).size == (1280, 720)


def test_image_tiers_follow_the_frame_size():
    assert agnes.image_tier(1280, 720) == "1K"
    assert agnes.image_tier(1920, 1080) == "2K"
    assert agnes.image_tier(1080, 1920) == "2K"
    assert agnes.image_tier(8000, 4000) == "4K"


def test_image_base64_reply_and_one_request_per_image(s, http):
    log, replies = http
    b64 = base64.b64encode(png(736, 1312)).decode()
    replies += [Resp({"data": [{"b64_json": b64}]}), Resp({"data": [{"b64_json": b64}]})]
    out = cloud.generate_images(s, "img:agnes", "portrait", 2, 720, 1280)
    assert len(out) == 2 and len(log) == 2
    assert log[0]["json"]["model"] == "agnes-image-2.5-flash" and log[0]["json"]["ratio"] == "9:16"
    assert "image" not in log[0]["json"]["extra_body"]


def test_errors_are_readable_and_never_contain_the_key(s, http):
    log, replies = http
    replies += [Resp({"error": {"message": f"Invalid token Bearer {KEY}"}}, 401)]
    with pytest.raises(cloud.CloudError) as err:
        cloud.generate_images(s, "img:agnes", "x", 1, 64, 64)
    assert "401" in str(err.value) and KEY not in str(err.value) and "Check the Agnes API key" in str(err.value)


def test_busy_service_is_retried_with_backoff(s, http):
    log, replies = http
    replies += [Resp({"error": {"message": "busy"}}, 503), Resp({"data": [{"b64_json": base64.b64encode(png()).decode()}]})]
    assert cloud.generate_images(s, "img:agnes", "x", 1, 320, 180)
    assert len(log) == 2


def test_video_keyframe_task_polls_with_model_name_and_downloads(s, http, tmp_path):
    log, replies = http
    first, last = tmp_path / "first.png", tmp_path / "last.png"
    first.write_bytes(png())
    last.write_bytes(png(color=(0, 0, 200)))
    replies += [Resp({"id": "task_1", "task_id": "task_1", "video_id": "video_9", "status": "queued", "progress": 0}),
                Resp({"status": "in_progress", "progress": 40}),
                Resp({"status": "completed", "progress": 100, "url": "https://cdn.agnes/v.mp4"}),
                Resp(content=b"mp4data")]
    submitted = []
    path, _elapsed, model, video_id = agnes.generate_video(
        Job(), s, str(first), "She turns to the window.", 3.2, str(tmp_path / "takes"),
        "agnes-video-2.5-flash", "16:9", last=str(last), on_submit=submitted.append)
    create = log[0]["json"]
    assert log[0]["url"] == "https://apihub.agnes-ai.com/v1/videos"
    assert create["mode"] == "keyframe" and create["seconds"] == "4" and create["size"] == "720P"
    assert "aspect_ratio" not in create and create["n"] == 1      # keyframe output follows the frame
    assert create["first_frame"].startswith("data:image/jpeg;base64,")
    assert create["last_frame"].startswith("data:image/jpeg;base64,")
    for forbidden in ("width", "height", "num_frames", "fps", "images"):
        assert forbidden not in create
    assert log[1]["url"] == "https://apihub.agnes-ai.com/agnesapi"
    assert log[1]["params"] == {"video_id": "video_9", "model_name": "agnes-video-2.5-flash"}
    assert submitted == ["video_9"] and video_id == "video_9" and model == "agnes-video-2.5-flash"
    assert open(path, "rb").read() == b"mp4data"


def test_video_failure_reports_the_agnes_reason(s, http, tmp_path):
    log, replies = http
    first = tmp_path / "first.png"
    first.write_bytes(png())
    replies += [Resp({"video_id": "video_1", "status": "queued"}),
                Resp({"status": "failed", "error": {"message": "Invalid reference media"}})]
    with pytest.raises(agnes.AgnesError, match="Invalid reference media"):
        agnes.generate_video(Job(), s, str(first), "x", 5, str(tmp_path), "agnes-video-2.5", "9:16")


def test_video_body_limits():
    flash = agnes.video_body("agnes-video-2.5-flash", "p", 30, "2.39:1", size="2K")
    assert flash["seconds"] == "12" and flash["size"] == "720P" and flash["aspect_ratio"] == "21:9"
    assert flash["mode"] == "text" and "first_frame" not in flash
    pro = agnes.video_body("agnes-video-2.5", "p", 1, "4:5", size="1080P")
    assert pro["seconds"] == "4" and pro["size"] == "1080P" and pro["aspect_ratio"] == "3:4"
    assert agnes.estimate_usd("agnes-video-2.5", 8, "2K") == 0.44


def test_engine_needs_the_key(monkeypatch):
    monkeypatch.delenv("AGNES_API_KEY", raising=False)
    cfg = settings.load()
    assert "Agnes AI connection" in providers.engine_problem(cfg, "agnes")
    monkeypatch.setenv("AGNES_API_KEY", KEY)
    assert providers.engine_problem(cfg, "agnes") == ""
    providers.validate_model("agnes", "agnes-video-2.5")
    with pytest.raises(ValueError):
        providers.validate_model("agnes", "agnes-video-v2.0")      # retired 2026-09-25


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "SETTINGS_PATH", str(tmp_path / "settings.json"))
    return TestClient(app)


def test_key_is_saved_privately_from_the_ai_models_page_and_unlocks_the_engine(client, monkeypatch):
    monkeypatch.delenv("AGNES_API_KEY", raising=False)
    view = client.put("/api/ai/agnes/key", json={"key": KEY}).json()
    conn = next(c for c in view["connections"] if c["id"] == "agnes")
    assert conn["key"] == "saved" and KEY not in json.dumps(view)
    models = {(m["engine"], m["id"]): m for m in client.get("/api/models").json()}
    assert models[("agnes", "agnes-video-2.5-flash")]["available"] is True


def test_takes_render_with_agnes_without_comfyui(client, monkeypatch):
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    eid = client.post(f"/api/s/{sid}/episodes", json={"title": "Pilot"}).json()["id"]
    sh = planner.new_shot(id="S01_SH01", order=0)
    store.update_episode(sid, eid, lambda e: e["shots"].append(sh))
    monkeypatch.setenv("AGNES_API_KEY", KEY)
    monkeypatch.setattr(jobs, "_gpu_prepare", lambda *a: pytest.fail("Cloud rendering must not require ComfyUI"))
    monkeypatch.setattr(jobs, "_first_frame_for", lambda *a: os.path.join(settings.DATA_ROOT, "first.png"))
    calls = []

    def fake(job, s, first, prompt, seconds, out_dir, model, aspect, last=""):
        calls.append((model, aspect, last))
        return os.path.join(settings.DATA_ROOT, "agnes.mp4"), 3, model, "video_7"
    monkeypatch.setattr(jobs.agnes, "generate_video", fake)
    monkeypatch.setattr(jobs.media, "probe", lambda *a: {"duration": 4, "fps": 24})
    monkeypatch.setattr(jobs.media, "qc_video", lambda *a: [])
    jobs.job_takes(jobs.Job("takes", "t", None, {}), sid, eid, force=True, takes=1,
                   engine_override="agnes", model_override="agnes-video-2.5-flash")
    assert calls == [("agnes-video-2.5-flash", "16:9", "")]
    item = store.get_episode(sid, eid)["shots"][0]["takes"]["items"][-1]
    assert item["engine"] == "agnes" and item["remote_job_id"] == "video_7" and item["cost_usd_list"] == 0.1


def test_only_the_trial_models_count_as_free():
    assert agnes.free_video("agnes-video-2.5-flash") and agnes.free_video("")
    assert not agnes.free_video("agnes-video-2.5")
    assert agnes.free_image_source("img:agnes") and agnes.free_image_source("img:agnes:agnes-image-2.1-flash")
    assert not agnes.free_image_source("img:agnes:agnes-image-9") and not agnes.free_image_source("img:openai:gpt-image")


def test_autopilot_keeps_free_agnes_takes_and_localizes_paid_ones(client, monkeypatch):
    from studio import app as studio_app
    monkeypatch.setenv("AGNES_API_KEY", KEY)
    sid = client.post("/api/series", json={"name": "Film"}).json()["id"]
    eid = client.post(f"/api/s/{sid}/episodes", json={"title": "Pilot"}).json()["id"]
    store.update_episode(sid, eid, lambda e: e["shots"].extend([
        planner.new_shot(id="S01_SH01", order=0, engine="agnes", video_model="agnes-video-2.5-flash"),
        planner.new_shot(id="S01_SH02", order=1, engine="agnes", video_model="agnes-video-2.5")]))
    monkeypatch.setattr(studio_app.movie_director, "chat_event", lambda *a, **k: None)
    studio_app._movie_autopilot_localize(sid, eid, store.get_episode(sid, eid))
    engines = {s["id"]: s["engine"] for s in store.get_episode(sid, eid)["shots"]}
    assert engines["S01_SH01"] == "agnes" and engines["S01_SH02"] != "agnes"
