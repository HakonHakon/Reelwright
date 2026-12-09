"""ffmpeg / image helpers: fitting uploads, last frames, QC, animatic, final cut, SRT, EDL."""

import io
import math
import json
import os
import subprocess
import tempfile
from functools import lru_cache

from PIL import Image, ImageOps

try:
    from pillow_heif import register_heif_opener
    register_heif_opener()
except ImportError:
    pass


class MediaError(RuntimeError):
    pass


def _run(cmd: list[str]) -> str:
    kwargs = {"capture_output": True, "text": True}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000  # CREATE_NO_WINDOW
    p = subprocess.run(cmd, **kwargs)
    if p.returncode != 0:
        raise MediaError(f"{os.path.basename(cmd[0])} failed: {p.stderr[-1500:]}")
    return p.stdout


def probe(ffprobe: str, path: str) -> dict:
    out = _run([ffprobe, "-v", "quiet", "-print_format", "json", "-show_format", "-show_streams", path])
    data = json.loads(out)
    v = next((s for s in data.get("streams", []) if s.get("codec_type") == "video"), {})
    fps = 0.0
    if v.get("r_frame_rate") and v["r_frame_rate"] != "0/0":
        n, d = v["r_frame_rate"].split("/")
        fps = float(n) / float(d or 1)
    return {
        "duration": float(data.get("format", {}).get("duration") or 0),
        "video_duration": float(v.get("duration") or data.get("format", {}).get("duration") or 0),
        "has_audio": any(s.get("codec_type") == "audio" for s in data.get("streams", [])),
        "width": int(v.get("width") or 0), "height": int(v.get("height") or 0), "fps": fps,
    }


# ── Images ──────────────────────────────────────────────────────────────

