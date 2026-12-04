"""Agnes AI (agnes-ai.com): cloud image and video generation with one API key.

Docs: https://wiki.agnes-ai.com/llms.txt (international site). Everything goes to one gateway,
https://apihub.agnes-ai.com, with "Authorization: Bearer <key>":

  images  POST /v1/images/generations   agnes-image-2.5-flash / 2.1-flash / 2.0-flash (synchronous)
  video   POST /v1/videos               agnes-video-2.5-flash (720P) / agnes-video-2.5 (up to 2K), async task
          GET  /agnesapi?video_id=<id>&model_name=<model>   poll until status is completed or failed

The key is the "agnes" AI connection's key (AI models page) or AGNES_API_KEY on the server; it never appears in
errors or logs. Image references and first/last frames are sent inline as data URIs, so nothing has to be hosted.
"""
from __future__ import annotations

import base64
import io
import os
import re
import time
import uuid

import requests
from PIL import Image, ImageOps

CONN_ID = "agnes"
ROOT = "https://apihub.agnes-ai.com"
BASE_URL = ROOT + "/v1"
KEY_ENV = "AGNES_API_KEY"

IMAGE_MODELS = ["agnes-image-2.5-flash", "agnes-image-2.1-flash", "agnes-image-2.0-flash"]
DEFAULT_IMAGE_MODEL = IMAGE_MODELS[0]
IMAGE_RATIOS = {"1:1": 1, "3:4": 3 / 4, "4:3": 4 / 3, "16:9": 16 / 9, "9:16": 9 / 16, "2:3": 2 / 3, "3:2": 3 / 2,
                "21:9": 21 / 9}
# Long side of the 16:9 output at each tier; the smallest tier that covers the frame is asked for.
IMAGE_TIERS = (("1K", 1312), ("2K", 2624), ("3K", 3936), ("4K", 5248))
IMAGE_MAX_REFS = 8

VIDEO_MODELS = [
    {"engine": "agnes", "id": "agnes-video-2.5-flash",
     "name": "Agnes Video 2.5 Flash · cloud, 720P, 4-12 s (free on the Agnes trial)"},
    {"engine": "agnes", "id": "agnes-video-2.5",
     "name": "Agnes Video 2.5 · cloud, up to 2K, 4-12 s (paid per second)"},
]
DEFAULT_VIDEO_MODEL = VIDEO_MODELS[0]["id"]
VIDEO_RATIOS = {"21:9": 21 / 9, "16:9": 16 / 9, "4:3": 4 / 3, "1:1": 1, "3:4": 3 / 4, "9:16": 9 / 16}
VIDEO_SIZES = ("720P", "1080P", "1K", "2K")
MIN_SECONDS, MAX_SECONDS = 4, 12
# List prices per output second (docs, Dec 2026). Flash is $0 for default ("Angel") trial users.
PRICE_PER_SECOND = {"720P": 0.025, "1080P": 0.040, "1K": 0.040, "2K": 0.055}


FREE_VIDEO_MODELS = {"agnes-video-2.5-flash"}      # $0 while the account is on the Agnes trial


def free_video(model: str = "") -> bool:
    """True when this video model costs nothing on the trial, so the Director may start it without asking."""
    return (model or DEFAULT_VIDEO_MODEL) in FREE_VIDEO_MODELS


def free_image_source(source: str) -> bool:
    """True for the Agnes image sources (img:agnes, img:agnes:<model>): every Agnes image model is $0 on the trial."""
    if not source.startswith("img:agnes"):
        return False
    rest = source[len("img:agnes"):]
    return rest == "" or (rest.startswith(":") and rest[1:] in IMAGE_MODELS)


class AgnesError(RuntimeError):
    pass


# ── key ─────────────────────────────────────────────────────────────────

def api_key(s: dict | None = None) -> str:
    """AGNES_API_KEY, else the key saved on the first enabled Agnes AI connection that has one."""
    env = os.environ.get(KEY_ENV, "").strip()
    if env:
        return env
    from . import cloud, settings
    s = s if s is not None else settings.load()
    ids = [c["id"] for c in cloud.connections(s) if c.get("type") == "agnes" and c.get("enabled", True)]
    return next((k for k in (cloud.api_key(s, cid) for cid in [CONN_ID, *ids]) if k), "")


def status(s: dict | None = None) -> dict:
    key = api_key(s)
    return {"ready": bool(key), "source": "env" if os.environ.get(KEY_ENV, "").strip() else ("saved" if key else "")}


def _need_key(s) -> str:
    key = api_key(s)
    if not key:
        raise AgnesError("Agnes AI has no API key. Paste it into the Agnes AI connection on the AI models page "
                         f"(or set {KEY_ENV} on the Studio server).")
    return key


def _scrub(text: str) -> str:
    return re.sub(r"(sk-|ak-|Bearer\s+)[A-Za-z0-9_.\-]{8,}", "[key]", str(text or ""))[:400]


