"""Video model catalogue and MiniMax's asynchronous image-to-video API."""
import base64
import mimetypes
import os
import re
import time
import uuid

import requests

from . import agnes

VIDEO_MODELS = [
    {"engine": "minimax_local", "id": "MiniMax-H3", "name": "MiniMax H3 · local, audio, no API fees"},
    {"engine": "ltx", "id": "ltx", "name": "LTX-2.3 · local, audio"},
    {"engine": "ltx_lipsync", "id": "ltx_lipsync", "name": "LTX-2.3 lip-sync · local, mouths follow the voiced lines"},
    {"engine": "infinitetalk", "id": "infinitetalk", "name": "InfiniteTalk · local, the speaker's mouth follows the voiced lines"},
    {"engine": "wan", "id": "wan", "name": "Wan 2.2 · local, silent"},
    {"engine": "wan_fun_control", "id": "wan_fun_control", "name": "Wan Fun Control · local, 3D camera depth"},
    {"engine": "wan_animate", "id": "wan_animate", "name": "Wan 2.2 Animate · local, copies a reference video's movement (dance)"},
    {"engine": "minimax", "id": "MiniMax-Hailuo-2.3", "name": "MiniMax Hailuo 2.3 · cloud"},
    {"engine": "minimax", "id": "MiniMax-Hailuo-2.3-Fast", "name": "MiniMax Hailuo 2.3 Fast · cloud"},
    {"engine": "minimax", "id": "MiniMax-Hailuo-02", "name": "MiniMax Hailuo 02 · cloud"},
    *agnes.VIDEO_MODELS,
]


LIPSYNC_ENGINES = {"infinitetalk", "ltx_lipsync"}
DIALOGUE_ENGINE = "infinitetalk"
MOTION_ENGINE = "wan"


def is_voiceover(shot: dict, line: dict) -> bool:
    """A line heard over the picture (narration, inner voice): nobody on screen mouths it, even when the narrator is
    the person we see walking."""
    return bool(line.get("voiceover") or shot.get("voiceover"))


def on_screen_speech(shot: dict) -> bool:
    """True when someone visible in the shot speaks one of its lines (off-screen speakers and voice-over lines are
    not lip-synced)."""
    cast = {str(c.get("id") or "") for c in shot.get("characters") or []}
    return any((d.get("line") or "").strip() and str(d.get("speaker") or "") in cast and not is_voiceover(shot, d)
               for d in shot.get("dialogue") or [])


SINGING = re.compile(r"\b(?:sings?|singing|sung|lip[- ]?syncs?|lip[- ]?syncing|mouths? (?:the |every )?(?:words|lyrics)|"
                     r"performs? the (?:song|verse|chorus|hook|bridge)|raps?|rapping|belts? out)\b", re.I)


def shot_sings(shot: dict) -> bool:
    """A performer on screen sings this shot's window of the song. An explicit `sings` flag wins; otherwise the action
    must say so. Before, every shot with a character in a song video counted as singing, so walk, run and dance
    shots went to the talking-head lip-sync model (driven by silence) and moved stiffly."""
    if not shot.get("characters"):
        return False
    if shot.get("sings") is not None:
        return bool(shot.get("sings"))
    return bool(SINGING.search(shot.get("action") or ""))


def needs_lipsync(shot: dict, lip_sync_to_song: bool = False) -> bool:
    return on_screen_speech(shot) or (lip_sync_to_song and shot_sings(shot))


def choose_engine(shot: dict, chosen: str, model: str = "", lip_sync_to_song: bool = False) -> tuple[str, str, str]:
    """(engine, model, reason) for one shot. A lip-sync engine is used only where a face must follow a voice
    (on-screen dialogue, or a performer singing the uploaded song); every other shot (walking, dancing, b-roll,
    voice-over) uses a motion engine, and on-screen dialogue always goes to a lip-sync engine because cloud video
    models cannot follow our voice files."""
    speaks = on_screen_speech(shot)
    sings = lip_sync_to_song and shot_sings(shot)
    if chosen in LIPSYNC_ENGINES:
        if speaks or sings:
            return chosen, model, "lip-sync: a face on screen follows the " + ("voice" if speaks else "song")
        return MOTION_ENGINE, "", "no one speaks or sings on screen, so a motion engine replaces lip-sync"
    if speaks:
        return DIALOGUE_ENGINE, "", "on-screen dialogue needs lip-sync to the voiced line"
    return chosen, model, "chosen video engine"


