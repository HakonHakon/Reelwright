"""Render a separate Film export with local lip-sync limited to approved soundtrack ranges."""
import os
import tempfile
import uuid
from pathlib import Path

from . import beatfilm, comfy, film_cut, jobs, lipsync, media, settings, store, timeline


def review(film, file, status):
    if status not in ("approved", "rejected"):
        raise ValueError("Choose whether the mouth movement is visible and in sync")
    item = next((row for row in film.get("word_sync_versions") or [] if row.get("file") == file), None)
    if not item:
        raise ValueError("Choose an existing lip-sync preview")
    item["review"] = status
    return item


def plan(episode, ranges, speaker):
    film = episode.get("film") or {}
    made = (film.get("cut") or {}).get("made") or {}
    version = next((v for v in reversed((episode.get("outputs") or {}).get("timeline_versions", []))
                    if v.get("file") and v["file"] == made.get("file")), None)
    if not version:
        raise ValueError("Render the Film cut first so there is existing footage to sync.")
    if made.get("revision") != (film.get("cut") or {}).get("revision"):
        raise ValueError("Render the updated cut first so the sync uses the visible edit.")
    edit = version["edit"]
    music = edit.get("music") or {}
    if not music.get("file"):
        raise ValueError("The exported cut needs a soundtrack.")
    if not isinstance(ranges, list) or not 1 <= len(ranges) <= 40 or not speaker:
        raise ValueError("Choose a speaker and enter 1–40 word ranges.")
    fps, frames = edit["fps"], version["frames"]
    by_id = {beat["id"]: beat for _, _, beat in beatfilm.beats(film)}
    spans, cursor = [], 0
    for clip in edit["clips"]:
        end = cursor + clip["frames"]
        beat = by_id.get(clip.get("beat_id") or clip["id"].removeprefix("seg_"))
        spans.append((cursor, end, (beat or {}).get("present") or []))
        cursor = end
    windows = []
    source_frame = round(float(music.get("source_in") or 0) * fps)
    cut_start = int(music.get("start_frame") or 0)
    for pair in ranges:
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError("Each range needs a start and end in seconds.")
        a, b = [round(film_cut._duration(v, "Word time") * fps) - source_frame + cut_start for v in pair]
        if a < cut_start or b > frames:
            raise ValueError("This soundtrack range is outside the exported cut.")
        if b <= a:
            raise ValueError("Each range must cover at least one frame.")
        if any(a < end and start < b for start, end, _, _ in windows):
            raise ValueError("Word ranges cannot overlap.")
        parts = [(max(a, start), min(b, end), start, end) for start, end, cast in spans
                 if a < end and start < b and cast == [speaker]]
        if sum(end - start for start, end, _, _ in parts) != b - a:
            raise ValueError(f"{a / fps:.2f}–{b / fps:.2f}s needs footage showing only {speaker}.")
        windows.extend(parts)
    return version, music["file"], sorted(windows)


def _voice_guide(job, cfg, vocal, destination, fps, left, right, start, end):
    """Keep the word and a short vocal lead-in, on the original frame clock."""
    a = max(0, (start - left) / fps - .10)
    b = min((right - left) / fps, (end - left) / fps + .10)
    # Gate after resampling so the model hears clear vocals, with silence for the
    # remaining video context. Keep the guide separate from the copied export audio.
    timeline.run(job, [cfg["ffmpeg"], "-v", "error", "-ss", str(left / fps), "-i", vocal,
                       "-vn", "-af", f"volume=8dB,alimiter=limit=0.9:level=false:latency=true,"
                       f"volume=0:enable='not(between(t,{a:.6f},{b:.6f}))',apad",
                       "-t", str((right - left) / fps), "-ac", "1", "-ar", "16000", destination])


def song_take_plan(episode, beat_id, cfg, source_start=None, duration=None):
    film = beatfilm.normalize(episode.get("film"))
    try:
        _, _, beat = beatfilm.find_beat(film, beat_id)
    except KeyError as exc:
        raise ValueError("Choose a shot in this film") from exc
    if (beat.get("clip") or {}).get("locked"):
        raise ValueError("Unlock the take first")
    kf = beat["keyframe"]
    if len(beat.get("present") or []) != 1 or not kf.get("selected") or not (kf.get("approved") or kf.get("status") == "passed"):
        raise ValueError("A singing take needs one visible singer and an approved first picture")
    cut = film_cut.current(film)
    fps = cfg["video"]["fps"]
    if source_start is not None:
        track = (cut.get("music") or {}).get("file")
        if not track:
            raise ValueError("Choose the soundtrack in Film Cut first.")
        start = film_cut._duration(source_start, "Soundtrack start")
        info = media.probe(cfg["ffprobe"], store.abs_media(track))
        if not info["has_audio"] or start + duration > info["duration"] + .001:
            raise ValueError("This beat's duration extends past the soundtrack.")
        return beat, track, start, duration
    edit = film_cut.timeline_edit(cut, film, fps)
    music = edit.get("music")
    if not music:
        raise ValueError("Choose the soundtrack in Film Cut first.")
    position = 0
    for clip in edit["clips"]:
        if clip.get("beat_id") == beat_id:
            start = float(music["source_in"]) + (position - music["start_frame"]) / fps
            seconds = clip["frames"] / fps
            if position < music["start_frame"]:
                raise ValueError("The shot starts before the soundtrack")
            info = media.probe(cfg["ffprobe"], store.abs_media(music["file"]))
            if not info["has_audio"] or start + seconds > info["duration"] + .001:
                raise ValueError("That shot spans beyond the original soundtrack")
            return beat, music["file"], start, seconds
        position += clip["frames"]
    raise ValueError("Enter a soundtrack start time or add the shot to the cut to define its soundtrack window.")


