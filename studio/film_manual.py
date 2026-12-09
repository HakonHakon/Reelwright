"""Model-specific Film generation. Paid requests are bound to a single quoted operation."""
import copy
import os
import time

from . import agnes, beatfilm, film_cut, film_word_sync, jobs, lipsync_engine, media, openart, openart_mcp, providers, settings, store, workflows


LOCAL_VIDEO = {"ltx", "wan", "wan_fun_control", "infinitetalk", "minimax_local", "ltx_lipsync", "wan_animate"}
OPENART_VIDEO = {"openart", "openart_mcp"}
LIP_SYNC_VIDEO = {"infinitetalk", "ltx_lipsync"}


def validate_video(ref):
    engine, _, model = ref.partition(":")
    if ref == "vivix":
        return engine, model
    providers.validate_model(engine, model)
    if engine not in LOCAL_VIDEO and not model:
        raise ValueError("Choose a specific video model.")
    return engine, model


def _video_inputs(film, beat_id, first_only=False):
    for scene, index, beat in beatfilm.beats(film):
        if beat["id"] != beat_id:
            continue
        if beat["clip"].get("locked"):
            raise ValueError("Unlock the selected take before generating another.")
        plan = next((item for item in beatfilm.clip_plan(scene) if item["beat"] == beat_id), None)
        if plan is None:
            raise ValueError("Give this shot a duration of at least 0.4 seconds before generating video.")
        if first_only:
            plan = {**plan, "to": None, "mode": "hold"}
        end = next((item for item in scene["beats"] if item["id"] == plan["to"]), None)
        frames = []
        for item in [beat, end] if end else [beat]:
            keyframe = item["keyframe"]
            if not (keyframe.get("approved") or keyframe.get("status") == "passed"):
                raise ValueError(f"Approve the picture for {item['id']} before generating video.")
            path = keyframe.get("selected")
            if not path or not os.path.isfile(store.abs_media(path)):
                raise ValueError(f"The approved picture for {item['id']} is missing.")
            frames.append(path)
        return scene, beat, end, plan, frames[0], frames[1] if end else ""
    raise ValueError("Choose a shot in this film.")


def _reference_items(characters, scene, beat, end):
    refs = {}
    for cid in dict.fromkeys([*(beat.get("present") or []), *((end or {}).get("present") or [])]):
        character = characters.get(cid) or {}
        costume = beatfilm._costume_file(scene, cid)
        for ref in [costume, *(character.get("refs") or [])]:
            if ref and os.path.isfile(store.abs_media(ref)):
                refs[store.abs_media(ref)] = character.get("name") or cid
                break
    plate = scene["plate"].get("selected")
    if plate and os.path.isfile(store.abs_media(plate)):
        refs[store.abs_media(plate)] = scene.get("location") or "Set"
    return list(refs.items())


def _motion_input(ep, beat):
    if beat.get("motion_ref"):
        return {"id": beat["id"], "motion_ref": beat["motion_ref"]}
    return next((shot for shot in ep.get("shots") or [] if shot["id"] == beat["id"]), {})


