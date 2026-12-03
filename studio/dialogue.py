"""Generate a film's dialogue with VoiceStudio and place each line on the Cut timeline.

* Every speaking character gets one reference voice (an uploaded voice sample, else designed from the
  character's voice description), so all its lines sound like the same person.
* Every line is acted with its direction (dialogue item "emotion"), checked with speech recognition and
  retried with a new seed when the words are off; the best take is kept.
* Takes are cached by (character voice, text, direction, engine) so unchanged lines are never re-voiced.
* Each line becomes its own audio-lane clip (one lane per character) inside its shot, marked as the
  lip-sync guide. Earlier generated dialogue clips (id "dlg_...") are replaced; other lane clips are kept.
"""
import hashlib
import json
import os
import subprocess

from . import comfy as comfy_mod
from . import llm, media, settings as settings_mod, store, timeline, voices

LEAD_IN, GAP = 0.35, 0.25          # seconds: first line after the cut, pause between lines in one shot


def _ctx():
    return settings_mod.load()


def _free_gpu(job, s):
    """Make room for the voice engines: ComfyUI and Ollama models off the GPU."""
    job.say("Freeing GPU memory (ComfyUI, Ollama) for the voice engine...")
    comfy_mod.Comfy(s["comfy_host"]).free()
    llm.unload(s["ollama_host"], [s["planner_model"], s["vision_model"]])


def voice_reference(job, s, sid, cid, force=False):
    """(reference wav path, its transcript) for a character, creating it if needed."""
    c = store.get_character(sid, cid)
    if c is None:
        raise ValueError(f"No character '{cid}'")
    v = c.setdefault("voice", {})
    if v.get("file") and not force and os.path.exists(store.abs_media(v["file"])):
        path = store.abs_media(v["file"])
        if not v.get("ref_text"):
            job.say(f"{c['name']}: transcribing the voice sample...")
            v["ref_text"] = voices.transcribe(s, path)
            store.save_character(sid, c, bump=False)
        return path, v["ref_text"]
    description = (v.get("description") or "").strip()
    if not description:
        raise ValueError(f"{c['name']} has no voice yet: upload a voice sample or write a voice description "
                         "(e.g. 'a cheerful four-year-old boy, high-pitched child voice') on the character page")
    job.say(f"{c['name']}: designing a voice from '{description}'...")
    wav, text = voices.design_reference(s, description, language="en")    # the reference line is English
    path = os.path.join(store.char_dir(sid, cid), "voice_reference.wav")
    with open(path, "wb") as f:
        f.write(wav)
    v.update(file=store.rel(path), ref_text=text, designed=True)
    store.save_character(sid, c, bump=False)           # not a look change: frames stay valid; takes are keyed on the audio
    return path, text


def job_design_voice(job, sid, cid, description=""):
    s = _ctx()
    voices.require(s)
    c = store.get_character(sid, cid)
    if description:
        c.setdefault("voice", {})["description"] = description
    c.setdefault("voice", {}).pop("file", None)
    c["voice"].pop("ref_text", None)
    c["voice"].pop("profile", None)
    store.save_character(sid, c, bump=False)
    _free_gpu(job, s)
    path, _ = voice_reference(job, sid=sid, s=s, cid=cid, force=True)
    job.say(f"Voice ready: {store.rel(path)}")


def _key(ref_path, text, emotion, s):
    h = hashlib.sha256()
    with open(ref_path, "rb") as f:
        h.update(f.read())
    c = voices.cfg(s)
    h.update(json.dumps([text, emotion, c["engine"], c["language"], c["emo_alpha"], c["emotion"]]).encode())
    return h.hexdigest()[:16]


def _duration(s, path):
    return media.probe(s["ffprobe"], path)["duration"]


def _clean(s, src, dst):
    """Trim leading/trailing silence and level the line (EBU R128, -16 LUFS)."""
    af = ("silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:stop_threshold=-45dB:"
          "stop_duration=0.35,loudnorm=I=-16:TP=-1.5:LRA=7,aresample=48000")
    subprocess.run([s["ffmpeg"], "-y", "-v", "error", "-i", src, "-af", af, "-ac", "1", dst], check=True)