def fit_image(src: str, dst: str, width: int, height: int, crop: dict | None = None,
              fit: str = "cover") -> str:
    """Fit a photo into a frame, optionally preserving its full image or cropping to fill."""
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    W, H = im.size
    if fit == "contain":
        im.thumbnail((width, height), Image.Resampling.LANCZOS)
        canvas = Image.new("RGB", (width, height), (18, 18, 18))
        canvas.paste(im, ((width - im.width) // 2, (height - im.height) // 2))
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        canvas.save(dst)
        return dst
    if fit != "cover":
        raise ValueError("Fit must be 'cover' or 'contain'")
    target = width / height
    if crop:
        if not isinstance(crop, dict) or not all(k in crop for k in ("x", "y", "w", "h")):
            raise ValueError("Crop must contain x, y, w and h")
        crop = {k: float(crop[k]) for k in ("x", "y", "w", "h")}
        if (not all(math.isfinite(v) for v in crop.values()) or
                crop["x"] < 0 or crop["y"] < 0 or crop["w"] <= 0 or crop["h"] <= 0 or
                crop["x"] + crop["w"] > 1.00001 or crop["y"] + crop["h"] > 1.00001):
            raise ValueError("Crop is outside the photo")
        box = (int(crop["x"] * W), int(crop["y"] * H), int((crop["x"] + crop["w"]) * W), int((crop["y"] + crop["h"]) * H))
        if box[2] <= box[0] or box[3] <= box[1]:
            raise ValueError("Crop is too small")
        im = im.crop(box)
        W, H = im.size
    if W / H > target:
        nw = int(H * target)
        im = im.crop(((W - nw) // 2, 0, (W - nw) // 2 + nw, H))
    else:
        nh = int(W / target)
        im = im.crop((0, (H - nh) // 2, W, (H - nh) // 2 + nh))
    im = im.resize((width, height), Image.LANCZOS)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    im.save(dst)
    return dst


def size_image(path: str, width: int, height: int) -> str:
    """Crop and resize a generated image to the project frame."""
    with Image.open(path) as image:
        if ImageOps.exif_transpose(image).size == (width, height):
            return path
    with tempfile.TemporaryDirectory(dir=os.path.dirname(path)) as folder:
        sized = os.path.join(folder, os.path.basename(path))
        fit_image(path, sized, width, height)
        os.replace(sized, path)
    return path


def size_video(ffmpeg: str, ffprobe: str, path: str, width: int, height: int) -> dict:
    """Fit a generated take to the project canvas while retaining the picture and sound."""
    info = probe(ffprobe, path)
    if not info["width"] or not info["height"] or not info["duration"]:
        raise MediaError("The model returned no playable video.")
    if (info["width"], info["height"]) == (width, height):
        return info
    with tempfile.TemporaryDirectory(dir=os.path.dirname(path)) as folder:
        sized = os.path.join(folder, "take.mp4")
        filters = (f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                   f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1")
        _run([ffmpeg, "-v", "error", "-y", "-i", path, "-map", "0:v:0", "-map", "0:a?",
              "-vf", filters, "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
              "-c:a", "aac", "-movflags", "+faststart", sized])
        output = probe(ffprobe, sized)
        if (output["width"], output["height"]) != (width, height):
            raise MediaError("Could not resize the take to the project frame size.")
        os.replace(sized, path)
    return output


POSITION_X = {"left": 0.32, "center": 0.5, "right": 0.68, "background": 0.5, "foreground": 0.5}


# How tall the face is in a punch-in, as a share of the frame height (eyes sit in the upper third).
FACE_SHARE = {"extreme close-up": 0.60, "close-up": 0.36, "medium close-up": 0.24, "medium": 0.15}
MAX_PUNCH_SCALE = 4.5      # beyond this the redraw cannot restore detail: render the shot fresh instead


def face_punch_box(size: tuple[int, int], face: tuple[int, int, int, int], framing: str, width: int, height: int):
    """(crop box, enlargement) that frames `face` (x, y, w, h in the master) for `framing` at the output aspect,
    or None when the framing is not a face framing."""
    share = FACE_SHARE.get((framing or "").lower())
    if not share:
        return None
    W, H = size
    fx, fy, fw, fh = face
    ch = fh / share
    cw = ch * width / height
    if cw > W:                                   # the master is too narrow for this aspect: use its full width
        cw = W; ch = cw * height / width
    if ch > H:
        ch = H; cw = ch * width / height
    cx = fx + fw / 2
    eyes = fy + fh * 0.42
    x0 = min(max(0.0, cx - cw / 2), W - cw)
    y0 = min(max(0.0, eyes - ch * (0.5 if share >= 0.5 else 0.36)), H - ch)
    box = (int(x0), int(y0), int(x0 + cw), int(y0 + ch))
    return box, height / max(1.0, ch)


def crop_to(src: str, dst: str, box, width: int, height: int) -> str:
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    im = im.crop(box).resize((width, height), Image.LANCZOS)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    im.save(dst)
    return dst


def punch_crop(src: str, dst: str, width: int, height: int, fraction: float, position: str = "center",
               y_center: float = 0.42) -> str:
    """Crop a closer framing out of a master frame (same aspect), centred on the character's screen side."""
    im = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
    W, H = im.size
    cw = max(16, int(W * fraction))
    ch = int(cw * height / width)
    if ch > H:
        ch = H
        cw = int(ch * width / height)
    cx = POSITION_X.get((position or "center").lower(), 0.5) * W
    cy = y_center * H
    x0 = int(min(max(0, cx - cw / 2), W - cw))
    y0 = int(min(max(0, cy - ch / 2), H - ch))
    im = im.crop((x0, y0, x0 + cw, y0 + ch)).resize((width, height), Image.LANCZOS)
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    im.save(dst)
    return dst


def last_frame(ffmpeg: str, video: str, dst: str) -> str:
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    _run([ffmpeg, "-y", "-sseof", "-0.25", "-i", video, "-frames:v", "1", "-update", "1", dst])
    if not os.path.exists(dst):
        raise MediaError(f"could not extract last frame of {video}")
    return dst


def frame_at(ffmpeg: str, video: str, dst: str, seconds: float) -> str:
    """One still at `seconds` into the video (used to check a take's faces against the character references)."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    _run([ffmpeg, "-y", "-ss", f"{max(0.0, seconds):.2f}", "-i", video, "-frames:v", "1", "-update", "1", dst])
    if not os.path.exists(dst):
        raise MediaError(f"could not extract a frame of {video} at {seconds:.2f}s")
    return dst


def scene_cuts(ffmpeg: str, video: str, threshold: float = 0.3) -> list[float]:
    """Times (s) where the picture jumps to a different shot. A take is one shot, so any cut means the model made its
    own edit: measured on MiniMax-H3 (Dangerous Chemistry S01_SH01), a cut 0.04 s in replaced the approved first
    frame with a new composition whose faces came from text. Pans and moving people stay under 0.3."""
    import re as _re
    kwargs = {"capture_output": True, "text": True}
    if os.name == "nt":
        kwargs["creationflags"] = 0x08000000
    p = subprocess.run([ffmpeg, "-hide_banner", "-i", video, "-an", "-vf",
                        f"select='gt(scene,{threshold})',showinfo", "-f", "null", "-"], **kwargs)
    return [round(float(x), 2) for x in _re.findall(r"pts_time:([0-9.]+)", p.stderr or "")]


def trim_letterbox(path: str, dark: int = 18, min_bar: float = 0.015) -> bool:
    """Remove black bars a model painted around a picture ("cinematic" letterbox): crop the near-black edge rows and
    columns, then crop to the original aspect ratio and scale back to the original size. True if it changed."""
    import numpy as np
    from PIL import Image
    with Image.open(path) as im:
        rgb = im.convert("RGB")
    a = np.asarray(rgb.convert("L"), dtype=np.float32)
    h, w = a.shape
    rows = a.max(axis=1) <= dark           # a bar row is uniformly near black (max, so a dim scene is not a bar)
    cols = a.max(axis=0) <= dark

    def run(mask):
        n = 0
        for v in mask:
            if not v:
                break
            n += 1
        return n
    top, bottom, left, right = run(rows), run(rows[::-1]), run(cols), run(cols[::-1])
    if max(top, bottom) < h * min_bar and max(left, right) < w * min_bar:
        return False
    if top + bottom > h * 0.4 or left + right > w * 0.4:
        return False                           # mostly black: a night scene, not bars
    box = [left, top, w - right, h - bottom]
    bw, bh = box[2] - box[0], box[3] - box[1]
    target = w / h
    if bw / bh > target:                        # too wide now: trim the sides to the original aspect
        nw = round(bh * target); box[0] += (bw - nw) // 2; box[2] = box[0] + nw
    else:
        nh = round(bw / target); box[1] += (bh - nh) // 2; box[3] = box[1] + nh
    rgb.crop(tuple(box)).resize((w, h), Image.LANCZOS).save(path)
    return True


# ── QC ──────────────────────────────────────────────────────────────────

def qc_video(path: str, expected_seconds: float, actual_seconds: float) -> list[str]:
    """Cheap automatic flags: black, frozen, wrong length."""
    flags = []
    if expected_seconds and abs(actual_seconds - expected_seconds) > 0.6:
        flags.append(f"length {actual_seconds:.1f}s, expected {expected_seconds:.1f}s")
    try:
        import cv2
        import numpy as np
    except ImportError:
        return flags
    cap = cv2.VideoCapture(path)
    n = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    if n <= 0:
        cap.release()
        return flags + ["unreadable video"]
    idxs = sorted({int(i * (n - 1) / 11) for i in range(12)})
    frames = []
    for i in idxs:
        cap.set(cv2.CAP_PROP_POS_FRAMES, i)
        ok, fr = cap.read()
        if ok:
            frames.append(cv2.resize(cv2.cvtColor(fr, cv2.COLOR_BGR2GRAY), (160, 90)).astype("float32"))
    cap.release()
    if not frames:
        return flags + ["unreadable video"]
    if np.mean([f.mean() for f in frames]) < 10:
        flags.append("mostly black")
    diffs = [float(np.abs(a - b).mean()) for a, b in zip(frames, frames[1:])]
    if diffs and max(diffs) < 1.5:
        flags.append("frozen / almost no motion")
    # A take that jumps to another picture (LTX sometimes cuts mid-shot) breaks continuity.
    if diffs:
        base = sorted(diffs)[len(diffs) // 2] or 1.0
        if max(diffs) > 35 and max(diffs) > 4 * base:
            flags.append("cut / jump inside the take")
    if len(frames) > 2 and float(np.abs(frames[0] - frames[-1]).mean()) > 45:
        flags.append("ends far from the first frame (drift)")
    return flags


# ── Cut ─────────────────────────────────────────────────────────────────

def audio_peaks(ffmpeg, path):
    stat = os.stat(path)
    return _audio_peaks(ffmpeg, path, stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=32)
def _audio_peaks(ffmpeg, path, modified, size):
    import numpy as np
    result = subprocess.run([ffmpeg, '-v', 'error', '-i', path, '-vn', '-ac', '1', '-ar', '2000',
                             '-f', 's16le', '-'], capture_output=True)
    if result.returncode:
        raise MediaError('Could not read the audio waveform')
    samples = np.abs(np.frombuffer(result.stdout, dtype='<i2').astype(np.float32))
    peaks = np.array([part.max() if part.size else 0 for part in np.array_split(samples, 512)])
    return np.round(peaks / max(1, float(peaks.max())), 4).tolist()

def normalize_clip(ffmpeg: str, ffprobe: str, src: str, dst: str, trim_in: float, trim_out: float,
                   width: int, height: int, fps: int, lufs: float) -> float:
    """Re-encode one take to the common format (size, fps, stereo 48 kHz, loudness). Returns duration."""
    info = probe(ffprobe, src)
    dur = max(0.2, info["duration"] - float(trim_in or 0) - float(trim_out or 0))
    vf = (f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
          f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,fps={fps},format=yuv420p")
    cmd = [ffmpeg, "-y", "-ss", f"{float(trim_in or 0):.3f}", "-t", f"{dur:.3f}", "-i", src]
    if info["has_audio"]:
        cmd += ["-map", "0:v:0", "-map", "0:a:0", "-af",
                f"loudnorm=I={lufs}:TP=-1.5:LRA=11,aresample=48000,aformat=channel_layouts=stereo"]
    else:
        cmd += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo",
                "-map", "0:v:0", "-map", "1:a:0"]
    cmd += ["-vf", vf, "-c:v", "libx264", "-preset", "medium", "-crf", "18",
            "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-shortest", dst]
    _run(cmd)
    return probe(ffprobe, dst)["duration"]


def concat(ffmpeg: str, clips: list[str], dst: str) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as f:
        for c in clips:
            f.write("file '" + os.path.abspath(c).replace("\\", "/").replace("'", "'\\''") + "'\n")
        listfile = f.name
    try:
        _run([ffmpeg, "-y", "-f", "concat", "-safe", "0", "-i", listfile, "-c", "copy",
              "-movflags", "+faststart", dst])
    finally:
        os.unlink(listfile)
    return dst


def add_music(ffmpeg: str, video: str, music: str, dst: str, volume: float, duck: bool) -> str:
    if duck:
        fc = (f"[0:a]asplit=2[dlg][sc];[1:a]volume={volume}[m];"
              f"[m][sc]sidechaincompress=threshold=0.05:ratio=8:attack=20:release=400[md];"
              f"[dlg][md]amix=inputs=2:duration=first:normalize=0[a]")
    else:
        fc = f"[1:a]volume={volume}[m];[0:a][m]amix=inputs=2:duration=first:normalize=0[a]"
    _run([ffmpeg, "-y", "-i", video, "-stream_loop", "-1", "-i", music, "-filter_complex", fc,
          "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", dst])
    return dst




# ── Text exports ────────────────────────────────────────────────────────

def _srt_time(t: float) -> str:
    ms = int(round(t * 1000))
    h, ms = divmod(ms, 3600000)
    m, ms = divmod(ms, 60000)
    s, ms = divmod(ms, 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt(entries: list[tuple[float, float, str]]) -> str:
    """entries: (start, end, text)."""
    out = []
    for i, (a, b, text) in enumerate(entries, 1):
        out.append(f"{i}\n{_srt_time(a)} --> {_srt_time(b)}\n{text}\n")
    return "\n".join(out)


def _tc(seconds: float, fps: int) -> str:
    f = int(round(seconds * fps))
    h, f = divmod(f, 3600 * fps)
    m, f = divmod(f, 60 * fps)
    s, f = divmod(f, fps)
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


def edl(title: str, events: list[dict], fps: int) -> str:
    """CMX3600. events: {clip, src_in, duration}. Resolve relinks by clip name."""
    lines = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
    rec = 0.0
    for i, ev in enumerate(events, 1):
        sin, dur = float(ev["src_in"]), float(ev["duration"])
        lines.append(f"{i:03d}  AX       B     C        {_tc(sin, fps)} {_tc(sin + dur, fps)} "
                     f"{_tc(rec, fps)} {_tc(rec + dur, fps)}")
        lines.append(f"* FROM CLIP NAME: {ev['clip']}")
        lines.append("")
        rec += dur
    return "\n".join(lines)



def image_preview(data: bytes) -> bytes:
    """Browser-readable, correctly oriented preview, including iPhone HEIC photos."""
    with Image.open(io.BytesIO(data)) as original:
        image = ImageOps.exif_transpose(original).convert("RGB")
        image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
        output = io.BytesIO()
        image.save(output, format="JPEG", quality=90)
        return output.getvalue()


def to_frame_rate(fps, source_fps=None):
    """ffmpeg filter that brings video to `fps` frames per second.

    A source slower than the project (a 24 fps take, LatentSync's 25 fps result) used to reach 30 fps by repeating
    frames, which makes motion stutter several times a second; it is interpolated (motion compensated) instead.
    A source at the project rate or faster keeps the exact frame-picking `fps` filter."""
    if source_fps and source_fps < fps - .01:
        return f'setpts=PTS-STARTPTS,minterpolate=fps={fps}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1'
    return f'fps={fps}:start_time=0'