def engine_problem(s, engine):
    """Why an engine cannot run on this install (a readable sentence), or "" when it can."""
    if engine == 'wan_fun_control':
        from .comfy import Comfy
        try:
            c = Comfy(s['comfy_host'], timeout=5)
            required = ['Wan22FunControlToVideo', 'DepthAnythingV2Preprocessor']
            missing = [node for node in required if not c.has_node(node)]
            models = c.options('UNETLoader', 'unet_name')
            missing += [name for name in ('wan2.2_fun_control_high_noise_14B_fp8_scaled.safetensors',
                                          'wan2.2_fun_control_low_noise_14B_fp8_scaled.safetensors') if name not in models]
            return 'Wan Fun Control is missing: ' + ', '.join(missing) if missing else ''
        except (requests.RequestException, ValueError):
            return 'Connect local ComfyUI to check the installed Wan Fun Control models.'
    if engine == "higgsfield":
        from . import higgsfield
        if not higgsfield.status()["connected"]:
            return "Connect Higgsfield from Studio → Video models to use its cloud video engines."
        if not higgsfield.video_models():
            return "Higgsfield is connected, but no video models are available to this account."
        return ""
    if engine == "agnes":
        from . import agnes
        if not agnes.status(s)["ready"]:
            return "Paste your Agnes AI API key into the Agnes AI connection on the AI models page."
        return ""
    if engine == "openart":
        from . import openart
        state = openart.status()
        if not state["installed"]:
            return "Install the OpenArt CLI from Studio → Models, then restart Reelwright."
        if not state["connected"]:
            return state.get("note") or "Sign in to OpenArt from Studio → Models first."
        try:
            if not openart.video_models():
                return "OpenArt is connected, but no image-to-video models are available to this account."
        except openart.OpenArtError as exc:
            return str(exc)
        return ""
    if engine == "openart_mcp":
        from . import openart_mcp
        if not openart_mcp.status()["connected"]:
            return "Connect OpenArt MCP from Studio → Video models to use its paid video engines."
        try:
            if not openart_mcp.video_models():
                return "OpenArt MCP is connected, but no first-frame video models are available."
        except openart_mcp.OpenArtMCPError as exc:
            return str(exc)
        return ""
    if engine == "wan_animate":
        from . import comfy
        a = s["wan_animate"]
        try:
            c = comfy.Comfy(s["comfy_host"], timeout=5)
            missing = [x for x, (node, field) in ((a["unet"], ("UNETLoader", "unet_name")),
                                                 (a["person_detector"], ("UNETLoader", "unet_name")),
                                                 (a["pose_model"], ("CheckpointLoaderSimple", "ckpt_name")))
                       if x not in c.options(node, field)]
        except Exception:
            return ""                    # ComfyUI not reachable: the render job reports what is missing
        return (f"Wan 2.2 Animate is not installed in ComfyUI (missing {', '.join(missing)})." if missing else "")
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
    if engine == "openart":
        from . import openart
        state = openart.status()
        if not state["connected"]:
            raise ValueError(state.get("note") or "Sign in to OpenArt before using it.")
        if model:
            try:
                if model not in {m["id"] for m in openart.video_models()}:
                    raise ValueError("Choose an image-to-video model available to the connected OpenArt account.")
            except openart.OpenArtError as exc:
                raise ValueError(str(exc)) from exc
        return
    if engine == "openart_mcp":
        from . import openart_mcp
        if not openart_mcp.status()["connected"]:
            raise ValueError("Connect OpenArt MCP from Studio → Video models first.")
        if model and model not in {m["id"] for m in openart_mcp.video_models()}:
            raise ValueError("Choose an image-to-video model available to the connected OpenArt MCP account.")
        return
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
