"""Durable feature-film directing progress, derived from Reelwright's saved reviews and jobs."""
from __future__ import annotations
import os

import time
import uuid

from . import elements, jobs, store

VERSION = 1
MAX_MESSAGES = 40


def is_movie(sid: str) -> bool:
    return (store.get_series(sid) or {}).get("production_type") == "movie"


def _initial(episode: dict) -> dict:
    return {
        "version": VERSION,
        "status": "planning",
        "stage": "planning",
        "paused": False,
        "autopilot_enabled": False,
        "mode": "manual",
        "pending_question": None,
        "event_ids": [],
        "plan_revision": 1,
        "active_job": None,
        "last_job": None,
        "recovery": None,
        "next_frame_shot": None,
        "next_take_shot": None,
        "updated_at": store.now(),
    }


AUTO_NOTE_PREFIXES = ("Frame fix:", "Director correction:")


def drop_auto_notes(shot: dict, fields=("image_prompt_extra", "motion_prompt_extra")) -> None:
    """Remove the Director's own earlier corrections from a shot: when the user asks for a change, older
    automatic notes (e.g. 'over-the-shoulder shot') must not contradict it."""
    for field in fields:
        shot[field] = "\n".join(x for x in str(shot.get(field) or "").splitlines()
                                if x.strip() and not x.startswith(AUTO_NOTE_PREFIXES))
    if "image_prompt_extra" in fields:
        if shot.get("frame_diagnoses"):
            shot.setdefault("frame_diagnoses_archived", []).extend(shot.pop("frame_diagnoses"))


def invalidate_plan(episode: dict, shot_ids: list[str], frame_ids: list[str] | None = None,
                    changes: list[str] | None = None, review: bool = True) -> None:
    """Record a plan revision and reopen review for exactly the shots that were changed. frame_ids: the shots
    whose first frame must be redrawn (default: all of shot_ids); the others keep their locked frame and only
    get a new take. The film-wide approvals (shot list, frames, takes) stay: every unchanged shot keeps its
    approved frame and take, so nothing has to be approved again from the shot list. With `review`, the Director
    first shows `changes` and what it will redo, and waits for the user's go-ahead."""
    state = episode.get("movie_director")
    if not isinstance(state, dict):
        state = _initial(episode)
    affected = set(shot_ids)
    frames = affected if frame_ids is None else set(frame_ids)
    for shot in episode.get("shots") or []:
        if shot.get("id") in affected:
            if shot.get("id") in frames:
                (shot.get("frame") or {})["locked"] = False
            (shot.get("takes") or {})["locked"] = False
    # The cut no longer matches the film; the approvals of the unchanged shots still hold.
    episode["outputs"] = {}
    state = {**state, "version": VERSION, "plan_revision": int(state.get("plan_revision") or 1) + 1,
             "invalidated_shots": sorted(set(shot_ids)), "stage": "plan_review", "status": "awaiting_review",
             "pending_question": None, "recovery": None, "assembly_decision": None,
             "change_review": ({"shots": sorted(affected), "frames": sorted(frames & affected),
                                "changes": [str(c)[:300] for c in (changes or [])][:20]} if review and affected else None),
             "updated_at": store.now()}
    for key in list((state.get("auto_retries") or {})):
        if any(key.endswith(f":{shot_id}") for shot_id in affected):
            state["auto_retries"].pop(key, None)
    for shot_id in affected:
        (state.get("auto_retry_pending") or {}).pop(shot_id, None)
    episode["movie_director"] = state


def start(sid: str, eid: str) -> dict:
    """Enable the chat-led run mode for a newly created movie."""
    episode = store.get_episode(sid, eid) or {}
    state = {**_initial(episode), **(episode.get("movie_director") or {})}
    state.update({"mode": "run", "paused": False, "pending_question": None, "updated_at": store.now()})
    store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    return state


def chat_event(sid: str, eid: str, content: str, *, artifacts: list[dict] | None = None,
               choices: list[dict] | None = None, event_id: str | None = None) -> dict:
    """Append a Director status/result/question message without replacing user chat history."""
    result = {}
    def apply(ep):
        state = ep.setdefault("movie_director", _initial(ep))
        if event_id and event_id in state.get("event_ids", []):
            result["duplicate"] = True
            return
        message = {"role": "assistant", "content": str(content)[:2000], "actions": [],
                   "choices": choices or [], "artifacts": artifacts or [], "movie_event": True, "at": time.time()}
        messages = ep.setdefault("director", {"messages": []}).setdefault("messages", [])
        messages.append(message)
        del messages[:-MAX_MESSAGES]
        if event_id:
            ids = state.setdefault("event_ids", [])
            ids.append(event_id)
            del ids[:-100]
        result["message"] = message
    store.update_episode(sid, eid, apply)
    return result


