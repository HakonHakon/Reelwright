"""Film-tab cut data, editor validation, and an adapter to the existing FFmpeg timeline renderer."""
from __future__ import annotations

import copy
import math
import os
import time
import uuid

from . import beatfilm, media, store, timeline


def _duration(value, label, low=0.0, high=36000.0):
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{label} must be a number") from None
    if not math.isfinite(number) or number < low or number > high:
        raise ValueError(f"{label} must be between {low:g} and {high:g} seconds")
    return number


def _clip_for(beat, file=None):
    clip = beat.get("clip") or {}
    file = file or clip.get("file")
    if not file:
        return None
    choices = beatfilm.clip_history(beat)
    return next((c for c in choices if c.get("file") == file), None)


def initial(film):
    """Create the first editable cut from each beat's currently selected clip."""
    segments, offset, dialogue = [], 0.0, []
    for sc, _, beat in beatfilm.beats(film):
        clip = beat.get("clip") or {}
        if not clip.get("file"):
            continue
        start = clip.get("trim_in_manual", 1.0 / beatfilm.FPS_OUT if clip.get("to") else 0.0)
        end = clip.get("trim_manual") if clip.get("trim_manual") is not None else clip.get("trim")
        duration = float(clip.get("seconds") or 2.0)
        end = min(float(end), duration) if end is not None else duration
        if end <= start:
            start, end = 0.0, duration
        if segment := beat.get("_cut_span"):
            start, end = segment["in"], segment["out"]
            offset += float(segment.get("gap") or 0)
        segments.append({"id": f"seg_{beat['id']}", "beat": beat["id"], "file": clip["file"],
                         "in": round(start, 3), "out": round(end, 3), "gap": 0.0})
        for index, line in enumerate(beat.get("dialogue") or []):
            text = str(line.get("line") or "").strip()
            if not text:
                continue
            audio_duration = beatfilm.duration_of(store.abs_media(line["audio"])) if line.get("audio") and \
                os.path.isfile(store.abs_media(line["audio"])) else 0
            line_duration = min(max(audio_duration, min(1.0, len(text) / 13)), max(0.4, end - start))
            dialogue.append({"id": f"line_{beat['id']}_{index}", "beat": beat["id"], "index": index,
                             "speaker": line.get("speaker", ""), "text": text, "audio": line.get("audio"),
                             "start": round(offset + float(line.get("start", 0.2)), 3),
                             "duration": round(line_duration, 3)})
        offset += (end - start)
    music = film.get("music") or {}
    return {"revision": 0, "segments": segments, "dialogue": dialogue,
            "music": {"file": music.get("file"), "tags": music.get("tags", ""), "volume": 0.35, "duck": True,
                      "source_in": 0, "start_frame": 0},
            "titles": [], "made": None}


def current(film):
    saved = film.get("cut")
    if not isinstance(saved, dict) or not isinstance(saved.get("segments"), list):
        return initial(film)
    cut = copy.deepcopy(saved)
    cut.setdefault("revision", 0)
    old_lines = {line["id"]: line for line in cut.get("dialogue") or []}
    dialogue = initial({**film, "scenes": _cut_scene_order(film, cut["segments"])})["dialogue"]
    for line in dialogue:
        old = old_lines.get(line["id"])
        if old and (line["speaker"], line["text"]) == (old["speaker"], old["text"]):
            line.update(start=old["start"], duration=old["duration"])
    cut["dialogue"] = dialogue
    cut.setdefault("music", initial(film)["music"])
    cut["music"].setdefault("source_in", 0)
    cut["music"].setdefault("start_frame", 0)
    cut.setdefault("titles", [])
    cut.setdefault("made", None)
    return cut


