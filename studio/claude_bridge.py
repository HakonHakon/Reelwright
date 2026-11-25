"""Takes rendered by Higgsfield through the user's own Claude chat.

Higgsfield grants its unlimited trial only to some client apps (Claude chat, Claude
Cowork, ChatGPT), not to Reelwright's own MCP client. So instead of calling
Higgsfield, the Takes job queues a request on the shot. The user then asks Claude
chat to "render pending takes": Claude reads the queue through Reelwright's local
MCP server (studio/mcp_server.py), generates with its own Higgsfield connector,
and hands the finished video back here.

The queue lives on the shot itself, in ``shot["takes"]["remote_pending"]``, so it
is saved and removed with the episode like everything else.
"""
from __future__ import annotations

import ipaddress
import os
import re
import socket
import uuid
from datetime import datetime, timezone
from urllib.parse import urlparse

import requests

from . import media, store

ENGINE = "higgsfield_claude"
DEFAULT_MODEL = "seedance_2_5"
MAX_SECONDS = 15.0
MAX_VIDEO_BYTES = 500 * 1024 * 1024
CLAIM_TIMEOUT_S = 30 * 60      # a claim older than this goes back to the queue
_MODEL_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")
# Higgsfield's presigned upload slots, and the CDNs its finished videos are served from.
_UPLOAD_HOSTS = ("upload.higgsfield.ai",)
_DOWNLOAD_SUFFIXES = (".higgsfield.ai", ".cloudfront.net")


class BridgeError(ValueError):
    pass


def valid_model(model: str) -> bool:
    return bool(_MODEL_RE.match(model or ""))


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _age_s(stamp: str) -> float:
    try:
        then = datetime.fromisoformat(stamp)
    except (TypeError, ValueError):
        return float("inf")
    if then.tzinfo is None:
        then = then.replace(tzinfo=timezone.utc)
    return (_now() - then).total_seconds()


def enqueue(sid: str, eid: str, shot_id: str, first_frame: str, prompt: str, seconds: float,
            aspect_ratio: str, model: str, sig: str = "", audio: str = "", mode: str = "",
            audio_role: str = "audio_references") -> dict:
    """Queue one take for Claude chat; returns the request.

    `audio` (a path) is the shot's driving audio for lip-sync: the chat uploads it and passes it to
    Higgsfield as an `audio_references` media with `mode` (e.g. seedance's 'omni_reference'), so the
    mouth follows the track at generation time instead of a local correction pass.
    """
    model = model or DEFAULT_MODEL
    if not valid_model(model):
        raise BridgeError("Choose a Higgsfield model id such as seedance_2_5.")
    request = {
        "id": "hfc_" + uuid.uuid4().hex[:16],
        "engine": ENGINE,
        "model": model,
        "prompt": prompt,
        "seconds": round(min(float(seconds or 5), MAX_SECONDS), 2),
        "aspect_ratio": aspect_ratio,
        "first_frame": store.rel(first_frame),
        "sig": sig,
        "status": "queued",
        "stage": "queued",
        "percent": 0,
        "created": _now().isoformat(timespec="seconds"),
    }
    if audio:
        request["audio"] = store.rel(audio)
        request["audio_role"] = audio_role or "audio_references"
        request["mode"] = mode or "omni_reference"

    def add(ep):
        takes = store.find_shot(ep, shot_id)["takes"]
        takes.setdefault("remote_pending", []).append(request)
    store.update_episode(sid, eid, add)
    return request


def _requests():
    """Every queued request: (sid, eid, series, episode, shot, request)."""
    for series in store.list_series():
        sid = series["id"]
        for listed in store.list_episodes(sid):
            eid = listed["id"]
            e = store.get_episode(sid, eid)
            if not e:
                continue
            for sh in e.get("shots", []):
                for req in (sh.get("takes") or {}).get("remote_pending") or []:
                    yield sid, eid, series, e, sh, req


def _locate(request_id: str):
    if not isinstance(request_id, str) or not request_id.startswith("hfc_"):
        raise BridgeError("Unknown take request id.")
    for sid, eid, _series, _e, sh, req in _requests():
        if req.get("id") == request_id:
            return sid, eid, sh["id"]
    raise BridgeError(f"No queued take {request_id}. It may be done or cancelled already.")


def _update(request_id: str, fn) -> dict:
    sid, eid, shot_id = _locate(request_id)
    found = {}

    def apply(ep):
        takes = store.find_shot(ep, shot_id)["takes"]
        for req in takes.get("remote_pending") or []:
            if req.get("id") == request_id:
                fn(req)
                found.update(req)
                return
    store.update_episode(sid, eid, apply)
    if not found:
        raise BridgeError(f"No queued take {request_id}.")
    return found


_AUDIO_TYPES = {".wav": "audio/wav", ".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".aac": "audio/aac",
                ".flac": "audio/flac", ".ogg": "audio/ogg"}


