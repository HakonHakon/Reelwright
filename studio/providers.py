"""Video model catalogue and MiniMax's asynchronous image-to-video API."""
import base64
import mimetypes
import os
import time
import uuid

import requests

VIDEO_MODELS = [
    {"engine": "minimax_local", "id": "MiniMax-H3", "name": "MiniMax H3 · local, audio, no API fees"},
    {"engine": "ltx", "id": "ltx", "name": "LTX-2.3 · local, audio"},
    {"engine": "ltx_lipsync", "id": "ltx_lipsync", "name": "LTX-2.3 lip-sync · local, mouths follow the voiced lines"},
    {"engine": "infinitetalk", "id": "infinitetalk", "name": "InfiniteTalk · local, the speaker's mouth follows the voiced lines"},
    {"engine": "wan", "id": "wan", "name": "Wan 2.2 · local, silent"},
    {"engine": "minimax", "id": "MiniMax-Hailuo-2.3", "name": "MiniMax Hailuo 2.3 · cloud"},
    {"engine": "minimax", "id": "MiniMax-Hailuo-2.3-Fast", "name": "MiniMax Hailuo 2.3 Fast · cloud"},
    {"engine": "minimax", "id": "MiniMax-Hailuo-02", "name": "MiniMax Hailuo 02 · cloud"},
]


def engine_problem(s, engine):
    """Why an engine cannot run on this install (a readable sentence), or "" when it can."""
    if engine == "higgsfield":
        from . import higgsfield
        if not higgsfield.status()["connected"]:
            return "Connect Higgsfield from Studio → Video models to use its cloud video engines."
        if not higgsfield.video_models():
            return "Higgsfield is connected, but no video models are available to this account."
        return ""
    if engine == "ltx_lipsync":
        from . import lipsync_engine
        if not os.path.isfile(lipsync_engine.template(s)):
            return (f"LTX-2.3 lip-sync is not set up: its workflow file is missing ({s['ltx_lipsync']['template']}).")
        return ""
    if engine == "ltx":
        from . import settings as settings_mod
        template = s["ltx"]["template"]
        path = template if os.path.isabs(template) else os.path.join(settings_mod.REPO_ROOT, template)
        if not os.path.isfile(path):
            return (f"LTX-2.3 is not set up: its ComfyUI workflow file is missing ({template}). "
                    "Choose Wan 2.2 or MiniMax H3, or export your LTX image-to-video workflow from ComfyUI "
                    "(API format) to that path.")
    return ""


def validate_model(engine, model=""):
    if engine == "higgsfield_claude":
        from . import claude_bridge
        if model and not claude_bridge.valid_model(model):
            raise ValueError("Choose a Higgsfield model id such as seedance_2_5.")
        return
    if engine == "higgsfield":
        from . import higgsfield
        if not model:
            return
        if model not in {m["id"] for m in higgsfield.video_models()}:
            raise ValueError("Choose a video model available from the connected Higgsfield account.")
        return
    if engine not in {m["engine"] for m in VIDEO_MODELS}:
        raise ValueError(f"Unknown video engine: {engine}")
    if model and not any(m["engine"] == engine and m["id"] == model for m in VIDEO_MODELS):
        raise ValueError(f"Unknown {engine} model: {model}")


def minimax_generate(job, settings, first, prompt, seconds, out_dir, model=""):
    cfg = settings["minimax"]
    model = model or cfg["model"]
    validate_model("minimax", model)
    key = os.environ.get(cfg["api_key_env"], "")
    if not key:
        raise ValueError(f"Set {cfg['api_key_env']} on the Studio server to use MiniMax")
    resolution = cfg["resolution"]
    if resolution not in ("768P", "1080P"):
        raise ValueError("MiniMax resolution must be 768P or 1080P")
    duration = 6 if seconds <= 6 or resolution == "1080P" else 10
    mime = mimetypes.guess_type(first)[0] or "image/png"
    with open(first, "rb") as f:
        image = "data:" + mime + ";base64," + base64.b64encode(f.read()).decode("ascii")
    headers = {"Authorization": f"Bearer {key}"}
    base = cfg["base_url"].rstrip("/")

    def request(method, endpoint, **kwargs):
        response = requests.request(method, base + endpoint, headers=headers, timeout=60, **kwargs)
        # Do not expose request headers or the base64 image in job errors.
        if not response.ok:
            raise RuntimeError(f"MiniMax HTTP {response.status_code}")
        data = response.json()
        status = data.get("base_resp") or {}
        if status.get("status_code", 0) != 0:
            raise RuntimeError(f"MiniMax: {status.get('status_msg', 'request failed')}")
        return data

    job.check()
    started = time.monotonic()
    data = request("POST", "/video_generation", json={
        "model": model, "first_frame_image": image, "prompt": prompt[:2000],
        "duration": duration, "resolution": resolution, "prompt_optimizer": False,
    })
    task_id = data.get("task_id")
    if not task_id:
        raise RuntimeError("MiniMax returned no task ID")
    job.say(f"MiniMax task {task_id}: {model}, {duration}s. Cancellation stops local polling; the cloud task may continue.")
    deadline = started + float(cfg["timeout_seconds"])
    while time.monotonic() < deadline:
        job.check()
        status = request("GET", "/query/video_generation", params={"task_id": task_id})
        if status.get("status") == "Success":
            file_id = status.get("file_id")
            if not file_id:
                raise RuntimeError("MiniMax completed without a file ID")
            break
        if status.get("status") in ("Fail", "Failed"):
            raise RuntimeError("MiniMax video generation failed")
        for _ in range(max(1, int(float(cfg["poll_seconds"]) * 10))):
            job.check()
            time.sleep(0.1)
    else:
        raise TimeoutError(f"MiniMax task {task_id} timed out; it may still finish in the cloud")
    result = request("GET", "/files/retrieve", params={"file_id": file_id})
    url = (result.get("file") or {}).get("download_url")
    if not url or not url.startswith("https://"):
        raise RuntimeError("MiniMax returned no secure download URL")
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"minimax_{uuid.uuid4().hex}.mp4")
    try:
        with requests.get(url, stream=True, timeout=120) as response:
            response.raise_for_status()
            with open(path, "wb") as f:
                for chunk in response.iter_content(1024 * 1024):
                    job.check()
                    f.write(chunk)
        if not os.path.getsize(path):
            raise RuntimeError("MiniMax returned an empty video")
    except BaseException:
        if os.path.exists(path):
            os.unlink(path)
        raise
    return path, time.monotonic() - started, model