def replace_take(episode, beat_id, revision, cfg):
    film = beatfilm.normalize(episode.get("film"))
    try:
        _, _, beat = beatfilm.find_beat(film, beat_id)
    except KeyError as exc:
        raise ValueError("Unknown shot") from exc
    cut = current(film)
    cut["revision"] = revision
    row = next((item for item in cut["segments"] if item["beat"] == beat_id), None)
    clip = beat.get("clip") or {}
    if not row or not clip.get("file"):
        raise ValueError("Choose a take for a shot already in the cut")
    duration = row["out"] - row["in"]
    start = clip.get("trim_in_manual", 1.0 / beatfilm.FPS_OUT if clip.get("to") else 0)
    if clip.get("trim_manual") is not None and start + duration > clip["trim_manual"] + .001:
        raise ValueError("The take trim is shorter than the cut segment. Adjust it in Timeline first.")
    row.update(file=clip["file"], **{"in": start, "out": start + duration})
    return validate(episode, cut, cfg)


def _cut_scene_order(film, segments):
    """Use the saved cut's order and trims when placing new dialogue."""
    by_id = {b["id"]: b for _, _, b in beatfilm.beats(film)}
    beats = []
    for segment in segments:
        beat = by_id.get(segment["beat"])
        if beat:
            beats.append({**beat, "_cut_span": segment})
    return [{"beats": beats}]


def view(episode, cfg):
    film = beatfilm.normalize(episode.get("film"))
    cut = current(film)
    music_files = []
    for item in [film.get("music", {}).get("file"), (film.get("cut") or {}).get("music", {}).get("file"),
                 (episode.get("music") or {}).get("file"), *(film.get("music_library") or []),
                 *episode.get("audio_assets", [])]:
        if item and item not in music_files and os.path.isfile(store.abs_media(item)):
            music_files.append(item)
    beats = {b["id"]: {"text": b["text"], "duration": b["duration"]} for _, _, b in beatfilm.beats(film)}
    used = {segment["beat"] for segment in cut["segments"]}
    available = [segment for segment in initial(film)["segments"] if segment["beat"] not in used]
    return {"cut": cut, "fps": int(cfg.get("video", {}).get("fps", 24)), "beats": beats,
            "music_files": music_files, "available_segments": available}