def voice_line(job, s, sid, eid, ref, ref_text, text, emotion, cache):
    """Path (episode-relative) of the best take for one line, using the cache when possible."""
    key = _key(ref, text, emotion, s)
    hit = cache.get(key)
    if hit and os.path.exists(store.abs_media(hit["file"])):
        return hit, True
    out_dir = os.path.join(store.ep_dir(sid, eid), "dialogue")
    os.makedirs(out_dir, exist_ok=True)
    best = None
    for attempt, seed in enumerate((7, 11, 23, 42, 101)[: int(voices.cfg(s)["tries"])], 1):
        job.check()
        raw = os.path.join(out_dir, f"{key}_{seed}_raw.wav")
        with open(raw, "wb") as f:
            f.write(voices.speak(s, text, ref, ref_text, emotion, seed=seed))
        heard = voices.transcribe(s, raw)
        score = voices.match(text, heard)
        if best is None or score > best[0]:
            best = (score, raw, heard, seed)
        if score >= voices.cfg(s)["min_match"]:
            break
        job.say(f"   take {attempt}: heard '{heard}' ({score:.2f}), trying again")
    score, raw, heard, seed = best
    final = os.path.join(out_dir, f"{key}.wav")
    _clean(s, raw, final)
    for f in os.listdir(out_dir):
        if f.startswith(key + "_") and f.endswith("_raw.wav"):
            os.remove(os.path.join(out_dir, f))
    hit = {"file": store.rel(final), "text": text, "emotion": emotion, "heard": heard, "match": round(score, 3),
           "seed": seed, "duration": round(_duration(s, final), 3)}
    cache[key] = hit
    return hit, False


def plan_placement(edit, fps, lines):
    """Lane clips for the lines: one lane per speaker, each line inside its shot (lines in a shot follow
    each other). lines: [(shot_id, speaker_id, take)]. Returns (clips, warnings)."""
    starts, t = {}, 0
    for c in edit["clips"]:
        starts.setdefault(c["shot_id"], (t, c["frames"]))
        t += c["frames"]
    lanes, clips, warnings, cursor = {}, [], [], {}
    for n, (shot_id, speaker, take) in enumerate(lines):
        if shot_id not in starts:
            warnings.append(f"{shot_id} is not on the timeline; its line was left out")
            continue
        lane = lanes.setdefault(speaker, len(lanes))
        start, length = starts[shot_id]
        at = cursor.get(shot_id, start / fps + LEAD_IN)
        frames = max(1, int(take["duration"] * fps))
        clips.append({"id": f"dlg_{n:03d}_{shot_id}", "file": take["file"], "lane": lane, "source_in": 0,
                      "start_frame": round(at * fps), "frames": frames, "loop": False, "volume": 1, "muted": False,
                      "fade_in": 0, "fade_out": 0, "guide": True})
        cursor[shot_id] = at + take["duration"] + GAP
        over = at + take["duration"] - (start + length) / fps
        if over > 0.3:
            warnings.append(f"{shot_id}: the dialogue runs {over:.1f} s past the shot")
    return clips, warnings


VO_PREFIX = "vo_"


def voiceover_lines(episode: dict, bible: dict) -> list[tuple[str, str, dict]]:
    """[(shot_id, character_id, line)] for every voice-over line in shot order (narration, inner voice)."""
    from . import providers
    out = []
    for shot in sorted(episode.get("shots") or [], key=lambda x: x.get("order", 0)):
        for line in shot.get("dialogue") or []:
            if (line.get("line") or "").strip() and providers.is_voiceover(shot, line):
                cid = store.resolve_character_id(bible["characters"], line.get("speaker"))
                if cid:
                    out.append((shot["id"], cid, line))
    return out


def voiced_take(episode: dict, bible: dict, cid: str, line: dict, elevenlabs_only: bool = False) -> dict | None:
    """The recorded take for a line: by its text, preferring the character's assigned ElevenLabs voice.
    elevenlabs_only: a character with an assigned ElevenLabs voice counts as unrecorded until that voice said it."""
    text = (line.get("line") or "").strip()
    voice_id = ((bible["characters"].get(cid) or {}).get("voice") or {}).get("elevenlabs_voice_id")
    found = [t for t in (episode.get("dialogue_takes") or {}).values()
             if (t.get("text") or "").strip() == text and os.path.isfile(store.abs_media(t.get("file", "")))]
    if voice_id:
        eleven = [t for t in found if t.get("engine") == "elevenlabs" and t.get("voice_id") == voice_id]
        if eleven:
            return eleven[-1]
        if elevenlabs_only:
            return None
    return found[-1] if found else None


