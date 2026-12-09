"""Studio web app: JSON API + a single-page UI (static/index.html)."""

import copy
import json
from contextlib import nullcontext
import html
import io
import ipaddress
import math
import os
import re
import shutil
import tempfile
import time
import threading
import uuid

import requests
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

from . import beatfilm, character_library, film_cut, film_director, film_manual, film_word_sync, migrate_film, shot_craft, staging
from . import comfy as comfy_mod
from . import movie_director
from . import agnes, assistant, beats, director, elements, blocking, expressions, motion_library, chatgpt_plan, claude_bridge, cloud, dialogue, elevenlabs, higgsfield, jobs, llm, media, planner, prompts, store, providers, timeline, voices, openart, openart_mcp, openart_images
from . import settings as settings_mod
from . import shotparser_import
from . import video_brief
from . import locations3d

HERE = os.path.dirname(os.path.abspath(__file__))
SHOT_PARSER_URL = os.environ.get("SHOT_PARSER_URL", "http://127.0.0.1:8765").rstrip("/")
_MOVIE_LOCKS: dict[tuple[str, str], threading.RLock] = {}
_MOVIE_LOCKS_GUARD = threading.Lock()
_FILM_CREDIT_QUOTES: dict[str, dict] = {}
_FILM_CREDIT_QUOTES_LOCK = threading.Lock()
app = FastAPI(title="Reelwright")
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")

EDITABLE_SHOT_FIELDS = {
    "scene_id", "location_id", "time_of_day", "framing", "camera", "characters", "action", "dialogue",
    "sound", "action_seconds", "duration_s", "duration_locked", "start_mode", "frame_source", "engine",
    "video_model", "image_prompt_extra", "motion_prompt_extra", "image_prompt_override", "motion_prompt_override", "notes",
    "cover", "cutaway", "cue_line", "frame_from", "post_sync", "face",
    "first_frame", "screen_text", "source_analysis", "source_video_props", "video_mode", "min_seconds",
    "sings", "voiceover", "motion_ref_start", "motion_preset", "light",
}



def _s():
    return settings_mod.load()


def _404(what):
    raise HTTPException(404, f"{what} not found")


def _require_loopback(request: Request) -> None:
    """Protect ChatGPT account controls and plan-funded inference on a LAN-hosted Studio."""
    host = request.client.host if request.client else ""
    try:
        local = ipaddress.ip_address(host).is_loopback
    except ValueError:
        local = host == "testclient"
    origin = request.headers.get("origin")
    if origin:
        from urllib.parse import urlparse
        origin_host = (urlparse(origin).hostname or "").lower()
        local = local and origin_host in ("127.0.0.1", "localhost", "::1")
    if not local:
        raise HTTPException(403, "ChatGPT plan sign-in and use are available only from the computer hosting Reelwright.")


def _require_local_studio_origin(request: Request) -> None:
    """Allow same-origin controls on a privately hosted LAN Studio.

    Many users open the host computer's Studio from another device using its
    private LAN address. Keep these actions same-origin and reject public or
    mismatched origins, while retaining direct loopback access for local use.
    """
    host = request.client.host if request.client else ""
    loopback = False
    try:
        address = ipaddress.ip_address(host)
        loopback = address.is_loopback
        local = loopback or address.is_private or address.is_link_local
    except ValueError:
        local = host == "testclient"
        loopback = local
    if not local:
        raise HTTPException(403, "This Reelwright connection is available only on the local network.")

    origin = request.headers.get("origin")
    if not origin and not loopback:
        raise HTTPException(403, "The request must come from this Reelwright page.")
    if origin:
        from urllib.parse import urlparse
        parsed = urlparse(origin)
        request_host = request.headers.get("host", "").lower()
        origin_host = (parsed.netloc or "").lower()
        if not request_host or origin_host != request_host or parsed.scheme != request.url.scheme:
            raise HTTPException(403, "The request must come from this Reelwright page.")


def _ep(sid, eid):
    e = store.get_episode(sid, eid)
    if not e:
        _404("episode")
    return e


async def _save_upload(f: UploadFile, dest_dir: str, name: str | None = None) -> str:
    os.makedirs(dest_dir, exist_ok=True)
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", name or f.filename or "upload")
    dest = os.path.join(dest_dir, base)
    if os.path.exists(dest):
        stem, ext = os.path.splitext(base)
        dest = os.path.join(dest_dir, f"{stem}_{int(time.time() * 1000) % 100000}{ext}")
    with open(dest, "wb") as out:
        shutil.copyfileobj(f.file, out)
    return dest


# ── pages / media ───────────────────────────────────────────────────────

@app.get("/", response_class=HTMLResponse)
def index():
    with open(os.path.join(HERE, "static", "index.html"), encoding="utf-8") as f:
        return f.read()


@app.get("/media/{path:path}")
def media_file(path: str):
    try:
        p = store.abs_media(path)
    except ValueError:
        _404("file")
    if not os.path.isfile(p):
        _404("file")
    return FileResponse(p)


# ── status / settings / jobs ────────────────────────────────────────────

def _required_model_options(s):
    """Check configured render families, including existing project/shot overrides."""
    sources, engines = set(), set()
    flux1_loras, klein_loras = set(), set()
    flux1_needed = False

    def include_flux_source(sh, b, source):
        nonlocal flux1_needed
        if source != "flux_lora":
            return
        loras = prompts.image_loras(sh, b, 1.0)
        families = {lora.get("model_family", "flux1") for lora in loras}
        if families == {"flux2_klein"}:
            klein_loras.update(lora["name"] for lora in loras if lora.get("name"))
        else:
            flux1_needed = True
            flux1_loras.update(lora["name"] for lora in loras if lora.get("name"))

    def include_style(b):
        style = b["style"]
        sh = {"frame_source": style["default_frame_source"], "characters": []}
        source = jobs._resolve_source(sh, b)
        sources.add(source)
        include_flux_source(sh, b, source)
        engines.add(style["default_engine"])

    include_style({"style": {**store.DEFAULT_STYLE, **s.get("style_defaults", {})}, "characters": {}})
    for series in store.list_series():
        sid = series["id"]
        b = store.bible(sid)
        include_style(b)
        for character in b["characters"].values():
            if character.get("frame_source"):
                sh = {"characters": [{"id": character["id"]}]}
                source = jobs._resolve_source(sh, b)
                sources.add(source)
                include_flux_source(sh, b, source)
        for episode in store.list_episodes(sid):
            for shot in (store.get_episode(sid, episode["id"]) or {}).get("shots", []):
                source = jobs._resolve_source(shot, b)
                sources.add(source)
                include_flux_source(shot, b, source)
                engines.add(shot.get("engine") or b["style"]["default_engine"])

    needed = {}

    def require(node, field, *names):
        needed.setdefault((node, field), set()).update(names)

    if flux1_needed:
        require("UNETLoader", "unet_name", s["flux"]["unet"])
        require("DualCLIPLoader", "clip_name1", s["flux"]["clip_l"])
        require("DualCLIPLoader", "clip_name2", s["flux"]["t5"])
        require("VAELoader", "vae_name", s["flux"]["vae"])
        if flux1_loras:
            require("LoraLoaderModelOnly", "lora_name", *flux1_loras)
    if klein_loras:
        klein = s["flux2_klein"]
        require("UNETLoader", "unet_name", klein["unet"])
        require("CLIPLoader", "clip_name", klein["clip"])
        require("VAELoader", "vae_name", klein["vae"])
        require("LoraLoaderModelOnly", "lora_name", *klein_loras)
    if sources & {"zimage", "qwen_refs"}:
        require("UNETLoader", "unet_name", s["zimage"]["unet"])
        require("CLIPLoader", "clip_name", s["zimage"]["clip"])
        require("VAELoader", "vae_name", s["zimage"]["vae"])
    if "qwen_refs" in sources or s["face_correction"]["model"] == "qwen_identity":
        require("UNETLoader", "unet_name", s["qwen_edit"]["unet"])
        require("CLIPLoader", "clip_name", s["qwen_edit"]["clip"])
        require("VAELoader", "vae_name", s["qwen_edit"]["vae"])
        require("LoraLoaderModelOnly", "lora_name", s["qwen_edit"]["lora"])
    if "qwen_2511" in sources:
        q = s["qwen_2511"]
        require("UNETLoader", "unet_name", q["unet"])
        require("CLIPLoader", "clip_name", q["clip"])
        require("VAELoader", "vae_name", q["vae"])
        if q.get("lora"):
            require("LoraLoaderModelOnly", "lora_name", q["lora"])
    if "wan" in engines:
        require("UNETLoader", "unet_name", s["wan"]["high"], s["wan"]["low"])
        require("CLIPLoader", "clip_name", s["wan"]["text_encoder"])
        require("VAELoader", "vae_name", s["wan"]["vae"])
        require("LoraLoaderModelOnly", "lora_name", s["wan"]["high_lightning"], s["wan"]["low_lightning"])
    if "wan_animate" in engines:
        a = s["wan_animate"]
        require("UNETLoader", "unet_name", a["unet"], a["person_detector"])
        require("CheckpointLoaderSimple", "ckpt_name", a["pose_model"])
        require("LoraLoaderModelOnly", "lora_name", a["lora"])
    if "minimax_local" in engines:
        h = s["minimax_local"]
        require("UNETLoader", "unet_name", h["unet"])
        require("CLIPLoader", "clip_name", h["clip"])
        require("VAELoader", "vae_name", h["video_vae"], h["audio_vae"])
        if h.get("lora"):
            require("LoraLoaderModelOnly", "lora_name", h["lora"])
    if s["face_correction"]["model"] == "minimax_identity":
        face, h = s["face_correction"], s["minimax_local"]
        require("UNETLoader", "unet_name", face["identity_unet"])
        require("CLIPLoader", "clip_name", h["clip"])
        require("VAELoader", "vae_name", h["video_vae"])
        require("LoraLoaderModelOnly", "lora_name", face["identity_lora"], face["identity_turbo_lora"])
    return needed


@app.get("/api/status")
def status():
    s = _s()
    c = comfy_mod.Comfy(s["comfy_host"])
    alive = c.alive()
    out = {"comfy": alive, "comfy_host": s["comfy_host"], "ollama_models": llm.installed(s["ollama_host"]),
           "planner_model": s["planner_model"], "vision_model": s["vision_model"], "loras": [], "missing": [],
           "image_lora_presets": s.get("image_lora_presets", {})}
    if alive:
        try:
            out["loras"] = c.options("LoraLoaderModelOnly", "lora_name")
            needed = _required_model_options(s)
            for (node, inp), names in needed.items():
                opts = set(c.options(node, inp))
                out["missing"] += sorted(n for n in names if n not in opts and n not in out["missing"])
        except Exception as exc:
            out["error"] = str(exc)
    vh = voices.health(s)
    out["voices"] = {"ok": bool(vh), "device": (vh or {}).get("device"), "engine": voices.cfg(s)["engine"]}
    out["planner_provider"], out["vision_provider"] = llm.provider(s, "planner"), llm.provider(s, "vision")
    out["planner"], out["vision"] = llm.describe(s, "planner"), llm.describe(s, "vision")
    for role in ("planner", "vision"):
        p = llm.provider(s, role)
        if p != "ollama" and not cloud.key_source(s, p):
            out["missing"].append(f"{p}:api_key")
    for m in {llm.ollama_model(s, r) for r in ("planner", "vision")} - {""}:
        names = out["ollama_models"]
        if m not in names and f"{m}:latest" not in names:
            out["missing"].append(f"ollama:{m}")
    return out


@app.post("/api/admin/restart")
def admin_restart(request: Request, body: dict = Body(default={})):
    """Reload the studio's code in place (same process id, so systemd keeps tracking it): the process re-executes
    itself a moment after answering. Local callers only; refused while a job runs unless force is set."""
    import sys
    host = (request.client.host if request.client else "") or ""
    if host not in ("127.0.0.1", "::1", "localhost"):
        raise HTTPException(403, "Restart is only allowed from this computer.")
    with jobs.QUEUE.cv:
        busy = [j.title for j in jobs.QUEUE.jobs.values() if j.status in ("queued", "running")]
    if busy and not (body or {}).get("force"):
        raise HTTPException(409, "Jobs are running: " + ", ".join(busy[:5]))

    def reexec():
        time.sleep(1.0)
        os.execv(sys.executable, [sys.executable, *sys.argv])
    threading.Thread(target=reexec, daemon=True).start()
    return {"restarting": True, "pid": os.getpid(), "argv": sys.argv}


@app.get("/api/settings")
def get_settings():
    return {"effective": cloud.mask_keys(_s()), "user": cloud.mask_keys(settings_mod.raw_user())}