def validate(episode, body, cfg):
    if not isinstance(body, dict):
        raise ValueError("Provide cut settings")
    film = beatfilm.normalize(episode.get("film"))
    old = current(film)
    if type(body.get("revision")) is not int or body["revision"] != old["revision"]:
        raise ValueError("The Film cut changed in another window. Reload before saving.")
    by_id = {b["id"]: b for _, _, b in beatfilm.beats(film)}
    raw_segments = body.get("segments")
    if not isinstance(raw_segments, list) or len(raw_segments) > 300:
        raise ValueError("Provide up to 300 cut segments")
    segments, ids, beats_used = [], set(), set()
    for row in raw_segments:
        if not isinstance(row, dict):
            raise ValueError("Each cut segment needs a beat and clip")
        sid = str(row.get("id") or "")
        bid = str(row.get("beat") or "")
        if not sid or sid in ids or bid not in by_id or bid in beats_used:
            raise ValueError("Cut segments need unique ids and one segment per known beat")
        ids.add(sid); beats_used.add(bid)
        clip = _clip_for(by_id[bid], row.get("file"))
        if not clip or not os.path.isfile(store.abs_media(clip["file"])):
            raise ValueError(f"{bid}: choose one of its saved clips")
        try:
            source_duration = media.probe(cfg["ffprobe"], store.abs_media(clip["file"]))["video_duration"]
        except (KeyError, ValueError, media.MediaError) as exc:
            raise ValueError(f"{bid}: the selected clip could not be read") from exc
        start = _duration(row.get("in", 0), "Clip in point")
        end = _duration(row.get("out", source_duration), "Clip out point", low=0.001)
        gap = _duration(row.get("gap", 0), "Gap before clip", high=30)
        if not math.isfinite(source_duration) or source_duration <= 0 or end <= start or end > source_duration + 0.05:
            raise ValueError(f"{bid}: clip in/out points must fit the source duration")
        segments.append({"id": sid[:64], "beat": bid, "file": clip["file"], "in": round(start, 3),
                         "out": round(end, 3), "gap": round(gap, 3)})
    if not segments:
        raise ValueError("Add at least one video segment to the cut")
    fps = int(cfg.get("video", {}).get("fps", 24))
    total = sum(x["out"] - x["in"] + x["gap"] for x in segments)
    raw_dialogue = body.get("dialogue", [])
    dialogue, seen_lines = [], set()
    if not isinstance(raw_dialogue, list) or len(raw_dialogue) > 300:
        raise ValueError("Provide up to 300 dialogue placements")
    for row in raw_dialogue:
        if not isinstance(row, dict):
            raise ValueError("Dialogue placements must be objects")
        bid, index = str(row.get("beat") or ""), row.get("index")
        if bid not in by_id or type(index) is not int or index < 0 or index >= len(by_id[bid].get("dialogue") or []):
            raise ValueError("Dialogue placement refers to an unknown line")
        key = (bid, index)
        if key in seen_lines:
            raise ValueError("Each dialogue line can be placed once")
        seen_lines.add(key)
        original = by_id[bid]["dialogue"][index]
        start = _duration(row.get("start"), "Dialogue start", high=total)
        duration = _duration(row.get("duration", 1), "Dialogue length", low=0.05, high=total)
        dialogue.append({"id": f"line_{bid}_{index}", "beat": bid, "index": index,
                         "speaker": str(original.get("speaker") or ""), "text": str(original.get("line") or ""),
                         "audio": original.get("audio"), "start": round(start, 3), "duration": round(duration, 3)})
    music = body.get("music") or {}
    if not isinstance(music, dict):
        raise ValueError("Provide music settings")
    file = music.get("file") or None
    available = {x for x in [(episode.get("music") or {}).get("file"), (film.get("music") or {}).get("file"),
                             *(film.get("music_library") or []), *episode.get("audio_assets", [])] if x}
    if file and file not in available:
        raise ValueError("Choose music uploaded to this episode")
    if file:
        info = media.probe(cfg["ffprobe"], store.abs_media(file))
        if not info["has_audio"] or not math.isfinite(info["duration"]) or info["duration"] <= 0:
            raise ValueError("Choose a playable audio file")
    tags = str(music.get("tags") or "")[:300]
    volume = _duration(music.get("volume", 0.35), "Music volume", high=2)
    source_in = round(_duration(music.get("source_in", 0), "Soundtrack source in") * fps) / fps
    start_frame = music.get("start_frame", 0)
    if type(start_frame) is not int or not 0 <= start_frame < max(1, round(total * fps)):
        raise ValueError("Soundtrack start frame must be inside the cut")
    if file and source_in >= info["duration"]:
        raise ValueError("Soundtrack source in must be inside the audio")
    duck = music.get("duck", True)
    if not isinstance(duck, bool):
        raise ValueError("Music ducking must be on or off")
    raw_titles = body.get("titles", [])
    if not isinstance(raw_titles, list):
        raise ValueError("Titles must be a list")
    title_frames = []
    for t in raw_titles:
        if not isinstance(t, dict):
            raise ValueError("Titles must be objects")
        title_frames.append({**t, "start_frame": round(_duration(t.get("start", 0), "Title start", high=total) * fps),
                             "frames": max(1, round(_duration(t.get("duration", 2), "Title length", low=0.05) * fps))})
    titles = timeline.parse_titles(title_frames)
    title_data = [{"id": t["id"], "text": t["text"], "start": round(t["start_frame"] / fps, 3),
                   "duration": round(t["frames"] / fps, 3), "x": t["x"], "y": t["y"], "size": t["size"],
                   "color": t["color"], "box": t["box"]} for t in titles]
    return {"revision": old["revision"] + 1, "segments": segments, "dialogue": dialogue,
            "music": {"file": file, "tags": tags, "volume": volume, "duck": duck,
                      "source_in": source_in, "start_frame": start_frame},
            "titles": title_data, "made": old.get("made")}