def ask(sid: str, eid: str, question: str, choices: list[dict], *, kind: str, payload: dict | None = None,
        artifacts: list[dict] | None = None) -> dict:
    """Persist a typed decision and render it as clickable choices in Director chat."""
    episode = store.get_episode(sid, eid) or {}
    state = {**_initial(episode), **(episode.get("movie_director") or {})}
    if state.get("pending_question"):
        return state["pending_question"]
    qid = uuid.uuid4().hex[:12]
    options = [{"id": str(item["id"]), "label": str(item["label"])[:80],
                "description": str(item.get("description") or "")[:180]} for item in choices]
    pending = {"id": qid, "kind": kind, "payload": payload or {}, "choices": options, "created_at": store.now()}
    state.update({"pending_question": pending, "status": "awaiting_input", "stage": "user_input", "updated_at": store.now()})
    store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    chat_event(sid, eid, question, artifacts=artifacts,
               choices=[{"label": item["label"], "description": item["description"],
                         "value": item["id"], "question_id": qid} for item in options],
               event_id=None)
    def tag_question(ep):
        messages = (ep.get("director") or {}).get("messages") or []
        for message in reversed(messages):
            if any(item.get("question_id") == qid for item in message.get("choices") or []):
                message["question_id"] = qid
                break
    store.update_episode(sid, eid, tag_question)
    return pending


def answer(sid: str, eid: str, question_id: str, choice_id: str, user_text: str | None = None,
           actor: str = "user") -> tuple[dict, dict]:
    """Consume a current workflow choice once; callers perform its validated operation."""
    state = refresh(sid, eid)
    question = (state or {}).get("pending_question") or {}
    if not question or question.get("id") != question_id:
        raise ValueError("That Director question is no longer current. The conversation has been updated.")
    choice = next((item for item in question.get("choices") or [] if item.get("id") == choice_id), None)
    if not choice:
        raise ValueError("Choose one of the current Director options.")
    state["pending_question"] = None
    state["updated_at"] = store.now()
    store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    def save_answer(ep):
        messages = ep.setdefault("director", {"messages": []}).setdefault("messages", [])
        for message in reversed(messages):
            if message.get("question_id") == question_id:
                message["answered"] = True
                break
        messages.append({"role": actor if actor in {"user", "assistant"} else "user",
                         "content": str(user_text or choice["label"])[:2000], "at": time.time()})
        del messages[:-MAX_MESSAGES]
    store.update_episode(sid, eid, save_answer)
    return state, question


def dismiss_pending(ep: dict) -> None:
    state = ep.get("movie_director") or {}
    pending = state.get("pending_question") or {}
    qid = pending.get("id")
    if qid:
        for message in reversed((ep.get("director") or {}).get("messages") or []):
            if message.get("question_id") == qid:
                message["answered"] = True
                break
    state["pending_question"] = None
    ep["movie_director"] = state


def job_finished(job) -> None:
    """Wake the movie workflow after any of its planning or rendering jobs finish."""
    sid, eid = job.params.get("sid"), job.params.get("eid") or getattr(job, "director_eid", None)
    if sid and not eid and job.kind in {"sheet", "plates"}:
        # Older asset submissions did not carry an episode id. Resolve them from their target element.
        candidates = []
        for row in store.list_episodes(sid):
            episode = store.get_episode(sid, row.get("id")) or {}
            if (store.get_series(sid) or {}).get("production_type") != "movie":
                continue
            chars, locations = elements.usage(episode)
            target = job.params.get("cid") if job.kind == "sheet" else job.params.get("lid")
            if target in (chars if job.kind == "sheet" else locations):
                candidates.append(episode)
        active = next((episode for episode in candidates
                       if ((episode.get("movie_director") or {}).get("active_job") or {}).get("id") == job.id), None)
        eid = (active or (candidates[0] if len(candidates) == 1 else {})).get("id")
    if not sid or not eid or not is_movie(sid):
        return
    try:
        from . import app
        app.advance_movie_workflow(sid, eid)
    except Exception as exc:
        try:
            def mark(ep):
                state = ep.setdefault("movie_director", _initial(ep))
                state["recovery"] = {"kind": job.kind, "status": "director_error", "message": str(exc)[:500]}
                state["status"], state["stage"], state["updated_at"] = "needs_attention", "recovery", store.now()
            store.update_episode(sid, eid, mark)
        except Exception:
            pass


def _job_status(job_id: str | None) -> dict | None:
    if not job_id:
        return None
    return next((row for row in jobs.QUEUE.list() if row.get("id") == job_id), None)


