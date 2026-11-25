"""Higgsfield's remote MCP connection and video-generation adapter.

OAuth tokens are kept in the owner-only Studio secrets file. This module is
deliberately narrow: Reelwright uses the provider's MCP tools for image-to-video
and keeps all episode, shot and timeline state locally.
"""
from __future__ import annotations

import base64
import hashlib
import json
import mimetypes
import os
import secrets
import threading
import time
import uuid
from urllib.parse import urlencode

import requests

from . import settings

MCP_URL = "https://mcp.higgsfield.ai/mcp"
RESOURCE = MCP_URL
AUTH_SERVER_METADATA = "https://mcp.higgsfield.ai/.well-known/oauth-authorization-server"
_SECRET_KEY = "higgsfield_mcp"
_lock = threading.RLock()
_models_cache: tuple[float, list[dict]] | None = None


class HiggsfieldError(RuntimeError):
    pass


def _secrets_path() -> str:
    return os.path.join(settings.DATA_ROOT, "secrets.json")


def _secrets_lock():
    # Share the lock with cloud.set_key so neither provider overwrites the other's
    # owner-only secrets while updating the same file.
    from . import cloud
    return cloud._lock


def _read_secret_file() -> dict:
    try:
        with open(_secrets_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _read_secrets() -> dict:
    with _secrets_lock():
        return _read_secret_file()


def _write_secrets(data: dict) -> None:
    path = _secrets_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + "." + uuid.uuid4().hex + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _record() -> dict:
    return _read_secrets().get(_SECRET_KEY, {})


def _save_record(record: dict | None) -> None:
    with _secrets_lock():
        data = _read_secret_file()
        if record is None:
            data.pop(_SECRET_KEY, None)
        else:
            data[_SECRET_KEY] = record
        _write_secrets(data)


def status() -> dict:
    record = _record()
    token = record.get("access_token")
    if not token:
        return {"connected": False, "account": None, "expires_at": None}
    return {
        "connected": True,
        "account": record.get("email") or record.get("name"),
        "expires_at": record.get("expires_at"),
    }


def disconnect() -> None:
    global _models_cache
    with _lock:
        _save_record(None)
        _models_cache = None


def begin_authorization(redirect_uri: str) -> str:
    """Register a native public OAuth client and return its PKCE authorization URL."""
    if not redirect_uri.startswith("http://127.0.0.1:") and not redirect_uri.startswith("http://localhost:"):
        raise HiggsfieldError("Higgsfield sign-in must return to Reelwright on this computer.")
    try:
        meta = requests.get(AUTH_SERVER_METADATA, timeout=15).json()
        registration_url = meta.get("registration_endpoint")
        if not registration_url:
            raise HiggsfieldError("Higgsfield did not publish an OAuth client-registration endpoint.")
        registration = requests.post(registration_url, json={
            "client_name": "Reelwright",
            "application_type": "native",
            "redirect_uris": [redirect_uri],
            "grant_types": ["authorization_code", "refresh_token"],
            "response_types": ["code"],
            "token_endpoint_auth_method": "none",
        }, timeout=20)
        registration.raise_for_status()
        client = registration.json()
        if not client.get("client_id"):
            raise HiggsfieldError("Higgsfield OAuth registration returned no client ID.")

        verifier = secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        state = secrets.token_urlsafe(32)
        with _lock:
            _save_record({
                "oauth_pending": {
                    "client_id": client["client_id"],
                    "redirect_uri": redirect_uri,
                    "code_verifier": verifier,
                    "state": state,
                    "created_at": time.time(),
                },
            })
        params = {
            "response_type": "code",
            "client_id": client["client_id"],
            "redirect_uri": redirect_uri,
            "scope": "openid email offline_access",
            "state": state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "resource": RESOURCE,
        }
        return meta["authorization_endpoint"] + "?" + urlencode(params)
    except requests.RequestException as exc:
        raise HiggsfieldError(f"Could not start Higgsfield sign-in: {exc}") from exc


def finish_authorization(code: str, state: str, error: str = "") -> None:
    if error:
        raise HiggsfieldError("Higgsfield authorization was not completed.")
    with _lock:
        record = _record()
        pending = record.get("oauth_pending") or {}
        if not pending or not secrets.compare_digest(str(pending.get("state", "")), str(state or "")):
            raise HiggsfieldError("Higgsfield sign-in state did not match. Start the connection again.")
        if time.time() - float(pending.get("created_at", 0)) > 600:
            raise HiggsfieldError("Higgsfield sign-in expired. Start the connection again.")
        meta = requests.get(AUTH_SERVER_METADATA, timeout=15).json()
        response = requests.post(meta["token_endpoint"], data={
            "grant_type": "authorization_code",
            "client_id": pending["client_id"],
            "code": code,
            "redirect_uri": pending["redirect_uri"],
            "code_verifier": pending["code_verifier"],
            "resource": RESOURCE,
        }, timeout=20)
        response.raise_for_status()
        token = response.json()
        if not token.get("access_token"):
            raise HiggsfieldError("Higgsfield token exchange returned no access token.")
        _save_record({
            "client_id": pending["client_id"],
            "redirect_uri": pending["redirect_uri"],
            "access_token": token["access_token"],
            "refresh_token": token.get("refresh_token"),
            "expires_at": time.time() + int(token.get("expires_in") or 3600),
            "scope": token.get("scope", ""),
        })


def _access_token() -> str:
    with _lock:
        record = _record()
        token = record.get("access_token")
        if token and float(record.get("expires_at") or 0) > time.time() + 60:
            return token
        refresh = record.get("refresh_token")
        if not refresh or not record.get("client_id"):
            raise HiggsfieldError("Connect Higgsfield in Studio → Video models first.")
        try:
            meta = requests.get(AUTH_SERVER_METADATA, timeout=15).json()
            response = requests.post(meta["token_endpoint"], data={
                "grant_type": "refresh_token",
                "client_id": record["client_id"],
                "refresh_token": refresh,
                "resource": RESOURCE,
            }, timeout=20)
            response.raise_for_status()
            new = response.json()
        except requests.RequestException as exc:
            raise HiggsfieldError("Higgsfield sign-in expired. Reconnect it in Studio → Video models.") from exc
        if not new.get("access_token"):
            raise HiggsfieldError("Higgsfield sign-in expired. Reconnect it in Studio → Video models.")
        record["access_token"] = new["access_token"]
        record["refresh_token"] = new.get("refresh_token") or refresh
        record["expires_at"] = time.time() + int(new.get("expires_in") or 3600)
        _save_record(record)
        return record["access_token"]


def _decode_response(response: requests.Response) -> dict:
    content_type = response.headers.get("content-type", "")
    if "text/event-stream" not in content_type:
        try:
            return response.json()
        except ValueError as exc:
            raise HiggsfieldError("Higgsfield MCP returned an unreadable response.") from exc
    values = []
    for line in response.text.splitlines():
        if line.startswith("data:"):
            data = line[5:].strip()
            if data:
                try:
                    values.append(json.loads(data))
                except ValueError:
                    continue
    if not values:
        raise HiggsfieldError("Higgsfield MCP returned an empty event stream.")
    return values[-1]


class HiggsfieldMCP:
    """Small Streamable HTTP client for the request/response tools Reelwright needs."""

    def __init__(self, token: str | None = None):
        self.token = token or _access_token()
        self.session_id = None
        self.protocol_version = "2025-11-25"
        self._next_id = 1
        self._initialize()

    def _post(self, body: dict, initialize: bool = False) -> requests.Response:
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if not initialize:
            headers["MCP-Protocol-Version"] = self.protocol_version
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        try:
            response = requests.post(MCP_URL, headers=headers, json=body, timeout=90)
        except requests.RequestException as exc:
            raise HiggsfieldError(f"Could not reach Higgsfield MCP: {exc}") from exc
        if response.status_code == 401:
            raise HiggsfieldError("Higgsfield authorization expired. Reconnect it in Studio → Video models.")
        if response.status_code >= 400:
            raise HiggsfieldError(f"Higgsfield MCP returned HTTP {response.status_code}.")
        if response.status_code == 202 or not response.content:
            return response
        return response

    def _request(self, method: str, params: dict) -> dict:
        request_id = self._next_id
        self._next_id += 1
        response = self._post({
            "jsonrpc": "2.0", "id": request_id, "method": method, "params": params,
        })
        if not response.content:
            return {}
        data = _decode_response(response)
        if data.get("error"):
            err = data["error"]
            raise HiggsfieldError(str(err.get("message") or "Higgsfield MCP request failed."))
        return data.get("result") or {}

    def _initialize(self) -> None:
        response = self._post({
            "jsonrpc": "2.0", "id": self._next_id, "method": "initialize",
            "params": {
                "protocolVersion": self.protocol_version,
                "capabilities": {},
                "clientInfo": {"name": "Reelwright", "version": "0.9.0"},
            },
        }, initialize=True)
        self._next_id += 1
        self.session_id = response.headers.get("Mcp-Session-Id")
        if response.content:
            data = _decode_response(response)
            if data.get("error"):
                raise HiggsfieldError(str(data["error"].get("message") or "Higgsfield MCP initialization failed."))
            result = data.get("result") or {}
            if result.get("protocolVersion"):
                self.protocol_version = result["protocolVersion"]
        self._post({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        result = self._request("tools/call", {"name": name, "arguments": arguments or {}})
        if result.get("isError"):
            content = result.get("content") or []
            message = " ".join(str(x.get("text", "")) for x in content if x.get("text"))
            raise HiggsfieldError(message or f"Higgsfield tool {name} failed.")
        return result


def _payload(result: dict) -> dict:
    """Unwrap MCP structuredContent or JSON content blocks without assuming one SDK shape."""
    if isinstance(result.get("structuredContent"), dict):
        return result["structuredContent"]
    for block in result.get("content") or []:
        if block.get("type") == "text":
            try:
                value = json.loads(block.get("text", ""))
                if isinstance(value, dict):
                    return value
            except (TypeError, ValueError):
                pass
    return result


def _video_models_payload(payload: dict) -> list[dict]:
    models = next((payload.get(k) for k in ("items", "models", "data", "results")
                   if isinstance(payload.get(k), list)), [])
    out = []
    for item in models:
        if not isinstance(item, dict):
            continue
        model_id = item.get("id") or item.get("model_id")
        if not model_id:
            continue
        supported = item.get("output_type") or item.get("type") or item.get("kind")
        if supported and "video" not in str(supported).lower():
            continue
        media_inputs = item.get("medias") or []
        roles = {str(role) for media in media_inputs if isinstance(media, dict)
                 for role in (media.get("roles") or [])}
        if not roles.intersection({"start_image", "image"}) or model_id == "higgsfield_preset":
            continue
        durations = item.get("durations") or []
        duration_range = item.get("duration_range") or {}
        if not durations and duration_range:
            durations = [duration_range.get("min"), duration_range.get("max")]
        out.append({
            "engine": "higgsfield",
            "id": str(model_id),
            "name": str(item.get("name") or item.get("label") or model_id) + " · Higgsfield",
            "available": True,
            "note": "",
            "durations": [d for d in durations if d is not None],
            "duration_range": duration_range,
            "aspect_ratios": item.get("aspect_ratios") or [],
            "parameters": item.get("parameters") or [],
            "medias": media_inputs,
        })
    return out


def video_models(force: bool = False) -> list[dict]:
    """Read the connected account's video-capable Higgsfield models, cached briefly."""
    global _models_cache
    if not status()["connected"]:
        return []
    if not force and _models_cache and time.time() - _models_cache[0] < 60:
        return _models_cache[1]
    try:
        payload = _payload(HiggsfieldMCP().call_tool("models_explore", {
            "action": "list", "type": "video", "input": "image", "limit": 100,
        }))
        result = _video_models_payload(payload)
        _models_cache = (time.time(), result)
        return result
    except HiggsfieldError:
        if _models_cache and time.time() - _models_cache[0] < 300:
            return _models_cache[1]
        return []


def default_video_model() -> str:
    models = video_models()
    return next((m["id"] for m in models if m["id"] == "seedance_2_5"),
                models[0]["id"] if models else "")


def _upload_frame(client: HiggsfieldMCP, path: str) -> str:
    filename = os.path.basename(path)
    content_type = mimetypes.guess_type(filename)[0] or "image/png"
    upload = _payload(client.call_tool("media_upload", {
        "filename": filename, "content_type": content_type,
    }))
    media_id = upload.get("media_id") or upload.get("id")
    upload_url = upload.get("upload_url")
    headers = upload.get("headers") or {"Content-Type": content_type}
    if not upload_url:
        urls = upload.get("upload_urls") or upload.get("uploads") or {}
        if isinstance(urls, list):
            entry = urls[0] if urls else {}
        else:
            entry = next(iter(urls.values()), {}) if isinstance(urls, dict) else {}
        media_id = media_id or entry.get("media_id") or entry.get("asset_id")
        upload_url = entry.get("upload_url") or entry.get("url")
        headers = entry.get("headers") or headers
    if not media_id or not upload_url:
        raise HiggsfieldError("Higgsfield did not return an image upload slot.")
    with open(path, "rb") as source:
        try:
            response = requests.put(upload_url, data=source, headers=headers, timeout=120)
            response.raise_for_status()
        except requests.RequestException as exc:
            raise HiggsfieldError(f"Could not upload the shot frame to Higgsfield: {exc}") from exc
    client.call_tool("media_confirm", {"media_id": media_id, "type": "image"})
    return str(media_id)


def _duration_for_model(model: str, seconds: float) -> int:
    model_data = next((m for m in video_models() if m["id"] == model), {})
    duration_range = model_data.get("duration_range") or {}
    if duration_range:
        try:
            return int(min(float(duration_range["max"]), max(float(duration_range["min"]), round(float(seconds)))))
        except (KeyError, TypeError, ValueError):
            pass
    choices = model_data.get("durations") or []
    numeric = []
    for value in choices:
        try:
            numeric.append(int(float(value)))
        except (TypeError, ValueError):
            continue
    if numeric:
        return min(numeric, key=lambda value: abs(value - seconds))
    if len(choices) >= 2:
        try:
            low, high = sorted(float(v) for v in choices[:2])
            return int(min(high, max(low, round(float(seconds)))))
        except (TypeError, ValueError):
            pass
    return max(1, min(15, round(float(seconds))))


def _find_job_id(value) -> str:
    if isinstance(value, dict):
        for key in ("job_id", "jobId"):
            item = value.get(key)
            if isinstance(item, str) and item:
                return item
        if value.get("type") == "video" and value.get("status") and isinstance(value.get("id"), str):
            return value["id"]
        jobs = value.get("jobs")
        if isinstance(jobs, list):
            for item in jobs:
                if isinstance(item, dict):
                    for key in ("job_id", "jobId", "id"):
                        if isinstance(item.get(key), str) and item[key]:
                            return item[key]
        for child in value.values():
            found = _find_job_id(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_job_id(child)
            if found:
                return found
    return ""


def _find_video_url(value) -> str:
    if isinstance(value, dict):
        for key in ("download_url", "downloadUrl", "video_url", "videoUrl", "result_url", "resultUrl", "asset_url"):
            url = value.get(key)
            if isinstance(url, str) and url.startswith("https://"):
                return url
        url = value.get("url")
        if isinstance(url, str) and url.startswith("https://") and any(
                ext in url.lower() for ext in (".mp4", ".mov", ".webm", "download", "video")):
            return url
        for child in value.values():
            found = _find_video_url(child)
            if found:
                return found
    elif isinstance(value, list):
        for child in value:
            found = _find_video_url(child)
            if found:
                return found
            if isinstance(child, str) and child.startswith("https://") and any(
                    ext in child.lower() for ext in (".mp4", ".mov", ".webm")):
                return child
    return ""


def _job_states(value) -> list[str]:
    states = []
    if isinstance(value, dict):
        for key in ("status", "state"):
            item = value.get(key)
            if isinstance(item, str):
                states.append(item.lower())
        for child in value.values():
            states.extend(_job_states(child))
    elif isinstance(value, list):
        for child in value:
            states.extend(_job_states(child))
    return states


def generate_video(job, image_path: str, prompt: str, seconds: float, model: str,
                   out_dir: str, aspect_ratio: str = "16:9"):
    """Upload the approved still, submit image-to-video and save the completed MP4 locally."""
    model_info = next((m for m in video_models() if m["id"] == model), None)
    if not model_info:
        raise HiggsfieldError("That Higgsfield video model is not available. Refresh the Video models page.")
    client = HiggsfieldMCP()
    job.check()
    frame_id = _upload_frame(client, image_path)
    job.say(f"Frame uploaded to Higgsfield. Submitting {model}…")
    started = time.monotonic()
    supported_params = {p.get("name"): p for p in model_info.get("parameters") or []}
    model_params = {
        "model": model,
        "prompt": prompt[:4000],
        "duration": _duration_for_model(model, seconds),
    }
    mode_schema = next((p for p in model_info.get("parameters") or [] if p.get("name") == "mode"), {})
    mode_options = mode_schema.get("options") or []
    if "omni_reference" in mode_options:
        # Seedance defaults to t2v, which rejects start_image. First-frame
        # generation must explicitly use the multimodal/reference mode.
        model_params["mode"] = "omni_reference"
    # Keep Higgsfield's generated audio off; Reelwright owns the soundtrack.
    if "generate_audio" in supported_params:
        model_params["generate_audio"] = False
    if "sound" in supported_params:
        choices = supported_params["sound"].get("options") or []
        model_params["sound"] = "off" if "off" in choices else False
    if "audio" in supported_params:
        model_params["audio"] = False
    media_schema = next((m for m in model_info.get("medias") or [] if m.get("type") == "image"), {})
    roles = media_schema.get("roles") or []
    role = next((candidate for candidate in ("start_image", "image") if candidate in roles),
                roles[0] if roles else "image")
    generation_params = {
        **model_params,
        "aspect_ratio": aspect_ratio,
        "medias": [{"role": role, "value": frame_id}],
    }
    quote = _payload(client.call_tool("estimate_video_cost", {"params": generation_params}))
    if quote.get("error"):
        raise HiggsfieldError(str(quote["error"]))
    quote_ref = quote.get("quote_ref")
    if not quote_ref:
        raise HiggsfieldError("Higgsfield did not return a generation quote; no video was submitted.")
    cost = quote.get("cost") or {}
    if cost.get("credits") is not None:
        job.say(f"Higgsfield estimate: {cost['credits']} credits. Submitting the quoted request…")
    submitted = _payload(client.call_tool("generate_video", {
        "params": {"ref": quote_ref},
        "context": "Animate the approved first frame for a Reelwright video shot.",
    }))
    if submitted.get("error"):
        raise HiggsfieldError(str(submitted["error"]))
    if submitted.get("unlim_choice"):
        raise HiggsfieldError(str(submitted["unlim_choice"].get("message") or
                                  "Higgsfield needs a choice between an unlimited allowance and credits."))
    job_id = _find_job_id(submitted)
    if not job_id:
        raise HiggsfieldError("Higgsfield accepted no identifiable video job.")
    job.say(f"Higgsfield job {job_id} started.")
    while True:
        job.check()
        result = _payload(client.call_tool("jobs_wait", {
            "jobs": [{"index": 0, "job_id": job_id}],
            "timeout_seconds": 15,
        }))
        url = _find_video_url(result)
        if url:
            break
        states = _job_states(result)
        if any(state in ("failed", "error", "cancelled", "canceled", "nsfw", "ip_detected") for state in states):
            raise HiggsfieldError(f"Higgsfield video job {job_id} failed.")
        if any(state in ("completed", "succeeded", "success", "done") for state in states):
            raise HiggsfieldError(f"Higgsfield video job {job_id} completed without a downloadable video.")
        job.say(f"Waiting for Higgsfield job {job_id}…")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"higgsfield_{uuid.uuid4().hex}.mp4")
    try:
        with requests.get(url, stream=True, timeout=120) as response:
            response.raise_for_status()
            with open(path, "wb") as target:
                for chunk in response.iter_content(1024 * 1024):
                    job.check()
                    if chunk:
                        target.write(chunk)
        if not os.path.getsize(path):
            raise HiggsfieldError("Higgsfield returned an empty video.")
    except BaseException:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        raise
    return path, time.monotonic() - started, model, job_id