def render_song_video(cx, cfg, beat, track, start, seconds, engine, out):
    from . import film_video, lipsync_engine, workflows

    job, sid, eid = cx.job, cx.sid, cx.eid
    width, height = cx.size["video"]
    cfg = {**cfg, "video": {**cfg["video"], "width": width, "height": height}}
    client = comfy.Comfy(cfg["comfy_host"])
    jobs._gpu_prepare(job, cfg, client)
    token = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="film_singing_") as work:
        mix, guide = (str(Path(work) / name) for name in ("song.wav", "guide.wav"))
        timeline.run(job, [cfg["ffmpeg"], "-v", "error", "-i", store.abs_media(track), "-map", "0:a:0", "-ar", "44100", "-ac", "2", mix])
        vocals = jobs.song_vocals(job, cfg, client, sid, eid, mix, max_wait=300)
        _voice_guide(job, cfg, vocals, guide, 1, start, start + seconds, start, start + seconds)
        singer = beat["present"][0]
        prompt = film_video.prompt_for(beat, cx.names, beatfilm._look(cx.style), [singer])
        prompt += " The visible performer sings to the supplied vocal timing. No subtitles."
        first = client.upload(store.abs_media(beat["keyframe"]["selected"]), f"film_sing_{token}.png")
        audio = client.upload(guide, f"film_sing_{token}.wav")
        if engine == "infinitetalk":
            fps = int(cfg["infinitetalk"]["fps"])
            graph = workflows.infinitetalk(cfg, first, audio, prompt, max(1, round(seconds * fps)),
                                           cx.seed, f"film/singing_{token}")
        else:
            fps = int(cfg["video"]["fps"])
            model_seconds = (lipsync_engine.frames_for(seconds, fps) - 1) / fps
            graph = lipsync_engine.workflow(cfg, first, audio, prompt, model_seconds, cx.seed, f"film/singing_{token}")
        job.say(f"Rendering a singing take from {start:.2f}s of the original soundtrack.")
        result = client.run(graph, cancel=lambda: job.cancel_flag)
        if not result["videos"]:
            raise RuntimeError(f"{engine} produced no take")
        raw = str(Path(work) / "take.mp4")
        client.download(result["videos"][0], raw)
        timeline.run(job, [cfg["ffmpeg"], "-v", "error", "-i", raw, "-ss", str(start), "-i", mix,
                           "-map", "0:v:0", "-map", "1:a:0", "-vf",
                           f"fps={cfg['video']['fps']},tpad=stop_mode=clone:stop_duration=1",
                           "-t", str(seconds), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out)])


def render_song_take(job, sid, eid, beat_id):
    from . import providers

    ep = store.get_episode(sid, eid)
    cfg = settings.for_episode(settings.load(), ep)
    beat, track, start, seconds = song_take_plan(ep, beat_id, cfg)
    problem = providers.engine_problem(cfg, "infinitetalk")
    if problem:
        raise ValueError(problem)
    cx = beatfilm._Ctx(job, sid, eid)
    folder = Path(cx.dir) / "takes"
    folder.mkdir(parents=True, exist_ok=True)
    out = folder / f"singing_{uuid.uuid4().hex}.mp4"
    render_song_video(cx, cfg, beat, track, start, seconds, "infinitetalk", out)
    job.check()
    take = {"file": store.rel(str(out)), "engine": "infinitetalk", "seconds": beatfilm.duration_of(str(out)),
            "song": {"file": track, "source_in": start, "preview_audio": True}, "trim_in_manual": 0,
            "from": [beat["keyframe"]["selected"], None, "infinitetalk"]}
    def save(current):
        _, _, existing = beatfilm.find_beat(current["film"], beat_id)
        history = [*beatfilm.clip_history(existing), take]
        existing.setdefault("clip", {})["history"] = history
        if not existing["clip"].get("file"):
            beatfilm.pick_clip(existing, take["file"])
    store.update_episode(sid, eid, save)
    job.say("Singing take added to Advanced → Takes. Review it before replacing the cut segment.")


