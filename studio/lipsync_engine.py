"""LTX-2.3 lip-sync engine ("ltx_lipsync"): image + the voiced lines of whoever is on screen -> a take whose mouths
follow those lines (ComfyUI's official LTX-2.3 ia2v workflow, exported to API format). Also the sound-effect pass
(MMAudio, video-to-audio) and the cut that lays the lip-sync takes and their lines on the timeline.

Timing comes from the shots: each dialogue item may carry "pause" (seconds before the line, default 0.3) and the
shot's action_seconds is the hold after the last line; duration_s is the shortest the shot may be."""
import copy
import json
import math
import os

from . import media, providers, store
from . import settings as settings_mod

NEGATIVE = ("scene cut, jump cut, camera cut, transition, new scene, different location, different person, face changes, "
            "fade to black, dissolve, cartoon, video game, blurry, deformed hands, text, watermark, subtitles")
SFX_NEGATIVE = "speech, voice, talking, dialogue, singing, music, melody, piano, strings"


def template(s):
    path = s["ltx_lipsync"]["template"]
    return path if os.path.isabs(path) else os.path.join(settings_mod.REPO_ROOT, path)


def square_portrait(s):
    """Portrait projects render lip-sync square on a blurred-pad first frame and the timeline crops back to the
    project shape: at 9:16 the model paints burned-in subtitles under speech (phone-video habit), even with a clean
    prompt; at 1:1 it has not. Turn off with ltx_lipsync.portrait_square = false."""
    v = s["video"]
    return v["width"] < v["height"] and bool(s["ltx_lipsync"].get("portrait_square", True))


def pad_square(cfg, src, dst):
    """The portrait first frame centred on a square canvas, sides filled with a blurred copy (cropped away later)."""
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    media._run([cfg["ffmpeg"], "-y", "-v", "error", "-i", src, "-filter_complex",
                "[0]split[a][b];[a]scale='max(iw,ih)':'max(iw,ih)',boxblur=30:3[bg];[bg][b]overlay=(W-w)/2:(H-h)/2",
                "-frames:v", "1", dst])
    return dst


def size(s):
    """Render size: the project's aspect at about the configured pixel count, in multiples of 64 (two-stage LTX)."""
    v = s["video"]; ratio = 1.0 if square_portrait(s) else v["width"] / v["height"]; pixels = float(s["ltx_lipsync"]["pixels"])
    w = max(64, round(math.sqrt(pixels * ratio) / 64) * 64)
    h = max(64, round(math.sqrt(pixels / ratio) / 64) * 64)
    return w, h


def line_takes(episode):
    return {(v.get("text") or "").strip(): v for v in (episode.get("dialogue_takes") or {}).values() if v.get("text")}


def layout(episode, max_seconds):
    """[{id, start, len, lines: [[speaker, line, at, duration], ...]}] in shot order. Lines without a voiced take are
    skipped (voice the dialogue first)."""
    voiced = line_takes(episode)
    rows, t, covers = [], 0.0, {}
    for sh in sorted(episode["shots"], key=lambda x: x.get("order", 0)):
        if sh.get("cutaway"):                   # b-roll: no time of its own on the scene clock
            length = min(max(float(sh.get("duration_s") or 0), 1.0), float(max_seconds))
            rows.append({"id": sh["id"], "start": round(t, 3), "len": round(length, 3), "lines": []})
            continue
        c, lines = 0.0, []
        for d in sh.get("dialogue") or []:
            take = voiced.get((d.get("line") or "").strip())
            if not take:
                continue
            c += float(d.get("pause", 0.3))
            lines.append([d.get("speaker"), d["line"], round(c, 3), float(take["duration"])])
            c += float(take["duration"])
        need = c + float(sh.get("action_seconds") or 0.8) if lines else 0.0
        length = min(max(float(sh.get("duration_s") or 0), need, 1.0), float(max_seconds))
        group = covers.get(sh.get("cover")) if sh.get("cover") else None
        if group:                               # coverage: another angle on the same span of scene time
            group["len"] = max(group["len"], round(length, 3))
            rows.append({"id": sh["id"], "start": group["start"], "len": group["len"], "lines": lines, "group": group})
            t = group["start"] + group["len"]
            continue
        row = {"id": sh["id"], "start": round(t, 3), "len": round(length, 3), "lines": lines}
        rows.append(row)
        if sh.get("cover"):
            covers[sh["cover"]] = row
        t += length
    for r in rows:
        g = r.pop("group", None)
        if g:
            r["len"] = g["len"]
    return rows


