"""Studio settings: one JSON file under the data root, with defaults for a Windows PC."""

import copy
import math
import json
import os
import threading

from . import paths

REPO_ROOT = str(paths.REPO_ROOT)
DATA_ROOT = str(paths.data_root())
SETTINGS_PATH = os.path.join(DATA_ROOT, "settings.json")
LEGACY_SETTINGS = os.path.join(REPO_ROOT, "video_director_agent", "user_settings.json")

DEFAULTS = {
    "comfy_host": "127.0.0.1:8188",
    "ollama_host": "http://localhost:11434",
    "planner_model": "bonsai-2",
    "vision_model": "bonsai-2",
    # Default models for writing (bible draft, scenes, shots) and frame checks, as "<connection>:<model>"
    # ("ollama:<model>" = this PC). Empty: the Ollama planner/vision model above. See studio/cloud.py.
    "planner": "",
    "vision": "",
    # Dialogue voices: VoiceStudio running headless (service reelwright-voice). engine voices each line with an
    # acting direction; design_engine creates a character's reference voice from its description.
    "voices": {"host": "http://127.0.0.1:3900", "engine": "indextts2", "design_engine": "omnivoice",
               "language": "en", "emo_alpha": 0.75, "emotion": True, "min_match": 0.75, "tries": 3},
    # "ai_connections": the AI models page writes the list here (default: OpenAI and Gemini in cloud.py)
    "ffmpeg": "",
    "ffprobe": "",
    "candidates_per_shot": 4,
    "takes_per_shot": 2,
    # local takes whose faces drift from the character references are re-rendered with a new seed (free, GPU time)
    "likeness_rerolls": 2,
    "image": {"width": 1344, "height": 768},
    "video": {"width": 1024, "height": 576, "fps": 24},
    "flux": {
        "unet": "flux1-dev.safetensors",
        "weight_dtype": "fp8_e4m3fn",
        "clip_l": "clip_l.safetensors",
        "t5": "t5xxl_fp8_e4m3fn.safetensors",
        "vae": "ae.safetensors",
        "steps": 24,
        "guidance": 3.5,
        "sampler": "euler",
        "scheduler": "simple",
        "second_lora_scale": 0.75,
    },
    "flux2_klein": {
        "unet": "flux-2-klein-base-4b.safetensors",
        "clip": "qwen_3_4b.safetensors",
        "vae": "flux2-vae.safetensors",
        "steps": 30,
        "sampler": "euler",
        "guidance": 1.0,
    },
    "image_lora_presets": {
        "character_library/maryam_hknbln_zimage_v2.safetensors": {
            "trigger": "hknbln woman",
            "model_family": "zimage",
        },
        "character_library/hakon_hknvdo_zimage_v1.safetensors": {
            "trigger": "hknvdo man",
            "model_family": "zimage",
        },
        "character_library/tvapny_zimage_v1.safetensors": {
            "trigger": "tvapny woman",
            "model_family": "zimage",
        },
        "maryam_movie_actor_v1.safetensors": {
            "trigger": "mrvxwoman",
            "model_family": "flux2_klein",
        },
        "maryam_movie_actor_v2.safetensors": {
            "trigger": "mrvxwoman",
            "model_family": "flux2_klein",
        },
    },
    "zimage": {
        "unet": "z_image_turbo_bf16.safetensors",
        "clip": "qwen_3_4b.safetensors",
        "vae": "ae.safetensors",
        "steps": 8,
        "shift": 3.0,
    },
    "qwen_edit": {
        # First frames: Z-Image composition, then Qwen identity. Each Qwen pass reserves
        # one input for the composition; max_refs (up to 3 total inputs) includes it.
        "unet": "qwen_image_edit_2509_fp8_e4m3fn.safetensors",
        "clip": "qwen_2.5_vl_7b_fp8_scaled.safetensors",
        "vae": "qwen_image_vae.safetensors",
        "lora": "Qwen-Image-Edit-2509-Lightning-4steps-V1.0-bf16.safetensors",
        "steps": 4,
        "shift": 3.0,
        "max_refs": 3,
    },
    "qwen_2511": {
        # First frames drawn straight from the characters' photos (source "qwen_2511"). Settings from ComfyUI's
        # official Qwen-Image-Edit-2511 template; the default model has the 4-step Lightning LoRA fused in, so
        # lora stays empty. With the plain bf16/fp8 model set lora to the 2511 Lightning LoRA (or steps 40, cfg 4).
        "unet": "qwen_image_edit_2511_fp8_e4m3fn_scaled_lightning_comfyui_4steps_v1.0.safetensors",
        "clip": "qwen_2.5_vl_7b_fp8_scaled.safetensors",
        "vae": "qwen_image_vae.safetensors",
        "lora": "",
        "steps": 4, "cfg": 1.0, "shift": 3.1,
        "reference_method": "index_timestep_zero",
        "max_refs": 3,              # Qwen Edit reads at most three input images
    },
    "ltx": {
        "template": "video_director_agent/i2v_template.json",
        "max_seconds": 10,
        "first_frame_strength": 1.0,
        "end_frame_strength": 0.8,
        "id_lora": "ltx-2.3-id-lora-talkvid-3k.safetensors",
        "id_lora_strength": 1.0,
        "identity_guidance_scale": 3.0,
        "negative": "blurry, low quality, still frame, frozen motion, watermark, subtitles, "
                    "text on screen, deformed hands, extra fingers, background music, scene cut, jump cut, "
                    "camera cut, transition, new scene, different location, different person, reframing",
    },
    "infinitetalk": {                 # Wan 2.1 + InfiniteTalk: one face, mouth driven by the shot's voice
        "unet": "wan2.1_i2v_480p_14B_fp8_scaled.safetensors",
        "patch": "wan2.1_infiniteTalk_multi_fp16.safetensors",
        "lora": "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors",
        "clip": "umt5_xxl_fp8_e4m3fn_scaled.safetensors", "vae": "wan_2.1_vae.safetensors",
        "clip_vision": "clip_vision_h.safetensors", "audio_encoder": "wav2vec2-chinese-base_fp16.safetensors",
        "pixels": 399360,             # ~480x832 portrait / 832x480 landscape (the 480p model)
        "steps": 6, "shift": 8.0, "chunk": 81, "motion_frames": 9, "fps": 25, "max_seconds": 15,
    },
    "wan": {
        "high": "wan2.2_i2v_high_noise_14B_fp8_scaled.safetensors",
        "low": "wan2.2_i2v_low_noise_14B_fp8_scaled.safetensors",
        "high_lightning": "wan2.2_i2v_lightx2v_4steps_lora_v1_high_noise.safetensors",
        "low_lightning": "wan2.2_i2v_lightx2v_4steps_lora_v1_low_noise.safetensors",
        "text_encoder": "umt5_xxl_fp8_e4m3fn_scaled.safetensors",
        "vae": "wan_2.1_vae.safetensors",
        "width": 848,
        "height": 480,
        "fps": 16,
        # 6 steps on one schedule: 0-2 high-noise WITHOUT the speed LoRA at cfg motion_cfg (it lays out the motion;
        # the 4-step distill alone gives slow, small movement), 2-3 high-noise with it, 3-6 low-noise with it.
        "steps": 6,
        "motion_steps": 2,
        "motion_cfg": 2.0,          # 3.5 smeared limbs and made Wan repaint clothes from the prompt (A/B, 2026-11-30)
        "high_steps_end": 3,
        "high_lora_scale": 1.0,     # character LoRAs on the high-noise side (lower lost the faces in A/B tests)
        "interpolate": 2,           # RIFE doubles 16 fps to 32 fps in ComfyUI; ffmpeg's minterpolate warped fast limbs
        "interp_model": "rife_v4.26.safetensors",
        "shift": 8.0,               # 5.0 ghosted (double exposure) on walks across the frame with the motion pass (A/B 2026-12-01)
        "max_seconds": 5,
        "chain": True,              # a longer shot is built from chained clips (each segment's faces checked)
        "chain_max_seconds": 10,        # at most 2 pieces: past ~8 s light, room and faces drift; plan cuts instead
        "chain_segment_seconds": 5.0,   # each piece starts on a frame of the one before chosen for its faces
        "handover_window": 0.3,         # ...from the last 30% of the segment before
        "negative": "blurry, static, deformed, extra fingers, watermark, subtitles, text",
    },
    "wan_animate": {                  # Wan 2.2 Animate: the first frame performs a driving video's movement (SDPose)
        "unet": "wan2.2_animate_14B_int8_convrot.safetensors",
        "lora": "lightx2v_I2V_14B_480p_cfg_step_distill_rank64_bf16.safetensors",
        "clip_vision": "clip_vision_h.safetensors",
        "pose_model": "sdpose_wholebody_fp16.safetensors",
        "person_detector": "rt_detr_v4-x-hgnet_fp16.safetensors",
        "max_people": 2, "steps": 6, "cfg": 1.0, "shift": 5.0, "chunk": 77, "motion_frames": 5, "max_seconds": 20,
    },
    "ltx_lipsync": {
        "template": "workflows/ltx2.3_ia2v_api.json",
        "max_seconds": 10.5,
        "pixels": 983040,             # ~1536x640 at 2.4:1, ~720x1280 portrait
        "first_frame_strength": 1.0,
        "negative": "",               # "" = built-in: no scene cuts, no new people, no fades
    },
    "minimax_local": {
        "unet": "minimax_h3_fl2va_pruned_int8_convrot.safetensors",
        "clip": "qwen3vl_32b_minimax_h3_nvfp4_awq.safetensors",
        "video_vae": "minimax_h3_video_vae_int8_convrot.safetensors",
        "audio_vae": "minimax_h3_audio_vae_fp32.safetensors",
        "lora": "minimax_h3_fl2v_turbo_4step_v1.0_768p_comfyui_bf16.safetensors",
        "steps": 4, "width": 608, "height": 352, "max_seconds": 15,
    },
    "minimax": {
        "model": "MiniMax-Hailuo-2.3", "resolution": "768P",
        "api_key_env": "MINIMAX_API_KEY", "base_url": "https://api.minimax.io/v1",
        "poll_seconds": 5, "timeout_seconds": 1800, "max_seconds": 10,
    },
    # Agnes AI video (studio/agnes.py); the key is the "agnes" AI connection's. size applies to agnes-video-2.5
    # only (720P, 1080P, 1K or 2K); Flash is always 720P.
    "agnes": {
        "model": "agnes-video-2.5-flash", "size": "720P",
        "poll_seconds": 3, "timeout_seconds": 1800, "max_seconds": 12,
    },
    # Local engines remain the default; OpenArt needs a quote approval for each batch.
    "openart_budget": {"monthly_limit": 12000, "episode_limit": 2400, "reserve": 1800},
    "face_correction": {
        "model": "qwen_identity", "keep_dir": "", "codeformer_dir": "",
        "python": "", "fidelity": 0.8,
        "identity_unet": "minimax_h3_ref2va_pruned_int8_convrot.safetensors",
        "identity_lora": "h3_character_swap_v1.5.safetensors",
        "identity_turbo_lora": "minimax_h3_fl2v_turbo_8step_v1.0_768p_comfyui_bf16.safetensors",
    },
    # LatentSync 1.6. Guidance 2.0 scored clearly better lip-sync than the upstream 1.5 on A/B tests of this project's
    # clips (SyncNet confidence +33..72%) at the same speed; more steps cost ~60% more time for little gain.
    "lipsync": {"steps": 20, "guidance": 2.0, "seed": 1247},
    "loudness_lufs": -16,
    "continuity": {
        "punch_in_denoise": 0.32,   # low: keep the master's face, age and clothes; only re-sharpen
        # LTX tends to hard-cut to a new wide shot ~1 s into close-ups. Re-using the first frame as the
        # end guide pins the take to that picture (static-camera close/punch-in shots without an end frame).
        "anchor_end": True,
        "crop": {"medium": 0.62, "medium close-up": 0.46, "close-up": 0.34, "extreme close-up": 0.22,
                 "over-the-shoulder": 0.55, "two-shot": 0.7},
    },
    # Cloud first frames (Gemini/OpenAI accept several reference images). "views": up to per_character approved views
    # of each person as separate images, picked by framing; "turnaround": those views stitched into ONE image per
    # person (saves slots in crowded shots); "single": the old behaviour, one photo per person.
    "cloud_refs": {"mode": "views", "per_character": 3},
    "location_ref": {
        "enabled": True,
        "denoise": 0.82,
        "framings": ["extreme wide", "wide", "full", "medium wide", "medium", "two-shot"],
    },
}