def _error(response) -> AgnesError:
    detail = ""
    try:
        data = response.json()
        err = data.get("error") if isinstance(data, dict) else None
        detail = (err.get("message") if isinstance(err, dict) else err) or (data.get("message") if isinstance(data, dict) else "") or ""
    except ValueError:
        detail = response.text[:200]
    hint = {401: " Check the Agnes API key.", 402: " The Agnes account is out of balance or quota.",
            403: " This key has no access to that model.", 429: " Agnes rate limit; try again in a minute."
            }.get(response.status_code, "")
    return AgnesError(f"Agnes AI HTTP {response.status_code}" + (f": {_scrub(detail)}" if detail else "") + hint)


def _pause(job, seconds, why):
    """Wait between retries; with a job, say so in its log and stop at once when it is cancelled (a full Agnes queue
    can mean ~40 minutes of retries, which looked like a silent, uncancellable hang)."""
    if job is None:
        time.sleep(seconds)
        return
    job.say(f"Agnes: {why}; retrying in {seconds} s (cancel to stop waiting)")
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        job.check()
        time.sleep(min(1.0, end - time.monotonic()) if end > time.monotonic() else 0)


def _request(method, url, key, retries=(10, 30, 60), timeout=120, job=None, **kwargs):
    """One call with backoff on 429/5xx (the docs ask for it); other errors are raised at once."""
    for wait in (*retries, None):
        try:
            r = requests.request(method, url, headers={"Authorization": f"Bearer {key}"}, timeout=timeout, **kwargs)
        except requests.RequestException as exc:
            if wait is None:
                raise AgnesError(f"Agnes AI is unreachable: {type(exc).__name__}") from None
            _pause(job, wait, f"unreachable ({type(exc).__name__})")
            continue
        if r.ok:
            try:
                return r.json()
            except ValueError:
                raise AgnesError("Agnes AI returned a reply that is not JSON") from None
        if r.status_code not in (429, 500, 502, 503, 504, 520, 522, 524) or wait is None:
            raise _error(r)
        _pause(job, wait, f"busy (HTTP {r.status_code}{', video queue full' if r.status_code == 503 else ''})")


def data_uri(path: str, max_side: int = 2048, quality: int = 92) -> str:
    """An image file as a JPEG data URI (upright, at most max_side px) for image refs and video keyframes."""
    with Image.open(path) as im:
        im = ImageOps.exif_transpose(im).convert("RGB")
        if max(im.size) > max_side:
            im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
        if min(im.size) < 256:                 # the video API rejects images under 256 px on a side
            scale = 256 / min(im.size)
            im = im.resize((round(im.width * scale), round(im.height * scale)), Image.Resampling.LANCZOS)
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality)
    return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _nearest(ratios: dict, width: float, height: float) -> str:
    r = float(width) / float(height)
    return min(ratios, key=lambda k: abs(ratios[k] - r))


def _aspect_value(aspect: str) -> float | None:
    m = re.match(r"^\s*(\d+(?:\.\d+)?)\s*[:x/]\s*(\d+(?:\.\d+)?)\s*$", str(aspect or ""))
    return float(m.group(1)) / float(m.group(2)) if m and float(m.group(2)) else None


# ── images ──────────────────────────────────────────────────────────────

def image_tier(width: int, height: int) -> str:
    side = max(int(width), int(height))
    return next((tier for tier, long_side in IMAGE_TIERS if long_side >= side * 0.98), IMAGE_TIERS[-1][0])


def image_body(model: str, prompt: str, width: int, height: int, refs: list[str] | None = None) -> dict:
    extra = {"response_format": "url"}
    if refs:
        extra["image"] = [data_uri(p, max_side=1536) for p in refs[:IMAGE_MAX_REFS]]
    return {"model": model or DEFAULT_IMAGE_MODEL, "prompt": str(prompt)[:8000],
            "size": image_tier(width, height), "ratio": _nearest(IMAGE_RATIOS, width, height), "extra_body": extra}


def _image_bytes(item: dict) -> bytes | None:
    if item.get("b64_json"):
        return base64.b64decode(item["b64_json"])
    url = str(item.get("url") or "")
    if url.startswith("data:") and "," in url:
        return base64.b64decode(url.split(",", 1)[1])
    if url.startswith("https://"):
        r = requests.get(url, timeout=120)
        r.raise_for_status()
        return r.content
    return None


def generate_images(s: dict, model: str, prompt: str, n: int, width: int, height: int,
                    refs: list[str] | None = None, base_url: str = "", key: str = "") -> list[bytes]:
    """n images (raw bytes, provider size) from one Agnes image model; one request per image."""
    key = key or _need_key(s)
    url = (base_url or BASE_URL).rstrip("/") + "/images/generations"
    refs = [p for p in (refs or []) if p and os.path.isfile(p)]
    out = []
    for _ in range(max(1, int(n))):
        data = _request("POST", url, key, timeout=300, json=image_body(model, prompt, width, height, refs))
        for item in data.get("data") or []:
            raw = _image_bytes(item)
            if raw:
                out.append(raw)
    if not out:
        raise AgnesError("Agnes AI returned no image")
    return out


# ── video ───────────────────────────────────────────────────────────────

def video_seconds(seconds: float) -> int:
    return max(MIN_SECONDS, min(MAX_SECONDS, int(round(float(seconds or 5) + 0.49))))