def frames_for(seconds, fps):
    """LTX wants 8n+1 frames."""
    return math.ceil(seconds * fps / 8) * 8 + 1


def prompt(shot, bible):
    from . import prompts
    shot = prompts.staged(shot)
    chars = [(store.find_character(bible["characters"], ch.get("id")), ch) for ch in shot.get("characters", [])]
    chars = [(c, ch) for c, ch in chars if c]
    first = lambda c: (c.get("name") or c["id"]).split()[0]
    names = " and ".join(first(c) for c, _ in chars)
    talk = ""
    for c, _ in chars:
        mine = [d["line"] for d in shot.get("dialogue") or [] if d.get("speaker") == c["id"]]
        if mine and (shot.get("cover") or shot.get("post_sync")):
            # Coverage singles: the audio drives the mouth; quoting the words makes the model paint them as captions.
            talk += (f"{first(c)} speaks only when their voice is heard, mouth clearly opening and closing in sync with "
                     f"it, and listens silently with lips closed the rest of the time. ")
        elif mine:
            talk += (f"{first(c)} speaks, mouth clearly opening and closing, lips articulating every syllable in sync with "
                     f"the voice: " + " ".join(f'"{x}"' for x in mine) + ". ")
        else:
            talk += f"{first(c)} does not speak: lips stay closed. "
    only = (f"Only {names} {'is' if len(chars) == 1 else 'are'} in the frame the whole time; nobody else enters the frame "
            f"and nobody leaves it. ") if chars else ""
    face = prompts.expression_text(shot, bible)
    return ("One continuous unbroken shot that stays in this exact place with these exact people from start to end. " + only
            + f"{shot.get('framing', '')} shot, camera: {shot.get('camera') or 'static'}. {shot.get('action', '')} "
            + (face + ". " if face else "") + talk
            + "Same location, same lighting, same faces and clothes as the first frame the whole time. "
            + ("Clear, committed facial acting that keeps this expression, " if face else "Realistic restrained acting, ")
            + "natural blinking and breathing, subtle eye movement. Photorealistic cinematic film. "

            + (shot.get("motion_prompt_extra") or ""))


def shot_audio(cfg, episode, shot, row, seconds, path):
    """The lines of the characters on screen at their places in the shot, silence elsewhere (off-screen lines are left
    out so nobody on screen mouths them)."""
    on_screen = {ch.get("id") for ch in shot.get("characters", [])}
    voiced = line_takes(episode)
    over = {(d.get("line") or "").strip() for d in shot.get("dialogue") or [] if providers.is_voiceover(shot, d)}
    lines = [x for x in row["lines"] if x[0] in on_screen and x[1].strip() not in over]
    if not lines:
        media._run([cfg["ffmpeg"], "-y", "-v", "error", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo",
                    "-t", f"{seconds:.3f}", path])
        return path
    inputs, graph = [], []
    for k, (_, line, at, _) in enumerate(lines):
        inputs += ["-i", store.abs_media(voiced[line.strip()]["file"])]
        ms = max(0, round(at * 1000))
        graph.append(f"[{k}:a]aresample=48000,aformat=channel_layouts=stereo,adelay={ms}|{ms}[a{k}]")
    mix = "".join(f"[a{k}]" for k in range(len(lines))) + (f"amix=inputs={len(lines)}:normalize=0" if len(lines) > 1 else "anull")
    media._run([cfg["ffmpeg"], "-y", "-v", "error", *inputs, "-filter_complex", ";".join(graph + [mix + ",apad[out]"]),
                "-map", "[out]", "-t", f"{seconds:.3f}", "-ar", "48000", path])
    return path


