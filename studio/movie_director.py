"""Durable feature-film directing progress, derived from Reelwright's saved reviews and jobs."""
from __future__ import annotations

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


def invalidate_plan(episode: dict, shot_ids: list[str]) -> None:
    """Record a plan revision and reopen review for the affected feature-film shots."""
    state = episode.get("movie_director")
    if not isinstance(state, dict):
        state = _initial(episode)
    affected = set(shot_ids)
    for shot in episode.get("shots") or []:
        if shot.get("id") in affected:
            (shot.get("frame") or {})["locked"] = False
            (shot.get("takes") or {})["locked"] = False
    episode.setdefault("gates", {}).update({"shots": False, "frames": False, "animatic": False, "takes": False})
    episode["outputs"] = {}
    state = {**state, "version": VERSION, "plan_revision": int(state.get("plan_revision") or 1) + 1,
             "invalidated_shots": sorted(set(shot_ids)), "stage": "plan_review", "status": "awaiting_review",
             "pending_question": None, "recovery": None, "assembly_decision": None,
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
        linked_approved = bool(linked and ((linked.get("start_mode") == "chain") or
                                           (linked_frame.get("locked") and linked_fresh)))
        frame_approved = (shot.get("start_mode") == "chain" or linked_approved or
                          (selected is not None and bool(frame.get("locked")) and fresh))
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