def timeline_edit(cut, film, fps):
    """Adapt the Film cut model to the shared timeline renderer's clip/audio/title schema."""
    clips, audio, duck_intervals, cursor = [], [], [], 0.0
    beat_map = {b["id"]: b for _, _, b in beatfilm.beats(film)}
    for n, seg in enumerate(cut["segments"]):
        gap = float(seg.get("gap") or 0)
        if gap:
            clips.append({"id": f"gap_{n}", "shot_id": None, "source": "", "source_in": 0,
                          "frames": max(1, round(gap * fps)), "muted": True, "volume": 0, "lipsync": False,
                          "fade_in": 0, "fade_out": 0, "speed": 1, "transition": 0,
                          "reframe": dict(timeline.DEFAULT_REFRAME), "gap": gap})
            cursor += gap
        span = float(seg["out"]) - float(seg["in"])
        beat = beat_map[seg["beat"]]
        clip = _clip_for(beat, seg["file"])
        clips.append({"id": seg["id"], "beat_id": seg["beat"], "shot_id": None, "source": seg["file"], "source_in": seg["in"],
                      "frames": max(1, round(span * fps)), "muted": bool((clip or {}).get("song", {}).get("preview_audio")),
                      "volume": 1, "lipsync": False,
                      "fade_in": 0, "fade_out": 0, "speed": 1, "transition": 0,
                      "reframe": dict(timeline.DEFAULT_REFRAME)})
        for line in cut.get("dialogue") or []:
            if line["beat"] != seg["beat"] or not line.get("audio"):
                continue
            if (clip or {}).get("lipsync") and line.get("speaker") in (beat.get("present") or []):
                continue  # This line is already in the generated video.
            line_duration = min(float(line["duration"]), max(0.05, span))
            audio.append({"id": line["id"], "file": line["audio"], "lane": 0, "source_in": 0,
                          "start_frame": round(float(line["start"]) * fps), "frames": max(1, round(line_duration * fps)),
                          "loop": False, "volume": 1, "muted": False, "fade_in": 0, "fade_out": 0,
                          "guide": False})
            duck_intervals.append((float(line["start"]), float(line["start"]) + line_duration))
        cursor += span
    total_frames = max(1, sum(clip["frames"] for clip in clips))
    music = cut.get("music") or {}
    music_track = None
    if music.get("file"):
        start_frame = int(music.get("start_frame") or 0)
        music_track = {"file": music["file"], "source_in": music.get("source_in") or 0,
                       "start_frame": start_frame, "frames": max(1, total_frames - start_frame),
                       "loop": True, "volume": float(music.get("volume", 0.35)), "muted": False,
                       "isolate_vocals": False, "duck": bool(music.get("duck", True)),
                       "duck_intervals": duck_intervals}
    titles = []
    for title in cut.get("titles") or []:
        titles.append({"id": title["id"], "text": title["text"], "start_frame": round(float(title.get("start", 0)) * fps),
                      "frames": max(1, round(float(title.get("duration", 2)) * fps)), "x": title.get("x", .5),
                      "y": title.get("y", .85), "size": title.get("size", .06),
                      "color": title.get("color", "#ffffff"), "box": title.get("box", True)})
    return {"schema_version": 1, "revision": int(cut.get("revision", 0)), "fps": fps, "clips": clips,
            "music": music_track, "markers": [], "range": None, "titles": titles, "audio": audio, "overlays": []}