def plan_voiceover_placement(edit, fps, lines):
    """Lane clips for voice-over: [(shot_id, speaker_id, take)] in story order. Each line starts with its shot
    and may run on across the following cuts (narration over a montage); lines of one speaker never overlap,
    so a long line pushes the next one back instead of talking over it. Not lip-sync guides."""
    starts, t = {}, 0
    for c in edit["clips"]:
        starts.setdefault(c["shot_id"], t)
        t += c["frames"]
    total = t / fps
    lanes, ends, clips, warnings = {}, {}, [], []
    for n, (shot_id, speaker, take) in enumerate(lines):
        if shot_id not in starts:
            warnings.append(f"{shot_id} is not on the timeline; its narration was left out")
            continue
        lane = lanes.setdefault(speaker, len(lanes))
        at = max(starts[shot_id] / fps + LEAD_IN, ends.get(speaker, 0.0) + GAP)
        frames = max(1, int(take["duration"] * fps))
        clips.append({"id": f"{VO_PREFIX}{n:03d}_{shot_id}", "file": take["file"], "lane": lane, "source_in": 0,
                      "start_frame": round(at * fps), "frames": frames, "loop": False, "volume": 1, "muted": False,
                      "fade_in": 0, "fade_out": 0, "guide": False})
        ends[speaker] = at + take["duration"]
        if ends[speaker] > total + 0.05:
            warnings.append(f"{shot_id}: the narration runs {ends[speaker] - total:.1f} s past the end of the film")
    return clips, warnings


def with_voiceover(episode: dict, bible: dict, edit: dict, elevenlabs_only: bool = False
                   ) -> tuple[dict, list[tuple[str, str, dict]], list[str]]:
    """The edit with every voiced narration line on its own lanes (replacing earlier vo_ clips), plus the
    voice-over lines that have no recording yet."""
    fps = edit["fps"]
    voiced, missing = [], []
    for shot_id, cid, line in voiceover_lines(episode, bible):
        take = voiced_take(episode, bible, cid, line, elevenlabs_only)
        (voiced if take else missing).append((shot_id, cid, take or line))
    keep = [a for a in edit.get("audio") or [] if not str(a.get("id", "")).startswith(VO_PREFIX)]
    base = max((int(a.get("lane", 0)) for a in keep), default=-1) + 1
    clips, warnings = plan_voiceover_placement(edit, fps, voiced)
    for clip in clips:
        clip["lane"] += base
    return {**edit, "audio": keep + clips}, missing, warnings


def job_dialogue(job, sid, eid, shot_ids=None):
    s = settings_mod.for_episode(_ctx(), store.get_episode(sid, eid))
    voices.require(s)
    e = store.get_episode(sid, eid)
    b = store.bible(sid)
    shots = sorted(e["shots"], key=lambda x: x["order"])
    if shot_ids:
        shots = [sh for sh in shots if sh["id"] in shot_ids]
    todo = []
    for sh in shots:
        for d in sh.get("dialogue") or []:
            if not (d.get("line") or "").strip():
                continue
            cid = store.resolve_character_id(b["characters"], d.get("speaker"))
            if not cid:
                job.say(f"{sh['id']}: '{d.get('speaker')}' is not a character in the bible; line skipped")
                continue
            todo.append((sh["id"], cid, d["line"].strip(), (d.get("emotion") or "").strip()))
    if not todo:
        job.say("No dialogue to voice.")
        return
    _free_gpu(job, s)
    refs = {cid: voice_reference(job, s, sid, cid) for cid in dict.fromkeys(c for _, c, _, _ in todo)}
    cache = dict(e.get("dialogue_takes") or {})
    job.progress = [0, len(todo)]
    lines = []
    for i, (shot_id, cid, text, emotion) in enumerate(todo, 1):
        job.check()
        take, cached = voice_line(job, s, sid, eid, *refs[cid], text, emotion, cache)
        mark = "" if take["match"] >= voices.cfg(s)["min_match"] else "  ⚠ words may be off"
        job.say(f"{shot_id} {b['characters'][cid]['name']}: \"{text}\"" + (f" [{emotion}]" if emotion else "")
                + (" (unchanged)" if cached else f" -> heard \"{take['heard']}\"{mark}"))
        lines.append((shot_id, cid, take))
        job.progress = [i, len(todo)]
    voices.unload(s)

    def apply(ep):
        ep["dialogue_takes"] = cache
        assets = ep.setdefault("audio_assets", [])
        for _, _, take in lines:
            if take["file"] not in assets:
                assets.append(take["file"])
    store.update_episode(sid, eid, apply)

    ep = store.get_episode(sid, eid)
    edit = ep.get("timeline") or timeline.default_edit(ep, s)
    clips, warnings = plan_placement(edit, edit["fps"], lines)
    keep = [t for t in edit.get("audio") or [] if not str(t.get("id", "")).startswith("dlg_")]
    lanes_kept = sorted({t["lane"] for t in keep})
    shift = (max(lanes_kept) + 1) if lanes_kept else 0          # dialogue lanes go below the kept lanes
    for c in clips:
        c["lane"] += shift
    body = {**edit, "audio": keep + clips, "revision": ep.get("timeline", {}).get("revision", 0)}
    timeline.save(sid, eid, body, s)
    for w in warnings:
        job.say("⚠ " + w)
    speakers = len({c for _, c, _ in lines})
    job.say(f"Done: {len(clips)} lines on {speakers} dialogue lane(s) in Cut, each a lip-sync guide. "
            "Tick lip-sync on the shots where the speaker's face is clear, then export.")