def refresh(sid: str, eid: str) -> dict | None:
    """Reconcile durable progress with actual saved outputs, approvals, and queue/job history."""
    if not is_movie(sid):
        return None
    episode = store.get_episode(sid, eid)
    if not episode:
        return None
    current = episode.get("movie_director")
    state = {**_initial(episode), **(current if isinstance(current, dict) else {})}
    state["version"] = VERSION
    bible = store.bible(sid)
    shot_states = {}
    ordered = sorted(episode.get("shots") or [], key=lambda shot: shot.get("order", 0))
    by_id = {shot.get("id"): shot for shot in ordered}
    for shot in ordered:
        frame = shot.get("frame") or {}
        takes = shot.get("takes") or {}
        selected = frame.get("selected")
        candidates = frame.get("candidates") or []
        fresh = frame.get("bible_sig") in ("", store.bible_signature(bible, shot))
        linked = by_id.get(shot.get("frame_from")) if shot.get("frame_from") else None
        linked_frame = (linked or {}).get("frame") or {}
        linked_fresh = linked_frame.get("bible_sig") in ("", store.bible_signature(bible, linked)) if linked else False
        # A locked frame is approved, full stop: a later check, a changed signature or a re-run review must not
        # silently reopen it (that looped on locked shots and redrew accepted frames). Only an explicit request
        # (invalidate_plan for the shots the user changed) unlocks a frame.
        linked_approved = bool(linked and ((linked.get("start_mode") == "chain") or linked_frame.get("locked")))
        frame_approved = (shot.get("start_mode") == "chain" or linked_approved or
                          (selected is not None and bool(frame.get("locked"))))
        take_selected = takes.get("selected")
        take_items = takes.get("items") or []
        take_approved = take_selected is not None and bool(takes.get("locked")) and bool(take_items)
        shot_states[shot["id"]] = {
            "frame": "approved" if frame_approved else "review" if candidates else "pending",
            "frame_selected": selected,
            "frame_candidate_count": len(candidates),
            "frame_check": candidates[selected].get("check") if isinstance(selected, int) and 0 <= selected < len(candidates) else None,
            "take": "approved" if take_approved else "review" if take_items else "pending",
            "take_selected": take_selected,
            "take_count": len(take_items),
            "take_flags": sorted({flag for take in take_items for flag in take.get("flags", [])})[:8],
        }
    state["shots"] = shot_states
    state["completion"] = {
        "shot_count": len(ordered),
        "approved_frames": sum(1 for item in shot_states.values() if item["frame"] == "approved"),
        "approved_takes": sum(1 for item in shot_states.values() if item["take"] == "approved"),
        "missing_frames": [shot["id"] for shot in ordered if shot_states[shot["id"]]["frame"] != "approved"],
        "missing_takes": [shot["id"] for shot in ordered if shot_states[shot["id"]]["take"] != "approved"],
        "planned_seconds": round(sum(float(shot.get("duration_s") or 0) for shot in ordered), 1),
    }
    state["next_frame_shot"] = next((shot["id"] for shot in ordered
                                     if shot.get("start_mode") != "chain" and shot_states[shot["id"]]["frame"] != "approved"), None)
    state["next_take_shot"] = next((shot["id"] for shot in ordered
                                    if shot_states[shot["id"]]["take"] != "approved"), None)
    recovery = state.get("recovery")
    if isinstance(recovery, dict) and recovery.get("shot_id") in shot_states:
        recovered = shot_states[recovery["shot_id"]]
        if ((recovery.get("kind") == "frames" and recovered["frame"] == "approved") or
                (recovery.get("kind") == "takes" and recovered["take"] == "approved")):
            state["recovery"] = None

    active = state.get("active_job")
    if isinstance(active, dict) and active.get("id"):
        job = _job_status(active["id"])
        if job and job.get("status") in ("queued", "running"):
            active = {**active, "status": job["status"], "progress": job.get("progress"), "phase": job.get("phase") or ""}
            state["active_job"] = active
        elif job:
            state["last_job"] = {"id": job["id"], "kind": active.get("kind"), "shot_id": active.get("shot_id"),
                                 "status": job.get("status"), "error": (job.get("error") or "")[:500]}
            state["active_job"] = None
            if job.get("status") in ("error", "cancelled", "interrupted"):
                state["recovery"] = {"job_id": job["id"], "status": job["status"],
                                      "message": (job.get("error") or "Generation stopped before completion.")[:500],
                                      "shot_id": active.get("shot_id"), "kind": active.get("kind")}
            else:
                state["recovery"] = None
        else:
            state["active_job"] = None
            state["recovery"] = {"job_id": active["id"], "status": "missing",
                                  "message": "The linked job is no longer in Reelwright's job history. Review saved outputs, then retry this shot if needed.",
                                  "shot_id": active.get("shot_id"), "kind": active.get("kind")}

    gates = episode.get("gates") or {}
    if state.get("mode") == "complete" and (state.get("active_job") or {}).get("kind") == "audio":
        state["stage"], state["status"] = "audio_repair", "running"
    elif state.get("mode") == "complete":
        state["stage"], state["status"] = "complete", "complete"
    elif state.get("recovery"):
        state["stage"] = "recovery"
        state["status"] = "needs_attention"
    elif state.get("active_job"):
        kind = state["active_job"].get("kind")
        state["stage"] = ("frame_generation" if kind == "frames" else "take_generation" if kind == "takes"
                          else "review" if kind == "review" else "audio_repair" if kind == "audio"
                          else "asset_generation" if kind == "assets"
                          else "assembly" if kind == "assembly" else "planning")
        state["status"] = "running"
    elif (episode.get("assistant") or {}).get("status") not in ("planned", "complete"):
        state["stage"], state["status"] = "planning", "running"
    elif not gates.get("shots"):
        state["stage"], state["status"] = "plan_review", "awaiting_review"
    elif state["next_frame_shot"]:
        state["stage"], state["status"] = "frame_review", "running"
    elif not gates.get("frames"):
        state["stage"], state["status"] = "frame_stage_review", "awaiting_review"
    elif state["next_take_shot"]:
        state["stage"], state["status"] = "take_review", "running"
    elif not gates.get("takes"):
        state["stage"], state["status"] = "take_stage_review", "awaiting_review"
    else:
        state["stage"], state["status"] = "assembly", "ready"

    def persist(ep):
        latest = ep.get("movie_director")
        latest = dict(latest) if isinstance(latest, dict) else _initial(ep)
        # Refresh derived progress without replacing mutable controls another request may just have changed.
        for key in ("version", "shots", "completion", "next_frame_shot", "next_take_shot"):
            latest[key] = state.get(key)
        # A "retry this step?" question about a shot the user has since approved is answered by that approval
        # (Pink Kitchen S01_SH03: the stale question kept the Director in user_input after the frame was approved).
        question = latest.get("pending_question") or {}
        payload = question.get("payload") or {}
        shot_state = shot_states.get(payload.get("shot_id")) or {}
        if question.get("kind") == "recovery" and shot_state and (
                shot_state.get("take") == "approved" if payload.get("kind") == "takes"
                else shot_state.get("frame") == "approved"):
            latest["pending_question"] = None
        if latest.get("active_job") == (current or {}).get("active_job"):
            for key in ("active_job", "last_job", "recovery"):
                latest[key] = state.get(key)
        if latest.get("mode") == "complete" and (latest.get("active_job") or {}).get("kind") == "audio":
            latest["stage"], latest["status"] = "audio_repair", "running"
        elif latest.get("mode") == "complete":
            latest["stage"], latest["status"] = "complete", "complete"
        elif latest.get("recovery"):
            latest["stage"], latest["status"] = "recovery", "needs_attention"
        elif latest.get("active_job"):
            kind = latest["active_job"].get("kind")
            latest["stage"] = ("frame_generation" if kind == "frames" else "take_generation" if kind == "takes"
                                else "review" if kind == "review" else "audio_repair" if kind == "audio"
                                else "asset_generation" if kind == "assets"
                               else "assembly" if kind == "assembly" else "planning")
            latest["status"] = "running"
        elif latest.get("pending_question"):
            latest["stage"], latest["status"] = "user_input", "awaiting_input"
        else:
            latest["stage"], latest["status"] = state.get("stage"), state.get("status")
        latest["updated_at"] = store.now()
        ep["movie_director"] = latest

    # Always merge inside the store lock: GET/pulse requests can overlap job submission and chat updates.
    store.update_episode(sid, eid, persist)
    return store.get_episode(sid, eid).get("movie_director")