def video_request(s, ep, bible, beat_id, ref, audio_source="", audio_start=None):
    engine, model = validate_video(ref)
    if engine not in LOCAL_VIDEO | OPENART_VIDEO | {"vivix"} and not (engine == "agnes" and agnes.free_video(model)):
        raise ValueError("This connection does not provide a verifiable pre-generation price. Generation is blocked.")
    if engine != "vivix":
        problem = providers.engine_problem(s, engine)
        if problem:
            raise ValueError(problem)
    scene, beat, end, plan, first, last = _video_inputs(beatfilm.normalize(ep.get("film")), beat_id,
                                                      first_only=engine in LIP_SYNC_VIDEO)
    if engine == 'wan_fun_control' and not scene.get('set3d'):
        raise ValueError('Choose a saved 3D location and render this beat camera before using Fun Control.')
    song = None
    if engine in LIP_SYNC_VIDEO:
        if audio_source not in ("", "dialogue", "soundtrack"):
            raise ValueError("Choose dialogue or the cut soundtrack for lip-sync.")
        speakers = {line["speaker"] for line in beatfilm.on_screen_lines(beat)}
        if audio_source == "soundtrack" or (not audio_source and not speakers):
            if not audio_source and not (film_cut.current(beatfilm.normalize(ep.get("film"))).get("music") or {}).get("file"):
                raise ValueError("Add a dialogue line for a visible character, or choose Cut soundtrack as the lip-sync audio.")
            _, track, start, length = film_word_sync.song_take_plan(ep, beat_id, s, audio_start, plan["seconds"])
            song = {"file": track, "source_in": start, "seconds": length}
        elif not speakers:
            raise ValueError("Open Dialogue and add a line for a character listed as visible in this beat.")
        elif engine == "ltx_lipsync" and len(speakers) > 1:
            raise ValueError("Choose InfiniteTalk for two on-screen speakers.")
    if engine == "wan_animate":
        shot = _motion_input(ep, beat)
        if not (shot.get("motion_ref") or shot.get("motion_preset") or (shot.get("reference") or {}).get("start_s") is not None):
            raise ValueError("Upload a motion reference in the take editor for Wan Animate.")
    aspect = (bible.get("style") or {}).get("aspect") or "9:16"
    mode = "image2video"
    kwargs = {}
    seconds = plan["seconds"]
    if engine in OPENART_VIDEO:
        seconds = max(1, min(30, round(seconds)))
    if engine == "openart_mcp":
        modes = openart_mcp.video_modes(model)
        if "image2video" not in modes:
            if "element2video" not in modes or not _reference_items(bible.get("characters") or {}, scene, beat, end):
                raise ValueError("This model needs character or set reference images for an element video.")
            mode = "element2video"
        kwargs = openart_mcp.quote_params(model, seconds, aspect, mode)
        seconds = int(kwargs.get("duration") or seconds)
    if engine in {"openart", "openart_mcp", "ltx_lipsync", "infinitetalk", "wan_animate", "wan_fun_control"} and last and not (
            engine == "openart_mcp" and mode == "image2video" and openart_mcp.supports_end_frame(model)):
        raise ValueError("This model cannot use an ending picture. Choose “Use first picture only” in Shot controls, or select a model that supports both pictures.")
    return {"engine": engine, "model": model, "mode": mode, "seconds": seconds, "aspect": aspect,
            "first": first, "last": last, "kwargs": kwargs, "song": song}


def video_lines(request, beat_id):
    engine, model, mode = (request[key] for key in ("engine", "model", "mode"))
    if engine == "vivix":
        from . import film_video
        aspect = "9:16" if beatfilm.sizes(request["aspect"])["image"][0] < beatfilm.sizes(request["aspect"])["image"][1] else "16:9"
        quote = {"credits_per_generation": int(film_video.vivix_quote(aspect))}
        engine, model = "openart_mcp", "vivix-w1"
    elif engine == "openart":
        quote = openart.model_quote(model)
    elif engine == "openart_mcp":
        quote = openart_mcp.model_quote(model, request["kwargs"], mode)
    else:
        return []
    return [{"engine": engine, "model": model, "mode": mode, "shot_id": f"film-video:{beat_id}",
             "credits_per_generation": int(quote["credits_per_generation"]), "balance": quote.get("balance"),
             "seconds": request["seconds"], "aspect": request["aspect"],
             # The shared quote matcher fingerprints this field.
             "image_options": {key: request[key] for key in ("seconds", "aspect", "first", "last")}}]