def job_movie_audio_repair(job, sid, eid, voice_descriptions=None):
    """Repair a movie's dialogue tracks in place, retaining its existing video clips and timing."""
    s = settings_mod.for_episode(_ctx(), store.get_episode(sid, eid))
    voices.require(s)
    e = store.get_episode(sid, eid) or {}
    if not e.get("timeline") or not (e.get("timeline") or {}).get("clips"):
        raise ValueError("There is no existing Cut timeline to repair. Build the movie cut first.")
    descriptions = voice_descriptions if isinstance(voice_descriptions, dict) else {}
    if descriptions:
        _free_gpu(job, s)
        for cid, description in descriptions.items():
            character = store.get_character(sid, str(cid))
            if not character:
                job.say(f"Skipping voice refresh for missing character {cid}.")
                continue
            voice = character.setdefault("voice", {})
            voice.update(description=str(description).strip())
            for key in ("file", "ref_text", "profile"):
                voice.pop(key, None)
            store.save_character(sid, character, bump=False)
            voice_reference(job, s, sid, str(cid), force=True)
        job.say("Updated the requested voice references locally. Keeping the existing picture clips and cut timing.")
    job_dialogue(job, sid, eid)
    from . import movie_director
    movie_director.chat_event(sid, eid,
        "Voice repair is on the existing Cut timeline. The approved video clips and shot timings were preserved; "
        "export Cut to mix these tracks into a new final file.",
        event_id=f"movie-audio-repair-{job.id}")


# ── Re-voicing on-screen dialogue without touching the picture ──

ONSCREEN_PREFIX = "rv_"
FIT_RANGE = (0.8, 1.25)            # atempo range that keeps a voice natural while matching the old line's length


def speech_segments(ffmpeg: str, path: str, start: float, end: float, threshold_db: float = -38.0,
                    min_silence: float = 0.25) -> list[tuple[float, float]]:
    """[(start, end)] seconds (relative to `start`) where the file's audio is not silent, between start and end.
    A lip-sync take was driven by its line, so its speech segments are where the mouth moves."""
    length = max(0.05, end - start)
    try:
        p = subprocess.run([ffmpeg, "-hide_banner", "-nostats", "-ss", f"{start:.3f}", "-t", f"{length:.3f}", "-i",
                            path, "-vn", "-af", f"silencedetect=noise={threshold_db}dB:d={min_silence}", "-f", "null",
                            "-"], capture_output=True, text=True)
    except OSError:
        return []
    if "Audio:" not in p.stderr and "audio" not in p.stderr.lower():
        return []
    silences, current = [], None
    for line in p.stderr.splitlines():
        if "silence_start:" in line:
            current = float(line.split("silence_start:")[1].split()[0])
        elif "silence_end:" in line and current is not None:
            silences.append((max(0.0, current), float(line.split("silence_end:")[1].split()[0])))
            current = None
    if current is not None:
        silences.append((max(0.0, current), length))
    segments, cursor = [], 0.0
    for a, b in sorted(silences):
        if a - cursor > 0.15:
            segments.append((round(cursor, 3), round(a, 3)))
        cursor = max(cursor, b)
    if length - cursor > 0.15:
        segments.append((round(cursor, 3), round(length, 3)))
    return segments


def group_segments(segments: list[tuple[float, float]], n: int) -> list[tuple[float, float]]:
    """n line spans from the speech segments: pauses inside one line are merged by closing the smallest gaps."""
    segs = list(segments)
    while len(segs) > n and len(segs) > 1:
        gaps = [segs[i + 1][0] - segs[i][1] for i in range(len(segs) - 1)]
        k = gaps.index(min(gaps))
        segs[k:k + 2] = [(segs[k][0], segs[k + 1][1])]
    return segs if len(segs) == n else []