def track_job(sid: str, eid: str, job, kind: str, shot_id: str | None) -> dict | None:
    if not is_movie(sid):
        return None
    def apply(ep):
        state = ep.setdefault("movie_director", _initial(ep))
        state["active_job"] = {"id": job.id, "kind": kind, "shot_id": shot_id, "status": "queued"}
        state["recovery"] = None
        state["updated_at"] = store.now()
    store.update_episode(sid, eid, apply)
    return refresh(sid, eid)


def control(sid: str, eid: str, action: str) -> dict:
    if action not in {"pause", "resume", "autopilot_on", "autopilot_off"}:
        raise ValueError("Choose pause, resume, or an autopilot setting.")
    state = refresh(sid, eid)
    if state is None:
        raise ValueError("This project is not a feature film.")
    if action in {"pause", "resume"}:
        state["paused"] = action == "pause"
    else:
        state["autopilot_enabled"] = action == "autopilot_on"
        if action == "autopilot_on":
            state["paused"] = False
    state["updated_at"] = store.now()
    store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    return state


SHOT_REPAIR_FIELDS = ("light", "camera", "framing", "time_of_day", "frame_source", "solid_frame")


def _archive(container: dict, key: str) -> None:
    """Move generated items out of play without deleting them: files stay on disk and in '<key>_archived'."""
    items = container.get(key) or []
    if items:
        container.setdefault(f"{key}_archived", []).extend(items)
    container[key] = []


