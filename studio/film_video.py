"""Beat-film video with LTX-2.3 (studio's ia2v workflow, workflows/ltx2.3_ia2v_api.json): picture + sound in, video
with that sound out. A beat where someone speaks on screen is driven by their voiced line, so the mouth follows it;
a silent beat gets the same model with silence (no talking mouths) and natural body motion. An end picture is added
as a guide on the last frame, so the clip lands on the next approved keyframe like Wan first-last-frame.

Portrait films render square on a blurred pad and are cropped back: at 9:16 LTX paints burned-in subtitles under
speech (lipsync_engine.square_portrait). Engines are module-level functions so tests can replace them.
"""
from __future__ import annotations

import copy
import json
import math
import os
import subprocess

from . import lipsync_engine, settings as settings_mod
from .comfy import Comfy

FPS = 24
MAX_SECONDS = 10.0


def _ffmpeg(s) -> str:
    return s.get("ffmpeg") or "ffmpeg"


def _run(cmd):
    p = subprocess.run(cmd, capture_output=True, text=True)
    if p.returncode != 0:
        raise RuntimeError(f"{os.path.basename(cmd[0])} failed: {p.stderr[-800:]}")
    return p.stdout


def render_size(s, portrait: bool, ratio: float = 16 / 9) -> tuple[int, int]:
    """(width, height) of the LTX render, multiples of 64, about ltx_lipsync.pixels; square for portrait films."""
    pixels = float(s["ltx_lipsync"].get("pixels", 983040))
    if portrait:
        side = max(512, round(math.sqrt(pixels) / 64) * 64)
        return side, side
    w = round(math.sqrt(pixels * ratio) / 64) * 64
    h = round(math.sqrt(pixels / ratio) / 64) * 64
    return w, h


def pad_square(s, src: str, dst: str) -> str:
    return lipsync_engine.pad_square({"ffmpeg": _ffmpeg(s)}, src, dst)


def silence(s, seconds: float, dst: str) -> str:
    _run([_ffmpeg(s), "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=mono", "-t", f"{seconds:.3f}", dst])
    return dst


def fit_audio(s, src: str, seconds: float, dst: str, delay: float = 0.15) -> str:
    """The voiced line placed a little after the clip starts and padded with silence to the clip length."""
    _run([_ffmpeg(s), "-y", "-v", "error", "-i", src, "-af",
          f"adelay={int(delay * 1000)}|{int(delay * 1000)},apad", "-t", f"{seconds:.3f}", "-ar", "48000", "-ac", "1", dst])
    return dst


def workflow(s, image_name: str, audio_name: str, prompt: str, seconds: float, seed: int, prefix: str,
             size: tuple[int, int], end_name: str | None = None, end_strength: float = 0.85) -> dict:
    """The ia2v graph with our prompt, size, length and seed; with end_name, the end picture guides the last frame
    of the first (motion) stage, and the refine stage upsamples the guide-cropped latent."""
    lt = s["ltx_lipsync"]
    with open(lipsync_engine.template(s), encoding="utf-8") as f:
        wf = copy.deepcopy(json.load(f))
    w, h = size
    wf["269"]["inputs"]["image"] = image_name
    wf["276"]["inputs"]["audio"] = audio_name
    wf["340:319"]["inputs"]["value"] = prompt
    wf["340:306"]["inputs"]["text"] = ["340:319", 0]                 # our prompt as written, no Gemma rewrite
    for node in ("340:345", "340:346", "340:347", "340:348", "340:349"):
        wf.pop(node, None)
    wf["340:314"]["inputs"]["text"] = lt.get("negative") or lipsync_engine.NEGATIVE
    wf["340:325"]["inputs"]["strength"] = float(lt.get("first_frame_strength", 1.0))
    wf["340:323"]["inputs"]["value"] = FPS
    wf["340:330"]["inputs"]["value"] = int(w)
    wf["340:324"]["inputs"]["value"] = int(h)
    wf["340:331"]["inputs"]["value"] = float(seconds)
    wf["340:286"]["inputs"]["noise_seed"] = int(seed)
    wf["340:285"]["inputs"]["noise_seed"] = int(seed) + 1
    wf["341"]["inputs"]["filename_prefix"] = prefix
    if end_name:
        wf["400"] = {"class_type": "LoadImage", "inputs": {"image": end_name}}
        wf["401"] = {"class_type": "ResizeImageMaskNode", "inputs": {
            **{k: v for k, v in wf["340:297"]["inputs"].items() if k != "input"}, "input": ["400", 0]}}
        wf["402"] = {"class_type": "ResizeImageMaskNode", "inputs": {
            **{k: v for k, v in wf["340:350"]["inputs"].items() if k != "input"}, "input": ["401", 0]}}
        wf["403"] = {"class_type": "LTXVPreprocess", "inputs": {**wf["340:334"]["inputs"], "image": ["402", 0]}}
        wf["404"] = {"class_type": "LTXVAddGuide", "inputs": {
            "positive": ["340:307", 0], "negative": ["340:307", 1], "vae": ["340:317", 2],
            "latent": ["340:325", 0], "image": ["403", 0], "frame_idx": -1, "strength": float(end_strength)}}
        wf["340:326"]["inputs"]["video_latent"] = ["404", 2]
        wf["340:315"]["inputs"]["positive"] = ["404", 0]
        wf["340:315"]["inputs"]["negative"] = ["404", 1]
        wf["340:292"]["inputs"]["positive"] = ["404", 0]
        wf["340:292"]["inputs"]["negative"] = ["404", 1]
        wf["340:295"]["inputs"]["samples"] = ["340:292", 2]          # refine without the guide frame
    return wf


