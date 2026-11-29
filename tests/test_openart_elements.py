"""OpenArt element videos: references instead of a first frame, form quirks, resume without paying twice, QA."""
import pytest
from PIL import Image

from studio import jobs, openart_mcp, planner, settings, store

ELEMENT_FORM = {"jsonSchema": {"anyOf": [{"type": "object", "properties": {
    "prompt": {"type": "string"},
    "duration": {"type": "integer", "minimum": 3, "maximum": 15, "default": 5},
    "aspectRatio": {"type": "string", "enum": ["16:9", "9:16", "1:1"]},
    "creationMode": {"type": "string", "const": "element"},
    "visualReferences": {"type": "array", "maxItems": 2}}}]}}


class FakeClient:
    def __init__(self):
        self.calls = []

    def call_tool(self, name, args=None):
        self.calls.append((name, args))
        if name == "openart_model_form_get":
            return {"payload": ELEMENT_FORM}
        if name == "openart_generate_video":
            return {"payload": {"historyId": "hist-1", "status": "PENDING"}}
        if name == "openart_creation_get":
            return {"payload": {"status": "COMPLETED", "resources": [{"mediaType": "video", "url": "https://cdn/x.mp4"}]}}
        raise AssertionError(name)


class FakeJob:
    def check(self): pass
    def activity(self, *a, **k): pass
    def say(self, *a): pass


class FakeResponse:
    headers = {"Content-Length": "4"}
    def __enter__(self): return self
    def __exit__(self, *a): return False
    def raise_for_status(self): pass
    def iter_content(self, n): yield b"mp4!"


@pytest.fixture
def fake(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    client = FakeClient()
    monkeypatch.setattr(openart_mcp, "_mcp_client", lambda: client)
    monkeypatch.setattr(openart_mcp, "_payload", lambda result: result["payload"])
    monkeypatch.setattr(openart_mcp, "video_models", lambda force=False: [
        {"id": "kling-3-omni", "modes": [{"mode": "image2video"}, {"mode": "element2video"}]},
        {"id": "pixverseV6", "modes": [{"mode": "image2video"}]}])
    monkeypatch.setattr(openart_mcp, "reference", lambda job, c, path, purpose="", label="": {"id": path, "label": label})
    monkeypatch.setattr(openart_mcp.requests, "get", lambda *a, **k: FakeResponse())
    monkeypatch.setattr(openart_mcp.time, "sleep", lambda s: None)
    return client


def test_element_video_sends_labelled_references_within_the_model_limit(fake, tmp_path):
    submitted = []
    path, _elapsed, model = openart_mcp.generate(
        FakeJob(), None, "They kiss.", "kling-3-omni", 2.4, "9:16", str(tmp_path / "out"), mode="element2video",
        references=[("/m.png", "@Maryam character reference"), ("/h.png", "@Hakon character reference"),
                    ("/plate.png", "Location reference")], on_submit=submitted.append)
    name, args = next(c for c in fake.calls if c[0] == "openart_generate_video")
    params = args["params"]
    assert args["mode"] == "element2video" and params["creationMode"] == "element"
    assert [r["label"] for r in params["visualReferences"]] == ["@Maryam character reference", "@Hakon character reference"]
    assert params["duration"] == 3 and params["aspectRatio"] == "9:16"         # clamped to the model's 3 s minimum
    assert submitted == ["hist-1"] and open(path, "rb").read() == b"mp4!" and model == "kling-3-omni"


def test_resume_collects_a_paid_generation_without_resubmitting(fake, tmp_path):
    openart_mcp.generate(FakeJob(), None, "x", "kling-3-omni", 5, "9:16", str(tmp_path / "out"),
                         mode="element2video", references=[("/m.png", "M")], resume_history_id="hist-9")
    assert not any(name == "openart_generate_video" for name, _ in fake.calls)
    assert ("openart_creation_get", {"historyId": "hist-9"}) in fake.calls


def test_auto_mode_prefers_an_approved_frame_then_references(fake, tmp_path):
    b = {"characters": {"m": {"id": "m", "name": "Maryam", "refs": ["photo.png"]}}, "locations": {}}
    (tmp_path / "photo.png").write_bytes(b"x")
    shot = planner.new_shot(id="S01_SH01", characters=[{"id": "m"}])
    episode = {"shots": [shot]}
    assert jobs.video_mode(episode, shot, b, "openart_mcp", "kling-3-omni") == "element2video"
    assert jobs.video_mode(episode, shot, b, "openart_mcp", "pixverseV6") == "image2video"   # no element mode
    shot["frame"] = {"candidates": [{"file": "f.png"}], "selected": 0}
    assert jobs.video_mode(episode, shot, b, "openart_mcp", "kling-3-omni") == "image2video"
    shot["video_mode"] = "element2video"
    assert jobs.video_mode(episode, shot, b, "openart_mcp", "kling-3-omni") == "element2video"
    with pytest.raises(ValueError):
        jobs.video_mode(episode, shot, b, "openart_mcp", "pixverseV6")


def test_fixed_settings_in_a_form_are_sent_as_stated():
    props = {"duration": {"type": "number", "const": 8}, "mode": {"type": "string", "const": "fast"},
             "aspectRatio": {"enum": ["16:9", "9:16"]}, "visualReferences": {"type": "array"}}
    assert openart_mcp._config_params(props, 3, "9:16") == {"duration": 8, "mode": "fast", "aspectRatio": "9:16"}


def test_identity_flags_name_the_drifting_character():
    check = {"critical": ["detector: Maryam appears 2 times"], "identity_match": False,
             "identity_similarity": {"maryam": 0.21}}
    flags = jobs.identity_flags(check)
    assert flags == ["identity: Maryam appears 2 times", "identity drift: maryam looks like its reference only 0.21"]
    assert jobs.identity_flags(None) == []


def test_image_references_are_resolved_never_silently_dropped(tmp_path, monkeypatch):
    from studio import openart_images, store
    monkeypatch.setattr(settings, "DATA_ROOT", str(tmp_path))
    ref = tmp_path / "series" / "s" / "bible" / "characters" / "m" / "refs" / "a.png"
    ref.parent.mkdir(parents=True)
    Image.new("RGB", (8, 8)).save(ref)
    rel = store.rel(str(ref))
    assert not rel.startswith("/") and openart_images.resolve_refs([rel]) == [str(ref)]
    with pytest.raises(ValueError, match="missing"):
        openart_images.resolve_refs([rel, "series/s/gone.png"])
    sent = {}
    monkeypatch.setattr(openart_mcp, "generate_images", lambda job, prompt, model, mode, count, aspect, refs, *a: sent.update(refs=refs) or [])
    openart_images.generate(FakeJob(), "openart_mcp_image", "gpt-image-2-5-flare", "image2image", "x", 1, "9:16", [rel])
    assert sent["refs"] == [str(ref)]                       # absolute, existing: the model really gets them
    with pytest.raises(ValueError, match="needs reference images"):
        openart_images.generate(FakeJob(), "openart_mcp_image", "gpt-image-2-5-flare", "image2image", "x", 1, "9:16", [])
