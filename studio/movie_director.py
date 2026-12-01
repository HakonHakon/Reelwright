"""Durable feature-film directing progress, derived from Reelwright's saved reviews and jobs."""
from __future__ import annotations

from . import jobs, store

VERSION = 1


def is_movie(sid: str) -> bool:
    return (store.get_series(sid) or {}).get("production_type") == "movie"


def _initial(episode: dict) -> dict:
    return {
        "version": VERSION,
        "status": "planning",
        "stage": "planning",
        "paused": False,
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
    state = {**state, "version": VERSION, "plan_revision": int(state.get("plan_revision") or 1) + 1,
             "invalidated_shots": sorted(set(shot_ids)), "stage": "plan_review", "status": "awaiting_review",
             "updated_at": store.now()}
    episode["movie_director"] = state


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
    for shot in ordered:
        frame = shot.get("frame") or {}
        takes = shot.get("takes") or {}
        selected = frame.get("selected")
        candidates = frame.get("candidates") or []
        fresh = frame.get("bible_sig") in ("", store.bible_signature(bible, shot))
        frame_approved = (shot.get("start_mode") == "chain" or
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
    if state.get("recovery"):
        state["stage"] = "recovery"
        state["status"] = "needs_attention"
    elif state.get("active_job"):
        kind = state["active_job"].get("kind")
        state["stage"] = "frame_generation" if kind == "frames" else "take_generation" if kind == "takes" else "planning"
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

    if state != current:
        state["updated_at"] = store.now()
        store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    return state


def track_job(sid: str, eid: str, job, kind: str, shot_id: str | None) -> dict | None:
    if not is_movie(sid):
        return None
    state = refresh(sid, eid) or _initial(store.get_episode(sid, eid) or {})
    state["active_job"] = {"id": job.id, "kind": kind, "shot_id": shot_id, "status": "queued"}
    state["recovery"] = None
    state["updated_at"] = store.now()
    store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    return state


def control(sid: str, eid: str, action: str) -> dict:
    if action not in {"pause", "resume"}:
        raise ValueError("Choose pause or resume.")
    state = refresh(sid, eid)
    if state is None:
        raise ValueError("This project is not a feature film.")
    state["paused"] = action == "pause"
    state["updated_at"] = store.now()
    store.update_episode(sid, eid, lambda ep: ep.__setitem__("movie_director", state))
    return state