def fit_speech(ffmpeg: str, src: str, dst: str, duration: float, target: float) -> tuple[str, float]:
    """The new recording stretched or squeezed (within FIT_RANGE) to the old line's length, so the new words
    sit on the mouth movements already in the picture. Returns (file, new duration)."""
    if target <= 0.2 or duration <= 0.2:
        return src, duration
    tempo = duration / target
    tempo = min(max(tempo, FIT_RANGE[0]), FIT_RANGE[1])
    if abs(tempo - 1.0) < 0.03:
        return src, duration
    subprocess.run([ffmpeg, "-y", "-v", "error", "-i", src, "-af", f"atempo={tempo:.4f}", dst], check=True,
                   capture_output=True)
    return dst, round(duration / tempo, 3)


def plan_revoice(edit: dict, fps: int, lines: list[tuple[str, str, dict, dict]], ffmpeg: str, out_dir: str
                 ) -> tuple[list[dict], set[str], list[str]]:
    """Audio clips for re-voiced on-screen lines, placed where each old line is spoken in its take.
    lines: [(shot_id, speaker_id, take, line)] in shot order, take = {"file", "duration"}. Returns
    (clips, shot ids whose picture audio should be muted, warnings). A shot whose take has no audible old voice
    keeps the lead-in placement and is not muted (there is nothing to replace)."""
    import os
    starts, clip_of, t = {}, {}, 0
    for c in edit["clips"]:
        if c["shot_id"] not in starts:
            starts[c["shot_id"]], clip_of[c["shot_id"]] = t, c
        t += c["frames"]
    by_shot: dict[str, list] = {}
    for row in lines:
        by_shot.setdefault(row[0], []).append(row)
    lanes, clips, mute, warnings = {}, [], set(), []
    n = 0
    for shot_id, rows in by_shot.items():
        if shot_id not in starts:
            warnings.append(f"{shot_id} is not on the timeline; its line was left out")
            continue
        clip = clip_of[shot_id]
        speed = float(clip.get("speed") or 1)
        src_in = float(clip.get("source_in") or 0)
        shown = clip["frames"] / fps * speed
        spans = group_segments(speech_segments(ffmpeg, _abs(clip["source"]), src_in, src_in + shown), len(rows))
        if spans:
            mute.add(shot_id)
        else:
            warnings.append(f"{shot_id}: no old voice found in the take; the new line starts after the cut")
        cursor = starts[shot_id] / fps + LEAD_IN
        for k, (_sid, speaker, take, _line) in enumerate(rows):
            lane = lanes.setdefault(speaker, len(lanes))
            file, duration = take["file"], float(take["duration"])
            if spans:
                a, b = spans[k]
                at = starts[shot_id] / fps + a / speed
                fitted = os.path.join(out_dir, f"{os.path.splitext(os.path.basename(file))[0]}_{shot_id}_fit.wav")
                path, duration = fit_speech(ffmpeg, _abs(file), fitted, duration, (b - a) / speed)
                file = _rel(path) if path != _abs(file) else file
            else:
                at = cursor
            cursor = at + duration + GAP
            clips.append({"id": f"{ONSCREEN_PREFIX}{n:03d}_{shot_id}", "file": file, "lane": lane, "source_in": 0,
                          "start_frame": round(at * fps), "frames": max(1, int(duration * fps)), "loop": False,
                          "volume": 1, "muted": False, "fade_in": 0, "fade_out": 0, "guide": False})
            n += 1
    return clips, mute, warnings


def _abs(rel: str) -> str:
    return store.abs_media(rel)


def _rel(path: str) -> str:
    return store.rel(path)


def with_revoice(edit: dict, clips: list[dict], mute: set[str]) -> dict:
    """The edit with the re-voiced lines (replacing earlier rv_/dlg_ lines) and the old voices muted in the
    picture clips of those shots. Video clips, their timing and the takes are unchanged."""
    keep = [a for a in edit.get("audio") or []
            if not str(a.get("id", "")).startswith((ONSCREEN_PREFIX, "dlg_"))]
    base = max((int(a.get("lane", 0)) for a in keep), default=-1) + 1
    for c in clips:
        c["lane"] += base
    video = [{**c, "muted": True} if c["shot_id"] in mute else c for c in edit["clips"]]
    return {**edit, "clips": video, "audio": keep + clips}