def crop_portrait(s, src: str, dst: str, out_size: tuple[int, int]) -> str:
    """A square render back to the film's portrait frame (centre crop), sound kept."""
    w, h = out_size
    _run([_ffmpeg(s), "-y", "-v", "error", "-i", src, "-vf",
          f"crop=ih*{w}/{h}:ih,scale={w}:{h},setsar=1", "-c:v", "libx264", "-crf", "18", "-c:a", "aac", "-b:a",
          "192k", dst])
    return dst


def render_clip(s, prompt: str, first: str, last: str | None, seconds: float, seed: int, dest: str,
                out_size: tuple[int, int], voice: str | None = None, job=None) -> str:
    """One beat clip with LTX-2.3: `voice` drives the speaking mouth (else silence). Returns the mp4 (with sound)."""
    c = Comfy(s["comfy_host"])
    seconds = max(1.0, min(MAX_SECONDS, float(seconds)))
    portrait = out_size[0] < out_size[1]
    stem = os.path.splitext(os.path.basename(dest))[0]
    work = os.path.join(os.path.dirname(dest), "_ltx")
    os.makedirs(work, exist_ok=True)
    a = pad_square(s, first, os.path.join(work, f"{stem}_a.png")) if portrait else first
    b = (pad_square(s, last, os.path.join(work, f"{stem}_b.png")) if portrait else last) if last else None
    sound = os.path.join(work, f"{stem}.wav")
    fit_audio(s, voice, seconds, sound) if voice else silence(s, seconds, sound)
    wf = workflow(s, c.upload(a, f"film_{stem}_a.png"), c.upload(sound, f"film_{stem}.wav"), prompt, seconds, seed,
                  f"film/{stem}", render_size(s, portrait, out_size[0] / out_size[1]),
                  end_name=c.upload(b, f"film_{stem}_b.png") if b else None)
    if job is not None:
        from .locations3d import run_comfy
        res = run_comfy(job, c, wf)
    else:
        res = c.run(wf)
    raw = os.path.join(work, f"{stem}_raw.mp4")
    c.download(res["videos"][0], raw)
    return crop_portrait(s, raw, dest, out_size) if portrait else _copy(raw, dest)


def _copy(src, dst):
    import shutil
    shutil.copy(src, dst)
    return dst


def prompt_for(beat: dict, names: dict, look: str, speaking: list[str], gaze: str = "") -> str:
    """LTX prompt: the movement, who speaks (their mouth moves with the line), everyone else listening, and a
    living, natural performance (breathing, blinks, small weight shifts) instead of a frozen pose."""
    parts = [beat.get("motion") or beat.get("text") or ""]
    for d in beat.get("dialogue") or []:
        if d.get("speaker") in speaking:
            parts.append(f"{names.get(d['speaker'], d['speaker'])} speaks the line \"{d.get('line')}\" "
                         f"{('(' + d['emotion'] + ')') if d.get('emotion') else ''}, lips moving with the words.")
    if gaze:
        parts.append(gaze)
    quiet = [names.get(c, c) for c in beat.get("present") or [] if c not in speaking]
    if quiet:
        parts.append(", ".join(quiet) + (" listens" if speaking else " stays silent") + ", mouth closed.")
    parts.append("Natural, lifelike acting: breathing, blinking, small shifts of weight and head, eyes alive. "
                 "Static camera unless stated. Same people, same room, no cuts, no text. " + (look or ""))
    return " ".join(p.strip() for p in parts if p and p.strip())


# ── Vivix W1 on OpenArt (cloud, credits) ───────────────────────────────

VIVIX = "vivix-w1"
VIVIX_SECONDS = 5            # the model's shortest clip
MAX_SPEEDUP = 1.4            # a move is played at most this much faster to fit its beat (more looks sped up)


def vivix_quote(aspect: str) -> int:
    from . import openart_mcp
    return int(openart_mcp.model_quote(VIVIX, openart_mcp.quote_params(VIVIX, VIVIX_SECONDS, aspect))
               ["credits_per_generation"])


def fit_clip(s, src: str, dest: str, want: float, move: bool, out_size: tuple[int, int]) -> float:
    """A 5 s Vivix clip fitted to its beat: a hold is trimmed to `want`; a move (it must land on the next picture)
    is sped up to `want` but never more than MAX_SPEEDUP. Returns the clip's seconds."""
    have = VIVIX_SECONDS
    try:
        out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
                             capture_output=True, text=True).stdout.strip()
        have = float(out) or have
    except ValueError:
        pass
    w, h = out_size
    if move:
        length = max(float(want), have / MAX_SPEEDUP)
        vf = f"setpts=PTS*{length / have:.4f},scale={w}:{h},setsar=1"
        _run([_ffmpeg(s), "-y", "-v", "error", "-i", src, "-vf", vf, "-an", "-c:v", "libx264", "-crf", "18", dest])
    else:
        length = max(1.0, min(float(want), have))
        _run([_ffmpeg(s), "-y", "-v", "error", "-i", src, "-t", f"{length:.3f}", "-vf", f"scale={w}:{h},setsar=1",
              "-an", "-c:v", "libx264", "-crf", "18", dest])
    return round(length, 2)


def render_vivix(job, s, prompt: str, first: str, last: str | None, seconds: float, dest: str,
                 out_size: tuple[int, int]) -> float:
    """One beat clip with Vivix W1 through the studio's OpenArt MCP connection (spends credits). Returns seconds."""
    from . import openart_mcp
    aspect = "9:16" if out_size[0] < out_size[1] else "16:9" if out_size[0] > out_size[1] else "1:1"
    work = os.path.join(os.path.dirname(dest), "_vivix")
    raw, _, _ = openart_mcp.generate(job, first, prompt, VIVIX, VIVIX_SECONDS, aspect, work, end_frame=last or "")
    return fit_clip(s, raw, dest, seconds, bool(last), out_size)