@app.put("/api/settings")
def put_settings(user: dict = Body(...)):
    if "ai_connections" in user:
        try:
            user["ai_connections"] = cloud.validate_connections(user["ai_connections"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    user = cloud.keep_masked_keys(user, settings_mod.raw_user())
    if "openart_budget" in user:
        budget = user["openart_budget"]
        if not isinstance(budget, dict):
            raise HTTPException(400, "OpenArt budget settings must be an object.")
        previous = settings_mod.raw_user().get("openart_budget", settings_mod.DEFAULTS["openart_budget"])
        clean = dict(previous)
        for key, limit in (("monthly_limit", 120000), ("episode_limit", 50000), ("reserve", 120000)):
            if key in budget:
                value = budget[key]
                if type(value) is not int or not 0 <= value <= limit:
                    raise HTTPException(400, f"OpenArt {key.replace('_', ' ')} must be between 0 and {limit:,}.")
                clean[key] = value
        user["openart_budget"] = clean
    return cloud.mask_keys(settings_mod.save(user))


# ── AI models page ──────────────────────────────────────────────────────

def _full_ref(s, ref):
    try:
        conn, model = cloud.resolve_text(s, ref)
        if conn == "ollama" and not cloud.parse_ref(ref)[1]:
            return ref
        return f"{conn}:{model}"
    except cloud.CloudError:
        return ref


def _ai_view(refresh_openart: bool = False):
    s = _s()
    conns = [{**c, "key": cloud.key_source(s, c["id"])} for c in cloud.connections(s)]
    plan_status = chatgpt_plan.status()
    choices = cloud.choices(s, llm.installed(s["ollama_host"]), refresh_images=refresh_openart)
    try:
        choices["image"].extend(openart_images.choices(refresh_openart))
    except (openart.OpenArtError, openart_mcp.OpenArtMCPError, ValueError):
        pass
    return {"connections": conns, "types": cloud.TYPES, "presets": cloud.PRESETS,
            "defaults": {r: _full_ref(s, llm.ref(s, r)) for r in ("planner", "vision")},
            "labels": {"planner": llm.describe(s, "planner"), "vision": llm.describe(s, "vision")},
            "choices": choices,
            "chatgpt_plan": {"status": plan_status["status"], "sharing": bool(plan_status.get("sharing"))}}


@app.get("/api/ai")
def ai_get(refresh: bool = False):
    return _ai_view(refresh)


@app.put("/api/ai")
def ai_put(body: dict = Body(...)):
    """{connections: [...], defaults: {planner, vision}} - keys are set separately."""
    user = settings_mod.raw_user()
    try:
        if "connections" in body:
            user["ai_connections"] = cloud.validate_connections(body["connections"])
        for role in ("planner", "vision"):
            ref = (body.get("defaults") or {}).get(role)
            if ref is not None:
                conn = cloud.parse_ref(ref)[0]
                if conn == "chatgpt_plan":
                    raise ValueError("ChatGPT plan usage is available through the Assistant only.")
                ids = {c["id"] for c in (user.get("ai_connections") or cloud.connections(_s()))}
                if ref and conn != "ollama" and conn not in ids:
                    raise ValueError(f"Unknown connection '{conn}' for {role}")
                user[role] = ref
                user.pop(f"{role}_provider", None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    settings_mod.save(user)
    known = {c["id"] for c in cloud.connections(_s())}
    for cid in list(cloud._read_secrets()):
        if cid not in known and cid != "elevenlabs":
            cloud.set_key(cid, None)          # a deleted connection takes its key with it
    return _ai_view()


@app.put("/api/ai/{conn_id}/key")
def ai_key(conn_id: str, body: dict = Body(...)):
    """{key: "..."} stores the key; {key: ""} removes it. The key is never returned."""
    try:
        connection = cloud.get_conn(_s(), conn_id)
    except cloud.CloudError:
        _404("connection")
    if connection["type"] == "chatgpt_plan":
        raise HTTPException(400, "Sign in with ChatGPT to connect this plan; API keys are not used here.")
    key = str(body.get("key") or "").strip()
    if len(key) > 4096 or any(ch.isspace() for ch in key):
        raise HTTPException(400, "That does not look like an API key")
    cloud.set_key(conn_id, key or None)
    return _ai_view()


@app.get("/api/elevenlabs/status")
def elevenlabs_status():
    return elevenlabs.status()


@app.put("/api/elevenlabs/key")
def elevenlabs_key(body: dict = Body(...)):
    """Store or remove the dedicated ElevenLabs speech key; the key is never returned."""
    key = str(body.get("key") or "").strip()
    if len(key) > 4096 or any(ch.isspace() for ch in key):
        raise HTTPException(400, "That does not look like an API key")
    cloud.set_key("elevenlabs", key or None)
    return elevenlabs.status()


@app.get("/api/elevenlabs/voices")
def elevenlabs_voices(search: str = ""):
    try:
        return {"voices": elevenlabs.voices(search=search)}
    except elevenlabs.ElevenLabsError as exc:
        raise HTTPException(400, str(exc)) from None


@app.put("/api/s/{sid}/characters/{cid}/elevenlabs-voice")
def character_elevenlabs_voice(sid: str, cid: str, body: dict = Body(...)):
    character = store.get_character(sid, cid) or _404("character")
    voice_id = str(body.get("voice_id") or "").strip()
    if not voice_id or len(voice_id) > 128:
        raise HTTPException(400, "Choose an ElevenLabs voice first.")
    try:
        match = next((v for v in elevenlabs.voices(voice_ids=[voice_id]) if v["voice_id"] == voice_id), None)
    except elevenlabs.ElevenLabsError as exc:
        raise HTTPException(400, str(exc)) from None
    if not match:
        raise HTTPException(404, "That voice is not available in the connected ElevenLabs account.")
    character.setdefault("voice", {}).update(elevenlabs_voice_id=voice_id,
                                               elevenlabs_voice_name=match.get("name") or voice_id)
    return store.save_character(sid, character, bump=False)


@app.delete("/api/s/{sid}/characters/{cid}/elevenlabs-voice")
def character_elevenlabs_voice_delete(sid: str, cid: str):
    character = store.get_character(sid, cid) or _404("character")
    voice = character.setdefault("voice", {})
    voice.pop("elevenlabs_voice_id", None)
    voice.pop("elevenlabs_voice_name", None)
    return store.save_character(sid, character, bump=False)


@app.get("/api/chatgpt/status")
def chatgpt_status(request: Request):
    _require_loopback(request)
    return chatgpt_plan.status()


@app.post("/api/chatgpt/connect")
def chatgpt_connect(request: Request, body: dict = Body(default={})):
    _require_loopback(request)
    try:
        result = chatgpt_plan.begin_sign_in(
            launch_browser=False,
            profile_id=str(body.get("profile_id") or ""),
            new_profile=bool(body.get("new_profile")),
        )
        return {"attempt_id": result["attempt_id"], "status": result["status"],
                "authorization_url": result["authorization_url"]}
    except chatgpt_plan.ChatGPTPlanError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/chatgpt/connect/{attempt_id}")
def chatgpt_connect_status(attempt_id: str, request: Request):
    _require_loopback(request)
    return chatgpt_plan.poll(attempt_id)


@app.post("/api/chatgpt/disconnect")
def chatgpt_disconnect(request: Request):
    _require_loopback(request)
    try:
        return chatgpt_plan.disconnect()
    except chatgpt_plan.ChatGPTPlanError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/chatgpt/select")
def chatgpt_select(request: Request, body: dict = Body(...)):
    _require_loopback(request)
    try:
        return chatgpt_plan.select_profile(str(body.get("profile_id") or ""))
    except chatgpt_plan.ChatGPTPlanError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/chatgpt/models")
def chatgpt_models(request: Request):
    _require_loopback(request)
    try:
        return {"models": chatgpt_plan.list_models()}
    except chatgpt_plan.ChatGPTPlanError as exc:
        raise HTTPException(400, str(exc)) from exc


ASSISTANT_SCHEMA = assistant.SCHEMA
ASSISTANT_CHAT_MESSAGE_LIMIT = 20_000
ASSISTANT_CHAT_TOTAL_LIMIT = 40_000


@app.post("/api/assistant/chat")
def assistant_chat(request: Request, body: dict = Body(...)):
    """Help shape a creative brief. Uploaded files are not sent by this text-only turn."""
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages or len(messages) > 24:
        raise HTTPException(400, "Send one to 24 chat messages.")
    cleaned, total = [], 0
    for item in messages:
        if not isinstance(item, dict) or item.get("role") not in ("user", "assistant") or not isinstance(item.get("content"), str):
            raise HTTPException(400, "Each chat message needs a user or assistant role and text.")
        content = item["content"].strip()
        if not content or len(content) > ASSISTANT_CHAT_MESSAGE_LIMIT:
            raise HTTPException(400, f"Each chat message must contain 1–{ASSISTANT_CHAT_MESSAGE_LIMIT:,} characters.")
        total += len(content)
        cleaned.append(f"{item['role'].upper()}: {content}")
    if total > ASSISTANT_CHAT_TOTAL_LIMIT:
        raise HTTPException(413, "This chat is too long. Start a new Assistant session.")
    context = []
    if body.get("has_music"):
        context.append("A soundtrack upload is selected and will be stored locally.")
    try:
        reference_count = max(0, min(12, int(body.get("reference_count") or 0)))
    except (TypeError, ValueError):
        raise HTTPException(400, "Reference count must be a whole number.") from None
    if reference_count:
        context.append(f"{reference_count} reference photo(s) are selected. Match each uploaded photo to its named character when possible; all selected photos are retained locally.")
    try:
        attached, attachment_names = assistant.attachments_context(body.get("attachments"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if attached:
        context.append(attached)
    try:
        watched = assistant.videos_context(body.get("videos"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    if watched:
        context.append(watched)
    user = ("\n".join(context) + "\n\n" if context else "") + "\n".join(cleaned)
    model_ref = str(body.get("model_ref") or "").strip()
    s = _s()
    if model_ref:
        try:
            conn, _model = cloud.resolve_text(s, model_ref)
        except cloud.CloudError as exc:
            raise HTTPException(400, str(exc)) from exc
    else:
        conn = llm.provider(s, "planner")
    if conn == "chatgpt_plan":
        _require_loopback(request)
        if not chatgpt_plan.status().get("sharing"):
            raise HTTPException(400, "Connect ChatGPT and approve plan usage before selecting this model.")
    system = assistant.system_prompt()
    chosen = llm.with_choice(s, "planner", model_ref)
    try:
        if conn == "chatgpt_plan":
            with chatgpt_plan.assistant_plan_use():
                result = llm.chat(chosen, "planner", system, user, ASSISTANT_SCHEMA, temperature=0.5)
        else:
            result = llm.chat(chosen, "planner", system, user, ASSISTANT_SCHEMA, temperature=0.5)
    except (llm.LLMError, cloud.CloudError) as exc:
        raise HTTPException(502, str(exc)) from exc
    return assistant.enforce(result, attachment_names)


VIDEO_EXTS = {".mp4", ".mov", ".webm", ".m4v", ".mkv"}


@app.post("/api/assistant/watch")
def assistant_watch(request: Request, video: UploadFile = File(...), model_ref: str = Form(""), note: str = Form("")):
    """Let the Assistant "see" an attached video. OpenAI's APIs take images and audio but not video, so the Studio
    samples a keyframe per shot and transcribes the audio locally, and the chosen model reads both. Keyframes and
    the transcript (not the video file) go to that model; the file itself stays on this PC."""
    s = _s()
    ref = model_ref.strip()
    try:
        conn = cloud.resolve_text(s, ref)[0] if ref else llm.provider(s, "planner")
    except cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc
    if conn == "chatgpt_plan":
        _require_loopback(request)
        if not chatgpt_plan.status().get("sharing"):
            raise HTTPException(400, "Connect ChatGPT and approve plan usage before selecting this model.")
    name = os.path.basename(video.filename or "video")
    with tempfile.TemporaryDirectory(prefix="reelwright-watch-upload-") as staging:
        path = _stage_upload(video, staging, VIDEO_EXTS, 400 * 1024 * 1024, name)
        try:
            result = video_brief.analyze(s, path, ref, note[:2000])
        except media.MediaError as exc:
            raise HTTPException(400, f"{name}: the video could not be read.") from exc
        except video_brief.VideoBriefError as exc:
            raise HTTPException(400, f"{name}: {exc}") from exc
    return {"name": name, **result}


def _stage_upload(upload: UploadFile, directory: str, allowed: set[str], limit: int, label: str) -> str:
    filename = os.path.basename(upload.filename or "")
    ext = os.path.splitext(filename)[1].lower()
    if ext not in allowed:
        raise HTTPException(400, f"{label}: unsupported file type.")
    try:
        upload.file.seek(0, os.SEEK_END)
        size = upload.file.tell()
        upload.file.seek(0)
    except OSError:
        raise HTTPException(400, f"{label}: could not read the upload.") from None
    if size <= 0 or size > limit:
        raise HTTPException(413, f"{label}: file is empty or larger than {limit // (1024 * 1024)} MB.")
    target = os.path.join(directory, f"{uuid.uuid4().hex}{ext}")
    with open(target, "wb") as out:
        shutil.copyfileobj(upload.file, out, 1024 * 1024)
    return target


@app.post("/api/assistant/create")
async def assistant_create(
    request: Request,
    production_type: str = Form("series"),
    project_name: str = Form(""),
    episode_title: str = Form(""),
    story: str = Form(...),
    model_ref: str = Form(""),
    video_engine: str = Form(""),
    video_model: str = Form(""),
    loop_music: str = Form("true"),
    generate_frames: str = Form("false"),
    music: UploadFile | None = File(default=None),
    references: list[UploadFile] = File(default=[]),
    attachments: list[UploadFile] = File(default=[]),
    attachment_roles: str = Form(""),
    videos: str = Form(""),
    video_plan: str = Form(""),
):
    """Create a project and queue its Film bible/scene/beat planning with local uploads."""
    story = story.strip()
    production_type = production_type.strip().lower()
    if production_type not in {"movie", "series"}:
        raise HTTPException(400, "Choose movie or series episode.")
    if not story:
        raise HTTPException(400, "Describe the story or music-video idea first.")
    if len(story) > 40000:
        raise HTTPException(413, "Keep the story brief under 40,000 characters.")
    if len(references) > 12:
        raise HTTPException(400, "Upload at most 12 reference photos.")
    attachments = [upload for upload in attachments if upload.filename]
    if len(attachments) > assistant.MAX_ATTACHMENTS:
        raise HTTPException(400, f"Attach at most {assistant.MAX_ATTACHMENTS} files.")
    roles = {}
    if attachment_roles.strip():
        try:
            parsed_roles = json.loads(attachment_roles)
        except ValueError:
            raise HTTPException(400, "Attachment roles must be JSON.") from None
        roles = {item["name"]: item["role"] for item in assistant.clean_roles(
            parsed_roles, [os.path.basename(upload.filename) for upload in attachments])}
    try:
        watched = assistant.clean_videos(json.loads(videos) if videos.strip() else [])
    except ValueError:
        raise HTTPException(400, "Video breakdowns must be JSON.") from None
    video_plan = video_plan.strip() if video_plan.strip() in assistant.VIDEO_PLANS else ""
    if loop_music.strip().lower() not in ("true", "false", "1", "0", "yes", "no", "on", "off"):
        raise HTTPException(400, "Choose whether short music should loop.")
    loop_music_value = loop_music.strip().lower() in ("true", "1", "yes", "on")
    if generate_frames.strip().lower() not in ("true", "false", "1", "0", "yes", "no", "on", "off"):
        raise HTTPException(400, "Choose whether to render first-frame candidates.")
    generate_frames_value = generate_frames.strip().lower() in ("true", "1", "yes", "on")

    s = _s()
    conn, _model = ("", "")
    selected_ref = model_ref.strip() or llm.ref(s, "planner")
    if selected_ref:
        try:
            conn, _model = cloud.resolve_text(s, selected_ref)
        except cloud.CloudError as exc:
            raise HTTPException(400, str(exc)) from exc
    if conn == "chatgpt_plan":
        _require_loopback(request)
        if not chatgpt_plan.status().get("sharing"):
            raise HTTPException(400, "Connect ChatGPT and approve plan usage before selecting this model.")
    # Keep accepting the legacy form fields while the Assistant UI migrates. Film creation only
    # plans; its video model is selected later from the Film production controls.
    engine = video_engine.strip() or "wan"

    with tempfile.TemporaryDirectory(prefix="reelwright-assistant-") as staging:
        staged_music = None
        staged_refs = []
        staged_total = 0
        if music and music.filename:
            staged_music = _stage_upload(
                music, staging, {".mp3", ".wav", ".m4a", ".aac", ".mp4", ".mov", ".webm"},
                160 * 1024 * 1024, "Music",
            )
            staged_total += os.path.getsize(staged_music)
            try:
                info = media.probe(s["ffprobe"], staged_music)
                if not info["has_audio"] or info["duration"] <= 0:
                    raise ValueError("The file has no playable audio.")
            except (ValueError, media.MediaError) as exc:
                raise HTTPException(400, "Upload a playable MP3, WAV, M4A, AAC, or video with audio.") from exc
        for upload in references:
            if not upload.filename:
                continue
            staged = _stage_upload(upload, staging, {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"},
                                   15 * 1024 * 1024, "Reference photo")
            staged_total += os.path.getsize(staged)
            if staged_total > 220 * 1024 * 1024:
                raise HTTPException(413, "Keep the music and reference uploads under 220 MB total.")
            try:
                with Image.open(staged) as image:
                    image.verify()
            except Exception as exc:
                raise HTTPException(400, "One of the reference photos could not be opened.") from exc
            staged_refs.append(staged)

        image_exts = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
        media_exts = {".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".mp4", ".mov", ".webm"}
        reference_roles, staged_other = {}, []      # staged path -> role; [(path, role, name)]
        for upload in attachments:
            name = os.path.basename(upload.filename)
            ext = os.path.splitext(name)[1].lower()
            role = roles.get(name, "")
            if ext in image_exts:
                staged = _stage_upload(upload, staging, image_exts, 15 * 1024 * 1024, name)
                try:
                    with Image.open(staged) as image:
                        image.verify()
                except Exception as exc:
                    raise HTTPException(400, f"{name}: the photo could not be opened.") from exc
                if role in ("", "other") or role.startswith("character:"):
                    if len(staged_refs) >= 12:
                        raise HTTPException(400, "Attach at most 12 character photos.")
                    staged_refs.append(staged)
                    if role.startswith("character:"):
                        reference_roles[staged] = role
                else:
                    staged_other.append((staged, role, name))
            elif ext in media_exts:
                staged = _stage_upload(upload, staging, media_exts, 160 * 1024 * 1024, name)
                if staged_music is None and role in ("", "music", "source_video"):
                    try:
                        info = media.probe(s["ffprobe"], staged)
                        if not info["has_audio"] or info["duration"] <= 0:
                            raise ValueError("no audio")
                    except (ValueError, media.MediaError) as exc:
                        raise HTTPException(400, f"{name}: no playable audio.") from exc
                    staged_music = staged
                else:
                    staged_other.append((staged, role or "other", name))
            else:
                raise HTTPException(400, f"{name}: attach photos, audio or video only.")
            staged_total += os.path.getsize(staged)
            if staged_total > 400 * 1024 * 1024:
                raise HTTPException(413, "Keep the attachments under 400 MB total.")

        title = project_name.strip()[:100] or "AI Film Project"
        episode_name = episode_title.strip()[:120] or ("Feature film" if production_type == "movie" else "Episode 1")
        series = store.create_series(title, production_type=production_type)
        episode = store.create_episode(series["id"], episode_name)
        sid, eid = series["id"], episode["id"]
        upload_dir = os.path.join(store.ep_dir(sid, eid), "uploads")
        os.makedirs(upload_dir, exist_ok=True)
        music_rel = ""
        if staged_music:
            dest = os.path.join(upload_dir, "assistant_music" + os.path.splitext(staged_music)[1].lower())
            shutil.copy2(staged_music, dest)
            music_rel = store.rel(dest)
        reference_rels, reference_role_rels, other_files = [], {}, []
        for index, path in enumerate(staged_refs, 1):
            dest = os.path.join(upload_dir, f"assistant_reference_{index:02d}" + os.path.splitext(path)[1].lower())
            shutil.copy2(path, dest)
            reference_rels.append(store.rel(dest))
            if path in reference_roles:
                reference_role_rels[store.rel(dest)] = reference_roles[path]
        for index, (path, role, name) in enumerate(staged_other, 1):
            dest = os.path.join(upload_dir, f"assistant_file_{index:02d}" + os.path.splitext(path)[1].lower())
            shutil.copy2(path, dest)
            other_files.append({"file": store.rel(dest), "role": role, "name": name})

        def initialize(ep):
            ep["story"] = story
            ep["music"] = {"file": music_rel, "volume": 1.0 if music_rel else 0.25, "duck": False}
            ep["assistant"] = {"status": "queued", "reference_files": reference_rels,
                               "reference_roles": reference_role_rels, "other_files": other_files,
                               "production_type": production_type,
                               "model_ref": selected_ref, "video_engine": engine,
                               "videos": watched, "video_plan": video_plan if watched else ""}
            if music_rel:
                ep.setdefault("audio_assets", []).append(music_rel)
            for item in other_files:
                if os.path.splitext(item["file"])[1].lower() not in image_exts:
                    ep.setdefault("audio_assets", []).append(item["file"])
        store.update_episode(sid, eid, initialize)
        job = jobs.QUEUE.submit("assistant", f"Create project: {title}", jobs.job_assistant_build,
                                sid=sid, eid=eid,
                                model_ref=selected_ref, video_engine=engine,
                                video_model=video_model.strip(), loop_music=loop_music_value,
                                generate_frames=False, generate_sheets=False, film_mode=True)
    return {"series": series, "episode": store.get_episode(sid, eid), "job": job.public()}


@app.get("/api/ai/{conn_id}/models")
def ai_models(conn_id: str, request: Request):
    try:
        connection = cloud.get_conn(_s(), conn_id)
        if connection["type"] == "chatgpt_plan":
            _require_loopback(request)
        return {"models": cloud.list_models(_s(), conn_id)}
    except cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/ai/{conn_id}/test")
def ai_test(conn_id: str, request: Request, body: dict = Body(default={})):
    """Checks the key (model list) and, with {model}, writes one tiny JSON reply."""
    s = _s()
    try:
        c = cloud.get_conn(s, conn_id)
        if c["type"] == "chatgpt_plan":
            _require_loopback(request)
        models = cloud.list_models(s, conn_id)
        out = {"ok": True, "models": len(models), "message": f"Connected: {len(models)} models available."}
        if c["type"] == "chatgpt_plan":
            out["message"] += " No plan-funded response was sent."
            return out
        model = body.get("model") or c.get("text_model")
        if model:
            def check():
                return cloud.chat_json(s, conn_id, "Reply in JSON.", "Say hello in three words.",
                                       {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
                                       temperature=0.2, model=model)
            if c["type"] == "chatgpt_plan":
                with chatgpt_plan.assistant_plan_use():
                    reply = check()
            else:
                reply = check()
            out["message"] += f" {model} replied: {str(reply.get('text', ''))[:80]}"
        return out
    except (cloud.CloudError, chatgpt_plan.ChatGPTPlanError) as exc:
        return {"ok": False, "message": str(exc)}


@app.get("/api/locations3d/reviews")
def location_render_reviews():
    from . import location_reviews
    return location_reviews.overview()


@app.get("/api/locations3d/reviews/jobs/{job_id}/log")
def location_review_log(job_id: str):
    from . import location_reviews
    try:
        record = location_reviews.get_record(job_id)
        path = location_reviews.log_path(record)
        if not path:
            raise ValueError("Review log not available yet")
        return FileResponse(path, media_type="text/plain", filename=f"room-review-{job_id}.log")
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc


@app.post("/api/locations3d/reviews/occlusion-proof")
def render_occlusion_proof(body: dict = Body(default={})):
    from . import location_reviews
    mode = body.get('mode', 'static')
    if mode not in ('static', 'moving', 'two_actor'):
        raise HTTPException(400, 'Choose a supported foreground proof mode')
    title = f'Foreground layering proof · {mode} · CPU'
    with location_reviews.SUBMIT_LOCK:
        active = [j for j in jobs.QUEUE.list() if j['kind'] == 'location_review'
                  and j['status'] in ('running', 'queued') and j['title'] == title]
        if active:
            raise HTTPException(409, "Foreground proof is already queued or running")
        return _submit("location_review", title, location_reviews.render_occlusion_probe, mode=mode)


@app.post("/api/locations3d/reviews/{location_id}/{version}/render")
def render_location_review(location_id: str, version: str, body: dict = Body(default={})):
    from . import location_reviews
    try:
        device = body.get('device', 'gpu')
        if device not in ('gpu', 'cpu'):
            raise ValueError('Choose CPU or GPU rendering')
        with location_reviews.SUBMIT_LOCK:
            location_reviews.validate_request(location_id, version)
            options = {'device': device} if device != 'gpu' else {}
            return _submit("location_review", f"Room walkthrough · {location_id} {version} · {device.upper()}",
                           location_reviews.render_review, location_id=location_id, version=version, **options)
    except (OSError, ValueError) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/locations3d/reviews/{location_id}/{version}/verify")
def verify_location_review(location_id: str, version: str):
    from . import location_reviews
    try:
        with location_reviews.SUBMIT_LOCK:
            location_reviews.validate_request(location_id, version)
            return _submit('location_review',f'Verify saved room · {location_id} {version}',
                           location_reviews.verify_house_review,location_id=location_id,version=version)
    except (OSError,ValueError) as exc:
        raise HTTPException(409,str(exc)) from exc


@app.post("/api/locations3d/reviews/{location_id}/{version}/approve")
def approve_location_review(location_id: str, version: str):
    from . import location_reviews
    try:
        with location_reviews.SUBMIT_LOCK:
            location_reviews.validate_request(location_id, version)
            return _submit('location_review',f'Production readiness · {location_id} {version}',
                           location_reviews.approve_house_review,location_id=location_id,version=version)
    except (OSError,ValueError) as exc:
        raise HTTPException(409,str(exc)) from exc


@app.get("/api/jobs")
def list_jobs():
    local_jobs = jobs.QUEUE.list()
    from . import location_reviews
    room_jobs = location_reviews.review_jobs()
    native_reviews = {j['id']: j for j in room_jobs if not j['external']}
    local_jobs = [{**j, **native_reviews[j['id']]} if j['id'] in native_reviews else j for j in local_jobs]
    try:
        response = requests.get(f"{SHOT_PARSER_URL}/api/jobs", timeout=1.5)
        response.raise_for_status()
        shotparser_jobs = response.json().get("jobs", [])
    except (requests.RequestException, ValueError, AttributeError):
        shotparser_jobs = []
    external_active, external_recent = [], []
    status_map = {"queued": "queued", "processing": "running", "complete": "done", "failed": "error"}
    for item in shotparser_jobs:
        status = status_map.get(item.get("status"))
        if not status:
            continue
        mapped = {
            "id": f"shotparser_{item.get('id', '')}",
            "kind": "shotparser",
            "title": f"Analyze video · {item.get('name') or 'uploaded video'}",
            "status": status,
            "progress": item.get("progress") or ([100, 100] if status == "done" else [0, 100]),
            "error": item.get("error", ""),
            "log": item.get("log") or [],
            "external": True,
        }
        if status in {"queued", "running"}:
            external_active.append(mapped)
        elif status in {"done", "error"} and not external_recent:
            external_recent.append(mapped)
    room_active = [j for j in room_jobs if j['external'] and j['status'] in ('queued', 'running')]
    room_recent = [j for j in room_jobs if j['external'] and j['status'] not in ('queued', 'running')][:3]
    return room_active + external_active + local_jobs + room_recent + external_recent


@app.post("/api/jobs/{job_id}/cancel")
def cancel_job(job_id: str):
    return {"ok": jobs.QUEUE.cancel(job_id)}


def _text_choice(body, key="model") -> str:
    """A per-job text model choice ("<connection>:<model>"), checked before the job starts."""
    ref = str((body or {}).get(key) or "").strip()
    if ref:
        try:
            conn, _model = cloud.resolve_text(_s(), ref)
            if conn == "chatgpt_plan":
                raise ValueError("ChatGPT plan usage is available through the Assistant only.")
        except cloud.CloudError as exc:
            raise HTTPException(400, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    return ref


def _image_choice(source) -> str:
    source = str(source or "").strip()
    if cloud.is_image_source(source):
        try:
            cloud.resolve_image(_s(), source)
        except cloud.CloudError as exc:
            raise HTTPException(400, str(exc)) from exc
    elif openart_images.is_source(source):
        try:
            openart_images.validate_source(source)
        except (ValueError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
            raise HTTPException(400, str(exc)) from exc
    return source


def _film_image_billing_problem(source):
    try:
        return beatfilm.image_billing_problem(_s(), source)
    except cloud.CloudError as exc:
        return str(exc)


def _guard_asset_image_model(source):
    if source not in beatfilm.LOCAL_IMAGE_MODELS and not (
            cloud.is_image_source(source) or openart_images.is_source(source)):
        raise ValueError("Choose a connected image model.")
    problem = _film_image_billing_problem(source)
    if problem:
        raise ValueError(problem)


def _asset_image_lines(source: str, items: list[tuple[str, str]], aspect: str) -> list[dict]:
    """Get a live OpenArt price for each (operation id, mode), without submitting an image job."""
    _guard_asset_image_model(source)
    parsed = openart_images.parse_source(source)
    if not parsed:
        return []
    engine, model = openart_images.validate_source(source)
    costs = {}
    lines = []
    for operation_id, mode in items:
        key = (mode, aspect)
        if key not in costs:
            costs[key] = openart_images.quote(engine, model, mode, aspect)
        lines.append({"engine": engine, "shot_id": operation_id, "model": model, "mode": mode,
                      "credits_per_generation": int(costs[key]["credits_per_generation"])})
    return lines


def _new_asset_image_quote(sid: str, lines: list[dict], count: int) -> dict:
    if not lines:
        return {"required": False}
    budget = _s().get("openart_budget") or settings_mod.DEFAULTS["openart_budget"]
    quote = openart.create_quote(sid, openart.ASSET_SCOPE_ID, lines, count, budget)
    return {**quote, "required": True, "count": count, "total_images": len(lines) * count}


def _consume_asset_image_quote(sid: str, body: dict, lines: list[dict], count: int) -> dict | None:
    quote_id = str(body.get("quote_id") or "")
    if lines:
        if not quote_id:
            raise ValueError("OpenArt credit approval is required before generating these images.")
        if int(body.get("candidates") or count) != count:
            raise ValueError("The image count changed after the OpenArt quote. Request a fresh approval.")
        return openart.consume_quote(quote_id, sid, openart.ASSET_SCOPE_ID, lines, count)
    if quote_id:
        raise ValueError("This request no longer uses OpenArt. Request a fresh quote.")
    return None


def _submit(kind, title, fn, **params):
    director_eid = params.pop("_track_eid", None)
    job = jobs.QUEUE.submit(kind, title, fn, **params)
    if director_eid:
        job.director_eid = director_eid
    frame_job_kinds = {"frames", "refine", "frame_correction", "frame_expression"}
    tracked_kind = ("frames" if kind in frame_job_kinds else "takes" if kind == "takes"
                    else "review" if kind == "vision" else "assembly" if kind == "timeline"
                    else "audio" if kind == "dialogue"
                    else "assets" if kind in {"sheet", "plates"}
                    else "planning" if kind in {"plan", "replan"} else "")
    episode_id = params.get("eid") or director_eid
    if tracked_kind and params.get("sid") and episode_id:
        shot_ids = params.get("shot_ids") or []
        shot_id = (shot_ids[0] if isinstance(shot_ids, list) and len(shot_ids) == 1 else params.get("shot_id"))
        if tracked_kind == "assets":
            shot_id = params.get("cid") or params.get("lid") or shot_id
        movie_director.track_job(params["sid"], episode_id, job, tracked_kind, shot_id)
    return job.public()


# ── series & bible ──────────────────────────────────────────────────────

@app.get("/api/series")
def series_list():
    return store.list_series()


@app.put("/api/series/order")
def series_order(body: dict = Body(...)):
    try:
        return store.save_series_order(body.get("ids"))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/series")
def series_create(body: dict = Body(...)):
    return store.create_series(body.get("name", "").strip() or "My series")


@app.get("/api/s/{sid}")
def series_get(sid: str):
    s = store.get_series(sid) or _404("series")
    return {"series": s, "bible": store.bible(sid), "episodes": store.list_episodes(sid)}


@app.put("/api/s/{sid}/style")
def style_put(sid: str, body: dict = Body(...)):
    if 'film_3d_device' in body and body['film_3d_device'] not in ('cpu','gpu'):
        raise HTTPException(400, 'Choose CPU or GPU room rendering')
    if 'film_3d_resolution' in body and body['film_3d_resolution'] not in ('standard', 'detail'):
        raise HTTPException(400, 'Choose standard or detailed3D camera resolution.')
    if "film_images" in body and not beatfilm.valid_image_model(body["film_images"]):
        raise HTTPException(400, "Unknown picture model for the Film tab")
    try:
        if body.get("film_video"):
            film_manual.validate_video(body["film_video"])
        providers.validate_model(body.get("default_engine") or store.get_style(sid)["default_engine"],
                                 body.get("default_video_model") or "")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return store.save_style(sid, body)


@app.put("/api/s/{sid}/props")
def props_put(sid: str, body: list = Body(...)):
    store.save_props(sid, body)
    return body


@app.post("/api/s/{sid}/characters")
def char_create(sid: str, body: dict = Body(...)):
    c = store.new_character(body.get("name", "New character"))
    c["id"] = ""
    c = store.save_character(sid, c, bump=False)
    store.relink_characters(sid)
    return c


TRAINED_EDITABLE = set(character_library.ROLE_FIELDS) | {"elevenlabs_voice"}


# ── character library ───────────────────────────────────────────────────

def _library_error(exc):
    raise HTTPException(409 if "trained" in str(exc) else 400, str(exc)) from exc


@app.get("/api/character_library")
def library_list():
    return [{**e, "projects": [f"{sid}/{c['id']}" for sid, c in character_library.linked(e["id"])]}
            for e in character_library.list_entries()]


@app.get("/api/character_library/{lid}")
def library_get(lid: str):
    return character_library.get(lid) or _404("library character")


@app.post("/api/character_library")
def library_create(body: dict = Body(...)):
    """Save a project character to the library ({"from": {"sid", "cid"}}) or make a new one ({name, appearance...})."""
    try:
        src = body.get("from") or {}
        if src:
            return character_library.save_from_project(str(src.get("sid")), str(src.get("cid")), body.get("name") or "")
        return character_library.create({k: v for k, v in body.items() if k != "trained"}, trained=False)
    except character_library.LibraryError as exc:
        _library_error(exc)


@app.put("/api/character_library/{lid}")
def library_put(lid: str, body: dict = Body(...)):
    try:
        return character_library.update_user(lid, body)
    except character_library.LibraryError as exc:
        _library_error(exc)


@app.delete("/api/character_library/{lid}")
def library_delete(lid: str):
    try:
        character_library.delete(lid)
    except character_library.LibraryError as exc:
        _library_error(exc)
    return {"ok": True}


@app.post("/api/character_library/{lid}/fill")
def library_fill(lid: str):
    """The Director's fill step: a missing appearance is written from the front photo by the vision model."""
    try:
        return _library_fill(lid)
    except character_library.LibraryError as exc:
        _library_error(exc)


def _library_fill(lid: str, force: bool = False) -> dict:
    entry = character_library.get(lid) or _404("library character")
    if force and entry.get("refs"):
        entry["appearance"] = ""
        character_library._save(entry, bump=False)
    if (entry.get("appearance") or "").strip() or not entry.get("refs"):
        return entry
    views = entry.get("ref_views") or {}
    photo = next((r for r in entry["refs"] if views.get(r) in ("front", "photo")), entry["refs"][0])
    schema = {"type": "object", "properties": {"appearance": {"type": "string"}}, "required": ["appearance"]}
    out = llm.chat(_s(), "vision", "You describe visual references accurately.",
                   "Describe this person's stable visible identity for a production bible in one or two sentences "
                   "that start with 'A woman' or 'A man' (or the right noun): age range, face shape, eyes, hair "
                   "(say plainly if the head is bald or shaved; otherwise colour including roots or highlights, length, "
                   "usual style, fringe), facial hair, glasses if worn, skin tone, build, distinguishing marks such as "
                   "freckles or moles. Only what is visible: never list what is absent. Write it as a description, not as "
                   "a photo caption ('The individual appears...'). No clothing, no jewellery, no background, no personality.", schema,
                   images=[store.abs_media(photo)], temperature=0.2)
    text = shot_craft.clean(str(out.get("appearance") or ""))
    text = " ".join(x for x in re.split(r"(?<=[.!?])\s+", text) if x and not prompts._CLOTHES_SENTENCE.search(x))
    return character_library.director_update(lid, {"appearance": text.strip()})


@app.post("/api/s/{sid}/characters/from_library")
def char_from_library(sid: str, body: dict = Body(...)):
    store.get_series(sid) or _404("series")
    lid = str(body.get("library_id") or "")
    try:
        entry = character_library.get(lid) or _404("library character")
        if entry.get("missing") and "appearance" in entry["missing"]:
            _library_fill(lid)
        return character_library.add_to_project(sid, lid, str(body.get("role") or ""), str(body.get("character_id") or ""))
    except character_library.LibraryError as exc:
        _library_error(exc)


@app.put("/api/s/{sid}/characters/{cid}")
def char_put(sid: str, cid: str, body: dict = Body(...)):
    cur = store.get_character(sid, cid) or _404("character")
    if (cur.get("library") or {}).get("trained"):
        # A trained library actor playing a role: the face (photos, triggers, models, appearance) is locked; the
        # role's name, costumes and notes are the project's to edit.
        changed = [k for k, v in body.items() if k not in TRAINED_EDITABLE and k not in ("id", "version", "draft")
                   and v != cur.get(k)]
        if changed:
            raise HTTPException(409, f"{cur.get('name')} is played by the trained actor "
                                     f"{cur['library'].get('actor') or cur['library']['id']}; their face cannot be "
                                     f"edited ({', '.join(sorted(changed))}).")
        role = {k: v for k, v in body.items() if k in TRAINED_EDITABLE}
        c = store.save_character(sid, {**cur, **role, "draft": False}, bump=True)
        if (cur.get("name") or "") != (c.get("name") or ""):
            store.relink_characters(sid)
        return c
    _guard(lambda: elements.guard_identity("character", cur, body))
    keep = {k: cur.get(k) for k in ("id", "refs", "sheet", "version")}
    merged = {**cur, **body, **keep, "draft": False}
    image_lora = merged.get("image_lora") or {}
    preset = _s().get("image_lora_presets", {}).get(image_lora.get("name"))
    if preset:
        merged["image_lora"] = {**image_lora, "model_family": preset["model_family"]}
        merged["trigger"] = preset["trigger"]
    c = store.save_character(sid, merged, bump=True)
    if (cur.get("name") or "") != (c.get("name") or ""):
        store.relink_characters(sid)     # shots that still name a deleted id may now mean this character
    return c


@app.delete("/api/s/{sid}/characters/{cid}")
def char_delete(sid: str, cid: str):
    _ensure_idle(sid)
    store.get_character(sid, cid) or _404("character")
    store.archive_dir(store.char_dir(sid, cid))
    store.relink_characters(sid)
    return {"ok": True}


@app.post("/api/s/{sid}/characters/{cid}/upload")
async def char_upload(sid: str, cid: str, kind: str = Form("ref"), file: UploadFile = File(...),
                      view: str = Form("photo")):
    c = store.get_character(sid, cid) or _404("character")
    if kind == "voice":
        p = await _save_upload(file, store.char_dir(sid, cid), "voice" + os.path.splitext(file.filename or ".wav")[1])
        c["voice"]["file"] = store.rel(p)
        c["voice"].pop("ref_text", None)          # transcribed again for dialogue cloning
        c["voice"]["designed"] = False
        c["voice"].pop("profile", None)
        return store.save_character(sid, c, bump=True)
    _guard(lambda: elements.guard_identity("character", c, what="adding a reference photo"))
    if view not in elements.REF_VIEWS:
        raise HTTPException(400, f"Angle must be one of {', '.join(elements.REF_VIEWS)}.")
    p = await _save_upload(file, os.path.join(store.char_dir(sid, cid), "refs"))
    c["refs"] = (c.get("refs") or []) + [store.rel(p)]
    c.setdefault("ref_views", {})[store.rel(p)] = view
    c["draft"] = False            # a reference photo is the identity; the planner's text is no longer the source
    return store.save_character(sid, c, bump=False)


@app.post("/api/s/{sid}/characters/{cid}/refs")
def char_refs(sid: str, cid: str, body: dict = Body(...)):
    """{add: file} copies a sheet image into refs (keeping its view); {remove: file} drops it;
    {view: {file, view}} records which angle a reference shows."""
    c = store.get_character(sid, cid) or _404("character")
    _guard(lambda: elements.guard_identity("character", c, what="changing its references"))
    refs = c.get("refs") or []
    views = c.setdefault("ref_views", {})
    if body.get("add") and body["add"] not in refs:
        refs.append(body["add"])
        sheet_view = next((x.get("view") for x in c.get("sheet") or [] if x.get("file") == body["add"]), None)
        if sheet_view in elements.REF_VIEWS:
            views[body["add"]] = sheet_view
    if body.get("remove"):
        refs = [r for r in refs if r != body["remove"]]
        views.pop(body["remove"], None)
    if isinstance(body.get("view"), dict):
        file, view = body["view"].get("file"), body["view"].get("view")
        if file not in refs or view not in elements.REF_VIEWS:
            raise HTTPException(400, f"Choose one of this character's references and an angle: {', '.join(elements.REF_VIEWS)}.")
        views[file] = view
    c["refs"] = refs
    if body.get("add"):
        c["draft"] = False
    return store.save_character(sid, c, bump=False)


@app.post("/api/s/{sid}/characters/{cid}/describe-reference")
def char_describe_reference(sid: str, cid: str):
    """Suggest editable character fields from the most recently uploaded reference image."""
    c = store.get_character(sid, cid) or _404("character")
    refs = c.get("refs") or []
    if not refs:
        raise HTTPException(400, "Upload a character reference picture first.")
    schema = {"type": "object", "properties": {
        "appearance": {"type": "string"}, "outfit": {"type": "string"}},
        "required": ["appearance", "outfit"]}
    prompt = ("Inspect this character reference image. Fill concise, useful fields for a visual production bible. "
              "Appearance: detailed stable visible identity only (age range, face, hair, skin tone, build, distinguishing features); "
              "do not invent backstory. Outfit: describe the visible clothing. Return only the requested JSON fields.")
    try:
        return llm.chat(_s(), "vision", "You describe visual references accurately.", prompt, schema,
                        images=[store.abs_media(refs[-1])], temperature=0.2)
    except Exception as exc:
        raise HTTPException(502, f"Reference analysis failed: {exc}") from exc


@app.post("/api/s/{sid}/characters/{cid}/voice")
def char_voice(sid: str, cid: str, body: dict = Body(default={})):
    """Design the character's reference voice from {description} (or its saved voice description)."""
    c = store.get_character(sid, cid) or _404("character")
    desc = str(body.get("description") or (c.get("voice") or {}).get("description") or "").strip()
    if not desc:
        raise HTTPException(400, "Write a voice description first, e.g. 'a cheerful four-year-old boy, high-pitched child voice'")
    if not voices.health(_s()):
        raise HTTPException(400, "VoiceStudio is not running (systemctl --user start reelwright-voice)")
    return _submit("voice", f"Voice: {c['name']}", dialogue.job_design_voice, sid=sid, cid=cid, description=desc)


@app.get("/api/voices/profiles")
def voice_profiles():
    """Voices saved in VoiceStudio's library, to cast onto characters."""
    try:
        return voices.profiles(_s())
    except voices.VoiceError as exc:
        raise HTTPException(400, f"{exc}. Start it with: systemctl --user start reelwright-voice") from None


@app.post("/api/s/{sid}/characters/{cid}/voice/profile")
def char_voice_profile(sid: str, cid: str, body: dict = Body(...)):
    """Cast a VoiceStudio voice profile {profile_id} as the character's reference voice."""
    c = store.get_character(sid, cid) or _404("character")
    pid = str(body.get("profile_id") or "").strip()
    try:
        prof = next((p for p in voices.profiles(_s()) if p["id"] == pid), None)
        if prof is None:
            raise HTTPException(404, f"VoiceStudio has no voice '{pid}'")
        wav = voices.profile_audio(_s(), pid)
    except voices.VoiceError as exc:
        raise HTTPException(400, str(exc)) from None
    safe = re.sub(r"[^A-Za-z0-9_-]+", "_", pid)
    path = os.path.join(store.char_dir(sid, cid), f"voice_vs_{safe}.wav")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(wav)
    v = c.setdefault("voice", {})
    v.update(file=store.rel(path), designed=False, profile={"id": pid, "name": prof["name"]})
    if prof["ref_text"]:
        v["ref_text"] = prof["ref_text"]
    else:
        v.pop("ref_text", None)                  # transcribed when the dialogue is voiced
    return store.save_character(sid, c, bump=False)   # takes are keyed on the audio, frames stay valid


@app.post("/api/s/{sid}/characters/{cid}/sheet")
def char_sheet(sid: str, cid: str, body: dict = Body(default={})):
    src = _image_choice(body.get("source")) or "flux_lora"
    approval = None
    try:
        character = store.get_character(sid, cid) or _404("character")
        bible = store.bible(sid)
        refs = [rel for rel in (character.get("refs") or []) if os.path.isfile(store.abs_media(rel))]
        mode = "image2image" if refs else "text2image"
        aspect = bible["style"].get("aspect") or "16:9"
        lines = _asset_image_lines(src, [(f"character:{cid}:{view}", mode)
                                         for view, _prompt in prompts.character_sheet_prompts(character, bible)], aspect)
        approval = _consume_asset_image_quote(sid, body, lines, 1)
        return _submit("sheet", f"Character sheet: {cid}", jobs.job_character_sheet, sid=sid, cid=cid,
                       source=src, openart_approval=approval)
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        if approval:
            openart.release_quote(approval)
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/characters/{cid}/sheet/quote")
def char_sheet_quote(sid: str, cid: str, body: dict = Body(default={})):
    character = store.get_character(sid, cid) or _404("character")
    bible = store.bible(sid)
    src = _image_choice(body.get("source"))
    refs = [rel for rel in (character.get("refs") or []) if os.path.isfile(store.abs_media(rel))]
    mode = "image2image" if refs else "text2image"
    aspect = bible["style"].get("aspect") or "16:9"
    try:
        lines = _asset_image_lines(src, [(f"character:{cid}:{view}", mode)
                                         for view, _prompt in prompts.character_sheet_prompts(character, bible)], aspect)
        return _new_asset_image_quote(sid, lines, 1)
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/locations")
def loc_create(sid: str, body: dict = Body(...)):
    loc = store.new_location(body.get("name", "New location"))
    loc["id"] = ""
    return store.save_location(sid, loc, bump=False)


@app.put("/api/s/{sid}/locations/{lid}")
def loc_put(sid: str, lid: str, body: dict = Body(...)):
    cur = store.get_location(sid, lid) or _404("location")
    _guard(lambda: elements.guard_identity("location", cur, body))
    keep = {k: cur.get(k) for k in ("id", "plates", "candidates", "version")}
    return store.save_location(sid, {**cur, **body, **keep, "draft": False}, bump=True)


@app.delete("/api/s/{sid}/locations/{lid}")
def loc_delete(sid: str, lid: str):
    _ensure_idle(sid)
    store.get_location(sid, lid) or _404("location")
    store.archive_dir(store.loc_dir(sid, lid))
    return {"ok": True}


@app.post("/api/s/{sid}/locations/{lid}/plates")
def loc_plates(sid: str, lid: str, body: dict = Body(...)):
    store.get_location(sid, lid) or _404("location")
    variant = body.get("variant") or "day"
    src = _image_choice(body.get("source")) or "zimage"
    approval = None
    try:
        lines = _asset_image_lines(src, [(f"location:{lid}:{variant}", "text2image")],
                                   store.get_style(sid).get("aspect") or "16:9")
        image_count = 1 if openart_images.is_source(src) else 4
        approval = _consume_asset_image_quote(sid, body, lines, image_count)
        return _submit("plates", f"Plates: {lid}/{variant}", jobs.job_location_plate, sid=sid, lid=lid,
                       variant=variant, source=src, count=image_count, openart_approval=approval)
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        if approval:
            openart.release_quote(approval)
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/locations/{lid}/plates/quote")
def loc_plates_quote(sid: str, lid: str, body: dict = Body(default={})):
    store.get_location(sid, lid) or _404("location")
    variant = body.get("variant") or "day"
    src = _image_choice(body.get("source"))
    try:
        lines = _asset_image_lines(src, [(f"location:{lid}:{variant}", "text2image")],
                                   store.get_style(sid).get("aspect") or "16:9")
        return _new_asset_image_quote(sid, lines, 1 if lines else 4)
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/locations/{lid}/upload")
async def loc_upload(sid: str, lid: str, variant: str = Form("day"), file: UploadFile = File(...)):
    loc = store.get_location(sid, lid) or _404("location")
    p = await _save_upload(file, os.path.join(store.loc_dir(sid, lid), "candidates"))
    loc["candidates"] = (loc.get("candidates") or []) + [{"file": store.rel(p), "variant": variant, "source": "upload"}]
    return store.save_location(sid, loc, bump=False)


def _location_picture(loc: dict, variant: str = "", file: str = "") -> str:
    """The picture to describe a location from: the one asked for, else the approved plate for this time of day,
    any approved plate, the newest upload, the newest candidate."""
    known = {c.get("file") for c in loc.get("candidates") or []} | set((loc.get("plates") or {}).values())
    if file:
        if file not in known:
            raise HTTPException(400, "That picture does not belong to this location.")
        return file
    plates = loc.get("plates") or {}
    candidates = loc.get("candidates") or []
    uploads = [c["file"] for c in candidates if c.get("source") == "upload"]
    for choice in (plates.get(variant), next(iter(plates.values()), None), uploads[-1] if uploads else None,
                   candidates[-1]["file"] if candidates else None):
        if choice and os.path.exists(store.abs_media(choice)):
            return choice
    raise HTTPException(400, "Render, upload or approve a picture of this location first.")


@app.post("/api/s/{sid}/locations/{lid}/describe-reference")
def loc_describe_reference(sid: str, lid: str, body: dict | None = Body(default=None)):
    """Suggest the location's description, palette and the lighting of one time of day from its approved plate
    (or another of its pictures). Only suggestions: the page fills the fields and the user saves."""
    loc = store.get_location(sid, lid) or _404("location")
    body = body or {}
    variant = str(body.get("variant") or next(iter(loc.get("variants") or {"day": ""}))).strip()
    picture = _location_picture(loc, variant, str(body.get("file") or ""))
    schema = {"type": "object", "properties": {
        "name": {"type": "string"}, "description": {"type": "string"},
        "palette": {"type": "string"}, "lighting": {"type": "string"}, "day_variant": {"type": "string"}},
        "required": ["name", "description", "palette", "lighting"]}
    prompt = ("This picture is the approved reference plate of a film location: the place every shot set here is "
              "drawn from. Describe only what is visible and permanent, so an image model can redraw the same place. "
              "Name: a short label, 1-3 words. Description: 50-90 words of fixed geography: layout and size, "
              "architecture, walls, floor, ceiling or sky, doors and windows, key furniture and objects and where they "
              "are, materials and condition. Never mention people, characters, actions, story, camera or time of day "
              "in the description, and do not invent areas outside the picture. Palette: 3-6 dominant colours. "
              f"Lighting: one sentence on the light in this picture (source, direction, warmth) as the '{variant}' "
              "lighting of this place. Return the requested JSON.")
    try:
        fields = llm.chat(_s(), "vision", "You describe film locations from reference pictures, precisely and briefly.",
                          prompt, schema, images=[store.abs_media(picture)], temperature=0.2)
    except Exception as exc:
        raise HTTPException(502, f"Reference analysis failed: {exc}") from exc
    lighting = str(fields.get("lighting") or fields.get("day_variant") or "").strip()
    return {**fields, "lighting": lighting, "day_variant": lighting, "variant": variant, "picture": picture}


def _picked_files(body: dict, items: list[dict]) -> set[str]:
    """{all: true} picks every generated image; {files: [...]} picks those (each must be in the list)."""
    have = {x.get("file") for x in items if x.get("file")}
    if body.get("all") is True:
        return have
    files = body.get("files")
    if not isinstance(files, list) or not files or not all(isinstance(f, str) for f in files):
        raise HTTPException(400, "Send files: [paths] or all: true.")
    unknown = [f for f in files if f not in have]
    if unknown:
        raise HTTPException(400, f"Not among the generated images: {', '.join(unknown[:3])}")
    return set(files)


def _ensure_not_rendering(sid: str, kind: str, key: str, value: str, name: str):
    for job in jobs.QUEUE.list():
        params = job.get("params", {})
        if job["status"] in ("queued", "running") and job.get("kind") == kind \
                and params.get("sid") == sid and params.get(key) == value:
            raise HTTPException(409, f"{name} is still rendering images. Wait for it, or cancel it, before removing.")


@app.post("/api/s/{sid}/characters/{cid}/sheet/remove")
def char_sheet_remove(sid: str, cid: str, body: dict = Body(...)):
    """Remove generated character-sheet images from the list. Images in use as references stay; files stay on disk."""
    c = store.get_character(sid, cid) or _404("character")
    _ensure_not_rendering(sid, "sheet", "cid", cid, c.get("name") or cid)
    picked = _picked_files(body, c.get("sheet") or [])
    in_use = set(c.get("refs") or []) | {v for v in (c.get("outfit_refs") or {}).values() if isinstance(v, str)}
    if c.get("locked"):
        # A locked identity keeps every sheet view frames are drawn from: the views in the current brief look,
        # and the whole sheet when there are no references (frames then take the face from the sheet).
        if not c.get("refs"):
            _guard(lambda: elements.guard_identity("character", c, what="removing sheet images"))
        look = prompts.brief_look(c)
        in_use |= {x.get("file") for x in c.get("sheet") or [] if look and x.get("brief_look") == look}
    kept = sorted(picked & in_use)
    gone = picked - in_use
    if gone:
        c["sheet"] = [x for x in c.get("sheet") or [] if x.get("file") not in gone]
        c = store.save_character(sid, c, bump=False)
    return {"character": c, "removed": len(gone), "kept": kept}


@app.post("/api/s/{sid}/locations/{lid}/candidates/remove")
def loc_candidates_remove(sid: str, lid: str, body: dict = Body(...)):
    """Remove generated plate candidates from the list. Approved plates stay; files stay on disk."""
    loc = store.get_location(sid, lid) or _404("location")
    _ensure_not_rendering(sid, "plates", "lid", lid, loc.get("name") or lid)
    picked = _picked_files(body, loc.get("candidates") or [])
    approved = {f for f in (loc.get("plates") or {}).values() if isinstance(f, str)}
    kept = sorted(picked & approved)
    gone = picked - approved
    if gone:
        loc["candidates"] = [x for x in loc.get("candidates") or [] if x.get("file") not in gone]
        loc = store.save_location(sid, loc, bump=False)
    return {"location": loc, "removed": len(gone), "kept": kept}


@app.post("/api/s/{sid}/locations/{lid}/approve")
def loc_approve(sid: str, lid: str, body: dict = Body(...)):
    loc = store.get_location(sid, lid) or _404("location")
    _guard(lambda: elements.guard_identity("location", loc, what="approving a new plate"))
    loc.setdefault("plates", {})[body.get("variant") or "day"] = body["file"]
    loc["draft"] = False          # approving the picture is the review: the place now comes from this image
    return store.save_location(sid, loc, bump=False)


def _guard(check):
    try:
        check()
    except elements.Locked as exc:
        raise HTTPException(409, str(exc)) from None


@app.post("/api/s/{sid}/e/{eid}/takes/openart_resume")
def takes_openart_resume(sid: str, eid: str):
    """Collect paid OpenArt videos left behind by an interrupted job (spends nothing)."""
    e = _ep(sid, eid)
    if not jobs.openart_pending(e):
        raise HTTPException(400, "No interrupted OpenArt generations in this episode.")
    return _submit("takes", "Collect interrupted OpenArt videos", jobs.job_resume_openart, sid=sid, eid=eid)


@app.get("/api/health")
def health():
    """Fast readiness check for monitoring: storage, disk, GPU services, OpenArt, unfinished work."""
    s = _s()
    checks = {}
    try:
        probe = os.path.join(settings_mod.DATA_ROOT, f".health_{uuid.uuid4().hex}")
        with open(probe, "w") as f:
            f.write("ok")
        os.unlink(probe)
        checks["storage"] = {"ok": True}
    except OSError as exc:
        checks["storage"] = {"ok": False, "error": str(exc)}
    free = shutil.disk_usage(settings_mod.DATA_ROOT).free
    checks["disk"] = {"ok": free > 5 * 1024 ** 3, "free_gb": round(free / 1024 ** 3, 1)}
    checks["comfy"] = {"ok": comfy_mod.Comfy(s["comfy_host"]).alive(), "host": s["comfy_host"]}
    try:
        checks["openart_mcp"] = {"ok": bool(openart_mcp.status().get("connected"))}
    except Exception as exc:
        checks["openart_mcp"] = {"ok": False, "error": str(exc)}
    listed = jobs.QUEUE.list()
    pending = []
    for series in store.list_series():
        for episode in store.list_episodes(series["id"]):
            full = store.get_episode(series["id"], episode["id"]) or {}
            pending += [{"sid": series["id"], "eid": episode["id"], **row} for row in jobs.openart_pending(full)]
    checks["jobs"] = {"ok": True, "running": sum(j["status"] == "running" for j in listed),
                      "queued": sum(j["status"] == "queued" for j in listed),
                      "interrupted": sum(j["status"] == "interrupted" for j in listed)}
    checks["openart_pending"] = {"ok": not pending, "count": len(pending),
                                 "episodes": sorted({f"{p['sid']}/{p['eid']}" for p in pending})}
    essential = ("storage", "disk")
    return {"ok": all(checks[k]["ok"] for k in essential), "checks": checks}


@app.get("/api/s/{sid}/e/{eid}/director")
def director_get(sid: str, eid: str):
    e = _ep(sid, eid)
    return {"messages": (e.get("director") or {}).get("messages") or []}


def _legacy_movie_mode(sid: str, eid: str) -> bool:
    """The old movie autopilot is only used by unconverted Take-editor episodes."""
    episode = store.get_episode(sid, eid) or {}
    return movie_director.is_movie(sid) and not bool((episode.get("film") or {}).get("scenes"))


def _movie_action_shots(sid: str, eid: str, action: dict) -> list[str]:
    episode = store.get_episode(sid, eid) or {}
    shots = episode.get("shots") or []
    kind, target = action.get("type"), str(action.get("target") or "").strip()
    if kind == "split_shot":
        # the shot and the new pieces after it (ids <id>_2, <id>_3 ...): all of them need a frame and a take
        target = str(action.get("target") or "").strip()
        return [shot["id"] for shot in shots if shot["id"] == target or shot["id"].startswith(target + "_")]
    if kind in {"edit_shot", "delete_shot"}:
        # Sound notes feed ambience/SFX and do not change the existing frame or take pixels.
        # Reopening all 32 video approvals for an audio-only note previously restarted the film.
        if kind == "edit_shot" and action.get("field") == "sound":
            return []
        wanted = {shot["id"] for shot in shots} if target.lower() == "all" else {value.strip() for value in target.split(",")}
        return [shot["id"] for shot in shots if shot["id"] in wanted]
    if kind == "replan_scene":
        return [shot["id"] for shot in shots if shot.get("scene_id") == target]
    if kind == "edit_character":
        return [shot["id"] for shot in shots if any(c.get("id") == target for c in shot.get("characters") or [])]
    if kind == "edit_location":
        return [shot["id"] for shot in shots if shot.get("location_id") == target]
    return []


def _movie_audio_repair_intent(message: str) -> bool:
    text = (message or "").casefold()
    concerns_speech = re.search(r"\b(?:voice|voices|dialogue|speech|spoken lines|narration)\b", text)
    requests_repair = re.search(
        r"\b(?:fix|repair|replace|revoice|generate|add|restore|missing|wrong|weird|wired|child|robotic|"
        r"irrelevant|sync|change)\b", text)
    return bool(concerns_speech and requests_repair)


def _movie_elevenlabs_intent(message: str) -> bool:
    """Only use billed ElevenLabs speech when the user explicitly names the provider."""
    return bool(re.search(r"\beleven\s*labs\b", (message or "").casefold()))


def _movie_elevenlabs_model(message: str) -> str:
    text = (message or "").casefold()
    if re.search(r"\b(?:flash\s*v?2\.?5|v?2\.?5\s*flash)\b", text):
        return "eleven_flash_v2_5"
    if re.search(r"\b(?:multilingual\s*v?2|v?2\s*multilingual)\b", text):
        return "eleven_multilingual_v2"
    if re.search(r"\bv?3\b", text):
        return "eleven_v3"
    return "eleven_v4"


def _movie_voice_repair_descriptions(sid: str, eid: str, message: str) -> dict[str, str]:
    """Refresh only named or clearly problematic speaker voices, keeping their established gender/tone cues."""
    episode, bible = store.get_episode(sid, eid) or {}, store.bible(sid)
    speakers = {store.resolve_character_id(bible["characters"], d.get("speaker"))
                for shot in episode.get("shots") or [] for d in shot.get("dialogue") or []
                if (d.get("line") or "").strip()}
    speakers.discard(None)
    text = (message or "").casefold()
    named = {cid for cid in speakers
             if re.search(rf"\b{re.escape(str((bible['characters'].get(cid) or {}).get('name') or cid).casefold())}\b", text)
             or re.search(rf"\b{re.escape(str(cid).casefold())}\b", text)}
    has_quality_issue = bool(re.search(r"\b(?:wrong|weird|wired|child|robotic|irrelevant|bad|inconsistent|"
                                       r"doesn't sound|does not sound|not the right)\b", text))
    if not has_quality_issue:
        return {}
    targets = named or speakers
    result = {}
    for cid in targets:
        character = bible["characters"].get(cid) or {}
        voice = character.get("voice") or {}
        current = str(voice.get("description") or "").strip()
        cues = " ".join((current, str(character.get("appearance") or ""),
                         str(character.get("acting_notes") or ""))).casefold()
        gender = "male" if re.search(r"\b(?:male|man|boy|he|him)\b", cues) else \
                 "female" if re.search(r"\b(?:female|woman|girl|she|her)\b", cues) else ""
        base = re.sub(r"\b(?:childlike|child|boyish|girlish|little boy|little girl)\b", "", current,
                      flags=re.I).strip(" ,.;")
        prefix = f"Natural, clearly adult {gender} voice" if gender else "Natural, clearly adult voice"
        result[cid] = prefix + (f", preserving these qualities: {base}." if base else ".") + \
                      " Human and conversational; avoid childlike, robotic, or exaggerated delivery."
    return result


def _movie_expand_dependencies(sid: str, eid: str, shot_ids: set[str]) -> set[str]:
    episode = store.get_episode(sid, eid) or {}
    affected = set(shot_ids)
    changed = True
    while changed:
        changed = False
        for shot in episode.get("shots") or []:
            if shot.get("frame_from") in affected and shot.get("id") not in affected:
                affected.add(shot["id"])
                changed = True
    return affected


MOTION_FIELDS = ("action", "camera", "motion_prompt_extra", "motion_prompt_override")

TAKE_ONLY_FIELDS = {"motion_preset", "motion_prompt_extra", "engine", "video_model", "video_mode", "duration_s",
                    "sound", "voiceover", "sings", "notes"}


TAKE_REQUEST = re.compile(r"^\s*For movie shot (\S+?), the video take needs this change:", re.I)


def _apply_movie_actions(sid: str, eid: str, actions: list[dict], take_only: str | None = None) -> list[str]:
    """Apply only the validated, stored Director proposals, then reopen exactly what they change: a motion or
    video change reopens only the take (the locked frame stays); a picture change reopens the frame and take
    and drops the Director's older automatic notes so they cannot contradict the request."""
    applied, affected, source_changed, frame_changed, summaries = [], set(), set(), set(), []

    def replan(scene_id):
        _ensure_idle(sid, eid)
        return _submit("replan", f"Re-plan {scene_id} (Director)", jobs.job_replan_scene,
                       sid=sid, eid=eid, scene_id=scene_id)

    for item in actions:
        if item.get("status") != "proposed":
            continue
        action_shots = set(_movie_action_shots(sid, eid, item))
        if take_only and (item.get("type") != "edit_shot" or action_shots != {take_only}):
            # Asked from one take's card: only that shot's own fields change; nothing else is re-planned.
            item["status"] = "skipped"
            continue
        affected.update(action_shots)
        if item.get("type") == "edit_shot" and item.get("field") == "frame_source":
            source_changed.update(action_shots)
        if not take_only and not (item.get("type") == "edit_shot" and str(item.get("field") or "") in TAKE_ONLY_FIELDS):
            # (a take request keeps the approved first frame: only the video take is rendered again)
            frame_changed.update(action_shots)
        director.apply(sid, eid, str(item.get("id") or ""), submit_replan=replan)
        applied.append(str(item.get("id") or ""))
        summaries.append(str(item.get("summary") or f"{item.get('type')} {item.get('target')}"))
    if affected:
        frame_changed = _movie_expand_dependencies(sid, eid, frame_changed) if frame_changed else set()
        affected = affected | frame_changed
        def resume(ep):
            state = ep.setdefault("movie_director", movie_director._initial(ep))
            movie_director.dismiss_pending(ep)
            state = ep["movie_director"]
            state.update({"mode": "run", "paused": False, "pending_question": None, "recovery": None,
                          "updated_at": store.now()})
            if affected:
                for shot_id in affected:
                    shot = store.find_shot(ep, shot_id)
                    if shot:
                        movie_director.drop_auto_notes(shot, ("image_prompt_extra", "motion_prompt_extra")
                                                       if shot_id in frame_changed else ("motion_prompt_extra",))
                        # The old takes answer the old request: set them aside so a new take is rendered,
                        # instead of the review re-approving the clip the user asked to change.
                        takes = shot.setdefault("takes", {})
                        if takes.get("items"):
                            takes.setdefault("items_archived", []).extend(takes["items"])
                        takes.update({"items": [], "selected": None, "locked": False})
                        state.setdefault("auto_retry_pending", {}).pop(shot_id, None)
                movie_director.invalidate_plan(ep, sorted(affected), sorted(frame_changed), changes=summaries,
                                               review=not take_only)
                state = ep["movie_director"]
                state.update({"mode": "run", "paused": False})
            if frame_changed or source_changed:
                # New frames for the changed shots: never fall back to a candidate drawn for the old request.
                cursors = state.setdefault("frame_review_from", {})
                retries = state.setdefault("auto_retries", {})
                for shot_id in frame_changed | source_changed:
                    retries.pop(f"frame:{shot_id}", None)
                    retries.pop(f"take:{shot_id}", None)
                    shot = store.find_shot(ep, shot_id)
                    cursors[shot_id] = len((shot.get("frame") or {}).get("candidates") or [])
        store.update_episode(sid, eid, resume)
    return applied


@app.post("/api/s/{sid}/e/{eid}/director/chat")
def director_chat(sid: str, eid: str, request: Request, body: dict = Body(...)):
    """One Director turn: a reply plus proposed changes; nothing is changed until a proposal is applied."""
    _ep(sid, eid)
    message = str(body.get("message") or "").strip()
    # A typed answer to a workflow card is the same decision as clicking its button.
    # Route explicit option references directly so the LLM cannot acknowledge a choice
    # without actually consuming the pending production question.
    legacy_movie = _legacy_movie_mode(sid, eid)
    if legacy_movie and message:
        pending_state = movie_director.refresh(sid, eid) or {}
        question = pending_state.get("pending_question") or {}
        kind = question.get("kind")
        choice_id = None
        candidate_index = None
        if kind == "frame_review":
            option = re.search(r"\b(?:option|candidate|frame|image)\s*#?\s*(\d+)\b", message, re.I)
            unchanged = re.search(r"\bunchanged\b", message, re.I)
            if option:
                shot_id = str((question.get("payload") or {}).get("shot_id") or "")
                episode = store.get_episode(sid, eid) or {}
                shot = next((item for item in episode.get("shots") or [] if item.get("id") == shot_id), {})
                candidates = ((shot.get("frame") or {}).get("candidates") or [])
                cursor = (pending_state.get("frame_review_from") or {}).get(shot_id, 0)
                cursor = max(0, min(cursor if isinstance(cursor, int) else 0, len(candidates)))
                option_number = int(option.group(1))
                if 1 <= option_number <= len(candidates) - cursor:
                    candidate_index = cursor + option_number - 1
                    choice_id = "use_best_frame"
            elif unchanged:
                choice_id = "use_best_frame"
        if choice_id:
            try:
                _answer_movie_director(sid, eid, {"question_id": question.get("id"), "choice_id": choice_id,
                                                   "candidate_index": candidate_index, "user_text": message})
            except (ValueError, TypeError, director.Invalid) as exc:
                raise HTTPException(409, str(exc)) from exc
            shot = ((question.get("payload") or {}).get("shot_id") or "")
            selection = f"option {option.group(1)}" if candidate_index is not None else "the selected frame"
            content = f"I’ve locked {selection} for {shot} and continued production."
            movie_director.chat_event(sid, eid, content, event_id=f"typed-frame-choice-{question.get('id')}")
            return {"in_scope": True, "content": content,
                    "actions": [], "choices": []}
    s = _s()
    model_ref = "codex" if legacy_movie else str(body.get("model_ref") or "").strip()
    autopilot = bool((movie_director.refresh(sid, eid) or {}).get("autopilot_enabled")) if legacy_movie else False
    try:
        conn = cloud.resolve_text(s, model_ref)[0] if model_ref else llm.provider(s, "planner")
    except cloud.CloudError as exc:
        raise HTTPException(400, str(exc)) from exc
    plan_use = nullcontext()
    if conn == "chatgpt_plan":
        _require_loopback(request)
        if not chatgpt_plan.status().get("sharing"):
            raise HTTPException(400, "Connect ChatGPT and approve plan usage before selecting this model.")
        plan_use = chatgpt_plan.assistant_plan_use()
    try:
        with plan_use:
            turn = director.chat(s, sid, eid, message, model_ref, autopilot=autopilot)
        if legacy_movie:
            try:
                if _movie_audio_repair_intent(message):
                    episode = store.get_episode(sid, eid) or {}
                    use_elevenlabs = _movie_elevenlabs_intent(message)
                    voice_descriptions = {}
                    model_id = _movie_elevenlabs_model(message)
                    if use_elevenlabs:
                        bible = store.bible(sid)
                        required = {}
                        unresolved = set()
                        for shot in episode.get("shots") or []:
                            for line in shot.get("dialogue") or []:
                                if not (line.get("line") or "").strip():
                                    continue
                                cid = store.resolve_character_id(bible["characters"], line.get("speaker"))
                                character = bible["characters"].get(cid) if cid else None
                                if character:
                                    required[cid] = character
                                else:
                                    unresolved.add(str(line.get("speaker") or "Unknown speaker"))
                        missing = [character.get("name") or cid for cid, character in required.items()
                                   if not (character.get("voice") or {}).get("elevenlabs_voice_id")] + sorted(unresolved)
                        has_dialogue = bool(required or unresolved)
                        problem = ("There are no dialogue lines in this film to revoice."
                                   if not has_dialogue else "Connect ElevenLabs on AI models before I can generate these voices."
                                   if not elevenlabs.status()["ready"] else
                                   "Assign an ElevenLabs voice to " + ", ".join(missing) + "." if missing else
                                   "Build the Cut timeline before I can replace its dialogue tracks and export.")
                        if (has_dialogue and elevenlabs.status()["ready"] and not missing
                                and (episode.get("timeline") or {}).get("clips")):
                            problem = ""
                        if problem:
                            turn["content"] = problem + " I have not changed the audio or video."
                        else:
                            names = ", ".join(character.get("name") or cid for cid, character in required.items())
                            turn["content"] = (
                                f"I’m replacing the dialogue with the assigned ElevenLabs voices for {names} and exporting Cut. "
                                "I’ll keep the existing video clips and timing unchanged; no frames, takes, or lip-sync video passes will run."
                            )
                    else:
                        voice_descriptions = _movie_voice_repair_descriptions(sid, eid, message)
                        turn["content"] = (
                            "I’m repairing dialogue with local VoiceStudio voices on the existing Cut timeline. "
                            "Approved video clips and shot timing will stay unchanged; no frames or takes will be regenerated. "
                            "I’ll export Cut after the replacement voices are ready."
                        )
                    turn["actions"], turn["choices"] = [], []
                    turn_at = turn.get("at")
                    def prepare_audio_repair(ep):
                        for saved in reversed((ep.get("director") or {}).get("messages") or []):
                            if saved.get("role") == "assistant" and saved.get("at") == turn_at:
                                saved.update(content=turn["content"], actions=[], choices=[])
                                break
                        workflow = ep.setdefault("movie_director", movie_director._initial(ep))
                        movie_director.dismiss_pending(ep)
                        # Voice repair/export must never let Autopilot restart picture work afterward.
                        workflow["paused"] = True
                        workflow["updated_at"] = store.now()
                    store.update_episode(sid, eid, prepare_audio_repair)
                    workflow = store.get_episode(sid, eid).get("movie_director") or {}
                    active = workflow.get("active_job") or {}
                    if active.get("kind") in {"frames", "takes"} and active.get("id"):
                        jobs.QUEUE.cancel(active["id"])
                    if use_elevenlabs and problem:
                        movie_director.chat_event(sid, eid, turn["content"],
                            event_id=f"movie-audio-repair-needs-setup-{turn_at}")
                        return turn
                    if use_elevenlabs:
                        # Named in chat: later rebuilds of this film keep using the assigned ElevenLabs voices.
                        store.update_episode(sid, eid, lambda ep: ep.setdefault("movie_director", {}).update(
                            {"elevenlabs_voices": True}))
                    repair_fn = jobs.job_movie_elevenlabs_revoice_and_export if use_elevenlabs else dialogue.job_movie_audio_repair
                    params = ({"model_id": model_id} if use_elevenlabs else {"voice_descriptions": voice_descriptions})
                    job = _submit("dialogue", f"Director voice repair {eid}", repair_fn,
                                  sid=sid, eid=eid, **params)
                    movie_director.chat_event(sid, eid, turn["content"],
                        event_id=f"movie-audio-repair-start-{job['id']}")
                    return turn
                proposed_actions = turn.get("actions") or []
                take_request = TAKE_REQUEST.match(message)
                take_shot = take_request.group(1) if take_request else None
                applied = _apply_movie_actions(sid, eid, proposed_actions, take_only=take_shot)
                if take_shot:
                    turn["actions"] = [{**action, "status": "applied" if action.get("id") in applied else
                                        ("skipped" if action.get("status") == "skipped" else action.get("status"))}
                                       for action in proposed_actions]
                    return _movie_take_only_render(sid, eid, take_shot, turn, applied)
                if applied:
                    visual_changes = any(action.get("id") in applied and _movie_action_shots(sid, eid, action)
                                         for action in proposed_actions)
                    turn["content"] = (turn.get("content") or "") + (
                        " I’ve made those edits; below is what changed and what I’d redo. Nothing renders until you say go ahead."
                        if visual_changes else
                        " I’ve applied the audio note; approved frames and takes remain locked.")
                    turn["actions"] = [{**action, "status": "applied" if action.get("id") in applied else action.get("status")}
                                       for action in turn.get("actions") or []]
                else:
                    # A free-text note can replace the workflow's pending review question.
                    def resume_from_note(ep):
                        movie_director.dismiss_pending(ep)
                        workflow = ep["movie_director"]
                        workflow.update({"paused": bool(turn.get("choices")) and not workflow.get("autopilot_enabled"), "mode": "run",
                                                      "updated_at": store.now()})
                    store.update_episode(sid, eid, resume_from_note)
                advance_movie_workflow(sid, eid)
            except director.Invalid as exc:
                turn["content"] = (turn.get("content") or "") + f" I couldn’t safely apply that change: {exc}"
        elif _film_control(sid, eid):
            turn = _director_take_control(sid, eid, turn)
        return turn
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except (llm.LLMError, cloud.CloudError) as exc:
        raise HTTPException(502, str(exc)) from exc


def _film_control(sid: str, eid: str) -> bool:
    """The Director has full control of the beat film (default on): it applies its own changes and starts jobs."""
    return (store.get_episode(sid, eid) or {}).get("film", {}).get("director_control", True) is not False


def _film_submitter(sid, eid):
    def film(step, **params):
        if step == "stop":
            return _film_stop(sid, eid)
        return film_step(sid, eid, step, params)
    return film


def _is_film_action(a: dict) -> bool:
    return a.get("type") in film_director.ACTIONS or (a.get("type") == "edit_style"
                                                     and a.get("field") in ("film_images", "film_video"))


def _director_take_control(sid: str, eid: str, turn: dict) -> dict:
    """Full control: apply every proposal of this turn now, in order (edits first, then the job that uses them).
    A change that cannot be applied is reported in the reply instead of waiting for a click."""
    def replan(scene_id):
        _ensure_idle(sid, eid)
        return _submit("replan", f"Re-plan {scene_id} (Director)", jobs.job_replan_scene, sid=sid, eid=eid,
                       scene_id=scene_id)
    film = _film_submitter(sid, eid)
    actions = list(turn.get("actions") or [])
    mine = [a for a in actions if a.get("status") == "proposed" and _is_film_action(a)]
    if _film_jobs(sid, eid) and any(a.get("type") != "stop_film" for a in mine):
        # A job is working on the film: stop it, apply these once it has stopped, then carry on.
        _film_take_over(sid, eid, [a["id"] for a in mine if a.get("type") != "stop_film"])
        fresh = {a.get("id"): a for m in (store.get_episode(sid, eid).get("director") or {}).get("messages") or []
                 for a in m.get("actions") or []}
        turn["actions"] = [fresh.get(a.get("id"), a) for a in actions]
        if any(a.get("status") == "waiting" for a in turn["actions"]):
            turn["content"] = (turn.get("content") or "") + (" I'm stopping the running job first; these changes go "
                                                            "in as soon as it stops, then I carry on.")
        return turn
    order = sorted(range(len(actions)), key=lambda k: actions[k].get("type") in film_director.JOB_ACTIONS)
    done, problems = [], []
    for k in order:
        a = actions[k]
        if a.get("status") != "proposed" or not _is_film_action(a):
            continue          # full control covers the film; shot-list and bible changes still wait for Apply
        try:
            director.apply(sid, eid, a["id"], submit_replan=replan, submit_film=film)
            a["status"] = "applied"
            done.append(a.get("summary") or a.get("type"))
        except (director.Invalid, HTTPException, KeyError) as exc:
            msg = exc.detail if isinstance(exc, HTTPException) else str(exc)
            a["status"], a["error"] = "failed", str(msg)[:300]
            problems.append(f"{a.get('type')} {a.get('target')}: {msg}")
    if problems:
        turn["content"] = (turn.get("content") or "") + " Not done: " + "; ".join(problems)[:600]

    def save(ep):
        msgs = (ep.get("director") or {}).get("messages") or []
        for m in reversed(msgs):
            if m.get("role") == "assistant" and m.get("at") == turn.get("at"):
                m.update(content=turn["content"], actions=actions)
                break
    store.update_episode(sid, eid, save)
    turn["actions"] = actions
    return turn


@app.post("/api/s/{sid}/e/{eid}/director/apply")
def director_apply(sid: str, eid: str, body: dict = Body(...)):
    """Apply one stored Director proposal by its id (the client cannot change what it does)."""
    _ep(sid, eid)

    def replan(scene_id):
        _ensure_idle(sid, eid)
        return _submit("replan", f"Re-plan {scene_id} (Director)", jobs.job_replan_scene, sid=sid, eid=eid, scene_id=scene_id)

    film = _film_submitter(sid, eid)
    try:
        held = director._find(_ep(sid, eid), str(body.get("id") or ""))
    except KeyError:
        raise HTTPException(404, "That proposal no longer exists.") from None
    if _is_film_action(held) and held.get("type") != "stop_film" and held.get("status") == "proposed" \
            and _film_take_over(sid, eid, [held["id"]]):
        return {"summary": held.get("summary"), "waiting": True, "episode": _decorate(sid, _ep(sid, eid))}
    try:
        action = director._find(_ep(sid, eid), str(body.get("id") or ""))
        result = director.apply(sid, eid, str(body.get("id") or ""), submit_replan=replan, submit_film=film)
    except KeyError:
        raise HTTPException(404, "That proposal no longer exists.") from None
    except director.Invalid as exc:
        raise HTTPException(409, f"Not applied: {exc}") from None
    if _legacy_movie_mode(sid, eid):
        affected = _movie_expand_dependencies(sid, eid, set(_movie_action_shots(sid, eid, action)))
        source_changed = set(_movie_action_shots(sid, eid, action)) if (
            action.get("type") == "edit_shot" and action.get("field") == "frame_source") else set()
        def resume_movie(ep):
            movie_director.dismiss_pending(ep)
            if affected:
                movie_director.invalidate_plan(ep, affected, review=False)   # the Apply button was the confirmation
            state = ep.setdefault("movie_director", movie_director._initial(ep))
            state.update(
                {"mode": "run", "paused": False, "pending_question": None, "updated_at": store.now()})
            if source_changed:
                cursors = state.setdefault("frame_review_from", {})
                for shot_id in source_changed:
                    shot = store.find_shot(ep, shot_id)
                    cursors[shot_id] = len((shot.get("frame") or {}).get("candidates") or [])
        store.update_episode(sid, eid, resume_movie)
        advance_movie_workflow(sid, eid)
    return {**result, "episode": _decorate(sid, _ep(sid, eid))}


@app.post("/api/s/{sid}/e/{eid}/director/clear")
def director_clear(sid: str, eid: str):
    store.update_episode(sid, eid, lambda ep: ep.pop("director", None))
    return {"messages": []}




@app.post("/api/s/{sid}/elements/lock")
def element_lock(sid: str, body: dict = Body(...)):
    """{kind: character|location, id, locked}: a locked element keeps its identity until it is unlocked."""
    try:
        return elements.set_locked(sid, str(body.get("kind") or ""), str(body.get("id") or ""),
                                   bool(body.get("locked", True)))
    except KeyError as exc:
        raise HTTPException(404, f"Unknown {exc.args[0]}") from None
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None


# ── episodes ────────────────────────────────────────────────────────────

@app.post("/api/s/{sid}/episodes")
def ep_create(sid: str, body: dict = Body(...)):
    return store.create_episode(sid, body.get("title", "").strip() or "Episode 1")


@app.post("/api/s/{sid}/shotparser_import")
def ep_import_shotparser(sid: str, body: dict = Body(...)):
    """Import local ShotParser output as a new Reelwright episode and retain the video."""
    store.get_series(sid) or _404("series")
    analysis = body.get("analysis")
    job_id = str(body.get("job_id") or "")
    filename = os.path.basename(str(body.get("filename") or "analyzed_video.mp4").replace("\\", "/"))
    if not re.fullmatch(r"[a-f0-9]{32}", job_id):
        raise HTTPException(400, "The ShotParser job reference is invalid.")
    if not isinstance(analysis, dict) or not isinstance(analysis.get("shots"), list) or not analysis["shots"]:
        raise HTTPException(400, "ShotParser returned no shots to import.")
    suffix = os.path.splitext(filename)[1].lower()
    if suffix not in {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg"}:
        suffix = ".mp4"
    try:
        with tempfile.TemporaryDirectory(prefix="shotparser-import-") as work:
            source_path = os.path.join(work, "source" + suffix)
            response = requests.get(f"{SHOT_PARSER_URL}/api/jobs/{job_id}/video/download", stream=True, timeout=(10, 60))
            if response.status_code != 200:
                raise HTTPException(502, "ShotParser could not provide the analyzed source video.")
            total = 0
            with open(source_path, "wb") as output:
                for chunk in response.iter_content(chunk_size=1024 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > 8 * 1024 * 1024 * 1024:
                        raise HTTPException(413, "The source video exceeds Reelwright's 8 GB import limit.")
                    output.write(chunk)
            if not total:
                raise HTTPException(502, "ShotParser returned an empty source video.")
            episode = shotparser_import.import_analysis(sid, analysis, filename, source_path)
    except HTTPException:
        raise
    except requests.RequestException as exc:
        raise HTTPException(502, f"Could not reach local ShotParser at {SHOT_PARSER_URL}: {exc}") from exc
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc
    entities = analysis.get("globalEntityRegistry") or {}
    return {"id": episode["id"], "title": episode["title"], "shots": len(episode.get("shots", [])),
            "characters": len(entities.get("CHARACTERS", {})), "locations": len(entities.get("LOCATIONS", {}))}


@app.post("/api/s/{sid}/e/{eid}/clone")
def ep_clone(sid: str, eid: str, body: dict = Body(default={})):
    """Duplicate an episode in this project: story, shot list, frames, takes and cut."""
    _ensure_idle(sid, eid)
    _ep(sid, eid)
    try:
        return store.clone_episode(sid, eid, (body.get("title") or "").strip() or None)
    except KeyError:
        _404("episode")


def _motion_preview(sh: dict, b: dict, s: dict, engine: str) -> str:
    """The motion prompt exactly as the render sends it. A Wan shot longer than one clip is rendered from chained
    segments, each with its own part of the action: the preview showed the whole action as one prompt, so an edit
    seemed not to reach the render."""
    if engine == "wan" and not sh.get("motion_prompt_override"):
        n = prompts.wan_segment_count(sh, s)
        if n > 1:
            return "\n\n".join(f"Segment {i + 1}/{n}: " + prompts.motion_prompt(sh, b, "wan", segment=(i, n))
                                for i in range(n))
    text = prompts.motion_prompt(sh, b, engine)
    if engine in ("openart", "openart_mcp"):
        text = prompts.openart_mentions(text, sh, b)
    return text


@app.post("/api/s/{sid}/e/{eid}/shots/preview")
def shot_prompt_preview(sid: str, eid: str, body: dict = Body(...)):
    """The motion prompt of an edited, unsaved shot, so the Shots page preview follows typing."""
    e = _ep(sid, eid)
    s = settings_mod.for_episode(_s(), e)
    b = store.bible(sid)
    current = store.find_shot(e, str(body.get("id") or "")) or {}
    sh = {**current, **{k: v for k, v in body.items() if k in EDITABLE_SHOT_FIELDS}}
    sh.setdefault("frame", {})
    engine = sh.get("engine") or b["style"].get("default_engine") or "ltx"
    try:
        return {"motion_prompt": _motion_preview(sh, b, s, engine), "engine": engine}
    except Exception as exc:
        raise HTTPException(400, f"Could not build the prompt: {exc}") from exc


def _decorate(sid: str, e: dict) -> dict:
    s = settings_mod.for_episode(_s(), e)
    b = store.bible(sid)
    planner.add_entity_mentions(e.get("shots", []), sid)
    style_override = e.get("style_override") or (e.get("reference_rebuild") or {}).get("style_override") or {}
    if style_override:
        b = {**b, "style": {**b["style"], **style_override}}
    shots = sorted(e["shots"], key=lambda x: x.get("order", 0))
    for sh in shots:
        engine = sh.get("engine") or b["style"].get("default_engine") or "ltx"
        sh["_engine"] = engine
        sh["_source"] = prompts.frame_source(sh, b) if sh.get("start_mode") == "new" else sh.get("start_mode")
        src = jobs._resolve_source(sh, b)
        opening = prompts.opening_shot(sh, b)
        refs_2511 = jobs._qwen2511_refs(opening, b) if src == "qwen_2511" else []
        sh["_image_prompt"] = jobs.qwen2511_prompt(opening, b, refs_2511) if refs_2511 else \
            prompts.image_prompt(sh, b, composition=src == "qwen_refs")
        if openart_images.is_source(src):
            sh["_image_prompt"] = prompts.openart_mentions(sh["_image_prompt"], sh, b)
        sh["_motion_prompt"] = _motion_preview(sh, b, s, engine)
        sh["_prompt_issues"] = [i["text"] for i in shot_craft.lint(sh["_motion_prompt"], sh, b) if not i["fixed"]]
        sig = store.bible_signature(b, sh)
        sh["_stale"] = bool(sh["frame"].get("candidates")) and sh["frame"].get("bible_sig") not in ("", sig)
        sh["_loras"] = prompts.image_loras(sh, b, float(s["flux"]["second_lora_scale"]))
    e["shots"] = shots
    e["_runtime"] = planner.runtime_seconds(shots)
    e["_estimate_s"] = round(planner.estimate_render_seconds(shots, e["stats"].get("spf", {}), int(s["takes_per_shot"])))
    e["_settings"] = {"takes_per_shot": s["takes_per_shot"], "candidates_per_shot": s["candidates_per_shot"],
                      "video": s["video"], "image": s["image"], "face_model": s["face_correction"]["model"], "ltx_max": s["ltx"]["max_seconds"], "wan_max": s["wan"]["max_seconds"]}
    if _legacy_movie_mode(sid, e["id"]):
        e["movie_director"] = movie_director.refresh(sid, e["id"])
    return e


@app.get("/api/s/{sid}/e/{eid}")
def ep_get(sid: str, eid: str):
    return _decorate(sid, _ep(sid, eid))


def _movie_gate(sid: str, eid: str, gate: str) -> None:
    store.update_episode(sid, eid, lambda ep: ep["gates"].update({gate: True}))


def _movie_best_frame(shot: dict) -> int | None:
    return jobs.best_candidate((shot.get("frame") or {}).get("candidates") or [])


def _movie_retry_count(sid: str, eid: str, asset: str, shot_id: str) -> int:
    episode = store.get_episode(sid, eid) or {}
    retries = ((episode.get("movie_director") or {}).get("auto_retries") or {})
    return int(retries.get(f"{asset}:{shot_id}") or 0)


MOVIE_MANUAL_RETRIES = 1
MOVIE_AUTOPILOT_RETRIES = 3      # local re-rolls are free; Autopilot must not settle for a failed check after one


def _movie_retry_limit(state: dict | None) -> int:
    return MOVIE_AUTOPILOT_RETRIES if (state or {}).get("autopilot_enabled") else MOVIE_MANUAL_RETRIES


def _movie_clear_frame_review_cursor(sid: str, eid: str, shot_id: str) -> None:
    def clear(ep):
        state = ep.get("movie_director") or {}
        state.setdefault("frame_review_from", {}).pop(shot_id, None)
        state["updated_at"] = store.now()
    store.update_episode(sid, eid, clear)


def _movie_note_retry(sid: str, eid: str, asset: str, shot_id: str, field: str, note: str) -> None:
    def apply(ep):
        shot = store.find_shot(ep, shot_id)
        current = str(shot.get(field) or "").strip()
        marker = f"Director correction: {note}"
        if marker not in current and not (field == "motion_prompt_extra" and shot.get("motion_manual")):
            shot[field] = (current + "\n" + marker).strip()[:2400]
        state = ep.setdefault("movie_director", movie_director._initial(ep))
        counts = state.setdefault("auto_retries", {})
        counts[f"{asset}:{shot_id}"] = int(counts.get(f"{asset}:{shot_id}") or 0) + 1
        if asset == "take":
            pending = state.setdefault("auto_retry_pending", {})
            pending[shot_id] = len((shot.get("takes") or {}).get("items") or [])
        state["updated_at"] = store.now()
    store.update_episode(sid, eid, apply)


def _movie_ask_paid(sid: str, eid: str, kind: str, body: dict, quote: dict) -> dict:
    lines = quote.get("lines") or []
    credits = int(quote.get("total_credits") or 0)
    details = "; ".join(f"{item.get('shot_id')}: {item.get('model')} via {item.get('engine')}, "
                         f"{item.get('credits_per_generation', 0)} credits" for item in lines)
    label = "images" if kind == "frame_quote" else "videos"
    question = (f"The next {label[:-1]} uses a paid OpenArt model. Approve {credits:,} estimated credits "
                f"for {details or 'this shot'}? No generation starts until you choose.")
    if quote.get("warnings"):
        question += "\n\nBefore you approve:\n" + "\n".join(f"• {w}" for w in quote["warnings"])
    payload = {**body, "quote_id": quote.get("quote_id")}
    return movie_director.ask(sid, eid, question,
        [{"id": "approve_quote", "label": f"Approve {credits:,} credits", "description": "Start this quoted shot."},
         {"id": "cancel_quote", "label": "Keep directing paused", "description": "No paid render will start."}],
        kind=kind, payload=payload)


def _movie_asset_message(sid: str, eid: str, content: str, artifacts: list[dict], event_id: str) -> None:
    movie_director.chat_event(sid, eid, content, artifacts=artifacts, event_id=event_id)


def _movie_check_location_plate(sid: str, lid: str, variant: str, candidate: dict) -> dict:
    """Check one generated plate against its location brief and the empty-place requirement."""
    if candidate.get("director_check"):
        return candidate["director_check"]
    loc = store.get_location(sid, lid) or {}
    prompt = (f"Film location: {loc.get('name') or lid}. Permanent description: {loc.get('description') or ''}. "
              f"Palette: {loc.get('palette') or ''}. Time variant: {variant}. The image must show this place "
              "with no people, faces, animals, text, or watermark. Compare the visible place with the description. "
              "Return matches=true only when the image plausibly depicts the described place and is an empty plate; "
              "score 0-10 and list visible mismatches or people.")
    schema = {"type": "object", "properties": {"matches": {"type": "boolean"},
              "score": {"type": "integer", "minimum": 0, "maximum": 10},
              "issues": {"type": "array", "items": {"type": "string"}}},
              "required": ["matches", "score", "issues"]}
    try:
        result = llm.chat(_s(), "vision", "You are a strict continuity checker for empty film location plates.",
                          prompt, schema, images=[store.abs_media(candidate["file"])], temperature=0.1)
    except Exception as exc:
        result = {"matches": False, "score": 0, "issues": [f"visual check failed: {str(exc)[:180]}"]}
    issues = list(result.get("issues") or [])
    issues.extend(jobs.plate_issues(store.abs_media(candidate["file"])))
    result = {"matches": bool(result.get("matches")) and not issues,
              "score": int(result.get("score") or 0), "issues": issues}
    loc = store.get_location(sid, lid) or {}
    for item in loc.get("candidates") or []:
        if item.get("file") == candidate.get("file"):
            item["director_check"] = result
            break
    store.save_location(sid, loc, bump=False)
    return result


def _movie_prepare_assets(sid: str, eid: str, episode: dict) -> dict | None:
    """Prepare and review the cast and location references before any movie frames are generated."""
    used_chars, used_locs = elements.usage(episode)
    state = movie_director.refresh(sid, eid) or {}
    progress = state.get("production_assets") or {"sheets": [], "plates": []}
    done_sheets = set(progress.get("sheets") or [])
    done_plates = set(progress.get("plates") or [])
    bible = store.bible(sid)

    for cid in sorted(used_chars):
        character = bible.get("characters", {}).get(cid)
        if not character or cid in done_sheets:
            continue
        photos = elements.character_refs(character)
        if not photos:
            movie_director.ask(sid, eid,
                f"{character.get('name') or cid} has no uploaded reference photo, so I can’t make a faithful character sheet. How should I continue?",
                [{"id": "continue_without_sheet", "label": "Continue from the description"},
                 {"id": "pause", "label": "I’ll upload a photo"}],
                kind="missing_character_reference", payload={"character_id": cid})
            return movie_director.refresh(sid, eid)
        look = prompts.brief_look(character)
        needs_look_sheet = bool(look) and not jobs.brief_look_refs(character) and \
            _movie_retry_count(sid, eid, "sheet", cid) < 2
        if not character.get("sheet") or needs_look_sheet:
            if needs_look_sheet:
                # The script states a look the photo does not have (dark hair, not blonde): draw the sheet in that
                # look, so every frame takes its hair from the sheet and its face from the photo.
                def count(ep, c=cid):
                    retries = ep.setdefault("movie_director", {}).setdefault("auto_retries", {})
                    retries[f"sheet:{c}"] = int(retries.get(f"sheet:{c}") or 0) + 1
                store.update_episode(sid, eid, count)
                movie_director.chat_event(sid, eid,
                    f"The brief describes {character.get('name') or cid} as: {look}. I’m drawing a new character "
                    "sheet in that look from the photo; the face stays the photo’s.",
                    event_id=f"brief-look-sheet-{cid}-{_movie_retry_count(sid, eid, 'sheet', cid)}")
            job = _submit("sheet", f"Director character sheet: {character.get('name') or cid}",
                          jobs.job_character_sheet, sid=sid, cid=cid, source="qwen_refs", add_angles=True,
                          _track_eid=eid)
            if job:
                return movie_director.refresh(sid, eid)
        character = store.get_character(sid, cid) or character
        sheet = character.get("sheet") or []
        view_refs = {elements.ref_view(character, ref) for ref in elements.character_refs(character)}
        if not ({"three_quarter", "profile"} & view_refs) and sheet:
            movie_director.ask(sid, eid,
                f"I generated {character.get('name') or cid}’s character sheet from the uploaded photo, but none of the new turned-face views passed the identity check. Should I continue with the uploaded photo or try the sheet again?",
                [{"id": "continue_photo_only", "label": "Continue with uploaded photo"},
                 {"id": "retry_character_sheet", "label": "Try the character sheet again"},
                 {"id": "pause", "label": "Pause production"}],
                kind="character_sheet_review", payload={"character_id": cid},
                artifacts=[{"type": "image", "file": item["file"],
                            "label": f"{character.get('name') or cid} · {item.get('view', 'sheet view')}"}
                           for item in sheet[-5:] if item.get("file")])
            return movie_director.refresh(sid, eid)
        progress.setdefault("sheets", []).append(cid)
        store.update_episode(sid, eid, lambda ep, value=progress: ep.setdefault("movie_director", {}).update(
            {"production_assets": value, "updated_at": store.now()}))
        _movie_asset_message(sid, eid,
            f"I created and checked {character.get('name') or cid}’s character sheet from the uploaded photo. "
            "Usable matching angles are now part of the character references.",
            [{"type": "image", "file": item["file"],
              "label": f"{character.get('name') or cid} · {item.get('view', 'sheet view')}"}
             for item in sheet[-5:] if item.get("file")],
            f"movie-character-sheet-{cid}")

    for lid, usage in sorted(used_locs.items()):
        location = bible.get("locations", {}).get(lid)
        if not location:
            continue
        for variant in sorted(t for t in usage.get("times", set()) if t) or ["day"]:
            key = f"{lid}:{variant}"
            if key in done_plates or (location.get("plates") or {}).get(variant):
                continue
            candidates = [item for item in (location.get("candidates") or []) if item.get("variant") == variant]
            for candidate in candidates:
                if not candidate.get("director_check"):
                    _movie_check_location_plate(sid, lid, variant, candidate)
            location = store.get_location(sid, lid) or location
            candidates = [item for item in (location.get("candidates") or []) if item.get("variant") == variant]
            passing = [item for item in candidates if (item.get("director_check") or {}).get("matches")
                       and int((item.get("director_check") or {}).get("score") or 0) >= 6]
            if passing:
                best = max(passing, key=lambda item: int((item.get("director_check") or {}).get("score") or 0))
                loc_approve(sid, lid, {"variant": variant, "file": best["file"]})
                progress.setdefault("plates", []).append(key)
                store.update_episode(sid, eid, lambda ep, value=progress: ep.setdefault("movie_director", {}).update(
                    {"production_assets": value, "updated_at": store.now()}))
                _movie_asset_message(sid, eid,
                    f"I generated and checked the {variant} location plate for {location.get('name') or lid}. "
                    "It matches the location description and is clear of people, so I’m using it for continuity.",
                    [{"type": "image", "file": best["file"], "label": f"{location.get('name') or lid} · {variant}"}],
                    f"movie-location-plate-{lid}-{variant}")
                continue
            unchecked_or_new = any(not item.get("director_check") for item in candidates)
            if not candidates or unchecked_or_new:
                job = _submit("plates", f"Director location plate: {location.get('name') or lid} / {variant}",
                              jobs.job_location_plate, sid=sid, lid=lid, variant=variant, source="zimage", count=4,
                              _track_eid=eid)
                if job:
                    return movie_director.refresh(sid, eid)
            best = max(candidates, key=lambda item: int((item.get("director_check") or {}).get("score") or 0)) if candidates else None
            artifacts = [{"type": "image", "file": item["file"],
                          "label": f"{location.get('name') or lid} · {variant} · option {index + 1}"}
                         for index, item in enumerate(candidates) if item.get("file")]
            movie_director.ask(sid, eid,
                f"I generated and checked the {variant} plate for {location.get('name') or lid}, but none clearly matched the location brief and empty-place check. Which option should I use?",
                [{"id": "use_best_plate", "label": "Use the closest match"},
                 {"id": "retry_location_plate", "label": "Generate another set"},
                 {"id": "pause", "label": "I’ll give you a note"}],
                kind="location_plate_review", payload={"location_id": lid, "variant": variant,
                    "best_file": (best or {}).get("file")}, artifacts=artifacts)
            return movie_director.refresh(sid, eid)

    # Older frames were rendered before these references existed. Keep them in the library for comparison,
    # but reopen every shot so the actual production uses the checked cast sheets and location plates.
    revision = int(state.get("plan_revision") or 1)
    new_assets = (set(progress.get("sheets") or []) != done_sheets
                  or set(progress.get("plates") or []) != done_plates)
    if progress.get("prepared_revision") is not None and progress.get("prepared_revision") != revision \
            and not new_assets:
        # A plan edit (one shot changed in chat, a repair) raises the plan revision, but the cast sheets and
        # location plates are the same ones the frames were drawn with: reopening every shot then redrew the
        # whole accepted film. The edited shots were already reopened by invalidate_plan; just record it.
        def mark_prepared(ep):
            workflow = ep.setdefault("movie_director", movie_director._initial(ep))
            workflow.setdefault("production_assets", {"sheets": [], "plates": []})["prepared_revision"] = revision
            workflow["updated_at"] = store.now()
        store.update_episode(sid, eid, mark_prepared)
    elif progress.get("prepared_revision") != revision:
        def reopen_frames(ep):
            workflow = ep.setdefault("movie_director", movie_director._initial(ep))
            assets = workflow.setdefault("production_assets", {"sheets": [], "plates": []})
            cursor = workflow.setdefault("frame_review_from", {})
            for shot in ep.get("shots") or []:
                frame = shot.setdefault("frame", {})
                cursor[shot["id"]] = len(frame.get("candidates") or [])
                frame["selected"], frame["locked"], frame["bible_sig"] = None, False, ""
                takes = shot.setdefault("takes", {})
                takes["selected"], takes["locked"] = None, False
            ep.setdefault("gates", {}).update({"frames": False, "animatic": False, "takes": False})
            ep["outputs"] = {}
            assets["prepared_revision"] = revision
            workflow["updated_at"] = store.now()
        store.update_episode(sid, eid, reopen_frames)
        movie_director.chat_event(sid, eid,
            "Cast sheets and all six used location plates are ready. I’m now regenerating the movie’s first frames in shot order with those approved references, starting at the opening shot.",
            event_id=f"movie-assets-ready-{revision}")
    return None


def _movie_lock(sid: str, eid: str):
    with _MOVIE_LOCKS_GUARD:
        return _MOVIE_LOCKS.setdefault((sid, eid), threading.RLock())


def _movie_take_only_render(sid: str, eid: str, shot_id: str, turn: dict, applied: list[str]) -> dict:
    """Finish a Director request made from one take's card: render only that shot's take again from its approved
    frame, with the workflow paused so nothing else (frames, other shots, the cut) is started. A paid video engine is
    not started here: the user renders it from the Takes page, where the cost is approved."""
    def pause(ep):
        state = ep.setdefault("movie_director", movie_director._initial(ep))
        state.update({"paused": True, "updated_at": store.now()})
    store.update_episode(sid, eid, pause)
    note = ""
    if not applied:
        note = " I changed nothing: none of my proposals stayed within this take."
    else:
        e = _ep(sid, eid)
        shot = store.find_shot(e, shot_id)
        engine = shot.get("engine") or store.bible(sid)["style"].get("default_engine") or "ltx"
        if engine in jobs.CLOUD_ENGINES or engine.startswith("openart") or engine.startswith("higgsfield"):
            note = f" Only {shot_id} changed. Render it from the Takes page when ready (its engine uses credits)."
        else:
            try:
                _ensure_idle(sid, eid)
                _submit("takes", f"Takes {eid}", jobs.job_takes, sid=sid, eid=eid, shot_ids=[shot_id], takes=1,
                        force=True, engine_override="", model_override="", openart_approval=None)
                note = f" Only {shot_id} changed; I’m rendering a new take of it from its approved frame. Nothing else runs."
            except HTTPException:
                note = f" Only {shot_id} changed. Another job of this film is running; render {shot_id} again when it ends."
    turn["content"] = (turn.get("content") or "") + note
    turn_at, actions = turn.get("at"), turn.get("actions") or []

    def record(ep):
        for saved in reversed((ep.get("director") or {}).get("messages") or []):
            if saved.get("role") == "assistant" and saved.get("at") == turn_at:
                saved.update(content=turn["content"], actions=actions)
                break
    store.update_episode(sid, eid, record)
    return turn


def _movie_auto_recover(sid: str, eid: str, recovery: dict) -> bool:
    """A step that failed with an error is tried once more by the Director itself, saying so in the chat, before it
    asks the user. A step the user cancelled, or one that already failed the same way after a retry, is asked about.
    Paid work is unaffected: a retried paid step still stops at its cost approval."""
    if recovery.get("status") != "error":
        return False
    key = f"{recovery.get('kind')}:{recovery.get('shot_id') or ''}:{str(recovery.get('message') or '')[:120]}"
    done = {}

    def apply(ep):
        state = ep.setdefault("movie_director", movie_director._initial(ep))
        tried = state.setdefault("auto_recovered", [])
        if key in tried:
            return
        tried.append(key)
        del tried[:-50]
        state.update({"recovery": None, "updated_at": store.now()})
        done["yes"] = True
    store.update_episode(sid, eid, apply)
    if done:
        step = recovery.get("kind") or "production"
        movie_director.chat_event(sid, eid,
            f"The {step} step stopped ({str(recovery.get('message') or 'an error')[:200]}). I’m trying it once more "
            "on my own; if it fails the same way I’ll ask you.", event_id=f"auto-recover-{recovery.get('job_id')}")
    return bool(done)


def advance_movie_workflow(sid: str, eid: str) -> dict | None:
    with _movie_lock(sid, eid):
        state = None
        # Keep deciding through questions created by this same advance call, including asset and
        # assembly questions. This keeps Autopilot moving even when no browser is open to pulse it.
        for _ in range(128):
            state = _advance_movie_workflow(sid, eid)
            if not state or not state.get("autopilot_enabled") or state.get("paused") or state.get("active_job"):
                return state
            pending = state.get("pending_question") or {}
            automatic = _movie_autopilot_choice(pending) if pending else None
            if not automatic:
                return state
            choice_id, candidate_index = automatic
            selected = next((item for item in pending.get("choices") or [] if item.get("id") == choice_id), {})
            body = {"question_id": pending.get("id"), "choice_id": choice_id,
                    "candidate_index": candidate_index,
                    "actor": "assistant", "user_text": f"Autopilot: {selected.get('label') or choice_id}."}
            try:
                _answer_movie_director_locked(sid, eid, body, continue_workflow=False)
            except (ValueError, TypeError, director.Invalid, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
                movie_director.chat_event(sid, eid,
                    f"Autopilot couldn’t apply that decision yet; I’m refreshing the workflow and will retry: {str(exc)[:300]}")
                return movie_director.refresh(sid, eid)
        return state


def _movie_autopilot_choice(question: dict) -> tuple[str, int | None] | None:
    """Choose a safe, deterministic answer for a feature-film question in autopilot mode."""
    kind = question.get("kind")
    payload = question.get("payload") or {}
    choices = {str(item.get("id")): item for item in question.get("choices") or []}
    preferred = {
        "frame_review": "use_best_frame",
        "take_review": "use_take",
        "character_sheet_review": "continue_photo_only",
        "missing_character_reference": "continue_without_sheet",
        "recovery": "retry",
        "assembly_choice": "rebuild_cut",
        "change_review": "approve_changes",
        "split_advice": "split_shot",
    }.get(str(kind))
    if kind == "location_plate_review":
        preferred = "use_best_plate" if payload.get("best_file") else "retry_location_plate"
    choice_id = preferred if preferred in choices else None
    if not choice_id:
        choice_id = next((key for key in choices if key not in {"pause", "cancel_quote"}), None)
    if not choice_id:
        return None
    index = payload.get("index") if kind == "take_review" else None
    return choice_id, index if isinstance(index, int) else None


def _movie_local_frame_source(shot: dict, bible: dict) -> str:
    """Select a local image source when Autopilot must avoid paid generation."""
    if jobs._character_refs(shot, bible):
        return "qwen_2511"
    if prompts.image_loras(shot, bible, 1.0):
        return "flux_lora"
    return "zimage"


def _movie_free_agnes_take(shot: dict, default_engine: str = "") -> bool:
    """A shot rendered by Agnes with a model that is free on the trial: the Director may run it without asking."""
    if str(shot.get("engine") or default_engine) != "agnes":
        return False
    model = shot.get("video_model") or (settings_mod.load().get("agnes") or {}).get("model") or ""
    return agnes.free_video(model)


def _movie_local_video_engine(shot: dict, lip_sync_to_song: bool = False) -> str:
    """Route dialogue and singing to local InfiniteTalk; use local Wan for other shots."""
    engine, _, _ = providers.choose_engine(shot, "wan", lip_sync_to_song=lip_sync_to_song)
    return engine


def _movie_autopilot_localize(sid: str, eid: str, episode: dict) -> dict:
    """Persist local-only take routing before a quote or cloud request can be created."""
    changes = []
    paid = jobs.CLOUD_ENGINES | {"openart", "openart_mcp", "higgsfield", "higgsfield_claude"}
    song_present = bool(jobs.song_file(episode))
    default_engine = (store.bible(sid).get("style") or {}).get("default_engine") or ""
    for shot in episode.get("shots") or []:
        engine = str(shot.get("engine") or default_engine)
        if engine in paid and not _movie_free_agnes_take(shot, default_engine):
            local_engine = _movie_local_video_engine(shot, lip_sync_to_song=song_present)
            changes.append((shot.get("id"), engine, local_engine))
    if changes:
        def apply(ep):
            for shot_id, _, local_engine in changes:
                shot = store.find_shot(ep, shot_id)
                if shot:
                    shot["engine"] = local_engine
                    shot.pop("video_model", None)
                    shot.pop("video_mode", None)
        store.update_episode(sid, eid, apply)
        for shot_id, old, new in changes:
            movie_director.chat_event(sid, eid,
                f"Autopilot switched {shot_id} from paid {old} to local {new}; no generation credits will be used.",
                event_id=f"autopilot-local-{shot_id}-{new}")
        episode = store.get_episode(sid, eid) or episode
    return episode


def _advance_movie_workflow(sid: str, eid: str) -> dict | None:
    """Run one safe movie workflow step; auto-accept only outputs that pass existing checks."""
    if not movie_director.is_movie(sid):
        return None
    state = movie_director.refresh(sid, eid)
    episode = store.get_episode(sid, eid) or {}
    if state and state.get("autopilot_enabled"):
        episode = _movie_autopilot_localize(sid, eid, episode)
    # The durable pointer can be briefly stale while a worker and a chat/pulse request finish together.
    # Reconcile it against the queue before asking a new question or scheduling another production step.
    live_job = next((item for item in jobs.QUEUE.list()
                     if item.get("status") in {"queued", "running"}
                     and (item.get("params") or {}).get("sid") == sid
                     and ((item.get("params") or {}).get("eid") == eid or item.get("director_eid") == eid
                          or (item.get("kind") == "sheet" and
                              (item.get("params") or {}).get("cid") in elements.usage(episode)[0])
                          or (item.get("kind") == "plates" and
                              (item.get("params") or {}).get("lid") in elements.usage(episode)[1]))), None)
    if live_job and (((state or {}).get("active_job") or {}).get("id") != live_job.get("id")):
        kind = live_job.get("kind")
        tracked_kind = ("frames" if kind in {"frames", "refine", "frame_correction", "frame_expression"}
                        else "takes" if kind == "takes" else "review" if kind == "vision"
                        else "audio" if kind == "dialogue"
                        else "assets" if kind in {"sheet", "plates"} else "assembly" if kind == "timeline"
                        else "planning")
        def reconcile(ep):
            director_state = ep.setdefault("movie_director", movie_director._initial(ep))
            movie_director.dismiss_pending(ep)
            director_state = ep["movie_director"]
            director_state["active_job"] = {"id": live_job["id"], "kind": tracked_kind,
                                             "shot_id": (live_job.get("params") or {}).get("cid")
                                                        or (live_job.get("params") or {}).get("lid"),
                                             "status": live_job.get("status"),
                                             "progress": live_job.get("progress")}
            director_state["pending_question"] = None
            director_state["updated_at"] = store.now()
        store.update_episode(sid, eid, reconcile)
        state = movie_director.refresh(sid, eid)
    if state and state.get("autopilot_enabled") and (state.get("pending_question") or {}).get("kind") in {
            "frame_quote", "take_quote", "provider_approval"}:
        # Old paid-provider questions can survive enabling Autopilot. Dismiss them and let local routing continue.
        store.update_episode(sid, eid, lambda ep: movie_director.dismiss_pending(ep))
        state = movie_director.refresh(sid, eid)
    if not state or state.get("mode") != "run" or state.get("paused") or state.get("active_job") or state.get("pending_question"):
        return state
    if state.get("change_review"):
        review = state["change_review"]
        frames, shots = review.get("frames") or [], review.get("shots") or []
        take_only = [s for s in shots if s not in frames]
        lines = [f"• {c}" for c in review.get("changes") or []]
        plan = []
        if frames:
            plan.append("a new first frame and take for " + ", ".join(frames))
        if take_only:
            plan.append("a new take only for " + ", ".join(take_only))
        movie_director.ask(sid, eid,
            "Here is what changed:\n" + ("\n".join(lines) if lines else "• " + ", ".join(shots)) +
            f"\n\nTo apply it I’ll make {' and '.join(plan) or 'nothing new'}. Every other shot keeps its approved "
            "frame and take. Go ahead?",
            [{"id": "approve_changes", "label": "Go ahead"},
             {"id": "hold_changes", "label": "Not now"}],
            kind="change_review", payload={"shots": shots, "frames": frames})
        store.update_episode(sid, eid, lambda ep: ep["movie_director"].update({"change_review": None}))
        return movie_director.refresh(sid, eid)
    if state.get("recovery") and _movie_auto_recover(sid, eid, state["recovery"]):
        state = movie_director.refresh(sid, eid) or state
    if state.get("recovery"):
        recovery = state["recovery"]
        movie_director.ask(sid, eid,
            f"The {recovery.get('kind', 'production')} step stopped: {recovery.get('message', 'Review saved work before continuing.')}",
            [{"id": "retry", "label": "Retry this step"},
             {"id": "pause", "label": "Pause and discuss it"}],
            kind="recovery", payload={"kind": recovery.get("kind"), "shot_id": recovery.get("shot_id")})
        return movie_director.refresh(sid, eid)
    if (episode.get("assistant") or {}).get("status") != "planned":
        return state

    if not episode.get("gates", {}).get("shots"):
        _movie_gate(sid, eid, "shots")
        episode = store.get_episode(sid, eid) or {}
        # Said once, for the first plan: every later edit reopened the gate and repeated "I've turned your brief into
        # ... scenes", as if the film had been planned again.
        if int(state.get("plan_revision") or 1) <= 1:
            movie_director.chat_event(sid, eid,
                f"I’ve turned your brief into {len(episode.get('scenes') or [])} scenes and {len(episode.get('shots') or [])} shots. "
                "I’m preparing the cast sheets and location plates before I check the first frames. I’ll bring you a choice only when a check needs your judgment.",
                event_id=f"plan-ready-{state.get('plan_revision', 1)}")

    # A feature film needs its reusable cast and location references before the first shot frame.
    if not episode.get("gates", {}).get("frames"):
        asset_state = _movie_prepare_assets(sid, eid, episode)
        if asset_state and (asset_state.get("active_job") or asset_state.get("pending_question")):
            return asset_state

    # Advance clean frames one at a time. Failed or uncertain checks become a chat question.
    approved_now: set[str] = set()
    for _ in range(max(1, len(episode.get("shots") or []) * 2 + 4)):
        episode = store.get_episode(sid, eid) or {}
        state = movie_director.refresh(sid, eid) or state
        if state.get("active_job") or state.get("pending_question") or state.get("paused"):
            return state
        if state.get("recovery"):
            return advance_movie_workflow(sid, eid)
        frame = (_movie_frame_pending(sid, eid, episode)
                 if not episode.get("gates", {}).get("frames") or state.get("next_frame_shot") else None)
        if frame and frame["id"] in approved_now:
            # Never approve the same shot twice in one step: something keeps it pending (a stale fingerprint).
            # Stop and say so instead of looping while holding the Director lock.
            movie_director.chat_event(sid, eid,
                f"{frame['id']} is still pending right after its frame was approved; I stopped to avoid a loop. "
                "Re-approve it or edit the shot to continue.", event_id=f"frame-loop-{frame['id']}")
            def pause(ep):
                ep.setdefault("movie_director", {})["paused"] = True
            store.update_episode(sid, eid, pause)
            return movie_director.refresh(sid, eid)
        if frame:
            shot_id = frame["id"]
            source = jobs._resolve_source(frame, store.bible(sid))
            if (state.get("autopilot_enabled") and (openart_images.is_source(source) or cloud.is_image_source(source))
                    and not agnes.free_image_source(source)):
                source = _movie_local_frame_source(frame, store.bible(sid))
            if source in ("zimage", "flux_lora") and jobs._character_refs(frame, store.bible(sid)) \
                    and not prompts.image_loras(frame, store.bible(sid), 1.0):
                # Cast with photos: a text-only model invents their faces. Draw from the photos.
                source = "qwen_2511"
            candidates_all = (frame.get("frame") or {}).get("candidates") or []
            cursor = (state.get("frame_review_from") or {}).get(shot_id, 0)
            cursor = max(0, min(cursor if isinstance(cursor, int) else 0, len(candidates_all)))
            candidates = candidates_all[cursor:]
            if candidates:
                if any(candidate.get("check") is None or jobs.identity_only(candidate.get("check"))
                       for candidate in candidates):
                    _submit("vision", f"Director frame check {shot_id}", jobs.job_vision,
                            sid=sid, eid=eid, shot_ids=[shot_id], model="")
                    return movie_director.refresh(sid, eid)
                best_relative = jobs.best_candidate(candidates)
                if best_relative is not None:
                    best = cursor + best_relative
                    chosen = candidates_all[best]
                    shot_frame(sid, eid, shot_id, {"select": best})
                    shot_frame(sid, eid, shot_id, {"lock": True})
                    approved_now.add(shot_id)
                    _movie_clear_frame_review_cursor(sid, eid, shot_id)
                    movie_director.chat_event(sid, eid, f"The first-frame check passed for {shot_id}; I’m continuing to the next shot.",
                                              artifacts=[{"type": "image", "file": chosen["file"], "label": shot_id}],
                                              event_id=f"frame-approved-{shot_id}-{chosen.get('file')}" )
                    continue
                if (source not in {"upload", "openart", "openart_mcp", "higgsfield", "higgsfield_claude"}
                        and not cloud.is_image_source(source)
                        and _movie_retry_count(sid, eid, "frame", shot_id) < _movie_retry_limit(state)):
                    # Review the failure before trying again: the frame doctor compares the picture with the plan,
                    # the prompt that was sent and the references, fixes the cause in the shot's inputs, and moves
                    # the review cursor past this batch. The next pass of this loop then renders a fresh frame.
                    _submit("vision", f"Director frame review {shot_id}", jobs.job_frame_diagnosis,
                            sid=sid, eid=eid, shot_ids=[shot_id])
                    return movie_director.refresh(sid, eid)
                artifacts = [{"type": "image", "file": item["file"], "label": f"{shot_id} · option {index + 1}"}
                             for index, item in enumerate(candidates)]
                movie_director.ask(sid, eid,
                    f"None of the generated frames for {shot_id} passed the continuity check. Which direction should I take?",
                    [{"id": "use_best_frame", "label": "Use the closest match"},
                     {"id": "retry_frame", "label": "Try another frame", "description": "Keep the existing candidates and try this shot again."},
                     {"id": "pause", "label": "I’ll give you a note"}],
                    kind="frame_review", payload={"shot_id": shot_id, "best_index": cursor + (0 if not candidates else max(
                        range(len(candidates)), key=lambda index: (candidates[index].get("check") or {}).get("score") or 0))},
                    artifacts=artifacts)
                return movie_director.refresh(sid, eid)

            request_body = {"shot_ids": [shot_id]}
            request_body["source"] = source
            if openart_images.is_source(source):
                quote = ep_frames_quote(sid, eid, request_body)
                if quote.get("required"):
                    _movie_ask_paid(sid, eid, "frame_quote", request_body, quote)
                    return movie_director.refresh(sid, eid)
            elif cloud.is_image_source(source) and not agnes.free_image_source(source):
                movie_director.ask(sid, eid, f"The configured image model for {shot_id} is a paid cloud provider. Start this one-shot render?",
                    [{"id": "approve_provider", "label": "Start this render"}, {"id": "cancel_quote", "label": "Keep directing paused"}],
                    kind="provider_approval", payload={"asset": "frame", "body": request_body, "provider": source})
                return movie_director.refresh(sid, eid)
            ep_frames(sid, eid, request_body)
            return movie_director.refresh(sid, eid)

        if not episode.get("gates", {}).get("frames"):
            _movie_gate(sid, eid, "frames")
            episode = store.get_episode(sid, eid) or {}
            movie_director.chat_event(sid, eid, "Every first frame passed its check. I’m moving on to the video takes.",
                                      event_id=f"frames-complete-{state.get('plan_revision', 1)}")
            continue

        take_shot = next((shot for shot in sorted(episode.get("shots") or [], key=lambda item: item.get("order", 0))
                          if not (shot.get("takes") or {}).get("locked")), None)
        if take_shot:
            shot_id = take_shot["id"]
            takes = take_shot.get("takes") or {}
            items = takes.get("items") or []
            if items:
                retry_start = (state.get("auto_retry_pending") or {}).get(shot_id)
                if isinstance(retry_start, int) and len(items) > retry_start:
                    shot_take(sid, eid, shot_id, {"select": len(items) - 1})
                    def clear_retry(ep):
                        workflow = ep.get("movie_director") or {}
                        workflow.setdefault("auto_retry_pending", {}).pop(shot_id, None)
                        workflow["updated_at"] = store.now()
                    store.update_episode(sid, eid, clear_retry)
                    episode = store.get_episode(sid, eid) or {}
                    take_shot = next(shot for shot in episode.get("shots") or [] if shot.get("id") == shot_id)
                    takes = take_shot.get("takes") or {}
                    items = takes.get("items") or []
                selected = takes.get("selected")
                selected = selected if isinstance(selected, int) and 0 <= selected < len(items) else 0
                item = items[selected]
                flags = item.get("flags") or []
                # Local engines measure likeness on every take (item["likeness"]); that is the identity check for
                # them. Treating it as missing sent every local take to a question that Autopilot always answered
                # "use this take", so drifted faces and wrong people went straight into the cut.
                identity_unchecked = (bool(jobs._character_refs(take_shot, store.bible(sid)))
                                      and item.get("identity") is None and not item.get("likeness"))
                engine = take_shot.get("engine") or (store.bible(sid).get("style") or {}).get("default_engine") or "ltx"
                local_engine = engine not in jobs.CLOUD_ENGINES and engine not in {"openart", "openart_mcp", "higgsfield", "higgsfield_claude"}
                if (flags or identity_unchecked) and local_engine and state.get("autopilot_enabled") \
                        and _movie_retry_count(sid, eid, "take", shot_id) >= _movie_retry_limit(state):
                    # Out of retries: keep the take that holds the faces best, not simply the latest one.
                    best = max(range(len(items)), key=lambda k: (not (items[k].get("flags") or []),
                                                                  jobs.likeness_score(items[k]), k))
                    if best != selected:
                        shot_take(sid, eid, shot_id, {"select": best})
                        selected, item = best, items[best]
                        flags = item.get("flags") or []
                # A take that never shows the planned person is retried like any flagged take, from the same
                # approved frame. The Director does not redraw an accepted frame or switch a shot away from its
                # planned start (punch-in, reuse) by itself; that only happens when the user asks.
                if flags or identity_unchecked:
                    if (flags and local_engine
                            and _movie_retry_count(sid, eid, "take", shot_id) < _movie_retry_limit(state)):
                        _movie_note_retry(sid, eid, "take", shot_id, "motion_prompt_extra", "; ".join(flags[:3])[:500])
                        movie_director.chat_event(sid, eid,
                            f"The video check found a problem in {shot_id}. I’m applying a targeted motion correction and checking one more local take.",
                            event_id=f"take-retry-{shot_id}-{_movie_retry_count(sid, eid, 'take', shot_id)}")
                        ep_takes(sid, eid, {"shot_ids": [shot_id], "takes": 1, "force": True})
                        return movie_director.refresh(sid, eid)
                    findings = "; ".join(flags[:4]) or "the character identity check could not be completed"
                    movie_director.ask(sid, eid,
                        f"The take review for {shot_id} needs your judgment: {findings}. Should I keep it or try this shot again?",
                        [{"id": "use_take", "label": "Use this take"},
                         {"id": "retry_take", "label": "Try another take"},
                         {"id": "pause", "label": "I’ll give you a note"}], kind="take_review",
                        payload={"shot_id": shot_id, "index": selected},
                        artifacts=[{"type": "video", "file": item["file"], "label": shot_id}])
                    return movie_director.refresh(sid, eid)
                if takes.get("selected") != selected:
                    shot_take(sid, eid, shot_id, {"select": selected})
                shot_take(sid, eid, shot_id, {"lock": True})
                movie_director.chat_event(sid, eid, f"The take check passed for {shot_id}; I’m continuing to the next shot.",
                                          artifacts=[{"type": "video", "file": item["file"], "label": shot_id}],
                                          event_id=f"take-approved-{shot_id}-{item.get('file')}" )
                continue

            if shot_craft.needs_split(take_shot) and not take_shot.get("split_asked") and not items:
                # Before rendering a shot no video model can hold (too many actions, or a hand-over): offer to cut it.
                pieces = planner.split_shot_by_beats(take_shot)
                if len(pieces) > 1:
                    store.update_episode(sid, eid, lambda ep: store.find_shot(ep, shot_id).update(split_asked=True))
                    found = shot_craft.beat_count(take_shot.get("action") or "")
                    why = (f"{found} actions" + (" and an object passed between people" if shot_craft.has_handoff(
                        take_shot.get("action") or "") else ""))
                    movie_director.ask(sid, eid,
                        f"{shot_id} holds {why} in one shot. Video models skip beats, cut on their own or duplicate the "
                        f"object, so I’d split it into {len(pieces)} cuts with one or two actions each:\n"
                        + "\n".join(f"• {p['id']} ({p['duration_s']}s): {p['action'][:140]}" for p in pieces)
                        + "\n\nSplit it, or keep it as one long take?",
                        [{"id": "split_shot", "label": f"Split into {len(pieces)} cuts"},
                         {"id": "keep_long_take", "label": "Keep one long take"}],
                        kind="split_advice", payload={"shot_id": shot_id})
                    return movie_director.refresh(sid, eid)
            names_ = {cid: c.get("name") or cid for cid, c in (store.bible(sid).get("characters") or {}).items()}
            if (shot_craft.needs_end_frame(take_shot, names_) and not take_shot.get("end_frame")
                    and not take_shot.get("end_frame_tried") and _engine_takes_end_frame(take_shot, store.bible(sid))):
                # A face first seen at the end of the shot: draw that last frame from the cast's photos (local,
                # free) so the video ends on the right face instead of inventing one.
                store.update_episode(sid, eid, lambda ep: store.find_shot(ep, shot_id).update(end_frame_tried=True))
                job = _submit("frames", f"End frame {shot_id}", jobs.job_end_frame, sid=sid, eid=eid, shot_id=shot_id)
                movie_director.chat_event(sid, eid,
                    f"{shot_id} shows a face only after its first frame, so I’m drawing its last frame from the cast’s photos "
                    "first (local, free); the take will end on it.", event_id=f"end-frame-{shot_id}")
                return movie_director.refresh(sid, eid)
            request_body = {"shot_ids": [shot_id], "takes": 1, "force": True}
            engine = take_shot.get("engine") or (store.bible(sid).get("style") or {}).get("default_engine") or "ltx"
            free_agnes = _movie_free_agnes_take(take_shot, engine)
            if (state.get("autopilot_enabled") and not free_agnes
                    and (engine in jobs.CLOUD_ENGINES or engine in {"openart", "openart_mcp", "higgsfield", "higgsfield_claude"})):
                engine = _movie_local_video_engine(take_shot, lip_sync_to_song=bool(jobs.song_file(episode)))
                def localize_one(ep):
                    shot = store.find_shot(ep, shot_id)
                    if shot:
                        shot["engine"] = engine
                        shot.pop("video_model", None)
                        shot.pop("video_mode", None)
                store.update_episode(sid, eid, localize_one)
            if engine in {"openart", "openart_mcp"}:
                quote = ep_takes_quote(sid, eid, request_body)
                _movie_ask_paid(sid, eid, "take_quote", request_body, quote)
                return movie_director.refresh(sid, eid)
            if engine in jobs.CLOUD_ENGINES and not free_agnes:
                movie_director.ask(sid, eid, f"The configured video model for {shot_id} is {engine}, a paid cloud provider. Start this one-shot render?",
                    [{"id": "approve_provider", "label": "Start this render"}, {"id": "cancel_quote", "label": "Keep directing paused"}],
                    kind="provider_approval", payload={"asset": "take", "body": request_body, "provider": engine})
                return movie_director.refresh(sid, eid)
            ep_takes(sid, eid, request_body)
            return movie_director.refresh(sid, eid)

        if not episode.get("gates", {}).get("takes"):
            _movie_gate(sid, eid, "takes")
            movie_director.chat_event(sid, eid, "Every video take passed its check. I’m assembling the movie cut now.",
                                      event_id=f"takes-complete-{state.get('plan_revision', 1)}")
            episode = store.get_episode(sid, eid) or {}
        if (episode.get("outputs") or {}).get("final"):
            if state.get("mode") != "complete":
                store.update_episode(sid, eid, lambda ep: ep["movie_director"].update({"mode": "complete", "status": "complete", "stage": "complete", "updated_at": store.now()}))
                movie_director.chat_event(sid, eid, "The movie is assembled and the final render is ready in this conversation.",
                                          artifacts=[{"type": "video", "file": episode["outputs"]["final"], "label": "Finished movie"}],
                                          event_id=f"movie-complete-{episode['outputs']['final']}")
            return movie_director.refresh(sid, eid)
        timeline_clips = (episode.get("timeline") or {}).get("clips") or []
        decision = state.get("assembly_decision")
        if timeline_clips and not decision:
            movie_director.ask(sid, eid,
                "There is already a cut in the timeline. Should I rebuild it from the approved movie takes or render the existing cut?",
                [{"id": "rebuild_cut", "label": "Build from approved takes"},
                 {"id": "use_existing_cut", "label": "Keep the existing cut"}],
                kind="assembly_choice")
            return movie_director.refresh(sid, eid)
        if not timeline_clips or decision == "rebuild":
            ep_movie_director_assemble(sid, eid, {"replace_existing": bool(timeline_clips)})
        narration = _movie_ensure_voiceover(sid, eid, state)
        if narration:
            return narration
        return _timeline_export(sid, eid)
    return movie_director.refresh(sid, eid)


def _movie_ensure_voiceover(sid: str, eid: str, state: dict) -> dict | None:
    """Before the export: every narration line voiced and on the cut. Lines without a recording are voiced with
    the narrator's assigned ElevenLabs voice (once per plan revision); recorded lines missing from the cut are
    laid over it. Returns the Director state when a voicing job was started, else None (export may proceed)."""
    episode = store.get_episode(sid, eid) or {}
    bible = store.bible(sid)
    edit = episode.get("timeline")
    if not edit or not edit.get("clips"):
        return None
    revision = int(state.get("plan_revision") or 1)
    # Assigned ElevenLabs voices win over older local recordings; after one voicing attempt per plan revision,
    # fall back to whatever recording exists so a failed request cannot silence the film.
    # ElevenLabs is billed: Autopilot uses it only when the user turned it on for this film (repair body
    # "elevenlabs_voices": true, or by naming ElevenLabs in Director chat).
    try_eleven = (bool(state.get("elevenlabs_voices")) and elevenlabs.status()["ready"]
                  and state.get("voiceover_voiced_rev") != revision)
    updated, missing, warnings = dialogue.with_voiceover(episode, bible, edit, elevenlabs_only=try_eleven)
    if missing and try_eleven:
        speakers = {cid for _shot, cid, _line in missing}
        if not all(((bible["characters"].get(cid) or {}).get("voice") or {}).get("elevenlabs_voice_id")
                   for cid in speakers):
            try_eleven = False
            updated, missing, warnings = dialogue.with_voiceover(episode, bible, edit)
    # On-screen lines of speakers with an assigned ElevenLabs voice are re-voiced over the existing lip-sync takes
    # (old voice muted, new line where the old one was spoken); no frames or takes are regenerated.
    revoiced = {str(a.get("id", "")) for a in edit.get("audio") or []
                if str(a.get("id", "")).startswith(dialogue.ONSCREEN_PREFIX)}
    onscreen_pending = []
    for shot in episode.get("shots") or []:
        for line in shot.get("dialogue") or []:
            if not (line.get("line") or "").strip() or providers.is_voiceover(shot, line):
                continue
            cid = store.resolve_character_id(bible["characters"], line.get("speaker"))
            if (cid and ((bible["characters"].get(cid) or {}).get("voice") or {}).get("elevenlabs_voice_id")
                    and not any(x.endswith("_" + shot["id"]) for x in revoiced)):
                onscreen_pending.append(shot["id"])
    if try_eleven and onscreen_pending:
        store.update_episode(sid, eid, lambda ep: ep.setdefault("movie_director", {}).update(
            {"voiceover_voiced_rev": revision, "updated_at": store.now()}))
        movie_director.chat_event(sid, eid,
            f"Re-voicing {len(set(onscreen_pending))} dialogue shot(s) with the characters’ ElevenLabs voices at the "
            "moments they speak (old voices muted) and voicing the narration, before the export. No shots are "
            "regenerated.", event_id=f"revoice-{revision}")
        _submit("dialogue", f"Director ElevenLabs voices {eid}", jobs.job_dialogue_elevenlabs, sid=sid, eid=eid)
        return movie_director.refresh(sid, eid)
    if missing:
        speakers = {cid for _shot, cid, _line in missing}
        eleven = all(((bible["characters"].get(cid) or {}).get("voice") or {}).get("elevenlabs_voice_id")
                     for cid in speakers)
        if eleven and try_eleven:
            store.update_episode(sid, eid, lambda ep: ep.setdefault("movie_director", {}).update(
                {"voiceover_voiced_rev": revision, "updated_at": store.now()}))
            movie_director.chat_event(sid, eid,
                f"{len(missing)} narration line(s) have no recording yet. I’m voicing them with the narrator’s "
                "ElevenLabs voice and laying them over the cut before the export.",
                event_id=f"voiceover-voice-{revision}")
            _submit("dialogue", f"Director narration {eid}", jobs.job_dialogue_elevenlabs, sid=sid, eid=eid,
                    shot_ids=sorted({shot_id for shot_id, _cid, _line in missing}), voiceover_only=True)
            return movie_director.refresh(sid, eid)
        movie_director.chat_event(sid, eid,
            f"⚠ {len(missing)} narration line(s) have no recording and no ElevenLabs voice to make one; "
            "the export will play without them.", event_id=f"voiceover-missing-{revision}")
    if [a.get("id") for a in updated.get("audio") or []] != [a.get("id") for a in edit.get("audio") or []]:
        cfg = settings_mod.for_episode(_s(), episode)
        timeline.save(sid, eid, {**updated, "revision": int(edit.get("revision") or 0)}, cfg)
        movie_director.chat_event(sid, eid,
            f"Laid {sum(1 for a in updated['audio'] if str(a.get('id', '')).startswith(dialogue.VO_PREFIX))} "
            "narration line(s) over the cut." + ("".join(f" ⚠ {w}." for w in warnings[:3])),
            event_id=f"voiceover-laid-{revision}-{len(updated.get('audio') or [])}")
    return None


def _answer_movie_director(sid: str, eid: str, body: dict) -> dict:
    with _movie_lock(sid, eid):
        return _answer_movie_director_locked(sid, eid, body)


def _answer_movie_director_locked(sid: str, eid: str, body: dict, *, continue_workflow: bool = True) -> dict:
    candidate_index = body.get("candidate_index")
    current_state = movie_director.refresh(sid, eid) or {}
    current_question = current_state.get("pending_question") or {}
    if (current_state.get("autopilot_enabled")
            and current_question.get("kind") in {"frame_quote", "take_quote", "provider_approval"}
            and str(body.get("choice_id") or "") in {"approve_quote", "approve_provider"}):
        raise ValueError("Autopilot is local-only and cannot approve paid generation. The paid request was not started.")
    if str(body.get("choice_id") or "") == "use_best_frame":
        current = movie_director.refresh(sid, eid) or {}
        pending = current.get("pending_question") or {}
        shot_id = str((pending.get("payload") or {}).get("shot_id") or "")
        episode = store.get_episode(sid, eid) or {}
        shot = store.find_shot(episode, shot_id)
        candidates = ((shot or {}).get("frame") or {}).get("candidates") or []
        cursor = (current.get("frame_review_from") or {}).get(shot_id, 0)
        cursor = max(0, min(cursor if isinstance(cursor, int) else 0, len(candidates)))
        if pending.get("id") != str(body.get("question_id") or "") or not shot:
            raise ValueError("That frame review is no longer current. The review will refresh.")
        selected_index = int(candidate_index if candidate_index is not None
                             else (pending.get("payload") or {}).get("best_index") or 0)
        if selected_index < cursor or selected_index >= len(candidates):
            raise ValueError("That frame option is no longer available. The review will refresh.")
        first_pending = _movie_frame_pending(sid, eid, episode)
        if not first_pending or first_pending.get("id") != shot_id:
            earlier = str((first_pending or {}).get("id") or "the earlier shot")
            raise ValueError(f"Review and lock {earlier} before continuing.")
    state, question = movie_director.answer(sid, eid, str(body.get("question_id") or ""),
                                             str(body.get("choice_id") or ""), body.get("user_text"),
                                             actor=str(body.get("actor") or "user"))
    choice = str(body.get("choice_id") or "")
    payload = question.get("payload") or {}
    kind = question.get("kind")
    if choice in {"pause", "cancel_quote"}:
        state["paused"] = True
        state["updated_at"] = store.now()
        store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    elif kind in {"frame_quote", "take_quote"} and choice == "approve_quote":
        request_body = dict(payload)
        if kind == "frame_quote":
            ep_frames(sid, eid, request_body)
        else:
            ep_takes(sid, eid, request_body)
    elif kind == "provider_approval" and choice == "approve_provider":
        request_body = payload.get("body") or {}
        if payload.get("asset") == "frame":
            ep_frames(sid, eid, request_body)
        else:
            ep_takes(sid, eid, request_body)
    elif kind == "frame_review":
        shot_id = str(payload.get("shot_id") or "")
        if choice == "use_best_frame":
            index = int(body.get("candidate_index") if body.get("candidate_index") is not None
                        else payload.get("best_index") or 0)
            def approve_frame(ep):
                shot = store.find_shot(ep, shot_id)
                frame = shot.setdefault("frame", {})
                candidates = frame.get("candidates") or []
                if index < 0 or index >= len(candidates):
                    raise ValueError("That frame option is no longer available. The review will refresh.")
                changed_selection = frame.get("selected") != index
                if changed_selection:
                    frame["locked"] = False
                    ep.setdefault("gates", {}).update({"frames": False, "animatic": False, "takes": False})
                    (shot.setdefault("takes", {}))["locked"] = False
                    ep["outputs"] = {}
                frame["selected"], frame["locked"] = index, True
                frame["bible_sig"] = store.bible_signature(store.bible(sid), shot)
                workflow = ep.setdefault("movie_director", movie_director._initial(ep))
                workflow.setdefault("frame_review_from", {}).pop(shot_id, None)
            store.update_episode(sid, eid, approve_frame)
        elif choice == "retry_frame":
            ep_frames(sid, eid, {"shot_ids": [shot_id], "force": True})
        else:
            raise ValueError("Choose a current frame-review option.")
    elif kind == "character_sheet_review":
        cid = str(payload.get("character_id") or "")
        if choice == "retry_character_sheet":
            _submit("sheet", f"Director character sheet retry: {cid}", jobs.job_character_sheet,
                    sid=sid, cid=cid, source="qwen_refs", add_angles=True, _track_eid=eid)
        elif choice == "continue_photo_only":
            progress = state.setdefault("production_assets", {"sheets": [], "plates": []})
            if cid not in progress.setdefault("sheets", []):
                progress["sheets"].append(cid)
            state["updated_at"] = store.now()
            store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
        else:
            raise ValueError("Choose a current character-sheet option.")
    elif kind == "missing_character_reference":
        cid = str(payload.get("character_id") or "")
        if choice != "continue_without_sheet":
            raise ValueError("Choose whether to continue without a character photo.")
        progress = state.setdefault("production_assets", {"sheets": [], "plates": []})
        if cid not in progress.setdefault("sheets", []):
            progress["sheets"].append(cid)
        state["updated_at"] = store.now()
        store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    elif kind == "location_plate_review":
        lid, variant = str(payload.get("location_id") or ""), str(payload.get("variant") or "day")
        if choice == "use_best_plate" and payload.get("best_file"):
            loc_approve(sid, lid, {"variant": variant, "file": payload["best_file"]})
        elif choice == "retry_location_plate":
            _submit("plates", f"Director location plate retry: {lid} / {variant}", jobs.job_location_plate,
                    sid=sid, lid=lid, variant=variant, source="zimage", count=4, _track_eid=eid)
        else:
            raise ValueError("Choose a current location-plate option.")
    elif kind == "take_review":
        shot_id = str(payload.get("shot_id") or "")
        if choice == "use_take":
            index = int(payload.get("index") or 0)
            shot_take(sid, eid, shot_id, {"select": index})
            shot_take(sid, eid, shot_id, {"lock": True})
        elif choice == "retry_take":
            ep_takes(sid, eid, {"shot_ids": [shot_id], "takes": 1, "force": True})
        else:
            raise ValueError("Choose a current take-review option.")
    elif kind == "split_advice" and choice in {"split_shot", "keep_long_take"}:
        shot_id = str(payload.get("shot_id") or "")

        def decide(ep):
            if choice == "keep_long_take":
                store.find_shot(ep, shot_id)["long_take"] = True
                return
            i = next(k for k, sh in enumerate(ep["shots"]) if sh["id"] == shot_id)
            pieces = planner.split_shot_by_beats(ep["shots"][i])
            ep["shots"][i:i + 1] = pieces
            for n, sh in enumerate(ep["shots"]):
                sh["order"] = n
            movie_director.invalidate_plan(ep, [p["id"] for p in pieces], review=False)   # the answer was the go-ahead
        store.update_episode(sid, eid, decide)
        state = movie_director.refresh(sid, eid) or state
    elif kind == "change_review" and choice in {"approve_changes", "hold_changes"}:
        state["updated_at"] = store.now()
        if choice == "hold_changes":
            state["paused"] = True
        store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    elif kind == "recovery" and choice == "retry":
        recovery_kind = str(payload.get("kind") or "")
        state["recovery"] = None
        state["updated_at"] = store.now()
        store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
        episode = store.get_episode(sid, eid) or {}
        assistant_state = episode.get("assistant") or {}
        if assistant_state.get("status") != "planned" and recovery_kind != "assets":
            engine = assistant_state.get("video_engine") or "wan"
            _submit("assistant", f"Retry feature-film plan {eid}", jobs.job_assistant_build,
                    sid=sid, eid=eid, model_ref="codex",
                    video_engine=engine, generate_frames=False, generate_sheets=False)
    elif kind == "assembly_choice" and choice in {"rebuild_cut", "use_existing_cut"}:
        state["assembly_decision"] = "rebuild" if choice == "rebuild_cut" else "existing"
        state["updated_at"] = store.now()
        store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    elif kind not in {"recovery"}:
        raise ValueError("That Director choice is not supported by this workflow.")
    if continue_workflow and choice not in {"pause", "cancel_quote", "hold_changes"}:
        state = advance_movie_workflow(sid, eid) or state
    return state


@app.get("/api/s/{sid}/e/{eid}/movie-director")
def ep_movie_director(sid: str, eid: str):
    _ep(sid, eid)
    current = movie_director.refresh(sid, eid)
    if current and current.get("mode") == "manual":
        movie_director.start(sid, eid)
    state = advance_movie_workflow(sid, eid)
    if state is None:
        raise HTTPException(409, "This project is not a feature film.")
    return state


@app.post("/api/s/{sid}/e/{eid}/movie-director/pulse")
def ep_movie_director_pulse(sid: str, eid: str):
    _ep(sid, eid)
    current = movie_director.refresh(sid, eid)
    if current and current.get("mode") == "manual":
        movie_director.start(sid, eid)
    state = advance_movie_workflow(sid, eid)
    if state is None:
        raise HTTPException(409, "This project is not a feature film.")
    return state


@app.post("/api/s/{sid}/e/{eid}/movie-director/respond")
def ep_movie_director_respond(sid: str, eid: str, body: dict = Body(...)):
    _ep(sid, eid)
    if not movie_director.is_movie(sid):
        raise HTTPException(409, "This project is not a feature film.")
    try:
        return _answer_movie_director(sid, eid, body)
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/movie-director/control")
def ep_movie_director_control(sid: str, eid: str, body: dict = Body(...)):
    _ep(sid, eid)
    try:
        # Serialize pause/resume with the polling and job-completion advances. Without this,
        # a concurrent pulse can save an older workflow snapshot after the user's pause.
        with _movie_lock(sid, eid):
            state = movie_director.control(sid, eid, str(body.get("action") or ""))
            if state.get("paused"):
                return state
            return advance_movie_workflow(sid, eid)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/movie-director/repair")
def ep_movie_director_repair(sid: str, eid: str, body: dict = Body(default={})):
    """Re-fit a feature film to its brief and let Autopilot regenerate only the shots that are wrong."""
    episode = _ep(sid, eid)
    cfg = settings_mod.for_episode(_s(), episode)
    if (movie_director.refresh(sid, eid) or {}).get("active_job"):
        raise HTTPException(409, "A Director job is running. Wait for it or cancel it before repairing.")
    body = dict(body or {})
    # The brief's stated looks (dark hair, no glasses) beat what a reference photo shows.
    looks = planner.brief_character_looks(cfg, episode.get("story") or "", store.bible(sid))
    changed = planner.apply_brief_looks(sid, looks)
    body["redraw_characters"] = sorted(set(body.get("redraw_characters") or []) | set(changed))
    try:
        with _movie_lock(sid, eid):
            report = movie_director.repair_from_brief(sid, eid, body, float(cfg["ltx"]["max_seconds"]))
            report["brief_looks"] = looks
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    state = advance_movie_workflow(sid, eid)
    return {"report": report, "movie_director": state}


@app.post("/api/s/{sid}/e/{eid}/movie-director/clear-frames")
def ep_movie_director_clear_frames(sid: str, eid: str, body: dict = Body(default={})):
    """Keep the plan; archive every first frame and take, undo frame-doctor edits, leave the Director paused."""
    _ep(sid, eid)
    if (movie_director.refresh(sid, eid) or {}).get("active_job"):
        raise HTTPException(409, "A Director job is running. Cancel it before clearing frames.")
    try:
        with _movie_lock(sid, eid):
            report = movie_director.clear_frames(sid, eid, bool((body or {}).get("undo_doctor", True)))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    movie_director.chat_event(sid, eid, f"Cleared {report['archived_candidates']} generated frames (archived); "
                              f"the plan is kept. Paused until you resume.")
    return {"report": report, "movie_director": movie_director.refresh(sid, eid)}


@app.post("/api/s/{sid}/e/{eid}/movie-director/purge-frames")
def ep_movie_director_purge_frames(sid: str, eid: str, body: dict = Body(default={})):
    """Delete (not archive) the first-frame images of every shot except body.keep."""
    _ep(sid, eid)
    if (movie_director.refresh(sid, eid) or {}).get("active_job"):
        raise HTTPException(409, "A Director job is running. Cancel it first.")
    keep = [str(x) for x in (body or {}).get("keep") or []]
    with _movie_lock(sid, eid):
        return movie_director.purge_frames(sid, eid, keep)


@app.post("/api/s/{sid}/e/{eid}/movie-director/accept-frames")
def ep_movie_director_accept_frames(sid: str, eid: str):
    """Lock every shot's newest frame and keep the Director from reopening them for redraw."""
    _ep(sid, eid)
    if (movie_director.refresh(sid, eid) or {}).get("active_job"):
        raise HTTPException(409, "A Director job is running. Cancel it first.")
    with _movie_lock(sid, eid):
        return movie_director.accept_current_frames(sid, eid)


@app.post("/api/s/{sid}/e/{eid}/movie-director/restore-cut")
def ep_movie_director_restore_cut(sid: str, eid: str, body: dict = Body(default={})):
    """Re-lock the frames and takes a finished cut used (body.timeline: its out/ folder name); leaves paused."""
    _ep(sid, eid)
    name = os.path.basename(str((body or {}).get("timeline") or ""))
    path = os.path.join(store.ep_dir(sid, eid), "out", name, "edit.json")
    if not name or not os.path.exists(path):
        raise HTTPException(404, "That cut was not found.")
    for j in list(jobs.QUEUE.jobs.values()):
        if j.status in ("queued", "running") and (j.params or {}).get("eid") == eid:
            jobs.QUEUE.cancel(j.id)
    with _movie_lock(sid, eid):
        return movie_director.restore_from_cut(sid, eid, path, [str(x) for x in body.get("newest_take_for") or []])


@app.post("/api/s/{sid}/e/{eid}/frames/once")
def ep_frames_once(sid: str, eid: str, body: dict = Body(default={})):
    """One-off batch: one OpenArt image for each listed shot, no retries, each locked as drawn. Without quote_id
    returns the quote; with it, runs. Bypasses the one-shot-at-a-time Director rule for this batch only."""
    source = _image_choice(body.get("source"))
    ids = body.get("shot_ids") or []
    try:
        lines, count = _openart_frame_lines(sid, eid, {**body, "source": source, "force": True})
        if not lines:              # only copies/crops of locked masters: nothing to pay, run directly
            return _submit("frames", f"One-time frames {eid}", jobs.job_frames_once, sid=sid, eid=eid,
                           shot_ids=ids, source=source, openart_approval=None)
        if not body.get("quote_id"):
            budget = _s().get("openart_budget") or settings_mod.DEFAULTS["openart_budget"]
            quote = openart.create_quote(sid, eid, lines, 1, budget)
            return {**quote, "shots": len(lines)}
        approval = openart.consume_quote(str(body["quote_id"]), sid, eid, lines, 1)
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return _submit("frames", f"One-time frames {eid}", jobs.job_frames_once, sid=sid, eid=eid, shot_ids=ids,
                   source=source, openart_approval=approval)


@app.post("/api/s/{sid}/e/{eid}/movie-director/replan")
def ep_movie_director_replan(sid: str, eid: str, body: dict = Body(default={})):
    """Stop the film's running work, archive its plan, frames and takes, and plan it again from the brief."""
    episode = _ep(sid, eid)
    if not movie_director.is_movie(sid):
        raise HTTPException(400, "This project is not a feature film.")
    previous = episode.get("movie_director") or {}
    for row in jobs.QUEUE.list():
        params = row.get("params") or {}
        if row.get("status") in ("queued", "running") and params.get("sid") == sid and (
                params.get("eid") == eid or row.get("director_eid") == eid):
            jobs.QUEUE.cancel(row["id"])
    assistant_state = episode.get("assistant") or {}
    with _movie_lock(sid, eid):
        summary = movie_director.archive_for_replan(
            sid, eid, autopilot=bool(body.get("autopilot", True)),
            elevenlabs_voices=bool(body.get("elevenlabs_voices", previous.get("elevenlabs_voices", False))),
            keep_character_refs=bool(body.get("keep_character_refs", True)))
    engine = body.get("video_engine") or assistant_state.get("video_engine") or "wan"
    # Remember the engine on the episode too: Autopilot's plan retry reads it from there.
    store.update_episode(sid, eid, lambda ep: ep.setdefault("assistant", {}).update(video_engine=engine))
    model_ref = body.get("model_ref") or assistant_state.get("model_ref") or ""
    job = jobs.QUEUE.submit("assistant", f"Re-plan feature film {eid}", jobs.job_assistant_build,
                            sid=sid, eid=eid, model_ref=model_ref, video_engine=engine,
                            generate_frames=False, generate_sheets=False)
    movie_director.track_job(sid, eid, job, "planning", None)
    movie_director.chat_event(sid, eid,
        f"Starting over from the brief: the previous {summary.get('shots', 0)} shots, their frames and takes are "
        "archived (files kept). Character sheets, location plates and recorded voices are reused. Planning now.")
    return {"archived": summary, "job": job.public(), "movie_director": movie_director.refresh(sid, eid)}


@app.post("/api/s/{sid}/e/{eid}/movie-director/assemble")
def ep_movie_director_assemble(sid: str, eid: str, body: dict = Body(default={})):
    """Seed the existing Takes timeline from the approved feature-film takes."""
    episode = _ep(sid, eid)
    if not movie_director.is_movie(sid):
        raise HTTPException(400, "This project is not a feature film.")
    state = movie_director.refresh(sid, eid) or {}
    completion = state.get("completion") or {}
    if not episode.get("gates", {}).get("takes") or completion.get("missing_takes"):
        missing = ", ".join(completion.get("missing_takes") or []) or "the Takes stage"
        raise HTTPException(409, f"Approve every feature-film take before assembling. Still pending: {missing}.")
    existing = episode.get("timeline") or {}
    if existing.get("clips") and body.get("replace_existing") is not True:
        raise HTTPException(409, "A Takes timeline already exists. Confirm replacement to rebuild it from approved movie takes.")
    cfg = _s()
    edit = timeline.default_edit(episode, cfg, selected_takes=True)
    if len(edit.get("clips") or []) != len(episode.get("shots") or []):
        raise HTTPException(409, "Some approved takes are unavailable. Review the take library before assembling.")
    # default_edit has no audio lanes: lay the recorded narration over the new cut, or the film plays silent
    # wherever nobody speaks on screen.
    edit, _missing_vo, _warnings = dialogue.with_voiceover(episode, store.bible(sid), edit)
    edit = timeline.apply_shot_titles(episode, edit)
    edit["revision"] = int(existing.get("revision") or 0)
    try:
        saved = timeline.save(sid, eid, edit, cfg)
    except timeline.EditConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, TypeError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc
    state = movie_director.refresh(sid, eid) or state
    state["stage"] = "assembly"
    state["status"] = "ready"
    state["assembled_at"] = store.now()
    store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    return {"timeline": timeline.view(saved, cfg), "movie_director": state}


@app.put("/api/s/{sid}/e/{eid}/story")
def ep_story(sid: str, eid: str, body: dict = Body(...)):
    def apply(e):
        if "story" in body:
            e["story"] = body["story"]
        if body.get("title"):
            e["title"] = body["title"]
    return store.update_episode(sid, eid, apply)


@app.put("/api/s/{sid}/e/{eid}/output")
def ep_output(sid: str, eid: str, body: dict = Body(...)):
    """Set episode-local aspect ratio and output size for frames and renders."""
    aspect = str(body.get("aspect") or "")
    resolution = str(body.get("resolution") or "")
    aspects = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:5": (4, 5), "4:3": (4, 3), "3:4": (3, 4)}
    sizes = {
        "standard": {"16:9": (1024, 576), "9:16": (576, 1024), "1:1": (1024, 1024),
                     "4:5": (800, 1000), "4:3": (1024, 768), "3:4": (768, 1024)},
        "720p": {"16:9": (1280, 720), "9:16": (720, 1280), "1:1": (1280, 1280),
                 "4:5": (1024, 1280), "4:3": (1280, 960), "3:4": (960, 1280)},
    }
    if aspect not in aspects:
        raise HTTPException(400, "Choose a supported aspect ratio")
    if resolution not in sizes:
        raise HTTPException(400, "Choose Standard or 720p resolution")
    width, height = sizes[resolution][aspect]

    def apply(e):
        e["video"] = {**(e.get("video") or {}), "width": width, "height": height}
        e["image"] = {**(e.get("image") or {}), "width": width, "height": height}
        e["style_override"] = {**(e.get("style_override") or {}), "aspect": aspect}
    return _decorate(sid, store.update_episode(sid, eid, apply))


@app.post("/api/s/{sid}/e/{eid}/draft_bible")
def ep_draft_bible(sid: str, eid: str, body: dict = Body(default={})):
    e = _ep(sid, eid)
    return _submit("draft_bible", "Draft bible from story", jobs.job_draft_bible, sid=sid, story=e.get("story", ""),
                   model=_text_choice(body))


@app.post("/api/s/{sid}/e/{eid}/dialogue")
def ep_dialogue(sid: str, eid: str, body: dict = Body(default={})):
    """Voice every dialogue line (VoiceStudio) and place each as a lip-sync-guide clip on the Cut timeline."""
    _ep(sid, eid)
    if not voices.health(_s()):
        raise HTTPException(400, "VoiceStudio is not running (systemctl --user start reelwright-voice)")
    return _submit("dialogue", f"Dialogue {eid}", dialogue.job_dialogue, sid=sid, eid=eid,
                   shot_ids=body.get("shot_ids") or None)


@app.post("/api/s/{sid}/e/{eid}/dialogue_elevenlabs")
def ep_dialogue_elevenlabs(sid: str, eid: str, body: dict = Body(default={})):
    """Voice dialogue with assigned ElevenLabs character voices and place lip-sync audio on Cut."""
    _ep(sid, eid)
    model_id = str(body.get("model_id") or "eleven_v4").strip()
    if model_id not in {"eleven_v4", "eleven_v3", "eleven_multilingual_v2", "eleven_flash_v2_5"}:
        raise HTTPException(400, "Choose a supported ElevenLabs speech model.")
    if not elevenlabs.status()["ready"]:
        raise HTTPException(400, "Connect ElevenLabs on the AI models page first.")
    episode, bible = store.get_episode(sid, eid) or {}, store.bible(sid)
    missing = set()
    for shot in episode.get("shots") or []:
        if body.get("shot_ids") and shot.get("id") not in body["shot_ids"]:
            continue
        for line in shot.get("dialogue") or []:
            cid = store.resolve_character_id(bible["characters"], line.get("speaker"))
            character = bible["characters"].get(cid) if cid else None
            if (line.get("line") or "").strip() and not (character or {}).get("voice", {}).get("elevenlabs_voice_id"):
                missing.add(str(line.get("speaker") or "Unknown speaker"))
    if missing:
        raise HTTPException(400, "Assign an ElevenLabs voice to: " + ", ".join(sorted(missing)) + ".")
    return _submit("dialogue", f"ElevenLabs dialogue {eid}", jobs.job_dialogue_elevenlabs, sid=sid, eid=eid,
                   shot_ids=body.get("shot_ids") or None, model_id=model_id)


@app.post("/api/s/{sid}/e/{eid}/sfx")
def ep_sfx(sid: str, eid: str, body: dict = Body(default={})):
    """Sound effects for each shot's selected take (MMAudio, from the picture and the shot's sound notes)."""
    _ep(sid, eid)
    return _submit("sfx", f"Sound effects {eid}", jobs.job_sfx, sid=sid, eid=eid, shot_ids=body.get("shot_ids") or None)






@app.post("/api/s/{sid}/e/{eid}/write_episode")
def ep_write_episode(sid: str, eid: str, body: dict = Body(...)):
    _ep(sid, eid)
    prev = str(body.get("previous") or "")
    if prev:
        _ep(sid, prev)
    return _submit("plan", f"Write episode {eid}", jobs.job_write_episode, sid=sid, eid=eid,
                   number=int(body.get("number") or 1), ep_title=str(body.get("title") or ""), previous_eid=prev,
                   model=_text_choice(body))


@app.post("/api/s/{sid}/e/{eid}/plan_cards")
def ep_plan_cards(sid: str, eid: str, body: dict = Body(default={})):
    _ep(sid, eid)
    return _submit("plan", f"Story spine and scene cards {eid}", jobs.job_plan_cards, sid=sid, eid=eid,
                   model=_text_choice(body))


@app.post("/api/s/{sid}/e/{eid}/plan_shots")
def ep_plan_shots(sid: str, eid: str, body: dict = Body(default={})):
    _ep(sid, eid)
    return _submit("plan", f"Shot design {eid}", jobs.job_plan_shots, sid=sid, eid=eid, model=_text_choice(body),
                   review=bool(body.get("review", True)))


@app.post("/api/s/{sid}/e/{eid}/plan")
def ep_plan(sid: str, eid: str, body: dict = Body(default={})):
    return _submit("plan", f"Plan {eid}", jobs.job_plan, sid=sid, eid=eid, model=_text_choice(body))


@app.post("/api/s/{sid}/e/{eid}/block_shots")
def ep_block_shots(sid: str, eid: str, body: dict = Body(default={})):
    _ep(sid, eid)
    return _submit("plan", f"First-frame blocking {eid}", jobs.job_block_shots, sid=sid, eid=eid,
                   model=_text_choice(body))


@app.post("/api/s/{sid}/e/{eid}/replan/{scene_id}")
def ep_replan(sid: str, eid: str, scene_id: str, body: dict = Body(default={})):
    return _submit("replan", f"Re-plan {scene_id}", jobs.job_replan_scene, sid=sid, eid=eid, scene_id=scene_id,
                   model=_text_choice(body))


@app.put("/api/s/{sid}/e/{eid}/shots")
def ep_shots(sid: str, eid: str, body: list = Body(...)):
    s = _s()
    b = store.bible(sid)

    def resolve_mentions(shot):
        """Turn @character/@location references into shot links and readable prompt text."""
        shot = dict(shot)
        text = shot.get("action") or ""
        entities = {}
        for kind, collection in (("character", b.get("characters", {})), ("location", b.get("locations", {}))):
            for entity_id, entity in collection.items():
                name = str(entity.get("name") or entity_id)
                for alias in (str(entity_id), name):
                    if re.fullmatch(r"[\w-]+", alias, re.UNICODE):
                        entities[alias.casefold()] = (kind, str(entity_id), name)
        mentioned_chars = []
        mentioned_locations = []
        def replace(match):
            found = entities.get(match.group(1).casefold())
            if not found:
                return match.group(1)
            kind, entity_id, name = found
            (mentioned_chars if kind == "character" else mentioned_locations).append(entity_id)
            # Keep the reference in the editable shot text. Prompt assembly resolves it
            # to the project entity's canonical name before sending it to a model.
            return match.group(0)
        shot["action"] = re.sub(r"@([\w-]+)", replace, text, flags=re.UNICODE)
        cast = list(shot.get("characters") or [])
        cast_ids = {str(item.get("id")) for item in cast if isinstance(item, dict)}
        for character_id in dict.fromkeys(mentioned_chars):
            if character_id not in cast_ids:
                character = b["characters"][character_id]
                cast.append({"id": character_id, "position": "center",
                             "outfit": character.get("default_outfit") or next(iter(character.get("outfits") or {}), "default")})
                cast_ids.add(character_id)
        if cast:
            shot["characters"] = cast
        # A location mention can describe a destination ("walk toward @the_meadow").
        # The composer sets location_id when a suggestion is selected, so only infer a
        # location for an unassigned shot; never replace an existing assignment here.
        if len(set(mentioned_locations)) == 1 and not shot.get("location_id"):
            shot["location_id"] = mentioned_locations[0]
            variants = list((b["locations"][mentioned_locations[0]].get("variants") or {}).keys())
            if variants and shot.get("time_of_day") not in variants:
                shot["time_of_day"] = variants[0]
        if shot.get("first_frame") is not None and mentioned_chars:
            plan = dict(shot["first_frame"])
            previous = {item.get("id"): item for item in plan.get("subjects", []) if isinstance(item, dict)}
            defaults = {"position": "center", "depth": "midground", "space": "inside", "zone": "center of frame",
                        "pose": "standing", "facing": "toward camera", "gaze_target": "camera",
                        "gaze_direction": "forward", "expression": "neutral", "visibility": "full_body",
                        "wardrobe_state": "as dressed"}
            plan["subjects"] = [{**defaults, **previous.get(item.get("id"), {}), "id": item["id"]}
                                 for item in shot.get("characters", [])]
            shot["first_frame"] = plan
        planner.add_entity_mentions([shot], sid)
        return shot

    body = [resolve_mentions(inc) for inc in body]

    movie_project = (store.get_series(sid) or {}).get("production_type") == "movie"
    current = {shot["id"]: shot for shot in _ep(sid, eid)["shots"]}
    for inc in body:
        try:
            providers.validate_model(inc.get("engine") or b["style"].get("default_engine") or "ltx", inc.get("video_model") or "")
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        if inc.get("video_mode", "auto") not in jobs.VIDEO_MODES:
            raise HTTPException(400, f"{inc.get('id') or 'Shot'}: video mode must be one of {', '.join(jobs.VIDEO_MODES)}.")
        merged = {**current.get(inc.get("id") or inc.get("_copy_of"), {}), **inc}
        errors = blocking.validate(merged, b)
        if errors:
            raise HTTPException(400, f"{inc.get('id') or 'Shot'}: " + "; ".join(errors))
    def apply(e):
        old = {sh["id"]: sh for sh in e["shots"]}
        new_list = []
        changed_ids = set()
        changed_fields = {}
        for inc in body:
            base = old.get(inc.get("id") or "") or planner.new_shot()
            before = json.dumps({key: base.get(key) for key in EDITABLE_SHOT_FIELDS}, sort_keys=True, ensure_ascii=False)
            if inc.get("_copy_of") and inc["_copy_of"] in old and not inc.get("id"):
                base = planner.new_shot(**{k: json.loads(json.dumps(v)) for k, v in old[inc["_copy_of"]].items()
                                           if k in EDITABLE_SHOT_FIELDS})
            motion_before = {k: base.get(k) for k in MOTION_FIELDS}
            for k in EDITABLE_SHOT_FIELDS:
                if k in inc:
                    base[k] = inc[k]
            if any(base.get(k) != v for k, v in motion_before.items()):
                # The user wrote the motion: it is theirs from now on. The Director's automatic notes go and it
                # adds no new ones (Director.motion_is_manual), so the preview shows exactly what they typed.
                base["motion_manual"] = True
                movie_director.drop_auto_notes(base, ("motion_prompt_extra",))
            if inc.get("motion_manual") is False:
                base.pop("motion_manual", None)
            store.normalize_cast(b["characters"], base)
            if not inc.get("duration_locked"):
                eng = base.get("engine") or b["style"].get("default_engine") or "ltx"
                # Cloud engines are provider names, not settings sections. Keep shot
                # editing valid for them and use the same limits as the render path.
                if eng == "higgsfield":
                    cap = 15.0
                elif eng == "openart":
                    cap = 30.0
                elif eng == "openart_mcp":
                    cap = 30.0
                elif eng == "higgsfield_claude":
                    cap = claude_bridge.MAX_SECONDS
                else:
                    cap = s[eng]["max_seconds"]
                base["duration_s"] = planner.compute_duration(base, b, cap)
            after = json.dumps({key: base.get(key) for key in EDITABLE_SHOT_FIELDS}, sort_keys=True, ensure_ascii=False)
            if before != after:
                changed_ids.add(base["id"])
                old_fields, new_fields = json.loads(before), json.loads(after)
                changed_fields[base["id"]] = [k for k in EDITABLE_SHOT_FIELDS if old_fields.get(k) != new_fields.get(k)]
            new_list.append(base)
        if {sh["id"] for sh in e["shots"]} - {sh.get("id") for sh in new_list}:
            _ensure_idle(sid, eid)
            e["gates"] = dict.fromkeys(e["gates"], False)
            e["outputs"] = {}
        if movie_project and changed_ids:
            _ensure_idle(sid, eid)
            # A change to what the still shows (action, camera, framing, cast...) redraws the frame; motion notes,
            # the motion override, engine or duration only need a new take.
            frame_ids = [i for i in changed_ids
                         if set(changed_fields.get(i) or ()) - set(TAKE_ONLY_FIELDS) - {"motion_prompt_override", "motion_ref_start"}]
            for shot in new_list:
                if shot["id"] in changed_ids:
                    if shot["id"] in frame_ids:
                        shot["frame"]["locked"] = False
                    shot["takes"]["locked"] = False
            # Only the edited shots reopen; the film's other approved frames and takes stay approved.
            movie_director.invalidate_plan(e, list(changed_ids), frame_ids,
                                           changes=[f"{i}: {', '.join(sorted(changed_fields.get(i) or []))} edited"
                                                    for i in sorted(changed_ids)])
        e["shots"] = new_list
        store.renumber_shots(e)
    return _decorate(sid, store.update_episode(sid, eid, apply))


@app.post("/api/s/{sid}/e/{eid}/continuity")
def ep_continuity(sid: str, eid: str):
    def apply(e):
        planner.assign_continuity(e["shots"])
    return _decorate(sid, store.update_episode(sid, eid, apply))


@app.post("/api/s/{sid}/e/{eid}/gate")
def ep_gate(sid: str, eid: str, body: dict = Body(...)):
    return store.update_episode(sid, eid, lambda e: e["gates"].update({body["gate"]: bool(body.get("value"))}))["gates"]


# frames
def _openart_frame_lines(sid: str, eid: str, body: dict) -> tuple[list[dict], int]:
    episode = _ep(sid, eid)
    bible = store.bible(sid)
    settings = settings_mod.for_episode(_s(), episode)
    requested = body.get("shot_ids") or []
    if not isinstance(requested, list) or any(not isinstance(value, str) for value in requested):
        raise ValueError("Choose existing episode shots.")
    if set(requested) - {shot["id"] for shot in episode["shots"]}:
        raise ValueError("Choose existing episode shots.")
    explicit, force, lines, quotes = bool(requested), bool(body.get("force")), [], {}
    warnings = body.setdefault("_warnings", [])          # filled for the quote dialog; never sent anywhere
    for shot in sorted(episode["shots"], key=lambda item: item.get("order", 0)):
        if explicit and shot["id"] not in requested:
            continue
        if shot["frame"].get("locked") and not force:
            continue
        if not force and not explicit and shot["frame"].get("candidates"):
            continue
        if shot.get("start_mode") in ("chain", "reuse", "punch_in"):
            continue
        if shot.get("frame_from") and not shot["frame"].get("candidates"):
            continue
        source = body.get("source") or jobs._resolve_source(shot, bible)
        parsed = openart_images.parse_source(source)
        if not parsed:
            continue
        engine, model = openart_images.validate_source(source)
        shot = prompts.opening_shot(shot, bible)        # who is in the first frame
        plate = jobs._location_plate(settings, bible, shot)
        ref_entries = jobs._character_refs(shot, bible)
        jobs._validate_distinct_character_refs(ref_entries)
        mode = "image2image" if ref_entries or plate else "text2image"
        ref_groups = [(character.get("name") or character.get("id"), 1, "views")
                      for character, _rel in ref_entries]
        prompt = jobs._refs_prompt(prompts.image_prompt(
            shot, bible, reference_ids={character["id"] for character, _rel in ref_entries}), ref_groups, bool(plate))
        # Long shots are fitted to the limit when they render (see jobs.job_frames), so this only checks that the
        # fitted prompt is valid; it never blocks a quote.
        openart_images.validate_prompt(openart_images.fit(
            prompt, prompts.prompt_removables(shot, bible, bool(ref_entries), bool(plate))))
        image_options = body.get("image_options") or {}
        if not isinstance(image_options, dict):
            raise ValueError("OpenArt image settings must be an object.")
        episode_aspect = ((episode.get("style_override") or {}).get("aspect")
                          or ((episode.get("reference_rebuild") or {}).get("style_override") or {}).get("aspect")
                          or bible["style"].get("aspect") or "16:9")
        quote_key = (engine, model, mode, episode_aspect,
                     tuple(sorted(image_options.items())))
        quote = quotes.get(quote_key)
        if quote is None:
            quote = quotes[quote_key] = openart_images.quote(engine, model, mode, quote_key[3], image_options)
        lines.append({"engine": engine, "shot_id": shot["id"], "model": model, "mode": mode,
                      "image_options": image_options,
                      "credits_per_generation": int(quote["credits_per_generation"])})
        risks = elements.identity_risks(shot, bible)
        if risks:
            warnings.append({"shot_id": shot["id"], "risks": risks})
    return lines, 1 if lines else int(settings.get("candidates_per_shot") or 4)


def _guard_movie_frame_step(sid: str, eid: str, body: dict) -> None:
    """Keep feature-film frame generation on the first not-yet-approved shot."""
    episode = _ep(sid, eid)
    series = store.get_series(sid) or {}
    if series.get("production_type") != "movie":
        return
    if not episode.get("gates", {}).get("shots"):
        raise HTTPException(409, "Approve the feature film shot list before rendering first frames.")
    requested = body.get("shot_ids") or []
    if not isinstance(requested, list) or len(requested) != 1:
        raise HTTPException(409, "Feature-film frames are generated one shot at a time. Choose the current shot.")
    pending = _movie_frame_pending(sid, eid, episode)
    if pending is None:
        raise HTTPException(409, "All feature-film first frames are approved.")
    if requested[0] != pending.get("id"):
        raise HTTPException(409, f"Review and lock {pending.get('id')} before generating the next feature-film frame.")
    _guard_no_movie_job(sid, eid, requested[0], {"frames", "refine", "frame_correction", "frame_expression"}, "frame")


def _movie_frame_pending(sid: str, eid: str, episode: dict) -> dict | None:
    bible = store.bible(sid)
    ordered = sorted(episode.get("shots") or [], key=lambda item: item.get("order", 0))
    by_id = {shot.get("id"): shot for shot in ordered}
    for shot in ordered:
        source_id = shot.get("frame_from")
        if source_id and source_id in by_id:
            source = by_id[source_id]
            if source.get("start_mode") == "chain":
                shot["frame_from"] = ""
                store.update_episode(sid, eid, lambda ep, shot_id=shot["id"]:
                                     store.find_shot(ep, shot_id).__setitem__("frame_from", ""))
                source_id = ""
            else:
                source_frame = source.get("frame") or {}
                source_fresh = source_frame.get("bible_sig") in ("", store.bible_signature(bible, source))
                if source_frame.get("locked") and source_fresh:
                    continue
                return source
        if source_id and source_id not in by_id:
            # A broken frame link should not stall movie direction; render this shot independently.
            shot["frame_from"] = ""
            store.update_episode(sid, eid, lambda ep, shot_id=shot["id"]:
                                 store.find_shot(ep, shot_id).__setitem__("frame_from", ""))
        frame = shot.get("frame") or {}
        fresh = frame.get("bible_sig") in ("", store.bible_signature(bible, shot))
        if shot.get("start_mode") != "chain" and not (frame.get("locked") and fresh):
            return shot
    return None


def _guard_movie_take_step(sid: str, eid: str, body: dict) -> None:
    """Feature-film takes: any unlocked shot whose first frame is approved may render, alone or in a batch; each take
    is still reviewed and approved by the user. A chained shot starts from the previous shot's approved take, so it
    waits for that approval. Without shot_ids, every unlocked shot that has no take yet is rendered."""
    episode = _ep(sid, eid)
    if (store.get_series(sid) or {}).get("production_type") != "movie":
        return
    if not episode.get("gates", {}).get("frames"):
        raise HTTPException(409, "Approve all feature-film first frames before generating takes.")
    shots = sorted(episode.get("shots") or [], key=lambda item: item.get("order", 0))
    requested = body.get("shot_ids")
    if not requested:
        requested = [shot["id"] for shot in shots if not (shot.get("takes") or {}).get("locked")
                     and not (shot.get("takes") or {}).get("items")]
        if not requested:
            raise HTTPException(409, "Every unapproved shot already has a take. Tick shots to render more takes.")
        body["shot_ids"] = requested
        body.setdefault("force", True)
    if not isinstance(requested, list):
        raise HTTPException(400, "shot_ids must be a list of shot ids")
    by_id = {shot.get("id"): shot for shot in shots}
    for shot_id in requested:
        shot = by_id.get(shot_id)
        if shot is None:
            raise HTTPException(404, f"No shot {shot_id}.")
        if (shot.get("takes") or {}).get("locked"):
            raise HTTPException(409, f"{shot_id}'s take is already approved. Unlock it first to render another.")
        if shot.get("start_mode") == "chain":
            index = shots.index(shot)
            prev = shots[index - 1] if index else None
            if prev and not (prev.get("takes") or {}).get("locked"):
                raise HTTPException(409, f"{shot_id} continues from {prev.get('id')}'s last frame: approve "
                                         f"{prev.get('id')}'s take first.")
        elif (shot.get("frame") or {}).get("selected") is None:
            source = by_id.get(shot.get("frame_from"))
            source_frame = (source or {}).get("frame") or {}
            if not source or not source_frame.get("locked") or source_frame.get("selected") is None:
                raise HTTPException(409, f"Approve the first frame for {shot_id} before generating its take.")
        _guard_no_movie_job(sid, eid, shot_id, {"takes"}, "take")


def _guard_no_movie_job(sid: str, eid: str, shot_id: str, kinds: set[str], label: str) -> None:
    with jobs.QUEUE.cv:
        for job in jobs.QUEUE.jobs.values():
            if job.kind not in kinds or job.status not in ("queued", "running"):
                continue
            if job.params.get("sid") != sid or job.params.get("eid") != eid:
                continue
            target_ids = job.params.get("shot_ids") or [job.params.get("shot_id", "")]
            if isinstance(target_ids, str):
                target_ids = [target_ids]
            if shot_id in target_ids:
                raise HTTPException(409, f"A {label} job for {shot_id} is already queued or running.")


@app.post("/api/s/{sid}/e/{eid}/frames/quote")
def ep_frames_quote(sid: str, eid: str, body: dict = Body(default={} )):
    _guard_movie_frame_step(sid, eid, body)
    try:
        lines, count = _openart_frame_lines(sid, eid, body)
        if not lines:
            return {"required": False}
        budget = _s().get("openart_budget") or settings_mod.DEFAULTS["openart_budget"]
        quote = openart.create_quote(sid, eid, lines, count, budget)
        return {**quote, "required": True, "count": count, "total_images": len(lines) * count,
                "warnings": body.get("_warnings") or []}
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _reframe_text(text: str, old: str, new: str) -> str:
    """'Eye-level medium-wide two-shot' -> 'Eye-level medium two-shot': the camera and action text must not keep
    the framing the shot no longer has."""
    if not text or not old:
        return text
    pattern = re.compile(r"\b" + r"[\s-]".join(re.escape(w) for w in old.split()) + r"\b", re.I)
    return pattern.sub(new, text)


@app.post("/api/s/{sid}/e/{eid}/frames/fix")
def ep_frames_fix(sid: str, eid: str, body: dict = Body(...)):
    """Apply the fixes the frames quote offered (re-framing a shot, drawing a character's missing angles) so the
    render can continue. Nothing here spends credits; the caller asks for a fresh quote afterwards."""
    episode = _ep(sid, eid)
    bible = store.bible(sid)
    offered = {}
    for shot in episode["shots"]:
        for risk in elements.identity_risks(shot, bible):
            if risk["fix"]:
                key = json.dumps({k: v for k, v in risk["fix"].items() if k != "label"}, sort_keys=True)
                offered[key] = risk["fix"]
    applied, jobs_queued = [], []
    for fix in body.get("fixes") or []:
        key = json.dumps({k: v for k, v in (fix or {}).items() if k != "label"}, sort_keys=True)
        if key not in offered:
            raise HTTPException(409, "That fix is no longer offered for this episode. Request the quote again.")
        if fix["type"] == "framing":
            def reframe(ep, shot_id=fix["shot_id"], to=fix["to"]):
                shot = store.find_shot(ep, shot_id)
                old = shot.get("framing") or ""
                shot["framing"] = to
                for field in ("camera", "action", "image_prompt_extra"):
                    shot[field] = _reframe_text(shot.get(field) or "", old, to)
                ep["gates"]["shots"] = False
            store.update_episode(sid, eid, reframe)
            applied.append(f"{fix['shot_id']} is now a {fix['to']} shot")
        elif fix["type"] == "angles":
            character = store.get_character(sid, fix["character"]) or {}
            jobs_queued.append(_submit("sheet", f"Character angles: {character.get('name') or fix['character']}",
                                       jobs.job_character_sheet, sid=sid, cid=fix["character"], source="qwen_refs",
                                       add_angles=True))
            applied.append(f"drawing {character.get('name')}'s three-quarter and profile views first")
    return {"applied": applied, "jobs": jobs_queued, "episode": _decorate(sid, _ep(sid, eid))}


@app.get("/api/openart/image-options")
def openart_image_options(source: str, mode: str = "image2image", aspect: str = "16:9"):
    try:
        engine, model = openart_images.validate_source(source)
        return openart_images.options(engine, model, mode, aspect)
    except (ValueError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc
@app.post("/api/s/{sid}/e/{eid}/reference_render")
def ep_reference_render(sid: str, eid: str, body: dict = Body(default={})):
    e = _ep(sid, eid)
    source = (e.get("reference_rebuild") or {}).get("source")
    if not source or not os.path.isfile(store.abs_media(source)):
        raise HTTPException(400, "This episode needs its uploaded performance reference first")
    ids = body.get("shot_ids") or []
    if not isinstance(ids, list) or any(not isinstance(x, str) for x in ids) or set(ids) - {sh["id"] for sh in e["shots"]}:
        raise HTTPException(400, "Choose existing episode shots")
    if not e["shots"] or any(not sh.get("reference") for sh in e["shots"]):
        raise HTTPException(400, "Plan the reference shot windows before rendering")
    recover_prompt = body.get("recover_prompt") or ""
    recover_shot = body.get("recover_shot") or ""
    if recover_prompt and (not isinstance(recover_prompt, str) or not re.fullmatch(r"[a-f0-9-]{36}", recover_prompt) or recover_shot not in {sh["id"] for sh in e["shots"]}):
        raise HTTPException(400, "Choose an existing frame render to recover")
    with jobs.QUEUE.cv:
        for job in jobs.QUEUE.jobs.values():
            if job.kind == "reference_render" and job.status in ("queued", "running") and job.params.get("sid") == sid and job.params.get("eid") == eid:
                return job.public()
        return _submit("reference_render", f"Reference film · {e['title']}", jobs.job_reference_rebuild,
                       sid=sid, eid=eid, shot_ids=ids, recover_prompt=recover_prompt, recover_shot=recover_shot)


# ── Beat film: plan beats -> checked keyframes -> video between keyframes -> cut (studio/beatfilm.py) ──

def _film_episode(sid, eid):
    ep = store.get_episode(sid, eid) or _404("episode")
    return ep


def _film_busy(sid, eid):
    for j in jobs.QUEUE.list():
        if j.get("kind") == "film" and j.get("status") in ("queued", "running") \
                and (j.get("params") or {}).get("sid") == sid and (j.get("params") or {}).get("eid") == eid:
            raise HTTPException(409, "This film is already being worked on; wait for that job or cancel it")


def _film_ids(body, key="beat_ids"):
    ids = body.get(key) or []
    if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
        raise HTTPException(400, f"{key} must be a list of ids")
    return ids


@app.post("/api/s/{sid}/e/{eid}/film/{step}")
def film_step(sid: str, eid: str, step: str, body: dict = Body(default={})):
    """Queue one stage of the beat film: plan, plates, keyframes, clips, cut, or make (all of them)."""
    return _film_start(sid, eid, step, body)


@app.get("/api/s/{sid}/e/{eid}/film/cut")
def get_film_cut(sid: str, eid: str):
    episode = _film_episode(sid, eid)
    return film_cut.view(episode, settings_mod.for_episode(_s(), episode))


@app.put("/api/s/{sid}/e/{eid}/film/cut")
def save_film_cut(sid: str, eid: str, body: dict = Body(...)):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    def apply(ep):
        try:
            saved = film_cut.validate(ep, body, settings_mod.for_episode(_s(), ep))
        except (ValueError, TypeError, media.MediaError) as exc:
            raise HTTPException(400, str(exc)) from exc
        f = beatfilm.normalize(ep.get("film"))
        f["cut"] = saved
        f["music"] = {**(f.get("music") or {}), "tags": saved["music"]["tags"]}
        ep["film"] = f
    store.update_episode(sid, eid, apply)
    return get_film_cut(sid, eid)


@app.post("/api/s/{sid}/e/{eid}/film/cut/replace-take")
def film_replace_take(sid: str, eid: str, body: dict = Body(...)):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    def apply(ep):
        try:
            ep["film"]["cut"] = film_cut.replace_take(ep, body.get("beat"), body.get("revision"),
                                                       settings_mod.for_episode(_s(), ep))
        except (ValueError, TypeError, media.MediaError) as exc:
            raise HTTPException(400, str(exc)) from exc
    store.update_episode(sid, eid, apply)
    return get_film_cut(sid, eid)


@app.get("/api/s/{sid}/e/{eid}/film/cut/waveform")
def film_cut_waveform(sid: str, eid: str, file: str):
    ep = _film_episode(sid, eid)
    cfg = settings_mod.for_episode(_s(), ep)
    view = film_cut.view(ep, cfg)
    if file not in view["music_files"] and file not in {line.get("audio") for line in view["cut"]["dialogue"]}:
        raise HTTPException(404, "Choose audio from this film")
    try:
        path = store.abs_media(file)
        info = media.probe(cfg["ffprobe"], path)
        return {"duration": info["duration"], "peaks": media.audio_peaks(cfg["ffmpeg"], path)}
    except (ValueError, OSError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/film/word-sync/review")
def film_review_word_sync(sid: str, eid: str, body: dict = Body(...)):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    def apply(ep):
        try:
            film_word_sync.review(ep.get("film") or {}, body.get("file"), body.get("review"))
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    store.update_episode(sid, eid, apply)
    return {"review": body["review"]}


@app.post("/api/s/{sid}/e/{eid}/film/music/upload")
async def upload_film_music(sid: str, eid: str, file: UploadFile = File(...)):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    path = await _save_upload(file, os.path.join(store.ep_dir(sid, eid), "film", "music"))
    try:
        info = media.probe(_s()["ffprobe"], path)
        if not info["has_audio"] or not math.isfinite(info["duration"]) or info["duration"] <= 0:
            raise ValueError("Upload a playable audio file")
    except (ValueError, media.MediaError) as exc:
        os.unlink(path)
        raise HTTPException(400, "Upload a playable audio file") from exc
    rel = store.rel(path)
    def apply(ep):
        f = beatfilm.normalize(ep.get("film"))
        library = f.setdefault("music_library", [])
        if rel not in library:
            library.append(rel)
        music = film_cut.current(f)
        music["music"]["file"] = rel
        f["cut"] = music
        f["music"] = {**(f.get("music") or {}), "file": rel}
        ep["film"] = f
    store.update_episode(sid, eid, apply)
    return {"file": rel, "duration": info["duration"],
            "cut": film_cut.view(store.get_episode(sid, eid), settings_mod.for_episode(_s(), _film_episode(sid, eid)))["cut"]}


def _film_start(sid: str, eid: str, step: str, body: dict, chain: bool = False):
    """Queue a film job. chain=True queues it behind whatever film job is queued (the Director's follow-ups)."""
    ep = _film_episode(sid, eid)
    steps = {"plan": (beatfilm.job_plan, "Plan beats"), "make": (beatfilm.job_make, "Make film"),
             "plates": (beatfilm.job_plates, "Draw sets"), "plates3d": (locations3d.render_plates, "Render camera plates"),
             "keyframes": (beatfilm.job_keyframes, "Draw keyframes"),
             "clips": (beatfilm.job_clips, "Make video"), "cut": (film_cut.job_render, "Render Film cut"),
             "animatic": (beatfilm.job_animatic, "Make stills animatic"),
             "word-sync": (film_word_sync.render, "Word-range lip-sync"),
             "sing-take": (film_word_sync.render_song_take, "Generate local singing take"),
             "manual-video": (film_manual.job_video, "Generate take"),
             "manual-image": (film_manual.job_asset_image, "Generate Film picture"),
             "music": (film_cut.job_music, "Generate film score")}
    if step not in steps:
        _404("film step")
    if not chain:
        _film_busy(sid, eid)
    fn, title = steps[step]
    params = {"sid": sid, "eid": eid}
    if step in {"manual-video", "manual-image"}:
        try:
            if step == "manual-video":
                params["beat_id"] = str(body.get("beat") or "")
                params["request"] = film_manual.video_request(settings_mod.for_episode(_s(), ep), ep, store.bible(sid),
                                                              params["beat_id"], str(body.get("model") or ""),
                                                              str(body.get("audio_source") or ""), body.get("audio_start"))
                lines = film_manual.video_lines(params["request"], params["beat_id"])
            else:
                asset, lines = _film_manual_asset(sid, eid, body)
                params.update(asset)
            if lines:
                params["openart_approval"] = openart.consume_quote(
                    str(body.get("quote_id") or ""), sid, eid, lines, 1)
        except (ValueError, TypeError, media.MediaError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
            raise HTTPException(400, str(exc)) from exc
    if step == "sing-take":
        params["beat_id"] = str(body.get("beat") or "")
        try:
            film_word_sync.song_take_plan(ep, params["beat_id"], settings_mod.for_episode(_s(), ep))
        except (ValueError, media.MediaError) as exc:
            raise HTTPException(400, str(exc)) from exc
    if step == "word-sync":
        params.update(ranges=body.get("ranges"), speaker=str(body.get("speaker") or ""))
        try:
            film_word_sync.plan(ep, params["ranges"], params["speaker"])
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
    if step in ("plan", "make"):
        brief = str(body.get("brief") or "").strip()
        if step == "plan" and not brief and not (ep.get("film") or {}).get("brief"):
            raise HTTPException(400, "Write what happens in the film first")
        params["brief"] = brief
    elif step in ("keyframes", "clips"):
        params.update(beat_ids=_film_ids(body), force=bool(body.get("force")))
        film_state = beatfilm.normalize((ep.get("film") or {}))
        if step == "keyframes":
            requested = set(params["beat_ids"])
            selected_beats = [b for scene in film_state.get("scenes", []) for b in scene.get("beats", [])
                              if not requested or b.get("id") in requested]
            paid_beats = [b.get("id") for b in selected_beats
                          if str(b.get("image_model") or "").startswith((openart_images.CLI_PREFIX, openart_images.MCP_PREFIX))]
            unquotable_beats = [b.get("id") for b in selected_beats
                                if _film_image_billing_problem(str(b.get("image_model") or ""))]
            if paid_beats and not body.get("source"):
                raise HTTPException(409, "These beats use OpenArt credits. Redraw one beat at a time to see its exact credit quote and approve it.")
            if unquotable_beats and not body.get("source"):
                raise HTTPException(409, "These API models may bill your provider account, but no pre-generation price quote is available. They are blocked to prevent an unapproved charge.")
        if step == "keyframes" and body.get("source"):
            source = str(body["source"])
            if not beatfilm.valid_image_model(source):
                raise HTTPException(400, "That image model is not connected or available.")
            if problem := _film_image_billing_problem(source):
                raise HTTPException(409, problem)
            if len(params["beat_ids"]) != 1 or not any(
                    b["id"] == params["beat_ids"][0] for _, _, b in beatfilm.beats(film_state)):
                raise HTTPException(400, "Choose one existing beat for a model-specific redraw.")
            params.update(source=source, exact=True)
            parsed = openart_images.parse_source(source)
            if parsed:
                if len(params["beat_ids"]) != 1:
                    raise HTTPException(400, "OpenArt redraws one beat at a time.")
                lines, count = _openart_film_lines(sid, eid, body)
                quote_id = str(body.get("quote_id") or "")
                if not quote_id:
                    raise HTTPException(400, "OpenArt credit approval is required before drawing this beat.")
                if int(body.get("candidates") or 0) != count:
                    raise HTTPException(400, "The OpenArt quote changed; request approval again.")
                try:
                    params["openart_approval"] = openart.consume_quote(quote_id, sid, eid, lines, count)
                except (ValueError, openart.OpenArtError) as exc:
                    raise HTTPException(400, str(exc)) from exc
    elif step in ("plates", "plates3d"):
        params["scene_id"] = str(body.get("scene_id") or "") or None
        if step == "plates3d":
            params["beat_ids"] = _film_ids(body)
    if step in ("clips", "make"):
        if step == "make" and str(body.get("brief") or "").strip() and \
                str(body.get("brief") or "").strip() != str(((ep.get("film") or {}).get("brief") or "")).strip():
            old_film = beatfilm.normalize(ep.get("film") or {})
            has_vivix = ((store.bible(sid).get("style") or {}).get("film_video") == "vivix" or
                         any(b.get("engine") == "vivix" for scene in old_film.get("scenes", [])
                             for b in scene.get("beats", [])))
            if has_vivix:
                raise HTTPException(409, "Re-plan beats before a Vivix render; the new plan must be quoted first.")
        paid_clips = _film_vivix_clips(sid, ep, body, step)
        if step == "make" and not (ep.get("film") or {}).get("scenes") and \
                ((store.bible(sid).get("style") or {}).get("film_video") == "vivix"):
            raise HTTPException(409, "Plan the beats first so Film can show the exact Vivix credit total before you approve a render.")
        if paid_clips and not body.get("credit_approved"):
            raise HTTPException(409, "Get and approve the current Vivix credit quote before starting this Film job.")
        if paid_clips:
            quote_id = str(body.get("credit_quote_id") or "")
            with _FILM_CREDIT_QUOTES_LOCK:
                quote = _FILM_CREDIT_QUOTES.pop(quote_id, None)
            if not quote or quote.get("expires_at", 0) < time.time() or \
                    (quote.get("sid"), quote.get("eid"), quote.get("step"), quote.get("clips")) != \
                    (sid, eid, step, paid_clips):
                raise HTTPException(409, "The Vivix credit quote expired or changed. Request a fresh quote and approve it.")
            aspect = (store.bible(sid).get("style") or {}).get("aspect") or "9:16"
            ratio = "16:9" if beatfilm.sizes(aspect)["image"][0] > beatfilm.sizes(aspect)["image"][1] else "9:16"
            from . import film_video
            current_price = int(film_video.vivix_quote(ratio))
            if quote.get("credits_per_clip") != current_price or quote.get("total_credits") != paid_clips * 2 * current_price:
                raise HTTPException(409, "Vivix pricing changed after approval. Request a fresh quote and approve the new total.")
    if step in {"make", "plates", "keyframes"} and not body.get("source"):
        default_image = (store.get_style(sid).get("film_images") or "")
        if (step == "make" or step == "plates" or any(not b.get("image_model") for b in selected_beats)) and (
                openart_images.is_source(default_image) or _film_image_billing_problem(default_image)):
            raise HTTPException(409, "The project image model requires individual approval. Use Generate in the card editor to see the price.")
    if step == "make":
        all_beats = [b for scene in beatfilm.normalize((ep.get("film") or {})).get("scenes", [])
                     for b in scene.get("beats", [])]
        paid_beats = [b.get("id") for b in all_beats
                      if str(b.get("image_model") or "").startswith((openart_images.CLI_PREFIX, openart_images.MCP_PREFIX))]
        if paid_beats:
            raise HTTPException(409, "This film has beats assigned to OpenArt credits. Redraw each one individually so you can approve its exact quote before it starts.")
        if any(_film_image_billing_problem(str(b.get("image_model") or "")) for b in all_beats):
            raise HTTPException(409, "This film has an API image model without pre-generation pricing. It is blocked to prevent an unapproved provider charge.")
    if step not in ("plan", "make") and not (ep.get("film") or {}).get("scenes"):
        raise HTTPException(400, "Plan the beats first")
    approval = params.get("openart_approval")
    try:
        out = _submit("film", f"{title} {eid}", fn, **params)
    except Exception:
        if approval:
            openart.release_quote(approval)
        raise
    job = jobs.QUEUE.jobs.get(out.get("id")) if isinstance(out, dict) else None
    if job is not None:
        job.on_finish = lambda j: _film_job_ended(sid, eid, j)

    def running(e):
        e.setdefault("film", {})["running"] = {"job": out.get("id"), "step": step,
                                               "params": {k: v for k, v in params.items() if k not in ("sid", "eid")}}
    store.update_episode(sid, eid, running)
    return out


def _openart_film_lines(sid: str, eid: str, body: dict) -> tuple[list[dict], int]:
    """The quote for one explicit Film beat redraw. One OpenArt generation, no automatic retries."""
    source = str(body.get("source") or "")
    parsed = openart_images.parse_source(source)
    if not parsed:
        return [], 0
    engine, model = openart_images.validate_source(source)
    ids = _film_ids(body)
    if len(ids) != 1:
        raise ValueError("OpenArt redraws one beat at a time.")
    film = beatfilm.normalize(_film_episode(sid, eid).get("film"))
    sc, index, beat = beatfilm.find_beat(film, ids[0])
    cx = beatfilm._Ctx(jobs.Job("film", "Image quote", None, {}), sid, eid)
    refs = [path for path in beatfilm._beat_inputs(cx, sc, index) if os.path.isfile(path)]
    selected = beat["keyframe"].get("selected")
    if not refs and selected and os.path.isfile(store.abs_media(selected)):
        refs.append(store.abs_media(selected))
    if beat.get("custom_pose_map"):
        refs.append(store.abs_media(beat["custom_pose_map"]))
    if refs:
        openart_images.resolve_refs(refs)
    auto_pose = beat.get("present") and beatfilm.cfg(cx.s).get("staging", True)
    mode = "image2image" if refs or auto_pose else "text2image"
    bible = store.bible(sid)
    aspect = (bible.get("style") or {}).get("aspect") or "9:16"
    quote = openart_images.quote(engine, model, mode, aspect, {})
    return ([{"engine": engine, "shot_id": beat["id"], "model": model, "mode": mode,
              "credits_per_generation": int(quote["credits_per_generation"])}], 1)


def _film_vivix_clips(sid: str, ep: dict, body: dict, step: str) -> int:
    """Count planned Vivix clips so all Film paths (including Director calls) require explicit approval."""
    film = beatfilm.normalize(ep.get("film") or {})
    requested = set(_film_ids(body)) if step == "clips" else None
    count = 0
    default = (store.bible(sid).get("style") or {}).get("film_video") or "ltx"
    changed = step == "make" and bool(str(body.get("brief") or "").strip()) and (
        str(body["brief"]).strip() != str(film.get("brief") or "").strip())
    for scene in film["scenes"]:
        by_id = {beat["id"]: beat for beat in scene["beats"]}
        for item in beatfilm.clip_plan(scene):
            beat = by_id[item["beat"]]
            clip = beat.get("clip") or {}
            if (requested is not None and beat["id"] not in requested) or clip.get("locked"):
                continue
            engine = beat.get("engine") or default
            if engine != "vivix":
                continue
            expected = beatfilm._clip_key(beat, by_id.get(item["to"]), engine)
            previous = clip.get("from") or []
            current = clip.get("file") and (previous == expected or
                       (previous == expected[:2] and (clip.get("engine") or default) == engine))
            if body.get("force") or changed or not current:
                count += 1
    return count


def _vivix_clip_quote(sid: str, ep: dict, body: dict, step: str) -> dict:
    count = _film_vivix_clips(sid, ep, body, step)
    aspect = (store.bible(sid).get("style") or {}).get("aspect") or "9:16"
    ratio = "16:9" if beatfilm.sizes(aspect)["image"][0] > beatfilm.sizes(aspect)["image"][1] else "9:16"
    from . import film_video
    price = int(film_video.vivix_quote(ratio)) if count else 0
    attempts = 2  # make_clips can submit once more after a failed technical check
    maximum = count * attempts * price
    return {"required": maximum > 0, "clips": count, "credits_per_clip": price,
            "max_attempts_per_clip": attempts, "total_credits": maximum}


@app.post("/api/s/{sid}/e/{eid}/film/credit-quote")
def film_credit_quote(sid: str, eid: str, body: dict = Body(default={} )):
    ep = _film_episode(sid, eid)
    step = str(body.get("step") or "clips")
    if step not in ("clips", "make"):
        raise HTTPException(400, "Quote Film clips or Make film.")
    try:
        quote = _vivix_clip_quote(sid, ep, body, step)
        if quote["required"]:
            quote_id = uuid.uuid4().hex
            with _FILM_CREDIT_QUOTES_LOCK:
                now = time.time()
                for key in [key for key, value in _FILM_CREDIT_QUOTES.items() if value.get("expires_at", 0) < now]:
                    _FILM_CREDIT_QUOTES.pop(key, None)
                _FILM_CREDIT_QUOTES[quote_id] = {"sid": sid, "eid": eid, "step": step,
                                                  "clips": quote["clips"], "credits_per_clip": quote["credits_per_clip"],
                                                  "total_credits": quote["total_credits"], "expires_at": now + 300}
            quote["quote_id"] = quote_id
        return quote
    except Exception as exc:
        raise HTTPException(400, f"Could not get the Vivix credit estimate: {exc}") from exc


@app.post("/api/s/{sid}/e/{eid}/film/keyframes/quote")
def film_keyframes_quote(sid: str, eid: str, body: dict = Body(default={})):
    _film_episode(sid, eid)
    source = str(body.get("source") or "")
    try:
        if not beatfilm.valid_image_model(source):
            raise ValueError("That image model is not connected or available.")
        if problem := _film_image_billing_problem(source):
            raise ValueError(problem)
        lines, count = _openart_film_lines(sid, eid, body)
        if not lines:
            return {"required": False}
        quote = openart.create_quote(sid, eid, lines, count,
                                     _s().get("openart_budget") or settings_mod.DEFAULTS["openart_budget"])
        return {**quote, "required": True, "count": count, "total_images": len(lines) * count}
    except (KeyError, ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _film_manual_asset(sid, eid, body):
    source = str(body.get("source") or "")
    scene_id = str(body.get("scene") or "")
    cid = str(body.get("character") or "")
    _guard_asset_image_model("img:" + source if source.startswith("agnes:") else
                             "zimage" if source == "local" else source)
    job = jobs.Job("film", "Image quote", None, {})
    cx = beatfilm._Ctx(job, sid, eid)
    _, _, refs, operation = film_manual.asset_inputs(cx, scene_id, cid, source)
    lines = _asset_image_lines(source, [(operation, "image2image" if refs else "text2image")],
                               cx.style.get("aspect") or "9:16") if openart_images.is_source(source) else []
    return {"scene_id": scene_id, "cid": cid, "source": source}, lines


@app.post("/api/s/{sid}/e/{eid}/film/{kind}/quote")
def film_manual_quote(sid: str, eid: str, kind: str, body: dict = Body(default={})):
    ep = _film_episode(sid, eid)
    try:
        if kind == "manual-image":
            _, lines = _film_manual_asset(sid, eid, body)
        elif kind == "manual-video":
            beat = str(body.get("beat") or "")
            request = film_manual.video_request(settings_mod.for_episode(_s(), ep), ep, store.bible(sid),
                                                beat, str(body.get("model") or ""), str(body.get("audio_source") or ""),
                                                body.get("audio_start"))
            lines = film_manual.video_lines(request, beat)
        else:
            _404("Film quote")
        if not lines:
            return {"required": False}
        budget = _s().get("openart_budget") or settings_mod.DEFAULTS["openart_budget"]
        return {**openart.create_quote(sid, eid, lines, 1, budget), "required": True, "count": 1, "total_images": 1}
    except (ValueError, TypeError, media.MediaError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/film/beat/{beat_id}/motion")
async def film_motion_upload(sid: str, eid: str, beat_id: str, file: UploadFile = File(...)):
    ep = _film_episode(sid, eid)
    _film_busy(sid, eid)
    try:
        beatfilm.find_beat(beatfilm.normalize(ep.get("film")), beat_id)
    except KeyError:
        _404("beat")
    suffix = os.path.splitext(file.filename or "")[1]
    path = await _save_upload(file, os.path.join(store.ep_dir(sid, eid), "film", "motion"),
                              f"motion_{time.time_ns()}{suffix}")
    try:
        if not media.probe(_s()["ffprobe"], path)["width"]:
            raise ValueError("Upload a playable motion video.")
        _film_busy(sid, eid)
        def save(episode):
            film = beatfilm.normalize(episode.get("film"))
            _, _, beat = beatfilm.find_beat(film, beat_id)
            beat["motion_ref"] = store.rel(path)
            episode["film"] = film
        store.update_episode(sid, eid, save)
    except (ValueError, media.MediaError, HTTPException, KeyError) as exc:
        os.unlink(path)
        if isinstance(exc, HTTPException):
            raise
        raise HTTPException(400, "Upload a playable motion video.") from exc
    return {"file": store.rel(path)}


def _film_jobs(sid, eid, states=("queued", "running")):
    return [j for j in jobs.QUEUE.list() if j.get("kind") == "film" and j.get("status") in states
            and (j.get("params") or {}).get("sid") == sid and (j.get("params") or {}).get("eid") == eid]


def _film_take_over(sid: str, eid: str, action_ids: list[str]) -> bool:
    """The Director wants to change the film while a film job works on it: hold the changes, stop the job, and apply
    them once it has stopped (_film_job_ended), then carry on. Returns True when the changes were held."""
    if not action_ids or not _film_jobs(sid, eid):
        return False

    def hold(ep):
        f = ep.setdefault("film", {})
        f["director_queue"] = list(dict.fromkeys((f.get("director_queue") or []) + action_ids))
        for m in (ep.get("director") or {}).get("messages") or []:
            for a in m.get("actions") or []:
                if a.get("id") in action_ids:
                    a["status"] = "waiting"
    store.update_episode(sid, eid, hold)
    for j in _film_jobs(sid, eid):
        jobs.QUEUE.cancel(j["id"])
    if not _film_jobs(sid, eid, ("running",)):     # only queued jobs: they were dropped at once, nothing will finish
        _film_job_ended(sid, eid, None)
    return True


def _film_job_ended(sid: str, eid: str, job) -> None:
    """A film job ended. If the Director held changes back for it, apply them now, start the jobs they ask for, and
    otherwise pick the stopped production up again."""
    ep = store.get_episode(sid, eid) or {}
    film = ep.get("film") or {}
    queue = film.get("director_queue") or []
    running = film.get("running") or {}
    if job is not None and running.get("job") not in (None, job.id):
        return                                      # a newer film job is already under way

    def clear(e):
        f = e.setdefault("film", {})
        f.pop("director_queue", None)
        if job is None or (f.get("running") or {}).get("job") == job.id:
            f.pop("running", None)
    store.update_episode(sid, eid, clear)
    if not queue:
        if job is not None and getattr(job, "status", "") == "error":
            # Stopped on a failure: the Director explains and asks how to proceed, with clickable suggestions.
            threading.Thread(target=lambda: director.suggest_after_failure(_s(), sid, eid, job.error or ""),
                             daemon=True).start()
        return
    chain = lambda step, **params: (_film_stop(sid, eid) if step == "stop"
                                    else _film_start(sid, eid, step, params, chain=True))

    def replan(scene_id):
        return _submit("replan", f"Re-plan {scene_id} (Director)", jobs.job_replan_scene, sid=sid, eid=eid,
                       scene_id=scene_id)
    done, problems, started, stop = [], [], False, False
    by_id = {a.get("id"): a for m in (ep.get("director") or {}).get("messages") or [] for a in m.get("actions") or []}
    ordered = sorted(queue, key=lambda i: (by_id.get(i) or {}).get("type") in film_director.JOB_ACTIONS)
    for aid in ordered:
        a = by_id.get(aid) or {}

        def reopen(e, aid=aid):
            for m in (e.get("director") or {}).get("messages") or []:
                for x in m.get("actions") or []:
                    if x.get("id") == aid and x.get("status") == "waiting":
                        x["status"] = "proposed"
        store.update_episode(sid, eid, reopen)
        try:
            director.apply(sid, eid, aid, submit_replan=replan, submit_film=chain)
            done.append(a.get("summary") or a.get("type"))
            started = started or (a.get("type") in film_director.JOB_ACTIONS and a.get("type") != "stop_film")
            stop = stop or a.get("type") == "stop_film"
            _set_action_status(sid, eid, aid, "applied")
        except (director.Invalid, HTTPException, KeyError) as exc:
            msg = exc.detail if isinstance(exc, HTTPException) else str(exc)
            problems.append(f"{a.get('type')} {a.get('target')}: {msg}")
            _set_action_status(sid, eid, aid, "failed", str(msg))
    resumed = ""
    if not started and not stop and running.get("step"):
        step = "plan" if running["step"] == "plan" else "make"
        try:
            _film_start(sid, eid, step, running.get("params") if step == "plan" else {}, chain=True)
            resumed = f" Then I picked production up again ({'planning' if step == 'plan' else 'Make film'})."
        except HTTPException as exc:
            resumed = f" I could not restart production: {exc.detail}"
    text = ("I stopped the running job and applied " + (f"{len(done)} change(s)" if done else "nothing")
            + "." + (" Not done: " + "; ".join(problems)[:500] if problems else "")
            + (" My jobs are queued." if started else "") + resumed)
    turn = {"role": "assistant", "content": text, "actions": [], "choices": [], "at": time.time()}

    def say(e):
        d = e.setdefault("director", {"messages": []})
        d["messages"] = ((d.get("messages") or []) + [turn])[-60:]
    store.update_episode(sid, eid, say)


def _film_stop(sid, eid):
    stopped = [j["id"] for j in _film_jobs(sid, eid)]
    for jid in stopped:
        jobs.QUEUE.cancel(jid)
    return {"stopped": stopped}


def _set_action_status(sid, eid, aid, status, error=""):
    def put(e):
        for m in (e.get("director") or {}).get("messages") or []:
            for a in m.get("actions") or []:
                if a.get("id") == aid:
                    a["status"] = status
                    if error:
                        a["error"] = error[:300]
    store.update_episode(sid, eid, put)


FILM_BEAT_FIELDS = {"text": str, "frame_prompt": str, "motion": str, "framing": str, "duration": (int, float),
                    "cut": bool, "present": list, "new_in_frame": list, "checks": list, "dialogue": list,
                    "facts": list, "start_from": str, "end_reference": str, "engine": str, "image_model": str}
FILM_SCENE_FIELDS = {"title": str, "location": str, "blocking": str, "cast": list, "positions": list}


@app.post("/api/s/{sid}/e/{eid}/convert_film")
def convert_episode_to_film(sid: str, eid: str):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    try:
        return migrate_film.migrate(sid, eid)
    except migrate_film.MigrationError as exc:
        raise HTTPException(409, str(exc)) from exc


@app.get("/api/locations3d")
def locations3d_library():
    return {"locations": locations3d.list_locations(), "moves": list(locations3d.PRESETS)}


@app.get("/api/locations3d/{location_id}/versions")
def locations3d_versions(location_id: str):
    try:
        return {"versions": locations3d.location_versions(location_id)}
    except FileNotFoundError as exc:
        raise HTTPException(404, "Location not found") from exc
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _camera3d_options(sid):
    style = store.get_style(sid)
    width, height = locations3d.video_size(style)
    return {"engine": style.get("film_video") or beatfilm.DEFAULT_FILM_VIDEO,
            "image": {"width": width, "height": height}}


@app.post("/api/s/{sid}/e/{eid}/film/scene/{scene_id}/location3d")
def film_scene_location3d(sid: str, eid: str, scene_id: str, body: dict = Body(default={})):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    def apply(ep):
        film = beatfilm.normalize(ep.get("film"))
        sc = next((row for row in film["scenes"] if row["id"] == scene_id), None)
        if sc is None:
            raise ValueError("Choose an existing scene")
        locations3d.bind_scene(sc, body.get("location_id"), body.get("version"),
                               light=body.get("light"), marks=body.get("marks"), prop_state=body.get('prop_state'))
        ep["film"] = film
    try:
        store.update_episode(sid, eid, apply)
        if body.get("location_id"):
            saved_scene = next(sc for sc in store.get_episode(sid, eid)["film"]["scenes"] if sc["id"] == scene_id)
            locations3d.link_bible_location(sid, saved_scene["set3d"])
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"film": store.get_episode(sid, eid)["film"]}


@app.post("/api/s/{sid}/e/{eid}/film/beat/{beat_id}/camera3d")
def film_beat_camera3d(sid: str, eid: str, beat_id: str, body: dict = Body(default={})):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    options = _camera3d_options(sid)
    def apply(ep):
        film = beatfilm.normalize(ep.get("film"))
        sc, _, b = beatfilm.find_beat(film, beat_id)
        locations3d.set_beat_camera(sc, b, body.get("camera"), **{**options, "engine": b.get("engine") or options["engine"]})
        ep["film"] = film
    try:
        store.update_episode(sid, eid, apply)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"film": store.get_episode(sid, eid)["film"]}


@app.get("/api/s/{sid}/e/{eid}/film/beat/{beat_id}/camera3d")
def film_camera3d_preview(sid: str, eid: str, beat_id: str):
    ep = _film_episode(sid, eid)
    try:
        sc, _, beat = beatfilm.find_beat(beatfilm.normalize(ep.get("film")), beat_id)
        options = _camera3d_options(sid)
        shot, signature = locations3d.solve_camera(sc, beat, **{**options, "engine": beat.get("engine") or options["engine"]})
        return {"shot": shot, "signature": signature, "plates": beat.get("plate3d")}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/film/3d/render")
def film_render_locations3d(sid: str, eid: str, body: dict = Body(default={})):
    ep = _film_episode(sid, eid)
    _film_busy(sid, eid)
    scene_id = body.get("scene_id")
    scenes = [sc for sc in beatfilm.normalize(ep.get("film"))["scenes"]
              if sc.get("set3d") and (not scene_id or sc["id"] == scene_id)]
    if not scenes:
        raise HTTPException(400, "Choose a 3D location for this scene first")
    requested = _film_ids(body)
    if set(requested) - {b["id"] for sc in scenes for b in sc["beats"]}:
        raise HTTPException(400, "Choose existing beats from these 3D scenes")
    return _film_start(sid, eid, "plates3d", {"scene_id": scene_id, "beat_ids": requested})


@app.post("/api/s/{sid}/e/{eid}/film_edit")
def film_edit(sid: str, eid: str, body: dict = Body(default={})):
    """Edit the brief, a scene or a beat, or pick a keyframe / set picture by hand.
    {brief} | {scene: id, set: {...}} | {beat: id, set: {...}} | {beat: id, select: file} |
    {beat: id, use: source-beat-or-library-photo} |
    {scene: id, plate: file} | {beat: id, approve: bool}"""
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    chars = set(store.bible(sid)["characters"])
    result = {}

    def apply(ep):
        film = beatfilm.normalize(ep.get("film"))
        if "brief" in body:
            film["brief"] = str(body["brief"])[:6000]
        if "director_control" in body:
            film["director_control"] = bool(body["director_control"])
        if body.get("beat"):
            try:
                sc, _, b = beatfilm.find_beat(film, body["beat"])
            except KeyError:
                raise HTTPException(404, "beat not found") from None
            prior_engine = b.get("engine")
            for k, v in (body.get("set") or {}).items():
                if k not in FILM_BEAT_FIELDS or not isinstance(v, FILM_BEAT_FIELDS[k]) or isinstance(v, bool) != (k == "cut"):
                    raise HTTPException(400, f"cannot set {k}")
                if k in ("present", "new_in_frame") and not set(v) <= chars:
                    raise HTTPException(400, f"unknown character in {k}")
                if k == "start_from" and v not in ("previous", "set"):
                    raise HTTPException(400, "start_from is previous or set")
                if k == "end_reference" and v not in {"", "hold", *(x["id"] for x in sc["beats"] if x is not b)}:
                    raise HTTPException(400, "Choose another beat in this scene for the end picture")
                if k == "framing" and v not in beatfilm.FRAMINGS:
                    raise HTTPException(400, "unknown framing")
                if k == "image_model" and not beatfilm.valid_image_model(v):
                    raise HTTPException(400, "that image model is not connected or available")
                if k == "facts":
                    v = [{"who": str(f.get("who", "")), "looks_at": str(f.get("looks_at", "")),
                          "feeling": str(f.get("feeling", ""))[:60], "where": str(f.get("where", ""))[:200],
                          "facing": str(f.get("facing", "")) if f.get("facing") in ("camera", "away", "left", "right") else "",
                          **({"pose": str(f["pose"])} if f.get("pose") in staging.POSE_TYPES else {})}
                         for f in v if isinstance(f, dict)]
                    if not {f["who"] for f in v} <= chars or not {f["looks_at"] for f in v} <= chars | {"", "camera"}:
                        raise HTTPException(400, "facts name an unknown character")
                if k == "checks":
                    v = [{"q": str(c.get("q", ""))[:300], "expect": bool(c.get("expect", True))}
                         for c in v if isinstance(c, dict) and str(c.get("q", "")).strip()]
                if k == "dialogue":
                    try:
                        v = film_director.dialogue_lines(v, chars, b.get("dialogue") or [])
                    except film_director.Invalid as exc:
                        raise HTTPException(400, str(exc)) from exc
                b[k] = v
            if "select" in body:
                files = {c["file"] for c in [*(b["keyframe"].get("candidates") or []),
                                               *(b["keyframe"].get("earlier") or [])]}
                if body["select"] not in files:
                    raise HTTPException(400, "not one of this beat's pictures")
                b["keyframe"]["selected"] = body["select"]
                candidate = next((c for c in [*(b["keyframe"].get("candidates") or []),
                                              *(b["keyframe"].get("earlier") or [])]
                                  if c["file"] == body["select"]), {})
                b["keyframe"]["manual"] = body["select"] if candidate.get("manual") else None
                b["keyframe"]["approved"] = True
                b["keyframe"]["status"] = "approved"
            if "use" in body:
                try:
                    path, source = film_director._picture_source(sid, film, str(body["use"]))
                except film_director.Invalid as exc:
                    raise HTTPException(400, str(exc)) from exc
                kf = b["keyframe"]
                pictures = [*(kf.get("candidates") or []), *(kf.get("earlier") or [])]
                if not any(c.get("file") == path for c in pictures):
                    kf.setdefault("candidates", []).append({**source, "file": path})
                kf["selected"], kf["manual"], kf["approved"], kf["status"] = path, path if source.get("manual") else None, True, "approved"
            if "engine" in (body.get("set") or {}):
                engine = (body["set"].get("engine") or "").strip()
                if engine and engine != prior_engine:
                    try:
                        film_manual.validate_video(engine)
                    except (ValueError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
                        raise HTTPException(400, str(exc)) from exc
                b["engine"] = engine
            if "approve" in body:
                if body["approve"] and not b["keyframe"].get("selected"):
                    raise HTTPException(400, "this beat has no picture to approve")
                b["keyframe"]["approved"] = bool(body["approve"])
                b["keyframe"]["status"] = "approved" if body["approve"] else "failing"
            try:
                if "pick_clip" in body:
                    beatfilm.pick_clip(b, body["pick_clip"])
                if "take_lock" in body or "take_trim" in body:
                    beatfilm.edit_take(b, lock=body.get("take_lock"), trim=body.get("take_trim"))
                if "trim_clip" in body:
                    clip = b.get("clip") or {}
                    if clip.get("locked"):
                        raise ValueError("Unlock the take before trimming it")
                    raw = body["trim_clip"]
                    if raw in (None, ""):
                        clip["trim_manual"] = None
                        for item in clip.get("history") or []:
                            if item.get("file") == clip.get("file"):
                                item["trim_manual"] = None
                    else:
                        beatfilm.edit_take(b, trim=[clip.get("trim_in_manual", 0), raw])
            except (ValueError, TypeError, KeyError, OSError) as exc:
                raise HTTPException(400, str(exc)) from exc
        elif body.get("scene"):
            sc = next((x for x in film["scenes"] if x["id"] == body["scene"]), None) or _404("scene")
            for k, v in (body.get("set") or {}).items():
                if k not in FILM_SCENE_FIELDS or not isinstance(v, FILM_SCENE_FIELDS[k]):
                    raise HTTPException(400, f"cannot set {k}")
                if k == "positions" and any(not isinstance(p, dict) or p.get("id") not in chars or p.get("side") not in ("left", "center", "right") for p in v):
                    raise HTTPException(400, "positions need a known character and left, center or right")
                sc[k] = v
            if "plate" in body:
                if body["plate"] not in {c["file"] for c in [*(sc["plate"].get("candidates") or []), *(sc["plate"].get("earlier") or [])]}:
                    raise HTTPException(400, "not one of this scene's set pictures")
                sc["plate"]["selected"] = body["plate"]
            if "costume" in body:
                item = body["costume"] or {}
                person = next((c for c in sc.get("cast", []) if c.get("id") == item.get("id")), None)
                if not person or not isinstance(item.get("wardrobe"), str):
                    raise HTTPException(400, "choose a character in this scene and enter wardrobe")
                person["wardrobe"] = item["wardrobe"][:400]
                person.pop("costume", None)
                (film.get("costumes") or {}).pop(person["id"], None)
            if "costume_picture" in body:
                item = body["costume_picture"] or {}
                person = next((c for c in sc.get("cast", []) if c.get("id") == item.get("id")), None)
                files = {x.get("file") for x in [*(person or {}).get("costume_earlier", []), *(person or {}).get("costume_candidates", [])]}
                if not person or item.get("file") not in files:
                    raise HTTPException(400, "not one of this character's costume pictures")
                person["costume"] = item["file"]
                film.setdefault("costumes", {})[person["id"]] = {"wardrobe": person.get("wardrobe") or "", "file": item["file"]}
        ep["film"] = beatfilm.normalize(film)
        result["film"] = ep["film"]
    if set(body) - {"director_control"}:
        _film_busy(sid, eid)
    store.update_episode(sid, eid, apply)
    return result


@app.post("/api/s/{sid}/e/{eid}/film/{scene_id}/cast")
def film_cast_library(sid: str, eid: str, scene_id: str, body: dict = Body(...)):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    lid = str(body.get("library_id") or "")
    try:
        entry = character_library.get(lid) or _404("library actor")
        if entry.get("missing") and "appearance" in entry["missing"]:
            _library_fill(lid)
        person = character_library.add_to_project(sid, lid, str(body.get("role") or ""))
    except character_library.LibraryError as exc:
        _library_error(exc)
    def apply(ep):
        film = beatfilm.normalize(ep.get("film"))
        sc = next((x for x in film["scenes"] if x["id"] == scene_id), None) or _404("scene")
        if not any(c.get("id") == person["id"] for c in sc["cast"]):
            sc["cast"].append({"id": person["id"], "wardrobe": "", "costume": None})
        ep["film"] = film
    store.update_episode(sid, eid, apply)
    return {"character": person, "film": store.get_episode(sid, eid).get("film")}


async def _read_film_image(file: UploadFile) -> Image.Image:
    data = await file.read(30 * 1024 * 1024 + 1)
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(413, "Choose a picture smaller than 30 MB")
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > 40_000_000:
                raise HTTPException(413, "Choose a picture smaller than 40 megapixels")
            source.load()
            image = ImageOps.exif_transpose(source).convert("RGB")
    except HTTPException:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(415, "This picture could not be opened. Try a JPEG, PNG or WebP image.") from exc
    return image


@app.get("/api/film/pose-preview/{pose}")
def film_pose_preview(pose: str):
    if pose not in staging.POSE_TYPES:
        raise HTTPException(404, "Unknown pose preset")
    return Response(staging.pose_preview(pose), media_type="image/svg+xml",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.post("/api/s/{sid}/e/{eid}/film/{beat_id}/pose")
async def film_upload_pose(sid: str, eid: str, beat_id: str, file: UploadFile = File(...)):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    image = await _read_film_image(file)
    _film_busy(sid, eid)
    film = beatfilm.normalize(_film_episode(sid, eid).get("film"))
    try:
        beatfilm.find_beat(film, beat_id)
    except KeyError:
        raise HTTPException(404, "Beat not found") from None
    image.thumbnail((2048, 2048))
    folder = os.path.join(store.ep_dir(sid, eid), "film", "poses")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"{uuid.uuid4().hex}.png")
    image.save(dest)
    return _set_film_pose(sid, eid, beat_id, store.rel(dest))


@app.delete("/api/s/{sid}/e/{eid}/film/{beat_id}/pose")
def film_remove_pose(sid: str, eid: str, beat_id: str):
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    return _set_film_pose(sid, eid, beat_id, None)


def _set_film_pose(sid: str, eid: str, beat_id: str, file: str | None):
    def apply(ep):
        film = beatfilm.normalize(ep.get("film"))
        try:
            _, _, beat = beatfilm.find_beat(film, beat_id)
        except KeyError:
            raise HTTPException(404, "Beat not found") from None
        if beat.get("pose_map") == beat.get("custom_pose_map"):
            beat.pop("pose_map", None)
        if file:
            beat["custom_pose_map"] = file
        else:
            beat.pop("custom_pose_map", None)
        ep["film"] = film
    store.update_episode(sid, eid, apply)
    return {"file": file}


@app.post("/api/s/{sid}/e/{eid}/film/{beat_id}/picture")
async def film_upload_picture(sid: str, eid: str, beat_id: str, file: UploadFile = File(...)):
    """Upload a manual beat picture. It is selected for review but never treated as approved automatically."""
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    image = await _read_film_image(file)

    film = beatfilm.normalize(_ep(sid, eid).get("film"))
    try:
        sc, _, beat = beatfilm.find_beat(film, beat_id)
    except KeyError:
        raise HTTPException(404, "beat not found") from None
    folder = os.path.join(store.ep_dir(sid, eid), "film", store.slug(sc["id"]), "manual")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"{store.slug(beat_id)}_{time.time_ns()}.png")
    image.save(dest, format="PNG", optimize=True)
    rel = store.rel(dest)

    def apply(ep):
        f = beatfilm.normalize(ep.get("film"))
        try:
            _, _, b = beatfilm.find_beat(f, beat_id)
        except KeyError:
            raise HTTPException(404, "beat not found") from None
        kf = b["keyframe"]
        kf.setdefault("candidates", []).append({"file": rel, "manual": True, "passed": False, "failed": []})
        kf["selected"], kf["manual"], kf["approved"], kf["status"] = rel, rel, False, "manual"
        ep["film"] = f
    store.update_episode(sid, eid, apply)
    return {"file": rel, "film": store.get_episode(sid, eid).get("film")}


@app.post("/api/s/{sid}/e/{eid}/film/scene/{scene_id}/picture")
async def film_upload_scene_picture(sid: str, eid: str, scene_id: str, kind: str = Form(...), character_id: str = Form(""), file: UploadFile = File(...)):
    """Upload a set or costume picture and make it the selected picture for that scene."""
    _film_episode(sid, eid)
    _film_busy(sid, eid)
    if kind not in ("set", "costume"):
        raise HTTPException(400, "picture kind must be set or costume")
    data = await file.read(30 * 1024 * 1024 + 1)
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(413, "Choose a picture smaller than 30 MB")
    try:
        with Image.open(io.BytesIO(data)) as source:
            if source.width * source.height > 40_000_000:
                raise HTTPException(413, "Choose a picture smaller than 40 megapixels")
            source.load()
            image = ImageOps.exif_transpose(source).convert("RGB")
    except HTTPException:
        raise
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise HTTPException(415, "This picture could not be opened. Try a JPEG, PNG or WebP image.") from exc
    film = beatfilm.normalize(_film_episode(sid, eid).get("film"))
    sc = next((x for x in film["scenes"] if x["id"] == scene_id), None) or _404("scene")
    person = next((c for c in sc.get("cast", []) if c.get("id") == character_id), None) if kind == "costume" else None
    if kind == "costume" and not person:
        raise HTTPException(404, "character is not in this scene")
    folder = os.path.join(store.ep_dir(sid, eid), "film", store.slug(scene_id), "uploads")
    os.makedirs(folder, exist_ok=True)
    dest = os.path.join(folder, f"{kind}_{store.slug(character_id or scene_id)}_{time.time_ns()}.png")
    image.save(dest, format="PNG", optimize=True)
    rel = store.rel(dest)
    def apply(ep):
        current = beatfilm.normalize(ep.get("film"))
        scene = next((x for x in current["scenes"] if x["id"] == scene_id), None) or _404("scene")
        if kind == "set":
            plate = scene.setdefault("plate", {"candidates": [], "earlier": [], "selected": None})
            plate.setdefault("candidates", []).append({"file": rel, "manual": True, "passed": True, "failed": []})
            plate["selected"] = rel
        else:
            cast = next((c for c in scene.get("cast", []) if c.get("id") == character_id), None) or _404("character")
            cast.setdefault("costume_candidates", []).append({"file": rel, "manual": True, "passed": True, "failed": []})
            cast["costume"] = rel
            current.setdefault("costumes", {})[character_id] = {"wardrobe": cast.get("wardrobe") or "", "file": rel}
        ep["film"] = current
    store.update_episode(sid, eid, apply)
    return {"file": rel, "film": store.get_episode(sid, eid).get("film")}


@app.post("/api/s/{sid}/e/{eid}/frames")
def ep_frames(sid: str, eid: str, body: dict = Body(default={})):
    _guard_movie_frame_step(sid, eid, body)
    approval = None
    source = _image_choice(body.get("source"))
    try:
        lines, count = _openart_frame_lines(sid, eid, {**body, "source": source})
        quote_id = str(body.get("quote_id") or "")
        if lines:
            if not quote_id:
                raise ValueError("OpenArt credit approval is required before generating these images.")
            if int(body.get("candidates") or count) != count:
                raise ValueError("The candidate count changed after the OpenArt quote. Request a fresh approval.")
            approval = openart.consume_quote(quote_id, sid, eid, lines, count)
        elif quote_id:
            raise ValueError("This request no longer uses OpenArt. Request a fresh quote.")
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        return _submit("frames", f"First frames {eid}", jobs.job_frames, sid=sid, eid=eid,
                       shot_ids=body.get("shot_ids") or [], force=bool(body.get("force")),
                       source_override=source, check_model=_text_choice(body, "check_model"),
                       image_options=body.get("image_options") or {},
                       openart_approval=approval)
    except Exception:
        if approval:
            openart.release_quote(approval)
        raise


@app.post("/api/s/{sid}/e/{eid}/vision")
def ep_vision(sid: str, eid: str, body: dict = Body(default={})):
    e = _ep(sid, eid)
    ids = body.get("shot_ids") or [sh["id"] for sh in e["shots"]]
    return _submit("vision", f"Vision check {eid}", jobs.job_vision, sid=sid, eid=eid, shot_ids=ids,
                   model=_text_choice(body), force=bool(body.get("force")))


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/upload_frame")
async def shot_upload_frame(sid: str, eid: str, shot_id: str, file: UploadFile = File(...),
                            crop: str = Form(""), end: str = Form(""), fit: str = Form("cover")):
    s = _s()
    e = _ep(sid, eid)
    s = settings_mod.for_episode(s, e)
    store.find_shot(e, shot_id)
    raw = await _save_upload(file, os.path.join(store.ep_dir(sid, eid), "uploads"))
    out_dir = os.path.join(store.ep_dir(sid, eid), "frames", shot_id)
    dst = os.path.join(out_dir, f"{'end' if end else 'u'}_{int(time.time() * 1000)}.png")
    try:
        media.fit_image(raw, dst, s["image"]["width"], s["image"]["height"],
                        json.loads(crop) if crop else None, fit)
    except (OSError, ValueError, TypeError) as exc:
        raise HTTPException(400, "Could not read this photo or crop. Choose a valid JPEG, PNG, WebP or HEIC image.") from exc
    b = store.bible(sid)

    def apply(ep):
        sh = store.find_shot(ep, shot_id)
        if end:
            sh["end_frame"] = store.rel(dst)
        else:
            sh["frame"]["candidates"].append({"file": store.rel(dst), "source": "upload", "seed": None,
                                              "sig": store.bible_signature(b, sh), "original": store.rel(raw),
                                              "check": None})
            sh["frame"]["selected"] = len(sh["frame"]["candidates"]) - 1
    return _decorate(sid, store.update_episode(sid, eid, apply))


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/beats_from_video")
async def shot_beats_from_video(sid: str, eid: str, shot_id: str, file: UploadFile = File(None),
                                use: str = Form(""), model_ref: str = Form("")):
    """Write the shot's timed video prompt from a reference video (an upload, or `use`: an episode media path such
    as the shot's motion reference). Local vision model unless another model is chosen; nothing is spent."""
    e = _ep(sid, eid)
    shot = store.find_shot(e, shot_id)
    if file is not None:
        video = store.rel(await _save_upload(file, os.path.join(store.ep_dir(sid, eid), "reference"),
                                             f"{shot_id}_{file.filename or 'reference.mp4'}"))
    else:
        video = use or shot.get("motion_ref") or shot.get("reference_video") or ""
        if not video or not os.path.exists(store.abs_media(video)):
            raise HTTPException(400, "Upload the reference video for this shot.")
    return _submit("assistant", f"Beats from video {shot_id}", jobs.job_beats_from_video, sid=sid, eid=eid,
                   shot_id=shot_id, video=video, model_ref=model_ref)


@app.post("/api/s/{sid}/e/{eid}/frames/lora_pass")
def frames_lora_pass(sid: str, eid: str, body: dict = Body(default={})):
    """Redraw the chosen frames with the cast's Z-Image character LoRAs, keeping staging and costumes (local)."""
    _ep(sid, eid)
    return _submit("frames", f"Frames with character models {eid}", jobs.job_frames_lora_pass, sid=sid, eid=eid,
                   shot_ids=body.get("shot_ids") or None, denoise=float(body.get("denoise") or 0.5),
                   count=int(body.get("count") or 2))


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/end_frame_auto")
def shot_end_frame_auto(sid: str, eid: str, shot_id: str):
    """Draw the shot's last frame from the cast's photos (local Qwen 2511), for a face first seen at its end."""
    store.find_shot(_ep(sid, eid), shot_id)
    return _submit("frames", f"End frame {shot_id}", jobs.job_end_frame, sid=sid, eid=eid, shot_id=shot_id)


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/motion_ref")
async def shot_motion_ref(sid: str, eid: str, shot_id: str, file: UploadFile = File(None), start: float = Form(0.0),
                          clear: str = Form(""), preset: str | None = Form(None)):
    """A driving video for the Wan Animate engine: the shot's first frame performs this clip's movement (from
    `start` seconds). `clear` removes the uploaded clip; `preset` picks a motion-library clip ("" removes it)."""
    e = _ep(sid, eid)
    store.find_shot(e, shot_id)
    if preset is not None and file is None and not clear:
        if preset and not motion_library.get(preset):
            raise HTTPException(400, "That motion is no longer in the library.")

        def set_preset(ep):
            store.find_shot(ep, shot_id)["motion_preset"] = preset
        return _decorate(sid, store.update_episode(sid, eid, set_preset))
    rel = ""
    if file is not None and not clear:
        if not (file.content_type or "").startswith("video/") and not re.search(r"\.(mp4|mov|webm|mkv|m4v)$", file.filename or "", re.I):
            raise HTTPException(400, "Choose a video file (MP4, MOV or WebM) as the motion reference.")
        raw = await _save_upload(file, os.path.join(store.ep_dir(sid, eid), "motion"), f"{shot_id}_{file.filename or 'motion.mp4'}")
        try:
            media.probe(_s()["ffprobe"], raw)
        except media.MediaError as exc:
            raise HTTPException(400, "Could not read this video.") from exc
        rel = store.rel(raw)

    def apply(ep):
        sh = store.find_shot(ep, shot_id)
        sh["motion_ref"], sh["motion_ref_start"] = rel, max(0.0, float(start or 0)) if rel else 0.0
    return _decorate(sid, store.update_episode(sid, eid, apply))


# ── motion library (driving clips for Wan Animate, shared by all projects) ─

@app.get("/api/motion_library")
def motion_library_list():
    return motion_library.items()


@app.post("/api/motion_library")
async def motion_library_add(file: UploadFile = File(...), name: str = Form(""), tags: str = Form(""),
                             framing: str = Form("full_body"), people: int = Form(1), description: str = Form("")):
    if not (file.content_type or "").startswith("video/") and not re.search(r"\.(mp4|mov|webm|mkv|m4v)$", file.filename or "", re.I):
        raise HTTPException(400, "Choose a video file (MP4, MOV or WebM).")
    raw = await _save_upload(file, os.path.join(motion_library.root(), "_uploads"))
    try:
        info = media.probe(_s()["ffprobe"], raw)
    except media.MediaError as exc:
        raise HTTPException(400, "Could not read this video.") from exc
    return motion_library.add(raw, name or os.path.splitext(file.filename or "motion")[0], tags, framing, people,
                              "upload", description, seconds=info["duration"], move=True)


@app.post("/api/motion_library/from_take")
def motion_library_from_take(body: dict = Body(...)):
    sid, eid, shot_id = str(body.get("sid") or ""), str(body.get("eid") or ""), str(body.get("shot_id") or "")
    e = _ep(sid, eid)
    sh = store.find_shot(e, shot_id)
    items = sh["takes"].get("items") or []
    try:
        take = items[int(body.get("index", sh["takes"].get("selected") or 0))]
    except (ValueError, TypeError, IndexError):
        raise HTTPException(400, "No such take.") from None
    src = store.abs_media(take["file"])
    info = media.probe(_s()["ffprobe"], src)
    framing = body.get("framing") or motion_library.shot_framing(sh)
    return motion_library.add(src, body.get("name") or f"{shot_id} take", body.get("tags") or motion_library.shot_tags(sh),
                              framing if framing != "close" else "medium",
                              int(body.get("people") or max(1, len(sh.get("characters") or []))), "take",
                              (sh.get("action") or "")[:300], seconds=info["duration"])


@app.post("/api/motion_library/starter")
def motion_library_starter(body: dict = Body(default={})):
    return _submit("motion", "Motion library: starter moves", jobs.job_motion_starter, only=body.get("only") or None)


@app.post("/api/motion_library/{item_id}")
def motion_library_update(item_id: str, body: dict = Body(...)):
    try:
        return motion_library.update(item_id, **{k: v for k, v in body.items()
                                                  if k in ("name", "tags", "framing", "people", "description")})
    except KeyError:
        raise HTTPException(404, "No such motion") from None


@app.delete("/api/motion_library/{item_id}")
def motion_library_delete(item_id: str):
    if not motion_library.remove(item_id):
        raise HTTPException(404, "No such motion")
    return {"deleted": item_id}


@app.post("/api/s/{sid}/e/{eid}/bulk_upload")
async def bulk_upload(sid: str, eid: str, files: list[UploadFile] = File(...)):
    """Files named by shot id (S03_SH02.png) become uploaded first frames."""
    s = _s()
    e = _ep(sid, eid)
    s = settings_mod.for_episode(s, e)
    ids = {sh["id"].upper(): sh["id"] for sh in e["shots"]}
    matched, skipped = [], []
    b = store.bible(sid)
    for f in files:
        stem = os.path.splitext(os.path.basename(f.filename or ""))[0].upper()
        shot_id = ids.get(stem)
        if not shot_id:
            skipped.append(f.filename)
            continue
        raw = await _save_upload(f, os.path.join(store.ep_dir(sid, eid), "uploads"))
        dst = os.path.join(store.ep_dir(sid, eid), "frames", shot_id, f"u_{int(time.time() * 1000)}.png")
        media.fit_image(raw, dst, s["image"]["width"], s["image"]["height"])

        def apply(ep, shot_id=shot_id, dst=dst, raw=raw):
            sh = store.find_shot(ep, shot_id)
            sh["frame"]["candidates"].append({"file": store.rel(dst), "source": "upload", "seed": None,
                                              "sig": store.bible_signature(b, sh), "original": store.rel(raw),
                                              "check": None})
            sh["frame"]["selected"] = len(sh["frame"]["candidates"]) - 1
        store.update_episode(sid, eid, apply)
        matched.append(shot_id)
    return {"matched": matched, "skipped": skipped}


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/frame")
def shot_frame(sid: str, eid: str, shot_id: str, body: dict = Body(...)):
    """{select: idx} | {lock: bool} | {clear_end: true} | {remove: idx}"""
    movie_project = (store.get_series(sid) or {}).get("production_type") == "movie"
    if body.get("lock"):
        episode = _ep(sid, eid)
        series = store.get_series(sid) or {}
        if series.get("production_type") == "movie":
            if not episode.get("gates", {}).get("shots"):
                raise HTTPException(409, "Approve the feature film shot list before approving a first frame.")
            pending = _movie_frame_pending(sid, eid, episode)
            if not pending or pending.get("id") != shot_id:
                raise HTTPException(409, "Approve feature-film first frames in shot order.")
            if (pending.get("frame") or {}).get("selected") is None:
                raise HTTPException(409, "Pick the feature-film first frame before approving it.")
    def apply(ep):
        sh = store.find_shot(ep, shot_id)
        if "select" in body:
            changed_selection = sh["frame"].get("selected") != body["select"]
            sh["frame"]["selected"] = body["select"]
            if movie_project and changed_selection:
                sh["frame"]["locked"] = False
                ep["gates"].update({"frames": False, "animatic": False, "takes": False})
                sh["takes"]["locked"] = False
                ep["outputs"] = {}
        if "lock" in body:
            sh["frame"]["locked"] = bool(body["lock"])
            if body["lock"] and movie_project:
                # Approving a frame approves it for the shot as it is now. Without this, a note edited after the
                # frame was drawn left it 'stale', so the Director picked the same shot again forever.
                sh["frame"]["bible_sig"] = store.bible_signature(store.bible(sid), sh)
        if body.get("clear_end"):
            sh["end_frame"] = ""
        if "remove" in body:
            _ensure_idle(sid, eid)
            store.remove_assets(sh["frame"], "candidates", [int(body["remove"])])
            ep["gates"].update({"frames": False, "animatic": False, "takes": False})
            ep["outputs"] = {}
        if "set_end" in body:
            sh["end_frame"] = body["set_end"]
    try:
        return _decorate(sid, store.update_episode(sid, eid, apply))
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/refine")
def shot_refine(sid: str, eid: str, shot_id: str, body: dict = Body(...)):
    _guard_movie_frame_step(sid, eid, {"shot_ids": [shot_id]})
    return _submit("refine", f"Refine {shot_id}", jobs.job_refine, sid=sid, eid=eid, shot_id=shot_id,
                   cand_index=int(body.get("index", 0)), engine=body.get("engine") or "flux_lora",
                   denoise=float(body.get("denoise") or 0.3))


@app.get("/api/expressions")
def expression_options():
    return {"expressions": expressions.options(), "strengths": list(expressions.STRENGTHS)}


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/expression")
def shot_expression(sid: str, eid: str, shot_id: str, body: dict = Body(...)):
    """Force a cast member's facial expression in this shot: {character, expression ("" clears), strength}."""
    _ep(sid, eid)
    key, strength = str(body.get("expression") or ""), str(body.get("strength") or "clear")
    if key and key not in expressions.EXPRESSIONS:
        raise HTTPException(400, f"Unknown expression {key!r}")
    if strength not in expressions.STRENGTHS:
        raise HTTPException(400, "Strength must be subtle, clear or intense")

    def apply(ep):
        sh = store.find_shot(ep, shot_id)
        entry = next((ch for ch in sh.get("characters") or [] if ch.get("id") == body.get("character")), None)
        if entry is None:
            raise HTTPException(400, "That character is not in this shot")
        if key:
            entry["expression"], entry["expression_strength"] = key, strength
        else:
            entry.pop("expression", None); entry.pop("expression_strength", None)
    return _decorate(sid, store.update_episode(sid, eid, apply))


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/frame_expression")
def frame_expression(sid: str, eid: str, shot_id: str, body: dict = Body(default={})):
    _guard_movie_frame_step(sid, eid, {"shot_ids": [shot_id]})
    sh = store.find_shot(_ep(sid, eid), shot_id)
    index = body.get("index", sh["frame"].get("selected"))
    if type(index) is not int or not 0 <= index < len(sh["frame"]["candidates"]):
        raise HTTPException(400, "Choose an existing frame first")
    if not expressions.forced(sh):
        raise HTTPException(400, "Choose an expression for at least one character first")
    return _submit("frame_expression", f"Set expression: {shot_id}", jobs.job_frame_expression,
                   sid=sid, eid=eid, shot_id=shot_id, source_file=sh["frame"]["candidates"][index]["file"])


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/frame_correction")
def frame_correction(sid: str, eid: str, shot_id: str, body: dict = Body(default={})):
    _guard_movie_frame_step(sid, eid, {"shot_ids": [shot_id]})
    sh = store.find_shot(_ep(sid, eid), shot_id)
    index = body.get("index", sh["frame"].get("selected"))
    if type(index) is not int or not 0 <= index < len(sh["frame"]["candidates"]):
        raise HTTPException(400, "Choose an existing frame first")
    _correction_character(sid, sh)
    return _submit("frame_correction", f"Qwen face correction: {shot_id}", jobs.job_frame_correction,
                   sid=sid, eid=eid, shot_id=shot_id,
                   source_file=sh["frame"]["candidates"][index]["file"])


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/face_detail")
def frame_face_detail(sid: str, eid: str, shot_id: str, body: dict = Body(default={})):
    """Run the local face detailer on one frame candidate (index): adds a corrected candidate, keeps the original."""
    sh = store.find_shot(_ep(sid, eid), shot_id) or _404("shot")
    index = body.get("index", sh["frame"].get("selected"))
    if type(index) is not int or not 0 <= index < len(sh["frame"]["candidates"]):
        raise HTTPException(400, "Choose an existing frame first")
    _guard_no_movie_job(sid, eid, shot_id, {"frames", "face_detail"}, "frame")
    return _submit("face_detail", f"Face detailer: {shot_id}", jobs.job_face_detail,
                   sid=sid, eid=eid, shot_id=shot_id, source_file=sh["frame"]["candidates"][index]["file"])


def _correction_character(sid, sh):
    if len(sh.get("characters", [])) != 1:
        raise HTTPException(400, "Character reference correction needs a single-character shot")
    character = store.find_character(store.bible(sid)["characters"], sh["characters"][0]["id"])
    if not character or not any(os.path.isfile(store.abs_media(p)) for p in character.get("refs", []) if p):
        raise HTTPException(400, "Upload a reference photo for this character in Characters first")
    return character


# takes
@app.get('/api/s/{sid}/e/{eid}/timeline')
def get_timeline(sid: str, eid: str, selected_takes: bool = False):
    episode = _ep(sid, eid)
    if selected_takes:
        episode = {**episode, 'timeline': timeline.default_edit(episode, _s(), selected_takes=True)}
    return timeline.view(episode, _s())


@app.get('/api/s/{sid}/e/{eid}/timeline/source')
def timeline_source(sid: str, eid: str, file: str, audio: bool = False):
    try:
        return timeline.source_info(_ep(sid, eid), file, _s(), audio=audio)
    except (ValueError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get('/api/s/{sid}/e/{eid}/timeline/waveform')
def timeline_waveform(sid: str, eid: str, file: str):
    try:
        info = timeline.source_info(_ep(sid, eid), file, _s(), audio=True)
        return {'duration': info['duration'], 'peaks': media.audio_peaks(_s()['ffmpeg'], store.abs_media(file))}
    except (ValueError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get('/api/s/{sid}/e/{eid}/timeline/thumb')
def timeline_thumb(sid: str, eid: str, file: str, t: float = 0.0, h: int = 96):
    try:
        path = timeline.thumbnail(sid, eid, _ep(sid, eid), file, t, h, _s())
    except (ValueError, TypeError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return FileResponse(path, media_type='image/jpeg', headers={'Cache-Control': 'private, max-age=3600'})


@app.get('/api/s/{sid}/e/{eid}/timeline/beats')
def timeline_beats(sid: str, eid: str, file: str):
    """Tempo and beat times for the episode's music (cached per file)."""
    try:
        cfg = _s()
        timeline.source_info(_ep(sid, eid), file, cfg, audio=True)
        return beats.analyze_file(cfg['ffmpeg'], store.abs_media(file), os.path.join(store.ep_dir(sid, eid), 'out', 'beats'))
    except (ValueError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post('/api/s/{sid}/e/{eid}/timeline/audio')
async def upload_timeline_audio(sid: str, eid: str, file: UploadFile = File(...)):
    """A voice-over or sound effect for an extra audio lane; the music track is not touched."""
    _ep(sid, eid)
    p = await _save_upload(file, os.path.join(store.ep_dir(sid, eid), "uploads"))
    try:
        info = media.probe(_s()['ffprobe'], p)
        if not info['has_audio'] or not math.isfinite(info['duration']) or info['duration'] <= 0:
            raise ValueError('Upload a playable audio file')
    except (ValueError, media.MediaError) as exc:
        os.unlink(p)
        raise HTTPException(400, 'Upload a playable audio file') from exc
    rel = store.rel(p)

    def apply(e):
        assets = e.setdefault('audio_assets', [])
        if rel not in assets:
            assets.append(rel)
    store.update_episode(sid, eid, apply)
    return {'file': rel, 'duration': info['duration']}


@app.put('/api/s/{sid}/e/{eid}/timeline')
def save_timeline(sid: str, eid: str, body: dict = Body(...)):
    _ep(sid, eid)
    try:
        episode = timeline.save(sid, eid, body, _s())
        return timeline.view(episode, _s())
    except timeline.EditConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (ValueError, TypeError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _timeline_export(sid, eid, window=None):
    episode = _ep(sid, eid)
    cfg = settings_mod.for_episode(_s(), episode)
    try:
        edit = timeline.validate(episode, episode.get('timeline') or timeline.default_edit(episode, cfg), cfg)
        if not edit['clips']:
            raise ValueError('Add clips to the timeline before rendering')
        if window:
            total = timeline.clip_starts(edit['clips'])[1]
            if window[0] >= total:
                raise ValueError('The range starts after the end of the timeline')
            window = (window[0], min(window[1], total))
    except (ValueError, TypeError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return _submit('timeline', f'Timeline {"preview" if window else "export"} {eid}', timeline.render, sid=sid, eid=eid,
                   edit=edit, video=dict(cfg['video']), window=window)


@app.get('/api/s/{sid}/e/{eid}/comfy_export')
def comfy_export_episode(sid: str, eid: str, all: int = 0, shots: str = '', ui: int = 1):
    """A zip of ComfyUI workflows that reproduce the episode's frames and takes (selected ones, or all=1),
    with their input files and a manifest of what happened outside ComfyUI. Needs no GPU, so it does not
    wait behind running jobs."""
    from . import comfy_export
    _ep(sid, eid)
    try:
        result = comfy_export.export_episode(sid, eid, everything=bool(all),
                                             shot_ids=[x for x in shots.split(',') if x] or None, ui=bool(ui),
                                             log=lambda msg: None)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return FileResponse(result['path'], media_type='application/zip', filename=os.path.basename(result['path']))


@app.post('/api/s/{sid}/e/{eid}/timeline/export')
def export_timeline(sid: str, eid: str, body: dict | None = Body(default=None)):
    """Render the whole timeline, or `{"range": [first_frame, end_frame]}` as a quick preview."""
    window = None
    value = (body or {}).get('range')
    if value is not None:
        if not isinstance(value, list) or len(value) != 2 or any(type(x) is not int for x in value) or value[0] < 0 or value[1] <= value[0]:
            raise HTTPException(400, 'Choose a range that ends after it starts')
        window = (value[0], value[1])
    return _timeline_export(sid, eid, window)


def _openart_take_lines(sid: str, eid: str, body: dict, require_frames: bool = True) -> tuple[list[dict], int]:
    episode = _ep(sid, eid)
    bible = store.bible(sid)
    settings = settings_mod.for_episode(_s(), episode)
    requested = set(body.get("shot_ids") or [])
    force = bool(body.get("force"))
    shots = sorted(episode["shots"], key=lambda item: item.get("order", 0))
    todo = [shot for shot in shots if (not requested or shot["id"] in requested)
            and not (shot["takes"].get("locked") and not force)
            and (force or requested or not (shot["takes"].get("items") or shot["takes"].get("remote_pending")))]
    count = int(body.get("takes") or _s()["takes_per_shot"])
    engine_override, model_override = str(body.get("engine") or ""), str(body.get("model") or "")
    lines = []
    model_quotes = {}
    # A chained shot can get its opening frame from an earlier shot rendered in
    # this same batch. Validate in shot order so the quote UI can approve a
    # sequence without requiring every intermediate take to exist beforehand.
    todo_ids = {shot["id"] for shot in todo}
    planned_takes = set()
    for shot in todo:
        engine = engine_override or shot.get("engine") or bible["style"].get("default_engine") or "ltx"
        if engine not in {"openart", "openart_mcp"}:
            continue
        model = model_override if engine_override == engine else str(shot.get("video_model") or "")
        if not model:
            raise ValueError(f"Choose an OpenArt video model for {shot['id']} in Takes before requesting a quote.")
        providers.validate_model(engine, model)
        mode = jobs.video_mode(episode, shot, bible, engine, model)
        chained = jobs.is_chained(episode, shot)
        if mode == "element2video":
            if not any(elements.character_refs(c) for c, _ in prompts.characters_in(shot, bible)) \
                    and not jobs._element_plate(bible, shot):
                raise ValueError(f"{shot['id']} has no character photo or location plate to build an element video from.")
            has_frame = True
        elif chained:
            previous = jobs._prev_shot(episode, shot)
            take = jobs._selected_take(previous) if previous else None
            frame_path = store.abs_media(take["file"]) if take else ""
            has_frame = bool(frame_path and os.path.isfile(frame_path)) or bool(
                previous and previous["id"] in todo_ids and previous["id"] in planned_takes)
        else:
            source = shot
            selected = jobs._selected_frame(source)
            if not selected and shot.get("frame_from"):
                source = next((item for item in shots if item["id"] == shot["frame_from"]), {})
                selected = jobs._selected_frame(source)
            frame_path = store.abs_media(selected["file"]) if selected else ""
            has_frame = bool(frame_path and os.path.isfile(frame_path))
        if require_frames and not has_frame:
            if chained:
                previous_id = previous["id"] if previous else "the previous shot"
                raise ValueError(
                    f"{shot['id']} needs a take from {previous_id} to supply its first frame. "
                    f"Render {previous_id} first or include it earlier in this batch."
                )
            raise ValueError(f"{shot['id']} needs an approved first frame before OpenArt can be quoted.")
        seconds = max(1, min(30, int(round(float(shot.get("duration_s") or 5)))))
        aspect = bible["style"].get("aspect") or "16:9"
        if engine == "openart_mcp":
            params = openart_mcp.quote_params(model, seconds, aspect, mode)
            seconds = int(params.get("duration", seconds))
            quote_key = (engine, model, seconds, aspect, mode)
            quote = model_quotes.get(quote_key)
            if quote is None:
                quote = model_quotes[quote_key] = openart_mcp.model_quote(model, params, mode)
        else:
            quote_key = (engine, model)
            quote = model_quotes.get(quote_key)
            if quote is None:
                quote = model_quotes[quote_key] = openart.model_quote(model)
        lines.append({"engine": engine, "shot_id": shot["id"], "model": model,
                      **({"mode": mode} if engine == "openart_mcp" else {}),
                      "credits_per_generation": quote["credits_per_generation"],
                      "balance": quote.get("balance"), "seconds": seconds, "aspect": aspect})
        if shot["id"] in todo_ids:
            planned_takes.add(shot["id"])
    return lines, count


@app.post("/api/s/{sid}/e/{eid}/takes/estimate")
def ep_takes_estimate(sid: str, eid: str, body: dict = Body(default={} )):
    """Read-only per-video estimate for the selected OpenArt model; this does not reserve or spend credits."""
    _ep(sid, eid)
    try:
        engine = str(body.get("engine") or "")
        if engine not in {"openart", "openart_mcp"} or not body.get("model"):
            raise ValueError("Choose an OpenArt CLI or MCP model to estimate its credit cost.")
        takes = int(body.get("takes") or 1)
        if not 1 <= takes <= 8:
            raise ValueError("The number of videos to estimate must be between 1 and 8.")
        lines, count = _openart_take_lines(sid, eid, body, require_frames=False)
        if not lines:
            raise ValueError("Choose at least one shot to estimate.")
        total = sum(int(line["credits_per_generation"]) * count for line in lines)
        return {"engine": engine, "model": body["model"], "takes": count, "lines": lines,
                "total_credits": total, "per_video_total": sum(int(line["credits_per_generation"]) for line in lines)}
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/takes/quote")
def ep_takes_quote(sid: str, eid: str, body: dict = Body(default={} )):
    _guard_movie_take_step(sid, eid, body)
    _ep(sid, eid)
    try:
        lines, count = _openart_take_lines(sid, eid, body)
        if not lines:
            raise ValueError("This selection does not use OpenArt.")
        if count > 2:
            raise ValueError("OpenArt allows at most two approved generations per shot per request.")
        budget = _s().get("openart_budget") or settings_mod.DEFAULTS["openart_budget"]
        quote = openart.create_quote(sid, eid, lines, count, budget)
        # Before money is spent: what is still wrong with each shot's prompt (too many beats, a hand-over, length).
        quote["warnings"] = (quote.get("warnings") or []) + _prompt_warnings(sid, eid, [l["shot_id"] for l in lines])
        return quote
    except (ValueError, TypeError, openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc


def _engine_takes_end_frame(shot: dict, bible: dict) -> bool:
    """Whether the shot's video engine can end on a given frame: LTX locally, and OpenArt models with an endFrame."""
    engine = shot.get("engine") or (bible.get("style") or {}).get("default_engine") or "ltx"
    if engine == "ltx":
        return True
    if engine == "openart_mcp" and shot.get("video_model"):
        return openart_mcp.supports_end_frame(str(shot["video_model"]))
    return False


def _prompt_warnings(sid: str, eid: str, shot_ids: list[str]) -> list[str]:
    e = _ep(sid, eid)
    s = settings_mod.for_episode(_s(), e)
    b = store.bible(sid)
    out = []
    for shot_id in dict.fromkeys(shot_ids):
        sh = store.find_shot(e, shot_id)
        engine = sh.get("engine") or b["style"].get("default_engine") or "ltx"
        for issue in shot_craft.lint(_motion_preview(sh, b, s, engine), sh, b):
            if not issue["fixed"]:
                out.append(f"{shot_id}: {issue['text']}")
        names = {cid: c.get("name") or cid for cid, c in (b.get("characters") or {}).items()}
        if (sh.get("end_frame") or shot_craft.needs_end_frame(sh, names)) and not _engine_takes_end_frame(sh, b):
            # Pink Kitchen S01_SH03: the end frame with Hakon's face was set, but the OpenArt CLI cannot send one,
            # so vivix invented him again and 25 credits went on a take that could not work.
            out.append(f"{shot_id}: {'its end frame will NOT be used' if sh.get('end_frame') else 'it needs an end frame, which'}"
                       f" — {engine}{' ' + sh['video_model'] if sh.get('video_model') else ''} cannot take one, so a face "
                       "first seen after the first frame will be invented. Use OpenArt MCP (vivix-w1 takes an end frame) "
                       "or local LTX.")
    return out


@app.post("/api/s/{sid}/e/{eid}/takes")
def ep_takes(sid: str, eid: str, body: dict = Body(default={} )):
    _guard_movie_take_step(sid, eid, body)
    _ep(sid, eid)
    approval = None
    try:
        if body.get("engine"):
            providers.validate_model(body["engine"], body.get("model") or "")
            problem = providers.engine_problem(_s(), body["engine"])
            if problem:
                raise ValueError(problem)
        elif body.get("model"):
            raise ValueError("Choose an engine with the model")
        if not 1 <= int(body.get("takes") or _s()["takes_per_shot"]) <= 8:
            raise ValueError("Takes per shot must be between 1 and 8")
        lines, count = _openart_take_lines(sid, eid, body)
        quote_id = str(body.get("quote_id") or "")
        if lines:
            if count > 2:
                raise ValueError("OpenArt allows at most two approved generations per shot per request.")
            if not quote_id:
                raise ValueError("OpenArt quote approval is required before generation.")
            approval = openart.consume_quote(quote_id, sid, eid, lines, count)
        elif quote_id:
            raise ValueError("This request no longer uses OpenArt. Request it again with the current engine selection.")
    except (ValueError, TypeError) as exc:
        raise HTTPException(400, str(exc)) from exc
    except (openart.OpenArtError, openart_mcp.OpenArtMCPError) as exc:
        raise HTTPException(400, str(exc)) from exc
    try:
        return _submit("takes", f"Takes {eid}", jobs.job_takes, sid=sid, eid=eid,
                       shot_ids=body.get("shot_ids") or [], takes=body.get("takes"), force=bool(body.get("force")),
                       engine_override=body.get("engine") or "", model_override=body.get("model") or "",
                       openart_approval=approval)
    except Exception:
        if approval:
            openart.release_quote(approval)
        raise


@app.post("/api/s/{sid}/e/{eid}/takes/song")
def ep_song_takes(sid: str, eid: str, body: dict = Body(default={})):
    """Music videos: InfiniteTalk takes driven by the song's isolated vocals, each from its shot's window in the song.
    {shot_ids?: [...]} - default: every InfiniteTalk shot with a face."""
    _guard_movie_take_step(sid, eid, body)
    e = _ep(sid, eid)
    shot_ids = body.get("shot_ids") or []
    if not isinstance(shot_ids, list) or not all(isinstance(x, str) for x in shot_ids):
        raise HTTPException(400, "shot_ids must be a list of shot ids")
    if not jobs.song_file(e):
        raise HTTPException(400, "This episode has no song. Upload the song on the Cut page (Music) first.")
    known = {sh["id"] for sh in e["shots"]}
    unknown = [x for x in shot_ids if x not in known]
    if unknown:
        raise HTTPException(400, f"Unknown shots: {', '.join(unknown)}")
    if not shot_ids and not jobs.song_shots(e):
        raise HTTPException(400, "No InfiniteTalk shots with a face to sing; tick the singing shots or set their engine.")
    problem = providers.engine_problem(_s(), "infinitetalk")
    if problem:
        raise HTTPException(400, problem)
    return _submit("takes", f"Song lip-sync {eid}", jobs.job_song_takes, sid=sid, eid=eid, shot_ids=shot_ids)


@app.post("/api/s/{sid}/e/{eid}/takes/song_correct")
def ep_song_lipsync_correct(sid: str, eid: str, body: dict = Body(default={})):
    """Keep each shot's selected take but correct its mouth to the song's vocals (local LatentSync pass).
    {shot_ids?: [...]} - default: every shot that has a selected take and a planned window in the song."""
    e = _ep(sid, eid)
    shot_ids = body.get("shot_ids") or []
    if not isinstance(shot_ids, list) or not all(isinstance(x, str) for x in shot_ids):
        raise HTTPException(400, "shot_ids must be a list of shot ids")
    if not jobs.song_file(e):
        raise HTTPException(400, "This episode has no song. Upload the song on the Cut page (Music) first.")
    known = {sh["id"] for sh in e["shots"]}
    unknown = [x for x in shot_ids if x not in known]
    if unknown:
        raise HTTPException(400, f"Unknown shots: {', '.join(unknown)}")
    return _submit("takes", f"Song lip-sync fix {eid}", jobs.job_song_lipsync_correct, sid=sid, eid=eid,
                   shot_ids=shot_ids)


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/take")
def shot_take(sid: str, eid: str, shot_id: str, body: dict = Body(...)):
    """{select: idx} | {lock: bool} | {trim_in, trim_out} | {remove: idx}"""
    movie_project = (store.get_series(sid) or {}).get("production_type") == "movie"
    if body.get("lock"):
        episode = _ep(sid, eid)
        if (store.get_series(sid) or {}).get("production_type") == "movie":
            _guard_movie_take_step(sid, eid, {"shot_ids": [shot_id]})
            shot = store.find_shot(episode, shot_id)
            takes = shot.get("takes") or {}
            if takes.get("selected") is None and "select" not in body:
                # Approving the only take approves that take; with several, the request names the one approved.
                if len(takes.get("items") or []) == 1:
                    body = {**body, "select": 0}
                else:
                    raise HTTPException(409, "Pick the feature-film take before approving it.")
    def apply(ep):
        sh = store.find_shot(ep, shot_id)
        t = sh["takes"]
        if "select" in body:
            changed_selection = t.get("selected") != body["select"]
            t["selected"] = body["select"]
            if movie_project and changed_selection:
                t["locked"] = False
                ep["gates"]["takes"] = False
                ep["outputs"] = {}
        if "lock" in body:
            t["locked"] = bool(body["lock"])
        for k in ("trim_in", "trim_out"):
            if k in body:
                t[k] = max(0.0, float(body[k] or 0))
        if "remove" in body:
            _ensure_idle(sid, eid)
            store.remove_assets(t, "items", [int(body["remove"])])
            ep["gates"]["takes"] = False
            ep["outputs"] = {}
    try:
        return _decorate(sid, store.update_episode(sid, eid, apply))
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/next_from_last")
def next_from_last(sid: str, eid: str, shot_id: str):
    """Use the selected take's last frame as the next shot's first frame."""
    s = _s()
    e = _ep(sid, eid)
    shots = sorted(e["shots"], key=lambda x: x["order"])
    i = next(k for k, x in enumerate(shots) if x["id"] == shot_id)
    if i + 1 >= len(shots):
        raise HTTPException(400, "This is the last shot.")
    take = jobs._selected_take(shots[i])
    if not take:
        raise HTTPException(400, "No take on this shot yet.")
    nxt = shots[i + 1]["id"]
    dst = os.path.join(store.ep_dir(sid, eid), "frames", nxt, f"chain_{int(time.time())}.png")
    media.last_frame(s["ffmpeg"], store.abs_media(take["file"]), dst)

    def apply(ep):
        sh = store.find_shot(ep, nxt)
        sh["frame"]["candidates"].append({"file": store.rel(dst), "source": "chain", "seed": None,
                                          "from": take["file"], "check": None})
        sh["frame"]["selected"] = len(sh["frame"]["candidates"]) - 1
    return _decorate(sid, store.update_episode(sid, eid, apply))


# animatic / cut


@app.post("/api/s/{sid}/e/{eid}/music")
async def ep_music(sid: str, eid: str, file: UploadFile = File(None), volume: float = Form(0.25),
                   duck: str = Form("true")):
    _ep(sid, eid)
    rel = None
    if file is not None and file.filename:
        p = await _save_upload(file, os.path.join(store.ep_dir(sid, eid), "uploads"))
        try:
            info = media.probe(_s()['ffprobe'], p)
            if not info['has_audio'] or not math.isfinite(info['duration']) or info['duration'] <= 0:
                raise ValueError('Upload a playable music or voice file')
        except (ValueError, media.MediaError) as exc:
            os.unlink(p)
            raise HTTPException(400, 'Upload a playable music or voice file') from exc
        rel = store.rel(p)

    def apply(e):
        m = e.setdefault("music", {})
        if rel:
            assets = e.setdefault('audio_assets', [])
            for path in (m.get('file'), rel):
                if path and path not in assets:
                    assets.append(path)
            m["file"] = rel
        m["volume"] = float(volume)
        m["duck"] = duck.lower() in ("1", "true", "yes", "on")
    return store.update_episode(sid, eid, apply)["music"]


@app.post('/api/s/{sid}/e/{eid}/lipsync')
def ep_lipsync(sid: str, eid: str, body: dict = Body(default={})):
    from . import lipsync
    episode = _ep(sid, eid)
    if episode.get('timeline'):
        raise HTTPException(400, 'Choose lip-sync clips and render the saved timeline in Takes')
    audio_file = (episode.get('music') or {}).get('file')
    if not audio_file or not os.path.isfile(store.abs_media(audio_file)):
        raise HTTPException(400, 'Upload music or a voice recording in Cut first')
    try:
        offset = float(body.get('audio_offset', 0))
        info = media.probe(_s()['ffprobe'], store.abs_media(audio_file))
        if not info['has_audio'] or not math.isfinite(offset) or not 0 <= offset < info['duration']:
            raise ValueError('Audio start must be within the uploaded recording')
        timeline = lipsync.plan_episode(episode, body.get('shot_ids'), _s())
        isolate = body.get('isolate_vocals', True)
        if type(isolate) is not bool:
            raise ValueError('Vocal isolation must be on or off')
    except (ValueError, TypeError, media.MediaError) as exc:
        raise HTTPException(400, str(exc)) from exc
    return _submit('lipsync', f'Lip-sync {eid}', lipsync.render, sid=sid, eid=eid, timeline=timeline,
                   audio_file=audio_file, audio_offset=offset, isolate_vocals=isolate)


@app.post('/api/s/{sid}/e/{eid}/lipsync/select')
def select_lipsync(sid: str, eid: str, body: dict = Body(...)):
    episode = _ep(sid, eid)
    versions = episode.get('outputs', {}).get('lipsync_versions', [])
    index = body.get('index')
    if type(index) is not int or not 0 <= index < len(versions):
        raise HTTPException(400, 'Choose an existing lip-sync preview')
    version = versions[index]
    if not os.path.isfile(store.abs_media(version['file'])):
        raise HTTPException(400, 'The lip-sync preview file is missing')
    def apply(ep):
        outputs = ep.setdefault('outputs', {})
        outputs.setdefault('before_lipsync', outputs.get('final'))
        outputs.update(final=version['file'], runtime=version['runtime'])
    return store.update_episode(sid, eid, apply)['outputs']


# Deletion is recoverable and blocked while jobs can still write into the project.
def _ensure_idle(sid, eid=None):
    for job in jobs.QUEUE.list():
        params = job.get("params", {})
        if job["status"] in ("queued", "running") and params.get("sid") == sid:
            if eid is None or params.get("eid") in (None, eid):
                raise HTTPException(409, "Cancel or finish this project's active jobs before deleting.")


@app.delete("/api/s/{sid}")
def series_delete(sid: str):
    _ensure_idle(sid)
    store.get_series(sid) or _404("project")
    store.archive_dir(store.series_dir(sid))
    return {"ok": True}


@app.delete("/api/s/{sid}/e/{eid}")
def episode_delete(sid: str, eid: str):
    _ensure_idle(sid, eid)
    _ep(sid, eid)
    store.archive_dir(store.ep_dir(sid, eid))
    return {"ok": True}


@app.post("/api/s/{sid}/e/{eid}/delete_assets")
def delete_assets(sid: str, eid: str, body: dict = Body(...)):
    _ensure_idle(sid, eid)
    kind = body.get("kind")
    if kind not in ("frame", "take"):
        raise HTTPException(400, "kind must be frame or take")
    def apply(ep):
        # Validate the entire request before changing any shot.
        for shot_id, indices in body.get("items", {}).items():
            sh = store.find_shot(ep, shot_id)
            group = sh["frame" if kind == "frame" else "takes"]
            values = group["candidates" if kind == "frame" else "items"]
            if any(type(i) is not int or i < 0 or i >= len(values) for i in indices):
                raise ValueError("invalid asset index")
        for shot_id, indices in body.get("items", {}).items():
            sh = store.find_shot(ep, shot_id)
            store.remove_assets(sh["frame" if kind == "frame" else "takes"],
                                "candidates" if kind == "frame" else "items", indices)
        ep["gates"].update({"frames": False, "animatic": False, "takes": False} if kind == "frame" else {"takes": False})
        ep["outputs"] = {}
    try:
        return _decorate(sid, store.update_episode(sid, eid, apply))
    except (ValueError, KeyError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/s/{sid}/e/{eid}/shots/{shot_id}/face_correction")
def face_correction(sid: str, eid: str, shot_id: str, body: dict = Body(default={})):
    sh = store.find_shot(_ep(sid, eid), shot_id)
    index = body.get("index", sh["takes"].get("selected"))
    index = 0 if index is None else index
    if type(index) is not int or not 0 <= index < len(sh["takes"]["items"]):
        raise HTTPException(400, "Choose an existing take first")
    model = body.get("model") or _s()["face_correction"]["model"]
    if model not in ("keep", "codeformer", "minimax_identity", "qwen_identity"):
        raise HTTPException(400, "Unknown face correction model")
    if model in ("minimax_identity", "qwen_identity"):
        _correction_character(sid, sh)
    return _submit("face_correction", f"Face correction: {shot_id}", jobs.job_face_correction,
                   sid=sid, eid=eid, shot_id=shot_id,
                   source_file=sh["takes"]["items"][index]["file"], model=model)


@app.get("/api/higgsfield/status")
def higgsfield_status():
    return higgsfield.status()


@app.post("/api/higgsfield/connect")
def higgsfield_connect(request: Request):
    _require_local_studio_origin(request)
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    redirect_uri = f"http://127.0.0.1:{port}/api/higgsfield/callback"
    try:
        return {"authorization_url": higgsfield.begin_authorization(redirect_uri)}
    except higgsfield.HiggsfieldError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/higgsfield/callback", response_class=HTMLResponse)
def higgsfield_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    _require_loopback(request)
    try:
        higgsfield.finish_authorization(code, state, error)
        message = "Higgsfield is connected to Reelwright. You can close this tab and return to Studio."
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>Higgsfield connected</title>"
            "<main style='font:16px system-ui;max-width:38rem;margin:12vh auto;padding:1rem'>"
            "<h1>Higgsfield connected</h1><p>" + message + "</p>"
            "<button onclick='window.close()'>Close tab</button></main>"
        )
    except (higgsfield.HiggsfieldError, requests.RequestException) as exc:
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>Higgsfield sign-in</title>"
            "<main style='font:16px system-ui;max-width:38rem;margin:12vh auto;padding:1rem'>"
            "<h1>Could not connect Higgsfield</h1><p>" + html.escape(str(exc)) + "</p>"
            "<a href='/#/models'>Return to Video models</a></main>",
            status_code=400,
        )


@app.delete("/api/higgsfield/connection")
def higgsfield_disconnect(request: Request):
    _require_local_studio_origin(request)
    higgsfield.disconnect()
    return {"connected": False}


@app.get("/api/openart/status")
def openart_status():
    state = openart.status()
    budget = _s().get("openart_budget") or settings_mod.DEFAULTS["openart_budget"]
    state["budget"] = budget
    state["usage"] = openart.usage_totals()
    return state


@app.get("/api/openart/mcp/status")
def openart_mcp_status():
    state = openart_mcp.status()
    if state["connected"]:
        try:
            state.update(openart_mcp.connection_details())
        except openart_mcp.OpenArtMCPError as exc:
            state["note"] = str(exc)
    else:
        state["note"] = "Connect your OpenArt account to Reelwright's remote MCP server."
    return state


@app.post("/api/openart/mcp/connect")
def openart_mcp_connect(request: Request):
    _require_local_studio_origin(request)
    port = request.url.port or (443 if request.url.scheme == "https" else 80)
    redirect_uri = f"http://127.0.0.1:{port}/api/openart/mcp/callback"
    try:
        openart_mcp.set_active_connection("mcp")
        openart.disconnect()
        return {"authorization_url": openart_mcp.begin_authorization(redirect_uri)}
    except (openart_mcp.OpenArtMCPError, openart.OpenArtError) as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/openart/mcp/callback", response_class=HTMLResponse)
def openart_mcp_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    _require_loopback(request)
    try:
        openart_mcp.finish_authorization(code, state, error)
        message = "OpenArt MCP is connected to Reelwright. You can close this tab and return to Studio."
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>OpenArt MCP connected</title>"
            "<main style='font:16px system-ui;max-width:38rem;margin:12vh auto;padding:1rem'>"
            "<h1>OpenArt MCP connected</h1><p>" + message + "</p>"
            "<button onclick='window.close()'>Close tab</button></main>"
        )
    except (openart_mcp.OpenArtMCPError, requests.RequestException) as exc:
        return HTMLResponse(
            "<!doctype html><meta charset='utf-8'><title>OpenArt MCP sign-in</title>"
            "<main style='font:16px system-ui;max-width:38rem;margin:12vh auto;padding:1rem'>"
            "<h1>Could not connect OpenArt MCP</h1><p>" + html.escape(str(exc)) + "</p>"
            "<a href='/#/models'>Return to Video models</a></main>", status_code=400,
        )


@app.delete("/api/openart/mcp/connection")
def openart_mcp_disconnect(request: Request):
    _require_local_studio_origin(request)
    openart_mcp.disconnect()
    if openart_mcp.active_connection() == "mcp":
        openart_mcp.set_active_connection(None)
    return {"connected": False}


@app.post("/api/openart/connect")
def openart_connect(request: Request):
    _require_local_studio_origin(request)
    try:
        return openart.start_login()
    except openart.OpenArtError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.delete("/api/openart/connection")
def openart_disconnect(request: Request):
    _require_local_studio_origin(request)
    if openart_mcp.active_connection() == "mcp":
        return {"installed": openart.cli_path() != "", "connected": False, "active": "mcp"}
    try:
        result = openart.disconnect()
        if openart_mcp.active_connection() == "cli":
            openart_mcp.set_active_connection(None)
        return result
    except openart.OpenArtError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/openart/quotes/{quote_id}/cancel")
def openart_quote_cancel(quote_id: str):
    openart.cancel_quote(quote_id)
    return {"cancelled": True}


@app.get("/api/models")
def video_models(refresh: bool = False):
    cfg = _s()
    result = [{**m, "available": not (note := providers.engine_problem(cfg, m["engine"])), "note": note}
              for m in providers.VIDEO_MODELS]
    connected = higgsfield.status()["connected"]
    remote_models = higgsfield.video_models(force=refresh) if connected else []
    if remote_models:
        result.extend(remote_models)
    else:
        result.append({
            "engine": "higgsfield",
            "id": "seedance_2_5",
            "name": "Seedance 2.5 · Higgsfield",
            "available": False,
            "note": ("Higgsfield is connected, but its image-to-video model list could not be loaded. Refresh status and models."
                     if connected else "Connect Higgsfield to load the video models available to your account."),
        })
    # The same Higgsfield models, rendered by the user's Claude chat through the RealWright MCP server.
    via_claude = [m for m in remote_models if m["id"] == claude_bridge.DEFAULT_MODEL] or [
        {"id": claude_bridge.DEFAULT_MODEL, "name": "Seedance 2.5 · Higgsfield"}]
    via_claude += [m for m in remote_models if m["id"] != claude_bridge.DEFAULT_MODEL]
    for m in via_claude:
        result.append({"engine": claude_bridge.ENGINE, "id": m["id"],
                       "name": m["name"].replace(" · Higgsfield", "") + " · Higgsfield via Claude chat",
                       "available": True, "note": ""})
    oa = openart.status()
    try:
        openart_models = openart.video_models(force=refresh) if oa["connected"] else []
    except openart.OpenArtError as exc:
        oa["note"] = str(exc)
        openart_models = []
    result.extend(openart_models)
    if not openart_models:
        result.append({"engine": "openart", "id": "", "name": "OpenArt · sign in to load models",
                       "available": False, "note": oa.get("note") or "No image-to-video models are available."})
    oa_mcp = openart_mcp.status()
    try:
        mcp_models = openart_mcp.video_models(force=refresh) if oa_mcp["connected"] else []
    except openart_mcp.OpenArtMCPError:
        mcp_models = []
    result.extend(mcp_models)
    if not mcp_models:
        result.append({"engine": "openart_mcp", "id": "", "name": "OpenArt MCP · connect to load models",
                       "available": False, "note": "Connect OpenArt MCP from Studio → Video models."})
    return result


# ── Higgsfield via Claude chat (the local MCP server calls these) ───────

def _bridge(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except claude_bridge.BridgeError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.get("/api/claude-bridge/takes")
def claude_bridge_list(request: Request, include_failed: bool = False):
    _require_local_studio_origin(request)
    return claude_bridge.listing(include_failed=include_failed)


@app.post("/api/claude-bridge/takes/{request_id}/claim")
def claude_bridge_claim(request_id: str, request: Request):
    _require_loopback(request)
    return _bridge(claude_bridge.claim, request_id)


@app.post("/api/claude-bridge/takes/{request_id}/upload_frame")
def claude_bridge_upload(request_id: str, request: Request, body: dict = Body(...)):
    _require_loopback(request)
    return _bridge(claude_bridge.upload_frame, request_id, str(body.get("upload_url") or ""),
                   str(body.get("content_type") or ""))


@app.post("/api/claude-bridge/takes/{request_id}/job")
def claude_bridge_job(request_id: str, request: Request, body: dict = Body(...)):
    _require_loopback(request)
    return _bridge(claude_bridge.note_job, request_id, str(body.get("higgsfield_job_id") or ""))


@app.post("/api/claude-bridge/takes/{request_id}/upload_audio")
def claude_bridge_upload_audio(request_id: str, request: Request, body: dict = Body(...)):
    _require_loopback(request)
    return _bridge(claude_bridge.upload_audio, request_id, str(body.get("upload_url") or ""),
                   str(body.get("content_type") or ""))


@app.post("/api/claude-bridge/takes/{request_id}/progress")
def claude_bridge_progress(request_id: str, request: Request, body: dict = Body(...)):
    _require_loopback(request)
    return _bridge(claude_bridge.progress, request_id, str(body.get("stage") or ""), body.get("percent"))


@app.post("/api/claude-bridge/takes/{request_id}/complete")
def claude_bridge_complete(request_id: str, request: Request, body: dict = Body(...)):
    _require_loopback(request)
    return _bridge(claude_bridge.complete, _s(), request_id, str(body.get("video_url") or ""),
                   str(body.get("higgsfield_job_id") or ""), str(body.get("model") or ""))


@app.post("/api/claude-bridge/takes/{request_id}/fail")
def claude_bridge_fail(request_id: str, request: Request, body: dict = Body(default={})):
    _require_loopback(request)
    return _bridge(claude_bridge.fail, request_id, str(body.get("error") or ""))


@app.post("/api/claude-bridge/takes/{request_id}/retry")
def claude_bridge_retry(request_id: str, request: Request):
    _require_local_studio_origin(request)
    return _bridge(claude_bridge.retry, request_id)


@app.delete("/api/claude-bridge/takes/{request_id}")
def claude_bridge_cancel(request_id: str, request: Request):
    _require_local_studio_origin(request)
    _bridge(claude_bridge.cancel, request_id)
    return {"ok": True}



@app.post("/api/image_preview")
async def image_preview(file: UploadFile = File(...)):
    data = await file.read(30 * 1024 * 1024 + 1)
    if len(data) > 30 * 1024 * 1024:
        raise HTTPException(413, "Choose a photo smaller than 30 MB")
    try:
        return Response(media.image_preview(data), media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except (OSError, ValueError) as exc:
        raise HTTPException(415, "This photo could not be opened. Try a JPEG, PNG, WebP or HEIC image.") from exc


@app.get("/sw.js")
def service_worker():
    return FileResponse(os.path.join(HERE, "static", "sw.js"), media_type="application/javascript",
                        headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@app.get("/api/mobile")
def mobile_config():
    return {"https_url": _s().get("mobile", {}).get("https_url", "")}


@app.get("/local-ca.crt")
def local_certificate():
    path = os.path.join(HERE, "static", "reelwright-local-ca.crt")
    if not os.path.isfile(path):
        _404("local HTTPS certificate")
    return FileResponse(path, media_type="application/x-x509-ca-cert", filename="Reelwright-Local-CA.crt")