def render(job, sid, eid, ranges, speaker):
    episode = store.get_episode(sid, eid)
    version, track, windows = plan(episode, ranges, speaker)
    cfg = settings.for_episode(settings.load(), episode)
    fps, total = version["edit"]["fps"], version["frames"]
    original, song = [store.abs_media(f) for f in (version["file"], track)]
    info = media.probe(cfg["ffprobe"], original)
    music = version["edit"]["music"]
    cut_start = int(music.get("start_frame") or 0)
    guide_offset = round(float(music.get("source_in") or 0) * fps) - cut_start
    if not info["has_audio"] or (max(b for _, b, _, _ in windows) + guide_offset) / fps > media.probe(cfg["ffprobe"], song)["duration"] + .001:
        raise ValueError("The export and original soundtrack must both cover the selected ranges.")
    client = comfy.Comfy(cfg["comfy_host"])
    if not all(client.has_node(name) for name in ("ReelwrightLatentSync", "ReelwrightSeparateVocals")):
        raise ValueError("Word-range sync requires the local LatentSync and vocal isolation workflows.")
    jobs._gpu_prepare(job, cfg, client)
    folder = Path(store.ep_dir(sid, eid)) / "film" / "out"
    folder.mkdir(parents=True, exist_ok=True)
    token = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix="word_sync_", dir=folder) as temp:
        work = Path(temp)
        mix = str(work / "soundtrack.wav")
        timeline.run(job, [cfg["ffmpeg"], "-v", "error", "-i", song, "-map", "0:a:0",
                           "-ar", "44100", "-ac", "2", mix])
        vocal = jobs.song_vocals(job, cfg, client, sid, eid, mix, max_wait=300)
        sync_cfg = {**cfg, "lipsync": {**settings.lipsync_params(cfg),
                                      "guidance": max(2.8, settings.lipsync_params(cfg)["guidance"])}}
        patches = []
        job.progress = [0, len(windows)]
        for i, (start, end, scene_start, scene_end) in enumerate(windows):
            job.check()
            job.say(f"Syncing {speaker}: {start / fps:.2f}–{end / fps:.2f}s")
            # Include context for the model, then discard its output outside the approved frames.
            left, right = max(scene_start, cut_start, start - fps), min(scene_end, end + fps)
            clip, voice, patch = [str(work / f"{i}_{name}") for name in ("clip.mp4", "voice.wav", "patch.mp4")]
            timeline.run(job, [cfg["ffmpeg"], "-v", "error", "-i", original, "-an", "-vf",
                               f"trim=start_frame={left}:end_frame={right},setpts=PTS-STARTPTS",
                               "-c:v", "libx264", "-pix_fmt", "yuv420p", clip])
            _voice_guide(job, cfg, vocal, voice, fps, left + guide_offset, right + guide_offset,
                         start + guide_offset, end + guide_offset)
            lipsync.correct_clip(job, sync_cfg, client, clip, voice, patch, right - left,
                                 info["width"], info["height"], fps, f"film_word_{token}_{i}")
            patches.append((patch, start, end, left))
            job.progress = [i + 1, len(windows)]
        args = [cfg["ffmpeg"], "-v", "error", "-i", original]
        graph, chunks, cursor = [], [], 0

        def chunk(source, start, end):
            if end > start:
                name = f"part{len(chunks)}"
                graph.append(f"[{source}:v]trim=start_frame={start}:end_frame={end},setpts=PTS-STARTPTS[{name}]")
                chunks.append(f"[{name}]")

        for i, (patch, start, end, left) in enumerate(patches, 1):
            args.extend(["-i", patch])
            chunk(0, cursor, start)
            chunk(i, start - left, end - left)
            cursor = end
        chunk(0, cursor, total)
        graph.append("".join(chunks) + f"concat=n={len(chunks)}:v=1:a=0[picture]")
        output = work / "preview.mp4"
        timeline.run(job, args + ["-filter_complex_threads", "1", "-filter_complex", ";".join(graph),
                                 "-map", "[picture]", "-map", "0:a", "-c:a", "copy", "-c:v", "libx264",
                                 "-crf", "16", "-pix_fmt", "yuv420p", "-r", str(fps),
                                 "-movflags", "+faststart", str(output)])
        count = media._run([cfg["ffprobe"], "-v", "error", "-count_frames", "-select_streams", "v:0",
                            "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", str(output)])
        if int(count.strip()) != total:
            raise RuntimeError("Word sync changed the frame count. The preview was discarded.")
        job.check()
        destination = folder / f"word_sync_{token}.mp4"
        os.replace(output, destination)
    item = {"file": store.rel(str(destination)), "source": version["file"], "speaker": speaker, "ranges": ranges,
            "guide": "isolated_vocals", "review": "pending",
            "cut_ranges": [[round(a / fps, 3), round(b / fps, 3)] for a, b, _, _ in windows]}
    store.update_episode(sid, eid, lambda ep: ep["film"].setdefault("word_sync_versions", []).append(item))
    job.say("Word-only lip-sync candidate saved in Film → Cut. Play each range to review mouth movement.")
