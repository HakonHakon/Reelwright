"""Film scorecard: three fixed test films made the same way every time, so a pipeline change is only kept when it
moves the numbers.

    .venv/bin/python -m studio.bench start [label]   # queue the three films in the running studio (needs :8020)
    .venv/bin/python -m studio.bench report [label]  # measure the finished films, append a row to docs/BENCH.md

Per film: beats, beats whose first batch passed, pictures drawn, Director restagings, stuck beats, minutes spent on
pictures + video, seconds of finished film, and a score column for Hakon (1-5) filled in by hand.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request

from . import character_library, settings, store

API = "http://127.0.0.1:8020"
FILMS = {
    "bench_entrance": ("Pink Kitchen", (
        "Maryam stands alone in her kitchen at sunset, calmly sipping coffee. Hakon walks in through the doorway behind "
        "her wearing a bright pink sports bra and pink leggings and strikes a proud pose. She doesn't notice at first, "
        "then turns, sees him and is completely shocked. Close-up on her shocked face looking at him. Cut to Hakon, "
        "grinning proudly at her and flexing. About 10 seconds, no dialogue.")),
    "bench_dialogue": ("The Envelope", (
        "Night, a small kitchen table. Maryam and Hakon sit facing each other. Hakon slides an envelope across the "
        "table to her. She opens it, reads it, then looks up at him with happy tears and says: \"You got the "
        "tickets?\" Hakon smiles and nods: \"Paris. Next week.\" About 12 seconds.")),
    "bench_walk": ("The Tap", (
        "Dusk on a quiet city sidewalk. Maryam walks toward the camera talking on her phone. Hakon runs up behind "
        "her and taps her shoulder. She turns round, sees him, lowers the phone and hugs him. About 10 seconds, no "
        "dialogue.")),
}
REPORT = os.path.join(settings.REPO_ROOT, "docs", "BENCH.md")


def _post(path, body):
    r = urllib.request.Request(API + path, data=json.dumps(body).encode(), headers={"content-type": "application/json"})
    return json.loads(urllib.request.urlopen(r, timeout=60).read())


def ensure(sid: str, title: str) -> str:
    """The bench project with the library actors, live-action style; returns the episode id."""
    if not store.get_series(sid):
        made = store.create_series(sid.replace("_", " ").title())["id"]
        if made != sid:
            raise SystemExit(f"could not create series {sid} (got {made})")
        for lid in ("maryam", "hakon"):
            character_library.add_to_project(sid, lid)
        store.save_style(sid, {**store.get_style(sid), "aspect": "9:16"})
    eps = store.list_episodes(sid)
    return eps[0]["id"] if eps else store.create_episode(sid, title)["id"]


def start(label: str):
    for sid, (title, brief) in FILMS.items():
        eid = ensure(sid, title)

        def reset(ep):
            # A fair run starts from nothing: everyone is dressed again.
            ep["film"] = {"brief": brief, "scenes": [], "output": {}, "director_control": True,
                          "bench": {"label": label, "started": time.time()}}
        store.update_episode(sid, eid, reset)
        job = _post(f"/api/s/{sid}/e/{eid}/film/make", {"brief": brief})
        print(f"{sid}/{eid}: job {job['id']}")


def measure(sid: str, eid: str) -> dict:
    ep = store.get_episode(sid, eid)
    film = ep.get("film") or {}
    beats = [b for sc in film.get("scenes") or [] for b in sc.get("beats") or []]
    first, pictures, restaged, stuck = 0, 0, 0, 0
    for b in beats:
        kf = b.get("keyframe") or {}
        cands = (kf.get("earlier") or []) + (kf.get("candidates") or [])
        pictures += len(cands)
        if any(c.get("passed") and "_a0r0_" in c.get("file", "") for c in cands):
            first += 1
        restaged += len(b.get("director_notes") or [])
        stuck += kf.get("status") == "stuck"
    started = (film.get("bench") or {}).get("started") or 0
    made = (film.get("output") or {}).get("made") or 0
    return {"film": sid, "beats": len(beats), "first_try": first, "pictures": pictures, "restaged": restaged,
            "stuck": stuck, "minutes": round((made - started) / 60, 1) if made and started else None,
            "seconds": (film.get("output") or {}).get("seconds"), "file": (film.get("output") or {}).get("file")}


def report(label: str):
    rows = []
    for sid in FILMS:
        eps = store.list_episodes(sid)
        if eps:
            rows.append(measure(sid, eps[0]["id"]))
    new = not os.path.exists(REPORT)
    with open(REPORT, "a", encoding="utf-8") as f:
        if new:
            f.write("# Film scorecard\n\nMade by `python -m studio.bench`. First try = beats whose first batch of "
                    "pictures passed. Score = Hakon's 1-5 after watching.\n\n"
                    "| date | label | film | beats | first try | pictures | restaged | stuck | minutes | film s | score |\n"
                    "|---|---|---|---|---|---|---|---|---|---|---|\n")
        for r in rows:
            f.write(f"| {time.strftime('%Y-%m-%d')} | {label} | {r['film']} | {r['beats']} | {r['first_try']} | "
                    f"{r['pictures']} | {r['restaged']} | {r['stuck']} | {r['minutes'] or '-'} | "
                    f"{r['seconds'] or '-'} | |\n")
    for r in rows:
        print(json.dumps(r))


if __name__ == "__main__":
    cmd, label = (sys.argv[1:] + ["", "baseline"])[:2]
    {"start": start, "report": report}.get(cmd, lambda _: print(__doc__))(label or "baseline")