def undo_frame_doctor(sh: dict) -> bool:
    """Put back the shot text the frame doctor changed: the planned action, no setting override, no 'Frame fix:'
    lines, the planned frame source. Camera and light edits are not recorded with their old values and stay."""
    if not (sh.get("frame_diagnoses") or sh.get("action_history") or sh.get("setting_override")
            or "Frame fix:" in (sh.get("image_prompt_extra") or "")):
        return False
    history = sh.pop("action_history", None) or []
    if history and history[0]:
        sh["action"] = history[0]
    if sh.get("frame_diagnoses"):
        sh["frame_source"] = ""
        sh.pop("solid_frame", None)
    sh.setdefault("frame_diagnoses_archived", []).extend(sh.pop("frame_diagnoses", None) or [])
    sh.pop("setting_override", None)
    sh["image_prompt_extra"] = "\n".join(x for x in (sh.get("image_prompt_extra") or "").splitlines()
                                         if x.strip() and not x.startswith("Frame fix:"))
    return True


def clear_frames(sid: str, eid: str, undo_doctor: bool = True) -> dict:
    """Keep the plan, drop every generated first frame and take (archived, files kept) and pause the Director, so a
    fresh frame pass starts from shot one. undo_doctor also reverts the frame doctor's edits to the shot text."""
    report: dict = {}

    def apply(ep):
        restored, cleared = [], 0
        for sh in ep.get("shots") or []:
            if undo_doctor and undo_frame_doctor(sh):
                restored.append(sh["id"])
            frame = sh.setdefault("frame", {})
            cleared += len(frame.get("candidates") or [])
            _archive(frame, "candidates")
            frame.update({"selected": None, "locked": False})
            frame.pop("bible_sig", None)
            takes = sh.setdefault("takes", {})
            _archive(takes, "items")
            takes.update({"selected": None, "locked": False, "trim_in": 0.0, "trim_out": 0.0})
        ep.setdefault("gates", {}).update({"frames": False, "animatic": False, "takes": False})
        outputs = ep.get("outputs") or {}
        ep["outputs"] = {"timeline_versions": outputs.get("timeline_versions") or [],
                         "previous_final": outputs.get("final") or outputs.get("previous_final")}
        dismiss_pending(ep)
        state = {**_initial(ep), **(ep.get("movie_director") or {})}
        for key in ("auto_retries", "auto_retry_pending", "frame_review_from"):
            state[key] = {}
        state.update({"paused": True, "pending_question": None, "recovery": None, "next_frame_shot": None,
                      "next_take_shot": None, "active_job": None, "assembly_decision": "rebuild",
                      "voiceover_voiced_rev": None, "updated_at": store.now()})
        ep["movie_director"] = state
        report.update({"restored_shots": restored, "archived_candidates": cleared,
                       "shots": len(ep.get("shots") or [])})

    store.update_episode(sid, eid, apply)
    return report


def purge_frames(sid: str, eid: str, keep: list[str]) -> dict:
    """Delete (not archive) every first-frame image and candidate record of the shots not in keep, archived ones
    included; the plan and the kept shots are untouched. Leaves the Director paused."""
    import shutil
    report = {"deleted_dirs": [], "records": 0}

    def apply(ep):
        for sh in ep.get("shots") or []:
            if sh["id"] in keep:
                continue
            frame = sh.setdefault("frame", {})
            report["records"] += len(frame.get("candidates") or []) + len(frame.get("candidates_archived") or [])
            frame.update({"candidates": [], "candidates_archived": [], "selected": None, "locked": False})
            frame.pop("bible_sig", None)
            folder = os.path.join(store.ep_dir(sid, eid), "frames", sh["id"])
            if os.path.isdir(folder):
                shutil.rmtree(folder)
                report["deleted_dirs"].append(sh["id"])
        ep.setdefault("gates", {})["frames"] = False
        state = {**_initial(ep), **(ep.get("movie_director") or {})}
        state.update({"paused": True, "active_job": None, "next_frame_shot": None, "updated_at": store.now()})
        ep["movie_director"] = state

    store.update_episode(sid, eid, apply)
    return report


def accept_current_frames(sid: str, eid: str) -> dict:
    """Lock each shot's newest frame as the accepted one and mark the production assets prepared for this plan
    revision, so resuming moves on to video instead of reopening every shot to redraw it."""
    report = {"locked": [], "empty": []}

    def apply(ep):
        b = store.bible(sid)
        for sh in ep.get("shots") or []:
            frame = sh.setdefault("frame", {})
            cands = frame.get("candidates") or []
            if not cands:
                report["empty"].append(sh["id"])
                continue
            frame.update({"selected": len(cands) - 1, "locked": True, "bible_sig": store.bible_signature(b, sh)})
            report["locked"].append(sh["id"])
        state = {**_initial(ep), **(ep.get("movie_director") or {})}
        assets = state.get("production_assets") or {"sheets": [], "plates": []}
        assets["prepared_revision"] = int(state.get("plan_revision") or 1)
        state.update({"production_assets": assets, "frame_review_from": {}, "auto_retries": {},
                      "updated_at": store.now()})
        ep["movie_director"] = state

    store.update_episode(sid, eid, apply)
    return report


