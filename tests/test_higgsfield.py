import json
from urllib.parse import parse_qs, urlparse

import pytest

from studio import higgsfield


class Response:
    def __init__(self, payload=None, headers=None, status_code=200, text=""):
        self.payload = payload or {}
        self.headers = headers or {}
        self.status_code = status_code
        self.text = text
        self.content = text.encode() if text else json.dumps(self.payload).encode()

    def json(self):
        return self.payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError("HTTP error")


def test_oauth_registration_and_pkce_callback(monkeypatch, tmp_path):
    monkeypatch.setattr(higgsfield.settings, "DATA_ROOT", str(tmp_path))
    calls = []

    def get(url, **_):
        assert url == higgsfield.AUTH_SERVER_METADATA
        return Response({
            "registration_endpoint": "https://mcp.higgsfield.ai/oauth2/register",
            "authorization_endpoint": "https://mcp.higgsfield.ai/oauth2/authorize",
            "token_endpoint": "https://mcp.higgsfield.ai/oauth2/token",
        })

    def post(url, **kwargs):
        calls.append((url, kwargs))
        if url.endswith("/register"):
            return Response({"client_id": "client-local"})
        return Response({"access_token": "access", "refresh_token": "refresh", "expires_in": 3600})

    monkeypatch.setattr(higgsfield.requests, "get", get)
    monkeypatch.setattr(higgsfield.requests, "post", post)
    authorization_url = higgsfield.begin_authorization("http://127.0.0.1:8020/api/higgsfield/callback")
    query = parse_qs(urlparse(authorization_url).query)
    assert query["client_id"] == ["client-local"]
    assert query["code_challenge_method"] == ["S256"]
    assert query["resource"] == [higgsfield.RESOURCE]

    pending = higgsfield._record()["oauth_pending"]
    higgsfield.finish_authorization("authorization-code", pending["state"])
    record = higgsfield._record()
    assert record["access_token"] == "access"
    assert record["refresh_token"] == "refresh"
    assert "oauth_pending" not in record
    assert higgsfield.status()["connected"] is True
    assert calls[0][1]["json"]["application_type"] == "native"
    assert calls[1][1]["data"]["code_verifier"] == pending["code_verifier"]


def test_oauth_callback_rejects_state_mismatch(monkeypatch, tmp_path):
    monkeypatch.setattr(higgsfield.settings, "DATA_ROOT", str(tmp_path))
    higgsfield._save_record({"oauth_pending": {"state": "expected", "created_at": 1}})
    with pytest.raises(higgsfield.HiggsfieldError, match="state did not match"):
        higgsfield.finish_authorization("code", "wrong")


def test_streamable_http_client_initializes_and_calls_tools(monkeypatch):
    requests_seen = []

    def post(url, headers, json, timeout):
        requests_seen.append((headers, json))
        if json["method"] == "initialize":
            return Response({"result": {"protocolVersion": "2025-11-25"}}, {"Mcp-Session-Id": "session-1"})
        if json["method"] == "notifications/initialized":
            return Response({}, status_code=202, text="")
        return Response({"result": {"structuredContent": {"models": [
            {"id": "seedance_2_5", "name": "Seedance 2.5", "type": "video"},
            {"id": "image_only", "name": "Still model", "type": "image"},
        ]}}})

    monkeypatch.setattr(higgsfield.requests, "post", post)
    client = higgsfield.HiggsfieldMCP(token="test-token")
    result = client.call_tool("models_list", {"type": "video"})
    assert result["structuredContent"]["models"][0]["id"] == "seedance_2_5"
    assert requests_seen[0][0]["Authorization"] == "Bearer test-token"
    assert "MCP-Protocol-Version" not in requests_seen[0][0]
    assert requests_seen[-1][0]["Mcp-Session-Id"] == "session-1"


def test_video_model_catalog_filters_non_video_models():
    models = higgsfield._video_models_payload({"models": [
        {"id": "seedance_2_5", "name": "Seedance 2.5", "type": "video",
         "medias": [{"type": "image", "roles": ["start_image", "end_image"]}]},
        {"id": "text_only", "name": "Text only", "type": "video", "medias": []},   # cannot start from a frame
        {"id": "flux", "name": "Flux", "type": "image", "medias": [{"type": "image", "roles": ["image"]}]},
        {"name": "Incomplete"},
    ]})
    assert [item["id"] for item in models] == ["seedance_2_5"]
    assert models[0]["engine"] == "higgsfield"
    assert "Higgsfield" in models[0]["name"]


def test_generation_uploads_frame_submits_waits_and_downloads(monkeypatch, tmp_path):
    frame = tmp_path / "approved.png"
    frame.write_bytes(b"png frame bytes")
    calls = []

    class Client:
        def __init__(self):
            pass

        def call_tool(self, name, arguments=None):
            calls.append((name, arguments or {}))
            if name == "media_upload":
                return {"structuredContent": {
                    "media_id": "media-1", "upload_url": "https://upload.example/image",
                    "headers": {"Content-Type": "image/png"},
                }}
            if name == "estimate_video_cost":
                return {"structuredContent": {"quote_ref": "quote-1", "cost": {"credits": 12}}}
            if name == "generate_video":
                return {"structuredContent": {"jobs": [{"job_id": "job-1"}]}}
            if name == "jobs_wait":
                return {"structuredContent": {"jobs": [{
                    "job_id": "job-1", "status": "completed",
                    "results": [{"url": "https://cdn.example/video.mp4"}],
                }]}}
            return {"structuredContent": {"ok": True}}

    class Download(Response):
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def iter_content(self, _):
            yield b"mp4 bytes"

    class Job:
        cancel_flag = False

        def check(self):
            pass

        def say(self, _):
            pass

    monkeypatch.setattr(higgsfield, "HiggsfieldMCP", Client)
    monkeypatch.setattr(higgsfield, "video_models", lambda: [{
        "engine": "higgsfield", "id": "seedance_2_5", "durations": [5, 10],
        "parameters": [{"name": "generate_audio"}],
        "medias": [{"type": "image", "roles": ["start_image"]}],
    }])
    monkeypatch.setattr(higgsfield.requests, "put", lambda *_, **__: Response())
    monkeypatch.setattr(higgsfield.requests, "get", lambda *_, **__: Download())
    path, _elapsed, model, job_id = higgsfield.generate_video(
        Job(), str(frame), "A performer dances.", 4, "seedance_2_5", str(tmp_path / "takes"), "9:16")

    assert open(path, "rb").read() == b"mp4 bytes"
    assert model == "seedance_2_5"
    assert job_id == "job-1"
    assert ("media_confirm", {"media_id": "media-1", "type": "image"}) in calls
    quoted = next(args for name, args in calls if name == "estimate_video_cost")["params"]
    assert quoted["duration"] == 5
    assert quoted["aspect_ratio"] == "9:16"
    assert quoted["generate_audio"] is False          # Reelwright owns the soundtrack
    assert quoted["medias"] == [{"role": "start_image", "value": "media-1"}]
    submitted = next(args for name, args in calls if name == "generate_video")
    assert submitted["params"] == {"ref": "quote-1"}, "only the quoted request is submitted"