def _local_video(cx, engine, scene, beat, end, plan, first, last, dest):
    if engine in {"ltx", "infinitetalk", "ltx_lipsync"}:
        beatfilm.make_voices(cx, beat_id=beat["id"])
    if engine in {"ltx", "infinitetalk", "wan", "wan_fun_control"}:
        return beatfilm._render_beat_clip(cx, engine, scene, beat, end, plan, first, last, dest, 1, 0, 0, 0)["voice"]
    c = beatfilm._comfy(cx.s)
    prefix = os.path.splitext(os.path.basename(dest))[0]
    start = c.upload(cx.abs(first), f"{prefix}_start.png")
    prompt = beatfilm.clip_prompt(beat, cx.style, cx.names, end)
    seconds = plan["seconds"]
    if engine == "minimax_local":
        finish = c.upload(cx.abs(last), f"{prefix}_end.png") if last else None
        workflow = workflows.minimax_h3_i2v(cx.s, prompt, start, workflows.minimax_h3_frames(max(4.0, seconds)),
                                            cx.seed, finish, f"film/{prefix}")
    elif engine == "ltx_lipsync":
        fps = int(cx.s["video"]["fps"])
        voice_path = os.path.splitext(dest)[0] + "_voice.wav"
        lines = beatfilm.on_screen_lines(beat)
        if any(not line.get("audio") or not os.path.isfile(cx.abs(line["audio"])) for line in lines):
            raise ValueError("The dialogue has no voiced audio to drive lip-sync.")
        seconds = max(seconds, beatfilm.talk_duration(cx, lines) + .1)
        length = (lipsync_engine.frames_for(seconds, fps) - 1) / fps
        beatfilm._talk_audio(cx, lines, voice_path, length)
        workflow = lipsync_engine.workflow(cx.s, start, c.upload(voice_path, f"{prefix}_voice.wav"), prompt,
                                            length, cx.seed, f"film/{prefix}")
    elif engine == "wan_animate":
        episode = store.get_episode(cx.sid, cx.eid)
        driver = jobs.motion_driver(cx.s, cx.sid, cx.eid, episode, _motion_input(episode, beat), seconds,
                                    os.path.dirname(dest))
        if not driver:
            raise ValueError("The motion reference could not be found.")
        workflow = workflows.wan_animate(cx.s, prompt, start, c.upload(driver, f"{prefix}_motion.mp4"),
                                         workflows.wan_frames(seconds, int(cx.s["wan"]["fps"])), cx.seed,
                                         f"film/{prefix}", interp_model=jobs.wan_interp(cx.s, c))
    else:
        raise ValueError("Unknown local video engine.")
    result = c.run(workflow, cancel=lambda: cx.job.cancel_flag)
    c.download(result["videos"][0], dest)
    return engine == "ltx_lipsync"


def job_video(job, sid, eid, beat_id, request, openart_approval=None):
    cx = beatfilm._Ctx(job, sid, eid)
    engine, model = request["engine"], request["model"]
    if engine in LIP_SYNC_VIDEO:
        cx.s = settings.for_episode(cx.s, store.get_episode(sid, eid))
    scene, beat, end, plan, first, last = _video_inputs(cx.film, beat_id, first_only=engine in LIP_SYNC_VIDEO)
    if (first, last) != (request["first"], request["last"]):
        raise ValueError("The shot's pictures changed. Reopen the editor and request a new render.")
    job.say(f"{beat_id}: rendering one take with {model or engine}")
    job.progress = [0, 1]
    folder = os.path.join(cx.dir, scene["id"])
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, f"{beat_id}_manual_{time.time_ns()}.mp4")
    prompt = beatfilm.clip_prompt(beat, cx.style, cx.names, end)
    voice = False
    song = request.get("song")
    if song and engine in LIP_SYNC_VIDEO:
        film_word_sync.render_song_video(cx, cx.s, beat, song["file"], song["source_in"], song["seconds"], engine, path)
    elif engine in LOCAL_VIDEO:
        voice = _local_video(cx, engine, scene, beat, end, plan, first, last, path)
    elif engine == "agnes" and agnes.free_video(model):
        path, _, _, _ = agnes.generate_video(job, cx.s, cx.abs(first), prompt, plan["seconds"], folder,
                                             model, request["aspect"], last=cx.abs(last) if last else "")
    elif engine in OPENART_VIDEO | {"vivix"}:
        operation = f"film-video:{beat_id}"
        approval_engine = "openart_mcp" if engine == "vivix" else engine
        line = openart.authorize_generation(openart_approval, operation, model or "vivix-w1", 1, approval_engine)
        try:
            if engine == "openart":
                path, _, _ = openart.generate(job, cx.abs(first), prompt, model,
                                              request["seconds"], request["aspect"], folder)
            elif engine == "openart_mcp":
                path, _, _ = openart_mcp.generate(job, cx.abs(first), prompt, model, request["seconds"],
                                                  request["aspect"], folder, mode=request["mode"],
                                                  references=_reference_items(cx.chars, scene, beat, end),
                                                  end_frame=cx.abs(last) if last else "")
            else:
                price = int(line["credits_per_generation"])
                beatfilm._render_beat_clip(cx, engine, scene, beat, end, plan, first, last, path, 1, 0, price, price)
        except BaseException:
            openart.finish_generation(openart_approval, line, sid, eid, operation, "uncertain")
            raise
        openart.finish_generation(openart_approval, line, sid, eid, operation, "complete")
    else:
        raise ValueError("This model has no approved generation route.")
    info = media.probe(cx.s["ffprobe"], path)
    if not info["width"] or not info["duration"]:
        raise ValueError("The selected model returned no playable video.")
    seconds = info["duration"]
    item = {"file": store.rel(path), "mode": plan["mode"], "to": plan["to"], "seconds": seconds,
            "from": beatfilm._clip_key(beat, end, engine), "engine": engine, "model": model,
            "lipsync": bool(voice), "checks": [], "status": "manual"}
    if getattr(cx, 'video3d', {}).get(beat_id):
        item['composite3d'] = cx.video3d[beat_id]
    if song:
        item["song"] = {**song, "preview_audio": True}
        item["trim_in_manual"] = 0
    history = copy.deepcopy(beatfilm.clip_history(beat))
    beat["clip"] = {**item, "history": [*history, item], "selected": item["file"]}
    cx.save()
    job.progress = [1, 1]