def restore_from_cut(sid: str, eid: str, edit_path: str, newest_take_for: list[str] | None = None) -> dict:
    """Re-lock the takes a finished cut used (and the first frames they started from) after the shots were
    reopened by mistake. Shots in newest_take_for get their newest take instead (a re-render asked for since)."""
    import json as _json
    with open(edit_path, encoding="utf-8") as fh:
        used = {c["shot_id"]: c["source"] for c in _json.load(fh).get("clips") or [] if c.get("shot_id")}
    newest = set(newest_take_for or [])
    report = {"restored": [], "missing": []}

    def apply(ep):
        b = store.bible(sid)
        for sh in ep.get("shots") or []:
            takes, frame = sh.setdefault("takes", {}), sh.setdefault("frame", {})
            items, cands = takes.get("items") or [], frame.get("candidates") or []
            if sh["id"] in newest and items:
                ti = len(items) - 1
            else:
                ti = next((i for i, it in enumerate(items) if it.get("file") == used.get(sh["id"])), None)
            if ti is None:
                report["missing"].append(sh["id"])
                continue
            first = items[ti].get("first_frame")
            fi = next((i for i, c in enumerate(cands) if c.get("file") == first), None)
            if fi is None:
                fi = 0 if cands else None
            if fi is not None:
                frame.update({"selected": fi, "locked": True, "bible_sig": store.bible_signature(b, sh)})
            takes.update({"selected": ti, "locked": True})
            report["restored"].append(sh["id"])
        ep.setdefault("gates", {}).update({"frames": True, "takes": not report["missing"]})
        dismiss_pending(ep)                    # a question from the mistaken redraw must not be answered later
        state = {**_initial(ep), **(ep.get("movie_director") or {})}
        state["pending_question"] = None
        assets = state.get("production_assets") or {"sheets": [], "plates": []}
        assets["prepared_revision"] = int(state.get("plan_revision") or 1)
        state.update({"production_assets": assets, "frame_review_from": {}, "auto_retries": {},
                      "paused": True, "active_job": None, "updated_at": store.now()})
        ep["movie_director"] = state

    store.update_episode(sid, eid, apply)
    return report