def speaker_audio(cfg, episode, shot, row, speaker_id, seconds, path):
    """One speaker's turn-timed dialogue, with silence throughout the other speaker's turns."""
    speaker_shot = {**shot, "characters": [{"id": speaker_id}]}
    speaker_row = {**row, "lines": [line for line in row["lines"] if line[0] == speaker_id]}
    return shot_audio(cfg, episode, speaker_shot, speaker_row, seconds, path)


# ── Who talks where: InfiniteTalk's two-speaker mode ─────────────────────────────────────────────────────────────
# In single-speaker mode InfiniteTalk's audio cross-attention reaches every face in the picture, so with two people in
# frame both mouths move to the one voice. Its two-speaker mode takes two time-aligned audio streams and two masks of
# the first frame; each picture token follows the stream of the person whose masked region it resembles most. So
# every lip-synced shot with two or more faces runs in two-speaker mode: each speaker gets their own lines with silence
# in the other's turns, and a listener gets a silent stream (silence drives a closed, still mouth).

HIDDEN_FACE = ("offscreen", "back_of_head", "silhouette")
_RANK = {"left": 0, "screen left": 0, "left side": 0, "foreground left": 0, "center": 1, "centre": 1, "middle": 1,
         "right": 2, "screen right": 2, "right side": 2, "foreground right": 2}


def visible_faces(shot):
    """Ids of the shot's cast whose face the first frame shows (the plan's offscreen, back-of-head and silhouette
    subjects have no mouth to drive)."""
    hidden = {sub.get("id") for sub in ((shot.get("first_frame") or {}).get("subjects") or [])
              if sub.get("visibility") in HIDDEN_FACE}
    return [ch.get("id") for ch in shot.get("characters", []) if ch.get("id") and ch.get("id") not in hidden]


def talk_plan(shot, row):
    """How the voiced lines of a lip-sync shot reach the faces. None: one face (or nobody on screen speaks), so the
    single-speaker mode is right. Otherwise {"slots": [[ids], [ids]], "voices": [speaker id | None, ...]}: slot k's
    region is driven by voices[k]'s lines alone, and a None voice is silence (the listeners)."""
    faces = visible_faces(shot)
    over = {(d.get("line") or "").strip() for d in shot.get("dialogue") or [] if providers.is_voiceover(shot, d)}
    talk = {}
    for speaker, line, _at, duration in row["lines"]:
        if speaker in faces and line.strip() not in over:
            talk[speaker] = talk.get(speaker, 0.0) + float(duration)
    if len(faces) < 2 or not talk:
        return None
    # The two who talk most (in order of their first line); a third voice has no stream of its own.
    order = list(talk)
    top = sorted(sorted(order, key=lambda cid: -talk[cid])[:2], key=order.index)
    if len(top) == 2:
        return {"slots": [[top[0]], [top[1]]], "voices": top}
    return {"slots": [[top[0]], [cid for cid in faces if cid != top[0]]], "voices": [top[0], None]}


def _fit(width, height, aspect):
    """The centre crop (x0, y0, x1, y1) ComfyUI's common_upscale(..., "center") takes to reach `aspect`."""
    if not aspect or abs(width / height - aspect) < 1e-3:
        return 0, 0, width, height
    if width / height > aspect:
        w = round(height * aspect)
        x0 = (width - w) // 2
        return x0, 0, x0 + w, height
    h = round(width / aspect)
    y0 = (height - h) // 2
    return 0, y0, width, y0 + h


def _position_order(characters, ids):
    by_id = {ch.get("id"): ch for ch in characters}
    rank = lambda cid: _RANK.get(str(by_id.get(cid, {}).get("position") or "").strip().lower())
    known = [rank(cid) for cid in ids]
    # Unknown positions keep the cast order between the known ones (cast order is left to right by default).
    return sorted(ids, key=lambda cid: (rank(cid) if rank(cid) is not None else ids.index(cid) * 2 / max(1, len(ids) - 1),
                                        ids.index(cid))) if any(k is not None for k in known) else list(ids)