_lock = threading.Lock()


def _deep_merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in (over or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _seed_from_legacy() -> dict:
    """First run: reuse what setup.ps1 already wrote for the legacy app."""
    seed = {}
    try:
        with open(LEGACY_SETTINGS, encoding="utf-8") as f:
            legacy = json.load(f)
    except (OSError, ValueError):
        return seed
    if legacy.get("comfyui_host"):
        seed["comfy_host"] = legacy["comfyui_host"]
    if legacy.get("ollama_host"):
        seed["ollama_host"] = legacy["ollama_host"]
    if legacy.get("ollama_model_creative"):
        seed["planner_model"] = legacy["ollama_model_creative"]
    if legacy.get("ollama_model_fast"):
        seed["vision_model"] = legacy["ollama_model_fast"]
    for src, dst in (("ffmpeg_path", "ffmpeg"), ("ffprobe_path", "ffprobe")):
        if legacy.get(src):
            seed[dst] = legacy[src]
    return seed


def load() -> dict:
    with _lock:
        os.makedirs(DATA_ROOT, exist_ok=True)
        user = {}
        if os.path.exists(SETTINGS_PATH):
            with open(SETTINGS_PATH, encoding="utf-8") as f:
                user = json.load(f)
        else:
            user = _seed_from_legacy()
            with open(SETTINGS_PATH, "w", encoding="utf-8") as f:
                json.dump(user, f, indent=2)
        s = _deep_merge(DEFAULTS, user)
    s["ffmpeg"] = paths.find_tool("ffmpeg", s["ffmpeg"])
    s["ffprobe"] = paths.find_tool("ffprobe", s["ffprobe"])
    # a bundled Linux ffmpeg needs its own libraries; children (ffmpeg, workers) inherit this
    os.environ.update(paths.tool_environment(s["ffmpeg"]))
    # the desktop supervisor picks the ports at start-up; these are never written to settings.json
    for key, variable in (("comfy_host", "REELWRIGHT_COMFY_HOST"), ("ollama_host", "REELWRIGHT_OLLAMA_HOST")):
        if os.environ.get(variable):
            s[key] = os.environ[variable]
    return s


def save(user_values: dict) -> dict:
    """Persist only what the user set (the defaults stay in code)."""
    with _lock:
        os.makedirs(DATA_ROOT, exist_ok=True)
        # may hold cloud API keys: owner-only
        fd = os.open(SETTINGS_PATH, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(user_values, f, indent=2)
        try:
            os.chmod(SETTINGS_PATH, 0o600)
        except OSError:
            pass
    return load()


def raw_user() -> dict:
    if os.path.exists(SETTINGS_PATH):
        with open(SETTINGS_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {}


def lipsync_params(cfg: dict) -> dict:
    """The LatentSync settings, each clamped to what the ComfyUI node accepts (bad values fall back to the defaults)."""
    import math
    raw = (cfg or {}).get("lipsync")
    if not isinstance(raw, dict):
        raw = {}
    defaults = DEFAULTS["lipsync"]

    def pick(key, kind, low, high):
        try:
            value = kind(raw.get(key, defaults[key]))
            if isinstance(raw.get(key), bool) or not math.isfinite(value):
                raise ValueError
        except (TypeError, ValueError, OverflowError):
            value = defaults[key]
        return max(low, min(high, value))
    return {"steps": pick("steps", int, 1, 100), "guidance": round(pick("guidance", float, 1.0, 3.0), 1),
            "seed": pick("seed", int, 0, 2**32 - 1)}


ASPECTS = {"16:9": (16, 9), "9:16": (9, 16), "1:1": (1, 1), "4:3": (4, 3), "3:4": (3, 4), "4:5": (4, 5),
           "3:2": (3, 2), "2:3": (2, 3)}


def sizes_for_aspect(aspect: str, s: dict | None = None) -> dict | None:
    """{"video": {width, height}, "image": {width, height}} at the project's aspect ratio with the configured pixel
    budget (1024x576 video becomes 576x1024 for 9:16), or None for an unknown aspect."""
    if aspect not in ASPECTS:
        return None
    s = s or DEFAULTS
    aw, ah = ASPECTS[aspect]
    out = {}
    for key, step in (("video", 16), ("image", 64)):
        area = int(s[key]["width"]) * int(s[key]["height"])
        out[key] = {"width": max(256, round(math.sqrt(area * aw / ah) / step) * step),
                    "height": max(256, round(math.sqrt(area * ah / aw) / step) * step)}
    return out


def for_episode(s: dict, episode: dict) -> dict:
    """Apply a project's portrait/landscape output sizes (and its dialogue-voice engine/language, e.g. a Persian
    film voiced with OmniVoice) without changing other projects."""
    if not episode.get('video') and not episode.get('image') and not episode.get('voices'):
        return s
    import math
    result = copy.deepcopy(s)
    if episode.get('voices'):
        result['voices'].update(episode['voices'])
    for key in ('video', 'image'):
        if episode.get(key):
            result[key].update(episode[key])
    if episode.get('video'):
        ratio = result['video']['width'] / result['video']['height']
        # Engines with their own render size keep their pixel budget but take the project's shape
        # (Wan needs multiples of 16, MiniMax H3 multiples of 32).
        for engine, step in (('minimax_local', 32), ('wan', 16)):
            size = result.get(engine)
            if not size or not size.get('width') or not size.get('height'):
                continue
            pixels = size['width'] * size['height']
            size['width'] = max(step, round(math.sqrt(pixels * ratio) / step) * step)
            size['height'] = max(step, round(math.sqrt(pixels / ratio) / step) * step)
    return result