def repair_from_brief(sid: str, eid: str, body: dict, max_seconds: float) -> dict:
    """Re-apply the brief to a finished or running feature film and reopen only what is wrong.

    Durations are re-fitted to the runtime the brief states, continuity is re-derived (a shot that cannot be a
    copy or crop of its scene master gets its own first frame), and shots whose first frame failed its check, whose
    take no longer fits its planned length, whose take lost a face, or that the caller names, are reopened. Their
    old frames and takes are archived, never deleted. Autopilot then regenerates them and rebuilds the cut.
    body: {"shots": {shot_id: {"note": str, "light"/"camera"/"framing"/"time_of_day": str,
                               "reframe": bool, "retake": bool}},
           "titles": [{"shot_id", "text", "shots", "x", "y", "size", "color", "box"}], "autopilot": bool}"""
    import copy
    from . import detect, planner
    if not is_movie(sid):
        raise ValueError("This project is not a feature film.")
    edits = body.get("shots") or {}
    if not isinstance(edits, dict):
        raise ValueError("shots must map shot ids to changes.")
    b = store.bible(sid)
    report: dict = {}

    def apply(ep):
        shots = sorted(ep.get("shots") or [], key=lambda x: x.get("order", 0))
        by_id = {sh["id"]: sh for sh in shots}
        unknown = sorted(set(edits) - set(by_id))
        if unknown:
            raise ValueError("Unknown shot ids: " + ", ".join(unknown))
        # 1. Runtime from the brief, then each scene's share and each shot's length.
        budget = planner.brief_budget(ep.get("story") or "")
        scenes = ep.get("scenes") or []
        if budget["seconds"]:
            planner.allocate_budget(scenes, budget["seconds"], budget["shots"] or len(shots))
            for sh in shots:
                sh.pop("vo_over_cut", None)
            planner.fit_durations(shots, scenes, b, max_seconds)
        ep["plan_check"] = planner.plan_check(budget, shots)
        # 2. Requested shot changes.
        reframe, retake, recheck_requested = set(), set(), set()
        for shot_id, change in edits.items():
            sh = by_id[shot_id]
            for field in SHOT_REPAIR_FIELDS:
                if isinstance(change.get(field), str) and change[field].strip():
                    sh[field] = change[field].strip()
            if change.get("reset_notes"):
                # Drop piled-up automatic corrections (some only restated a check finding) before the new note.
                for field in ("image_prompt_extra", "motion_prompt_extra"):
                    sh[field] = "\n".join(x for x in str(sh.get(field) or "").splitlines()
                                          if x.strip() and not x.startswith(("Director correction:", "Frame fix:")))
            note = str(change.get("note") or "").strip()
            if note:
                marker = f"Director correction: {note}"
                for field in ("image_prompt_extra", "motion_prompt_extra"):
                    if field == "motion_prompt_extra" and sh.get("motion_manual"):
                        continue            # the user writes this shot's motion; the Director leaves it alone
                    current = str(sh.get(field) or "").strip()
                    if marker not in current:
                        sh[field] = (current + "\n" + marker).strip()[:2400]
            if change.get("recheck") and not change.get("reframe"):
                # Check the existing candidates again (e.g. after the check itself was fixed) before drawing more.
                frame = sh.setdefault("frame", {})
                for cand in frame.get("candidates") or []:
                    cand["check"] = None
                frame.update({"selected": None, "locked": False, "bible_sig": ""})
                recheck_requested.add(shot_id)
            if change.get("reframe"):
                reframe.add(shot_id)
            if change.get("retake") or change.get("reframe") or note:
                retake.add(shot_id)
        # 2b. Characters whose brief look changed: every shot they appear in is redrawn from the new sheet.
        redraw = set(body.get("redraw_characters") or [])
        if redraw:
            for sh in shots:
                if redraw & {str(c.get("id") or "") for c in sh.get("characters") or []}:
                    reframe.add(sh["id"])
        recheck = set(recheck_requested)
        # 3. Frames that failed their own check.
        for sh in shots:
            frame = sh.get("frame") or {}
            cands, sel = frame.get("candidates") or [], frame.get("selected")
            check = (cands[sel].get("check") if isinstance(sel, int) and 0 <= sel < len(cands) else None) or {}
            if sh["id"] in recheck_requested:
                continue
            if check and check.get("matches") is False:
                reframe.add(sh["id"])
            elif check and jobs.identity_only(check) and sh["id"] not in reframe:
                # Approved on a face check alone: the composition was never looked at. Keep the candidates and
                # send them through the full check; the best passing one is selected again.
                frame.update({"selected": None, "locked": False, "bible_sig": ""})
                recheck.add(sh["id"])
        # 4. Continuity as it should be: no copies or crops of a master that shows another angle or cast.
        probe = copy.deepcopy(shots)
        for p in probe:
            (p.setdefault("frame", {}))["locked"] = False
        planner.assign_continuity(probe)
        for p in probe:
            sh = by_id[p["id"]]
            if sh.get("start_mode") != p.get("start_mode") and sh.get("start_mode") in ("reuse", "punch_in"):
                reframe.add(sh["id"])
        # A copy or crop of a master that is being redrawn must be redrawn after it.
        masters = {}
        for sh in shots:
            if sh.get("characters") and sh.get("scene_id") not in masters:
                masters[sh.get("scene_id")] = sh["id"]
        for sh in shots:
            master = masters.get(sh.get("scene_id"))
            if sh.get("start_mode") in ("reuse", "punch_in") and master in reframe:
                reframe.add(sh["id"])
        for shot_id in reframe:
            sh = by_id[shot_id]
            p = next(x for x in probe if x["id"] == shot_id)
            sh["start_mode"] = p.get("start_mode") if p.get("start_mode") != "chain" else "new"
            if sh["start_mode"] in ("reuse", "punch_in") and shot_id in edits and edits[shot_id].get("reframe"):
                sh["start_mode"] = "new"
            sh["frame_from"] = ""
        # 5. Takes that no longer fit, lost a face, or sit on a redrawn frame.
        for sh in shots:
            takes = sh.get("takes") or {}
            items, sel = takes.get("items") or [], takes.get("selected")
            item = items[sel] if isinstance(sel, int) and 0 <= sel < len(items) else (items[0] if items else None)
            if not item:
                continue
            seconds = float(item.get("seconds") or 0)
            measured = [v for vs in (item.get("likeness") or {}).values() for v in vs if v is not None]
            face_lost = any(vs and max([v for v in vs if v is not None] or [1.0]) < detect.RESEMBLES
                            for vs in (item.get("likeness") or {}).values())
            if (sh["id"] in reframe or abs(seconds - float(sh.get("duration_s") or 0)) > 0.25
                    or any("identity" in f or "drift" in f for f in item.get("flags") or []) or face_lost
                    or (measured and min(measured) < detect.RESEMBLES)):
                retake.add(sh["id"])
        retake |= reframe
        for shot_id in reframe:
            frame = by_id[shot_id].setdefault("frame", {})
            _archive(frame, "candidates")
            frame.update({"selected": None, "locked": False})
        for shot_id in retake:
            takes = by_id[shot_id].setdefault("takes", {})
            _archive(takes, "items")
            takes.update({"selected": None, "locked": False, "trim_in": 0.0, "trim_out": 0.0})
        # 6. Titles pinned to shots survive cut rebuilds.
        if isinstance(body.get("titles"), list):
            ep["shot_titles"] = [t for t in body["titles"] if isinstance(t, dict) and t.get("shot_id") in by_id]
        # 7. Reopen the gates and hand the film back to the workflow.
        if reframe or recheck:
            ep.setdefault("gates", {})["frames"] = False
        for shot_id in recheck - retake:
            takes = by_id[shot_id].setdefault("takes", {})
            _archive(takes, "items")
            takes.update({"selected": None, "locked": False})
        retake |= recheck
        if retake or reframe:
            ep.setdefault("gates", {}).update({"animatic": False, "takes": False})
        outputs = ep.get("outputs") or {}
        ep["outputs"] = {"timeline_versions": outputs.get("timeline_versions") or [],
                         "previous_final": outputs.get("final") or outputs.get("previous_final")}
        dismiss_pending(ep)
        state = {**_initial(ep), **(ep.get("movie_director") or {})}
        for key in ("auto_retries", "auto_retry_pending", "frame_review_from"):
            bucket = state.get(key) or {}
            for k in list(bucket):
                if any(k == s_ or k.endswith(f":{s_}") for s_ in retake | reframe):
                    bucket.pop(k, None)
            state[key] = bucket
        # The cast sheets and plates stay approved, except for characters that need a sheet in their new look.
        # Without this the next asset pass sees a new plan revision and reopens every frame in the film.
        assets = state.get("production_assets") or {"sheets": [], "plates": []}
        assets["sheets"] = [c for c in assets.get("sheets") or [] if c not in redraw]
        assets["prepared_revision"] = int(state.get("plan_revision") or 1) + 1
        state["production_assets"] = assets
        state.update({"mode": "run", "paused": False, "pending_question": None, "recovery": None,
                      "assembly_decision": "rebuild", "voiceover_voiced_rev": None,
                      "autopilot_enabled": bool(body.get("autopilot", state.get("autopilot_enabled", True))),
                      "elevenlabs_voices": bool(body.get("elevenlabs_voices", state.get("elevenlabs_voices", False))),
                      "plan_revision": int(state.get("plan_revision") or 1) + 1,
                      "invalidated_shots": sorted(retake | reframe), "updated_at": store.now()})
        ep["movie_director"] = state
        report.update({"plan_check": ep["plan_check"], "reframe": sorted(reframe), "retake": sorted(retake),
                       "redraw_characters": sorted(redraw), "recheck": sorted(recheck),
                       "runtime": round(sum(float(x.get("duration_s") or 0) for x in shots), 1)})

    store.update_episode(sid, eid, apply)
    chat_event(sid, eid,
        f"Repairing the film against the brief: {report['plan_check']['message']} "
        f"New first frames for {len(report['reframe'])} shot(s), new takes for {len(report['retake'])} shot(s); "
        "earlier frames and takes are archived, not deleted. Autopilot continues from here and rebuilds the cut "
        "with the narration.")
    return report