def asset_inputs(cx, scene_id, cid, source):
    scene = next((scene for scene in cx.film["scenes"] if scene["id"] == scene_id), None)
    if scene is None:
        raise ValueError("Choose a set in this film.")
    if not cid:
        current = scene["plate"].get("selected")
        edit_model = source in {"qwen_refs", "qwen_2511"}
        refs = [cx.abs(current)] if current and edit_model else []
        if edit_model and (not refs or not os.path.isfile(refs[0])):
            raise ValueError("Upload or select a set picture before using an image-edit model.")
        return scene, None, refs, f"set:{scene_id}"
    person = next((person for person in scene["cast"] if person["id"] == cid), None)
    if person is None:
        raise ValueError("Choose a performer in this scene.")
    refs = cx.ref_photos(cid, 3)
    if not refs:
        raise ValueError("Upload a reference photo for this performer first.")
    return scene, person, refs, f"costume:{scene_id}:{cid}"


def job_asset_image(job, sid, eid, scene_id, cid, source, openart_approval=None):
    cx = beatfilm._Ctx(job, sid, eid)
    cx.openart_approval = openart_approval
    scene, person, refs, operation = asset_inputs(cx, scene_id, cid, source)
    if person is None:
        prompt = beatfilm.plate_prompt(scene, cx.style)
    else:
        prompt = (f"Full body photograph of {cx.names.get(cid, cid)} on a plain light grey studio background. "
                  f"Keep exactly the face, hair and body in the reference pictures. Dress them in "
                  f"{person.get('wardrobe') or 'the same clothes'}. {beatfilm._look(cx.style)}. One person, no text.")
    job.progress = [0, 1]
    job.say(f"Rendering {operation} with {source}")
    paths = beatfilm.render_model_images(cx, source, prompt, refs, cx.seed, 1, os.path.join(cx.dir, scene_id),
                                         f"manual_image_{time.time_ns()}", operation)
    if not paths:
        raise RuntimeError("The image model returned no picture.")
    items = [{"file": store.rel(path), "manual": True, "source": source} for path in paths]
    if person is None:
        plate = scene["plate"]
        plate.setdefault("candidates", []).extend(items)
    else:
        person.setdefault("costume_candidates", []).extend(items)
    cx.save()
    job.progress = [1, 1]
    job.say("Picture saved. Select it in the card editor to use it.")