def _public(sid, eid, series, e, sh, req) -> dict:
    frame = store.abs_media(req["first_frame"])
    out = {
        "request_id": req["id"],
        "status": req.get("status", "queued"),
        "project": series.get("name") or sid,
        "episode": e.get("title") or eid,
        "shot": sh["id"],
        "model": req["model"],
        "mode": req.get("mode", ""),
        "duration_seconds": max(1, round(req["seconds"])),
        "aspect_ratio": req["aspect_ratio"],
        "prompt": req["prompt"],
        "frame_filename": os.path.basename(frame),
        "frame_content_type": "image/jpeg" if frame.lower().endswith((".jpg", ".jpeg")) else "image/png",
        "frame_exists": os.path.isfile(frame),
        "higgsfield_job_id": req.get("remote_job_id", ""),
        "stage": req.get("stage", req.get("status", "queued")),
        "percent": int(req.get("percent", 0)),
        "error": req.get("error", ""),
        "created": req.get("created", ""),
    }
    if req.get("audio"):
        audio = store.abs_media(req["audio"])
        out.update({
            "audio_filename": os.path.basename(audio),
            "audio_content_type": _AUDIO_TYPES.get(os.path.splitext(audio)[1].lower(), "audio/wav"),
            "audio_role": req.get("audio_role", "audio_references"),
            "audio_exists": os.path.isfile(audio),
        })
    return out


def listing(include_failed: bool = False) -> list[dict]:
    """Requests Claude should work on: queued ones, and claims that have gone quiet."""
    out = []
    for sid, eid, series, e, sh, req in _requests():
        status = req.get("status", "queued")
        stale = status == "claimed" and _age_s(req.get("claimed_at", "")) > CLAIM_TIMEOUT_S
        if status == "queued" or stale or (include_failed and status == "failed"):
            out.append(_public(sid, eid, series, e, sh, req))
    out.sort(key=lambda r: r["created"])
    return out


def claim(request_id: str) -> dict:
    def mark(req):
        if req.get("status") == "claimed" and _age_s(req.get("claimed_at", "")) <= CLAIM_TIMEOUT_S:
            raise BridgeError(f"Take {request_id} is already being rendered.")
        req["status"] = "claimed"
        req["stage"] = "preparing"
        req["percent"] = 5
        req["claimed_at"] = _now().isoformat(timespec="seconds")
        req.pop("error", None)
    return _update(request_id, mark)


STAGES = ("preparing", "uploading", "generating", "downloading")


def progress(request_id: str, stage: str, percent=None) -> dict:
    """Claude reports where a take is: preparing / uploading / generating / downloading, with a percent."""
    stage = (stage or "generating").strip().lower()
    if stage not in STAGES:
        raise BridgeError(f"Stage must be one of {', '.join(STAGES)}.")
    try:
        pct = max(0, min(100, int(float(percent)))) if percent is not None else None
    except (TypeError, ValueError):
        pct = None

    def mark(req):
        req["status"] = "claimed"
        req["stage"] = stage
        req["claimed_at"] = _now().isoformat(timespec="seconds")
        if pct is not None:
            req["percent"] = pct
        elif stage == "generating":
            req["percent"] = max(int(req.get("percent", 0)), 40)
    return _update(request_id, mark)


def _check_https(url: str, allowed) -> str:
    try:
        parsed = urlparse(url)
    except ValueError as exc:
        raise BridgeError("That is not a valid URL.") from exc
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host or not allowed(host):
        raise BridgeError(f"Refusing URL on {host or 'an unknown host'}: only Higgsfield's own https hosts are allowed.")
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError as exc:
        raise BridgeError(f"Could not resolve {host}.") from exc
    for info in infos:
        address = ipaddress.ip_address(info[4][0])
        if address.is_private or address.is_loopback or address.is_link_local or address.is_reserved:
            raise BridgeError(f"Refusing {host}: it resolves to a private address.")
    return url


def upload_frame(request_id: str, upload_url: str, content_type: str = "") -> dict:
    """PUT the shot's first frame to a Higgsfield presigned upload slot."""
    sid, eid, shot_id = _locate(request_id)
    e = store.get_episode(sid, eid)
    req = next(r for r in store.find_shot(e, shot_id)["takes"]["remote_pending"] if r["id"] == request_id)
    _check_https(upload_url, lambda host: host in _UPLOAD_HOSTS)
    frame = store.abs_media(req["first_frame"])
    if not os.path.isfile(frame):
        raise BridgeError("The shot's first frame is missing on disk. Cancel this take and render it again.")
    content_type = content_type or ("image/jpeg" if frame.lower().endswith((".jpg", ".jpeg")) else "image/png")
    _put_to_higgsfield(upload_url, frame, content_type, "frame")
    progress(request_id, "uploading", 20)
    return {"request_id": request_id, "uploaded_bytes": os.path.getsize(frame), "content_type": content_type}


def upload_audio(request_id: str, upload_url: str, content_type: str = "") -> dict:
    """PUT the shot's driving audio to a Higgsfield presigned upload slot (for audio-driven lip-sync)."""
    sid, eid, shot_id = _locate(request_id)
    e = store.get_episode(sid, eid)
    req = next(r for r in store.find_shot(e, shot_id)["takes"]["remote_pending"] if r["id"] == request_id)
    if not req.get("audio"):
        raise BridgeError("This take has no driving audio.")
    audio = store.abs_media(req["audio"])
    if not os.path.isfile(audio):
        raise BridgeError("The shot's audio is missing on disk. Cancel this take and render it again.")
    content_type = content_type or _AUDIO_TYPES.get(os.path.splitext(audio)[1].lower(), "audio/wav")
    _put_to_higgsfield(upload_url, audio, content_type, "audio")
    return {"request_id": request_id, "uploaded_bytes": os.path.getsize(audio), "content_type": content_type}