def face_boxes(image, characters, ids, refs=None, min_face=24):
    """{id: (x, y, w, h)} face box for each id in the first frame, and how they were matched ("identity",
    "position" or "" when fewer faces than people were found). Faces are matched by likeness to each character's
    reference photos when everyone has one and the best matching is convincing, else by planned screen position
    (left to right)."""
    from itertools import permutations
    from . import detect
    found = [f for f in detect.faces(image) if min(f[2], f[3]) >= min_face]
    found = sorted(found, key=lambda f: -f[2] * f[3])[:len(ids)]
    if len(found) < len(ids):
        return {}, ""
    refs = refs or {}
    if all(refs.get(cid) for cid in ids):
        embs = [detect.embedding(image, f) for f in found]
        ref_embs = {cid: [e for e in (detect.reference_embedding(p) for p in refs[cid] if os.path.isfile(p))
                          if e is not None] for cid in ids}
        if all(ref_embs.values()):
            sims = [[max(detect.similarity(emb, r) for r in ref_embs[cid]) for cid in ids] for emb in embs]
            best, score = None, -9.0
            for perm in permutations(range(len(found))):
                total = sum(sims[perm[k]][k] for k in range(len(ids)))
                if total > score:
                    best, score = perm, total
            worst = min(sims[best[k]][k] for k in range(len(ids)))
            if worst >= detect.RESEMBLES - 0.05:
                return {cid: tuple(float(v) for v in found[best[k]][:4]) for k, cid in enumerate(ids)}, "identity"
    by_x = sorted(found, key=lambda f: f[0] + f[2] / 2)
    return {cid: tuple(float(v) for v in by_x[k][:4]) for k, cid in enumerate(_position_order(characters, ids))}, \
        "position"


def speaker_masks(image_path, characters, slots, directory, refs=None, size=None):
    """Two white region masks for InfiniteTalk's two-speaker mode, one per slot (a slot is a list of character ids).
    Each person's region is their head and shoulders around the face found in the first frame; where two regions meet,
    a pixel belongs to the nearer face, so the regions never overlap. Without enough faces the frame is split into
    vertical strips by planned position. size=(W, H): the masks are cut and scaled like the node's start image (centre
    crop to that shape), so they line up with the picture. Returns ([path1, path2], how) - how is "identity",
    "position" or "strips"."""
    import cv2
    import numpy as np
    image = cv2.imread(image_path)
    if image is None:
        raise ValueError(f"Cannot read first frame for speaker masks: {image_path}")
    height, width = image.shape[:2]
    ids = [cid for slot in slots for cid in slot]
    try:
        boxes, how = face_boxes(image, characters, ids, refs)
    except Exception:                       # detector models unavailable: fall back to strips
        boxes, how = {}, ""
    label = np.full((height, width), -1, dtype=np.int32)
    if boxes:
        yy, xx = np.mgrid[0:height, 0:width].astype(np.float32)
        best = np.full((height, width), np.inf, dtype=np.float32)
        for k, cid in enumerate(ids):
            x, y, w, h = boxes[cid]
            cx, cy = x + w / 2, y + h / 2
            inside = (xx >= x - 1.1 * w) & (xx <= x + 2.1 * w) & (yy >= y - 0.6 * h) & (yy <= y + 2.2 * h)
            dist = np.hypot((xx - cx) / w, (yy - cy) / h)
            take = inside & (dist < best)
            label[take] = k
            best[take] = dist[take]
    else:
        how = "strips"
        order = _position_order(characters, ids)
        edges = np.linspace(0, width, len(order) + 1).round().astype(int)
        for k, cid in enumerate(order):
            label[:, edges[k]:edges[k + 1]] = ids.index(cid)
    os.makedirs(directory, exist_ok=True)
    x0, y0, x1, y1 = _fit(width, height, size[0] / size[1] if size else None)
    paths, start = [], 0
    for index, slot in enumerate(slots):
        members = list(range(start, start + len(slot)))
        start += len(slot)
        mask = np.isin(label, members).astype(np.uint8) * 255
        mask = mask[y0:y1, x0:x1]
        if size:
            mask = cv2.resize(mask, (int(size[0]), int(size[1])), interpolation=cv2.INTER_NEAREST)
        path = os.path.join(directory, f"speaker_{index + 1}_mask.png")
        if not cv2.imwrite(path, mask):
            raise RuntimeError(f"Could not write speaker mask: {path}")
        paths.append(path)
    return paths, how