def video_body(model: str, prompt: str, seconds: float, aspect: str, size: str = "720P",
               first: str = "", last: str = "", seed: int | None = None) -> dict:
    model = model or DEFAULT_VIDEO_MODEL
    size = size if size in VIDEO_SIZES else "720P"
    if model.endswith("-flash"):
        size = "720P"                       # Flash rejects every other size
    ratio = _aspect_value(aspect)
    body = {"model": model, "prompt": str(prompt)[:4000], "seconds": str(video_seconds(seconds)),
            "size": size, "aspect_ratio": _nearest(VIDEO_RATIOS, ratio, 1) if ratio else "16:9", "n": 1}
    if first or last:
        body["mode"] = "keyframe"
        body.pop("aspect_ratio")            # Agnes: "keyframe mode cannot set aspect_ratio; output follows the input image"
        if first:
            body["first_frame"] = data_uri(first)
        if last:
            body["last_frame"] = data_uri(last)
    else:
        body["mode"] = "text"
    if seed is not None:
        body["seed"] = int(seed)
    return body


def estimate_usd(model: str, seconds: float, size: str = "720P") -> float:
    """List price; Flash costs $0 while the account is on the Agnes trial."""
    size = "720P" if (model or DEFAULT_VIDEO_MODEL).endswith("-flash") else (size if size in PRICE_PER_SECOND else "720P")
    return round(video_seconds(seconds) * PRICE_PER_SECOND[size], 3)


def generate_video(job, s: dict, first: str, prompt: str, seconds: float, out_dir: str, model: str = "",
                   aspect: str = "16:9", last: str = "", on_submit=None, resume_video_id: str = ""):
    """Render one clip from the shot's first frame (and planned end frame, when given).
    Returns (path, elapsed seconds, model, video_id)."""
    cfg = s.get("agnes") or {}
    key = _need_key(s)
    model = model or cfg.get("model") or DEFAULT_VIDEO_MODEL
    started = time.monotonic()
    video_id = resume_video_id
    if not video_id:
        job.check()
        body = video_body(model, prompt, seconds, aspect, cfg.get("size", "720P"), first, last)
        try:
            data = _request("POST", BASE_URL + "/videos", key, retries=(15, 30, 60, 120, 180) + (300,) * 7, timeout=180,
                            job=job, json=body)
        except AgnesError as exc:
            # The video docs only show https frame URLs; the image API takes data URIs. Say so plainly if the video
            # gateway refuses an inline frame, rather than a bare HTTP 400.
            if body["mode"] == "keyframe" and re.search(r"HTTP (413|415)|url|image", str(exc), re.I):
                raise AgnesError(f"{exc} (Agnes may not accept the frame sent inline; it asks for a public image "
                                 "URL for first/last frames.)") from None
            raise
        video_id = data.get("video_id") or data.get("id")
        if not video_id:
            raise AgnesError("Agnes AI returned no video_id")
        if on_submit:
            on_submit(video_id)
        job.say(f"Agnes task {video_id}: {model}, {body['seconds']} s {body['size']} {body.get('aspect_ratio', 'frame shape')} "
                f"({body['mode']}). Cancelling stops local polling; the cloud task may still finish.")
    poll = max(1.0, float(cfg.get("poll_seconds", 3)))
    deadline = started + float(cfg.get("timeout_seconds", 1800))
    last_progress = -1
    while True:
        job.check()
        data = _request("GET", ROOT + "/agnesapi", key, retries=(5, 15, 30), timeout=60,
                        params={"video_id": video_id, "model_name": model})
        state = str(data.get("status") or "").lower()
        progress = data.get("progress")
        if isinstance(progress, (int, float)) and int(progress) != last_progress and state not in ("completed", "failed"):
            last_progress = int(progress)
            job.say(f"Agnes {video_id}: {state or 'working'} {last_progress}%")
        if state in ("completed", "succeeded", "success"):
            output = data.get("output") if isinstance(data.get("output"), dict) else {}
            url = data.get("url") or output.get("url") or ""
            break
        if state in ("failed", "error", "cancelled"):
            err = data.get("error")
            reason = (err.get("message") if isinstance(err, dict) else err) or "video generation failed"
            raise AgnesError(f"Agnes AI: {_scrub(reason)}")
        if time.monotonic() > deadline:
            raise TimeoutError(f"Agnes task {video_id} timed out here; it may still finish in the cloud")
        for _ in range(int(poll * 10)):
            job.check()
            time.sleep(0.1)
    if not url or not str(url).startswith("https://"):
        raise AgnesError("Agnes AI finished without a secure video URL")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"agnes_{uuid.uuid4().hex}.mp4")
    try:
        with requests.get(url, stream=True, timeout=180) as response:
            response.raise_for_status()
            with open(path, "wb") as f:
                for chunk in response.iter_content(1024 * 1024):
                    job.check()
                    f.write(chunk)
        if not os.path.getsize(path):
            raise AgnesError("Agnes AI returned an empty video")
    except BaseException:
        if os.path.exists(path):
            os.unlink(path)
        raise
    return path, time.monotonic() - started, model, video_id
