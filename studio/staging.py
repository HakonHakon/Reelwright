"""Staging as geometry: each beat's facts become an OpenPose stick-figure map (who stands where, how near, which way
the body faces), which the picture model follows. Words like "she has turned round to face him behind her" are
easy for an image model to ignore; a skeleton seen from the back is not.

Coordinates: x 0..1 left to right, y 0..1 top to bottom, of the picture. Keypoints are the 18-point COCO/OpenPose
layout used by ControlNet pose models and understood by Qwen Image Edit as a pose reference.
"""
from __future__ import annotations

import math
import re

# OpenPose COCO-18 limb pairs and colours (the standard drawing, so pose models recognise it).
LIMBS = [(1, 2), (1, 5), (2, 3), (3, 4), (5, 6), (6, 7), (1, 8), (8, 9), (9, 10), (1, 11), (11, 12), (12, 13),
         (1, 0), (0, 14), (14, 16), (0, 15), (15, 17)]
COLORS = [(255, 0, 0), (255, 85, 0), (255, 170, 0), (255, 255, 0), (170, 255, 0), (85, 255, 0), (0, 255, 0),
          (0, 255, 85), (0, 255, 170), (0, 255, 255), (0, 170, 255), (0, 85, 255), (0, 0, 255), (85, 0, 255),
          (170, 0, 255), (255, 0, 255), (255, 0, 170), (255, 0, 85)]

SIDE_X = {"left": 0.27, "center": 0.5, "right": 0.73}
BACK = re.compile(r"\b(background|behind|doorway|far|back of the room|hallway|distance)\b", re.I)
FRONT = re.compile(r"\b(foreground|front|near|close to the camera)\b", re.I)


def figure(cx: float, foot_y: float, height: float, facing: str = "camera", arms: str = "down") -> list:
    """18 keypoints (x, y) or None for hidden ones, for a standing person `height` tall (fraction of the picture)
    with feet at foot_y. facing: camera, away, left, right (as the viewer sees it)."""
    h = height
    head_y, neck_y, hip_y, knee_y = foot_y - 0.93 * h, foot_y - 0.82 * h, foot_y - 0.50 * h, foot_y - 0.25 * h
    side = facing in ("left", "right")
    sh = 0.11 * h if not side else 0.035 * h          # half shoulder width, narrow in profile
    hp = 0.07 * h if not side else 0.025 * h
    dirx = -1 if facing == "left" else 1 if facing == "right" else 0
    # The person's right side is on the viewer's left when they face the camera, on the right when they face away.
    r = -1 if facing == "camera" else 1 if facing == "away" else (1 if facing == "left" else -1)
    pt = {1: (cx, neck_y),
          2: (cx + r * sh, neck_y), 5: (cx - r * sh, neck_y),
          8: (cx + r * hp, hip_y), 11: (cx - r * hp, hip_y),
          9: (cx + r * hp, knee_y), 12: (cx - r * hp, knee_y),
          10: (cx + r * hp, foot_y), 13: (cx - r * hp, foot_y)}
    elbow_y, wrist_y = neck_y + 0.17 * h, neck_y + 0.33 * h
    for s_, e_, w_ in ((2, 3, 4), (5, 6, 7)):
        x0 = pt[s_][0]
        out = (x0 - cx)
        if arms == "hips":
            pt[e_] = (x0 + out * 1.6, neck_y + 0.15 * h)
            pt[w_] = (cx + out * 0.6, hip_y - 0.01 * h)
        elif arms == "flex":
            sgn = 1 if out >= 0 else -1
            pt[e_] = (x0 + sgn * 0.13 * h, neck_y + 0.01 * h)            # upper arm straight out to the side
            pt[w_] = (x0 + sgn * 0.12 * h, neck_y - 0.13 * h)            # forearm up: a double-biceps flex
        elif arms == "mug" and s_ == (2 if facing != "away" else 5):
            pt[e_] = (x0 + out * 0.4, neck_y + 0.16 * h)
            pt[w_] = (cx + out * 0.2, neck_y - 0.02 * h)
        else:
            pt[e_] = (x0 + out * 0.15, elbow_y)
            pt[w_] = (x0 + out * 0.2, wrist_y)
    # head: nose and eyes only when the face is toward the camera or in profile
    if facing == "camera":
        pt[0] = (cx, head_y + 0.02 * h)
        pt[14], pt[15] = (cx - 0.025 * h, head_y), (cx + 0.025 * h, head_y)
        pt[16], pt[17] = (cx - 0.05 * h, head_y + 0.005 * h), (cx + 0.05 * h, head_y + 0.005 * h)
    elif facing == "away":
        pt[16], pt[17] = (cx + 0.05 * h, head_y + 0.005 * h), (cx - 0.05 * h, head_y + 0.005 * h)
        pt[0] = None
    else:
        pt[0] = (cx + dirx * 0.06 * h, head_y + 0.02 * h)
        near_eye, near_ear = (14, 16) if facing == "right" else (15, 17)
        pt[near_eye] = (cx + dirx * 0.035 * h, head_y)
        pt[near_ear] = (cx - dirx * 0.01 * h, head_y + 0.005 * h)
    return [pt.get(k) for k in range(18)]