def archive_for_replan(sid: str, eid: str, autopilot: bool = True, elevenlabs_voices: bool = False,
                       keep_character_refs: bool = True) -> dict:
    """Start a feature film over from its brief: the current scenes, shots (with their frames and takes), cut and
    outputs move to episode['archive'] (files stay on disk), the Director state resets to a fresh run. Character
    sheets, location plates and recorded dialogue are kept, so the new plan reuses them."""
    if not is_movie(sid):
        raise ValueError("This project is not a feature film.")
    summary = {}

    def apply(ep):
        stamp = store.now()
        ep.setdefault("archive", []).append({
            "at": stamp, "scenes": ep.get("scenes") or [], "shots": ep.get("shots") or [],
            "timeline": ep.get("timeline") or {}, "outputs": ep.get("outputs") or {},
            "plan_check": ep.get("plan_check"), "director": (ep.get("director") or {}).get("messages") or []})
        del ep["archive"][:-3]
        summary.update(shots=len(ep.get("shots") or []), archived_at=stamp)
        ep["scenes"], ep["shots"], ep["timeline"] = [], [], {}
        previous = (ep.get("outputs") or {}).get("final") or (ep.get("outputs") or {}).get("previous_final")
        ep["outputs"] = {"previous_final": previous} if previous else {}
        ep["gates"] = {"shots": False, "frames": False, "animatic": False, "takes": False}
        ep.pop("plan_check", None)
        ep["director"] = {"messages": []}
        assistant = ep.setdefault("assistant", {})
        assistant["status"] = "queued"
        if keep_character_refs:
            # The cast already has its references (often replaced by the user since the first plan). Planning again
            # must not re-import the original upload photos as references or rewrite descriptions from them.
            if assistant.get("reference_files"):
                assistant["reference_files_archived"] = assistant.get("reference_files")
            assistant["reference_files"], assistant["reference_roles"] = [], {}
        state = _initial(ep)
        state.update({"mode": "run", "autopilot_enabled": bool(autopilot),
                      "elevenlabs_voices": bool(elevenlabs_voices), "status": "planning", "stage": "planning"})
        ep["movie_director"] = state

    store.update_episode(sid, eid, apply)
    return summary