def render(job, sid, eid):
    from . import settings
    episode = store.get_episode(sid, eid)
    film = beatfilm.normalize(episode.get("film"))
    cut = current(film)
    if not cut["segments"]:
        raise ValueError("Make video before exporting the cut")
    cfg = settings.for_episode(settings.load(), episode)
    style = store.bible(sid).get("style") or {}
    aspect = style.get("aspect") or "9:16"
    if any(scene.get("set3d") for scene in film["scenes"]):
        from .locations3d import video_size
        width, height = video_size(style)
    else:
        width, height = beatfilm.sizes(aspect)["video"]
    beat_map = {b["id"]: b for _, _, b in beatfilm.beats(film)}
    if not any(scene.get("set3d") for scene in film["scenes"]) and any((_clip_for(beat_map[seg["beat"]], seg["file"]) or {}).get("engine") == "vivix"
           for seg in cut["segments"]):
        width, height = (720, 1280) if aspect == "9:16" else (1280, 720)
    video = {**cfg["video"], "width": width, "height": height}
    fps = video["fps"]
    edit = timeline_edit(cut, film, fps)
    # Turn intentional gaps into ordinary silent black clips for the shared renderer.
    for clip in edit["clips"]:
        if clip.get("gap"):
            duration = clip["gap"]
            path = os.path.join(store.ep_dir(sid, eid), "film", "out", f"gap_{duration:.3f}_{fps}_{width}x{height}.mp4")
            if not os.path.isfile(path):
                os.makedirs(os.path.dirname(path), exist_ok=True)
                import subprocess
                subprocess.run([cfg["ffmpeg"], "-v", "error", "-y", "-f", "lavfi", "-i",
                                f"color=c=black:s={width}x{height}:r={fps}:d={duration}", "-f", "lavfi", "-i",
                                "anullsrc=r=48000:cl=stereo", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                                "-c:a", "aac", "-t", str(duration), path], check=True)
            clip["source"] = store.rel(path)
    timeline.render(job, sid, eid, edit, video)
    episode = store.get_episode(sid, eid)
    version = (episode.get("outputs") or {}).get("timeline_versions", [])[-1]
    file = version["file"]
    out = os.path.join(store.ep_dir(sid, eid), "film", "out")
    os.makedirs(out, exist_ok=True)
    subtitles = []
    for line in cut.get("dialogue") or []:
        text = line.get("text", "").strip()
        if text:
            a = float(line["start"])
            subtitles.append((a, a + float(line["duration"]), text))
    srt_path = os.path.join(out, f"captions_{uuid.uuid4().hex[:10]}.srt")
    with open(srt_path, "w", encoding="utf-8") as stream:
        stream.write(media.srt(subtitles))
    edl_file = (episode.get("outputs") or {}).get("edl")
    final = {"file": file, "srt": store.rel(srt_path), "edl": edl_file,
             "seconds": round(float(version["runtime"]), 3), "made": time.time(), "revision": cut["revision"]}
    def save(ep):
        current_film = beatfilm.normalize(ep.get("film"))
        current_film["cut"] = current_film.get("cut") or cut
        current_film["cut"]["made"] = final
        current_film["output"] = {**(current_film.get("output") or {}), "file": file,
                                   "seconds": final["seconds"], "made": final["made"]}
        ep["film"] = current_film
    store.update_episode(sid, eid, save)
    job.say(f"Film cut: {file} ({final['seconds']:.2f}s); SRT and EDL exported")
    return final


def job_render(job, sid, eid):
    return render(job, sid, eid)


def job_music(job, sid, eid):
    from . import beatfilm as pipeline
    cx = pipeline._Ctx(job, sid, eid)
    cut = current(cx.film)
    seconds = sum(float(s["out"]) - float(s["in"]) + float(s.get("gap") or 0) for s in cut["segments"])
    if seconds <= 0:
        seconds = sum(float(b.get("duration") or 0) for _, _, b in beatfilm.beats(cx.film))
    file = pipeline.make_music(cx, seconds)
    if file:
        cut["music"]["file"] = file
        cx.film["cut"] = cut
        cx.save()