def dialogue_track(cfg, episode, shot, row, seconds, path):
    """Every voiced line of the shot at its place (on-screen and off-screen speakers), for the take's sound."""
    speakers = [{"id": x[0]} for x in row["lines"]]
    return shot_audio(cfg, episode, {**shot, "characters": list(shot.get("characters", [])) + speakers}, row,
                      seconds, path)


def mux_audio(cfg, video, audio, dst):
    """The picture of `video` with `audio` as its sound (padded with silence, cut to the picture's length)."""
    tmp = dst + ".mux.mp4"
    media._run([cfg["ffmpeg"], "-y", "-v", "error", "-i", video, "-i", audio, "-map", "0:v:0", "-map", "1:a:0",
                "-c:v", "copy", "-af", "apad", "-c:a", "aac", "-b:a", "192k", "-shortest", tmp])
    os.replace(tmp, dst)
    return dst


def workflow(s, image_name, audio_name, text, seconds, seed, prefix):
    lt = s["ltx_lipsync"]
    with open(template(s), encoding="utf-8") as f:
        wf = copy.deepcopy(json.load(f))
    w, h = size(s)
    wf["269"]["inputs"]["image"] = image_name
    wf["276"]["inputs"]["audio"] = audio_name
    wf["340:319"]["inputs"]["value"] = text
    wf["340:306"]["inputs"]["text"] = ["340:319", 0]                 # the prompt as written, no Gemma rewrite
    for node in ("340:345", "340:346", "340:347", "340:348", "340:349"):
        wf.pop(node, None)
    wf["340:314"]["inputs"]["text"] = lt.get("negative") or NEGATIVE
    wf["340:325"]["inputs"]["strength"] = float(lt.get("first_frame_strength", 1.0))
    wf["340:323"]["inputs"]["value"] = int(s["video"]["fps"])
    wf["340:330"]["inputs"]["value"] = w
    wf["340:324"]["inputs"]["value"] = h
    wf["340:331"]["inputs"]["value"] = float(seconds)
    wf["340:286"]["inputs"]["noise_seed"] = int(seed)
    wf["341"]["inputs"]["filename_prefix"] = prefix
    return wf


def sfx_workflow(video_name, seconds, text, seed, prefix):
    return {
        "1": {"class_type": "LoadVideo", "inputs": {"file": video_name}},
        "2": {"class_type": "GetVideoComponents", "inputs": {"video": ["1", 0]}},
        "3": {"class_type": "MMAudioModelLoader", "inputs": {"mmaudio_model": "mmaudio_large_44k_v2_fp16.safetensors", "base_precision": "fp16"}},
        "4": {"class_type": "MMAudioFeatureUtilsLoader", "inputs": {
            "vae_model": "mmaudio_vae_44k_fp16.safetensors", "synchformer_model": "mmaudio_synchformer_fp16.safetensors",
            "clip_model": "apple_DFN5B-CLIP-ViT-H-14-384_fp16.safetensors", "mode": "44k", "precision": "fp16"}},
        "5": {"class_type": "MMAudioSampler", "inputs": {
            "mmaudio_model": ["3", 0], "feature_utils": ["4", 0], "duration": float(seconds), "steps": 25, "cfg": 4.5,
            "seed": int(seed), "prompt": text, "negative_prompt": SFX_NEGATIVE, "mask_away_clip": False,
            "force_offload": True, "images": ["2", 0]}},
        "6": {"class_type": "SaveAudio", "inputs": {"audio": ["5", 0], "filename_prefix": prefix}},
    }