def _arms(text: str) -> str:
    t = (text or "").lower()
    if "flex" in t or "bicep" in t:
        return "flex"
    if "hips" in t:
        return "hips"
    if "mug" in t or "coffee" in t or "cup" in t:
        return "mug"
    return "down"


def _person_text(beat: dict, cid: str, name: str) -> str:
    """The sentences of the beat that are about this person (so one person's pose does not go to another)."""
    text = " ".join([beat.get("frame_prompt") or "", beat.get("text") or ""])
    keys = {cid.lower(), (name or cid).lower()}
    parts = [p for p in re.split(r"(?<=[.;!?])\s+", text) if any(k in p.lower() for k in keys)]
    return " ".join(parts)


def layout(beat: dict, scene: dict, names: dict | None = None) -> list[dict]:
    """Where each person in the beat stands: [{id, x, foot_y, height, facing, arms}] from the beat's facts and the
    scene's screen sides. Background people are smaller and stand higher; close shots show bigger, cropped bodies."""
    present = beat.get("present") or []
    facts = {f.get("who"): f for f in beat.get("facts") or []}
    sides = {p.get("id"): p.get("side") for p in scene.get("positions") or []}
    framing = beat.get("framing") or "wide"
    out = []
    for n, cid in enumerate(present):
        f = facts.get(cid) or {}
        side = sides.get(cid) or (["left", "right", "center"][n % 3] if len(present) > 1 else "center")
        x = SIDE_X.get(side, 0.5)
        where = f.get("where") or ""
        far = bool(BACK.search(where)) and not FRONT.search(where)
        if framing in ("close-up", "medium close-up"):
            # head centred in the upper third, shoulders across the frame
            height, foot = (2.4, 2.55) if framing == "close-up" else (1.7, 1.85)
            x = 0.5 if len(present) == 1 else x
        elif framing == "medium":
            height, foot = (1.05, 1.15) if not far else (0.7, 0.85)
        else:
            height, foot = (0.82, 0.97) if not far else (0.5, 0.72)
        facing = f.get("facing") or "camera"
        out.append({"id": cid, "x": x, "foot_y": foot, "height": height, "facing": facing,
                    "arms": _arms(_person_text(beat, cid, (names or {}).get(cid, cid)))})
    return out


def draw(people: list[dict], size: tuple[int, int], dest: str) -> str:
    """Draw the stick figures on black, OpenPose style."""
    from PIL import Image, ImageDraw
    w, h = size
    img = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(img)
    for p in people:
        pts = figure(p["x"], p["foot_y"], p["height"], p["facing"], p.get("arms", "down"))
        px = [(int(q[0] * w), int(q[1] * h)) if q else None for q in pts]
        thick = max(4, int(p["height"] * h / 45))
        for k, (a, b) in enumerate(LIMBS):
            if px[a] and px[b]:
                d.line([px[a], px[b]], fill=COLORS[k % len(COLORS)], width=thick)
        for k, q in enumerate(px):
            if q:
                r = max(3, thick // 2 + 1)
                d.ellipse((q[0] - r, q[1] - r, q[0] + r, q[1] + r), fill=COLORS[k])
    img.save(dest)
    return dest


def pose_map(beat: dict, scene: dict, size: tuple[int, int], dest: str, names: dict | None = None) -> str:
    return draw(layout(beat, scene, names), size, dest)