def _put_to_higgsfield(upload_url: str, path: str, content_type: str, what: str) -> None:
    _check_https(upload_url, lambda host: host in _UPLOAD_HOSTS)
    with open(path, "rb") as source:
        try:
            response = requests.put(upload_url, data=source, headers={"Content-Type": content_type},
                                    timeout=120, allow_redirects=False)
        except requests.RequestException as exc:
            raise BridgeError(f"Uploading the {what} failed: {exc.__class__.__name__}") from exc
    if not response.ok:
        raise BridgeError(f"Higgsfield refused the {what} upload (HTTP {response.status_code}). "
                          "Get a fresh upload slot with media_upload and try again.")


def complete(s: dict, request_id: str, video_url: str, remote_job_id: str = "", model: str = "") -> dict:
    """Download the finished video and add it to the shot as a new take."""
    sid, eid, shot_id = _locate(request_id)
    _check_https(video_url, lambda host: host.endswith(_DOWNLOAD_SUFFIXES))
    e = store.get_episode(sid, eid)
    req = next(r for r in store.find_shot(e, shot_id)["takes"]["remote_pending"] if r["id"] == request_id)
    out_dir = os.path.join(store.ep_dir(sid, eid), "takes", shot_id)
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"higgsfield_claude_{uuid.uuid4().hex[:12]}.mp4")
    try:
        with requests.get(video_url, stream=True, timeout=120, allow_redirects=False) as response:
            if not response.ok:
                raise BridgeError(f"Downloading the video failed (HTTP {response.status_code}).")
            size = 0
            with open(path, "wb") as target:
                for chunk in response.iter_content(1024 * 1024):
                    size += len(chunk)
                    if size > MAX_VIDEO_BYTES:
                        raise BridgeError("The video is larger than 500 MB.")
                    target.write(chunk)
        try:
            info = media.probe(s["ffprobe"], path)
        except Exception as exc:  # ffprobe raises different errors per failure
            raise BridgeError("The downloaded file is not a playable video.") from exc
        if not info.get("duration"):
            raise BridgeError("The downloaded file is not a playable video.")
    except BaseException:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
        raise
    item = {
        "file": store.rel(path), "engine": ENGINE,
        "model": (model if valid_model(model) else req["model"]) + " · via Claude",
        "remote_job_id": str(remote_job_id or req.get("remote_job_id") or "")[:80],
        "seed": None, "frames": max(1, round(info["duration"] * (info.get("fps") or 24))),
        "seconds": round(info["duration"], 2), "render_s": round(max(0.0, _age_s(req.get("created", "")))),
        "flags": media.qc_video(path, req["seconds"], info["duration"]),
        "first_frame": req["first_frame"], "sig": req.get("sig", ""), "created": store.now(),
    }

    def apply(ep):
        takes = store.find_shot(ep, shot_id)["takes"]
        takes["items"] = takes.get("items") or []
        takes["items"].append(item)
        takes["remote_pending"] = [r for r in takes.get("remote_pending") or [] if r.get("id") != request_id]
        if not takes["remote_pending"]:
            takes.pop("remote_pending")
    store.update_episode(sid, eid, apply)
    return {"request_id": request_id, "shot": shot_id, "take": item["file"], "seconds": item["seconds"],
            "flags": item["flags"]}


def note_job(request_id: str, remote_job_id: str) -> dict:
    """Remember Higgsfield's job id, so a later chat can resume waiting instead of resubmitting."""
    remote_job_id = str(remote_job_id or "")[:80]

    def mark(req):
        req["remote_job_id"] = remote_job_id
        req["status"] = "claimed"
        req["stage"] = "generating"
        req["percent"] = max(int(req.get("percent", 0)), 40)
        req["claimed_at"] = _now().isoformat(timespec="seconds")
    return _update(request_id, mark)


def fail(request_id: str, error: str) -> dict:
    def mark(req):
        req["status"] = "failed"
        req["stage"] = "failed"
        req["error"] = str(error or "Failed")[:500]
    return _update(request_id, mark)


def retry(request_id: str) -> dict:
    def mark(req):
        req["status"] = "queued"
        req["stage"] = "queued"
        req["percent"] = 0
        for key in ("error", "claimed_at", "remote_job_id"):
            req.pop(key, None)
    return _update(request_id, mark)


def cancel(request_id: str) -> None:
    sid, eid, shot_id = _locate(request_id)

    def apply(ep):
        takes = store.find_shot(ep, shot_id)["takes"]
        takes["remote_pending"] = [r for r in takes.get("remote_pending") or [] if r.get("id") != request_id]
        if not takes["remote_pending"]:
            takes.pop("remote_pending")
    store.update_episode(sid, eid, apply)