PHONE = "highpass=f=350,lowpass=f=3400,acompressor=threshold=-18dB:ratio=4,volume=1.2"


def is_phone(line):
    return bool(line.get("phone")) or "phone" in (line.get("emotion") or "").lower()


def build_cut(cfg, episode, sid, eid, fps):
    """Timeline body: lip-sync takes cut to the layout, one dialogue lane per speaker (phone lines band-limited),
    the MMAudio bed, and a fade to black on the last clip. Returns (body, new audio assets)."""
    from . import timeline
    rows = {r["id"]: r for r in layout(episode, cfg["ltx_lipsync"]["max_seconds"])}
    voiced = line_takes(episode)
    F = lambda x: round(x * fps)
    shots = sorted(episode["shots"], key=lambda x: x.get("order", 0))
    clips, audio, assets, lanes = [], [], [], {}
    for i, sh in enumerate(shots):
        items = sh["takes"].get("items") or []
        if not items:
            raise ValueError(f"{sh['id']} has no take yet")
        take = items[sh["takes"].get("selected") or 0]
        r = rows[sh["id"]]
        avail = math.floor(media.probe(cfg["ffprobe"], store.abs_media(take["file"]))["duration"] * fps)
        n = max(1, min(F(r["start"] + r["len"]) - F(r["start"]), avail))
        clips.append({"id": "clip_" + sh["id"], "shot_id": sh["id"], "source": take["file"], "source_in": 0, "frames": n,
                      "muted": True, "volume": 1, "lipsync": False, "fade_in": 0,
                      "fade_out": min(n, round(1.5 * fps)) if i == len(shots) - 1 else 0, "speed": 1, "transition": 0,
                      "reframe": {"fit": "cover", "zoom": 1, "x": 0.5, "y": 0.5}})
    starts = timeline.clip_starts(clips)[0]
    by_line = {(d.get("line") or "").strip(): d for sh in shots for d in sh.get("dialogue") or []}
    for (sh, clip, start) in zip(shots, clips, starts):
        r = rows[sh["id"]]
        for speaker, line, at, _ in r["lines"]:
            f = voiced[line.strip()]["file"]
            if is_phone(by_line.get(line.strip(), {})):
                src = store.abs_media(f); dst = os.path.splitext(src)[0] + "_phone.wav"
                if not os.path.isfile(dst):
                    media._run([cfg["ffmpeg"], "-y", "-v", "error", "-i", src, "-af", PHONE, dst])
                f = store.rel(dst)
            assets.append(f)
            length = max(1, math.floor(media.probe(cfg["ffprobe"], store.abs_media(f))["duration"] * fps))
            audio.append({"id": f"dlg_{len(audio):03d}_{sh['id']}", "file": f, "lane": lanes.setdefault(speaker, len(lanes)),
                          "source_in": 0, "start_frame": start + F(at), "frames": length, "loop": False, "volume": 1,
                          "muted": False, "fade_in": 0, "fade_out": 0, "guide": True})
    bed = len(lanes)
    for sh, clip, start in zip(shots, clips, starts):
        p = os.path.join(store.ep_dir(sid, eid), "sfx", sh["id"] + ".flac")
        if not os.path.isfile(p):
            continue
        f = store.rel(p); assets.append(f)
        n = min(clip["frames"], math.floor(media.probe(cfg["ffprobe"], p)["duration"] * fps))
        if n < 1:
            continue
        audio.append({"id": f"sfx_{sh['id']}", "file": f, "lane": bed, "source_in": 0, "start_frame": start, "frames": n,
                      "loop": False, "volume": 0.45, "muted": False, "fade_in": min(3, n // 2), "fade_out": min(3, n // 2),
                      "guide": False})
    return {"clips": clips, "audio": audio}, assets
