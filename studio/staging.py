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
POSE_TYPES = {
    "standing": "Standing", "sitting_chair": "Sitting on a chair or sofa", "sitting_bed": "Sitting on a bed",
    "sitting_floor": "Sitting on the floor",
    "reclining": "Reclining", "lying_back": "Lying on the back", "lying_side": "Lying on the side",
    "lying_front": "Lying face down", "kneeling": "Kneeling", "crouching": "Crouching",
    "squatting": "Squatting", "bending": "Bending forward", "leaning": "Leaning",
    "walking": "Walking", "running": "Running", "reaching": "Reaching",
    "arms_raised": "Arms raised", "arms_crossed": "Arms crossed",
}
POSE_HINTS = (
    ("lying_front", re.compile(r"\b(face[- ]down|lying on (?:her|his|their|the) stomach|prone)\b", re.I)),
    ("lying_side", re.compile(r"\b(lying on (?:her|his|their|the) side|on her side|on his side|on their side)\b", re.I)),
    ("lying_back", re.compile(r"\b(lying on (?:her|his|their|the) back|on her back|on his back|on their back|lying down)\b", re.I)),
    ("sitting_floor", re.compile(r"\b(cross[- ]legged|sitting on the floor|sits on the floor|seated on the floor)\b", re.I)),
    ("reclining", re.compile(r"\b(reclin(?:es|ing)|loung(?:es|ing)|slouch(?:es|ing) back)\b", re.I)),
    ("kneeling", re.compile(r"\b(kneel(?:s|ing)?|on one knee|on both knees)\b", re.I)),
    ("crouching", re.compile(r"\b(crouch(?:es|ing)|squat(?:s|ting))\b", re.I)),
    ("sitting_bed", re.compile(r"\b(sits?|sitting|seated) (?:upright )?(?:on|in) (?:the )?bed\b", re.I)),
    ("sitting_chair", re.compile(r"\b(sits?|sitting|seated)\b|\b(on|in) (?:the )?(?:chair|sofa|couch|bench|stool)\b", re.I)),
    ("running", re.compile(r"\b(run(?:s|ning)|sprint(?:s|ing))\b", re.I)),
    ("walking", re.compile(r"\b(walk(?:s|ing)|steps? toward|steps? away)\b", re.I)),
    ("bending", re.compile(r"\b(bend(?:s|ing) forward|bent over|leans? down|stoop(?:s|ing))\b", re.I)),
    ("leaning", re.compile(r"\b(lean(?:s|ing) against|leans? on|leaning)\b", re.I)),
)


def infer_pose(text: str) -> str:
    for pose, pattern in POSE_HINTS:
        if pattern.search(text or ""):
            return pose
    return "standing"


def figure(cx: float, foot_y: float, height: float, facing: str = "camera", arms: str = "down",
           pose: str = "standing", aspect: float = 1.0) -> list:
    """18 normalized OpenPose keypoints (x, y) or None for hidden ones for a common body pose."""
    h = height
    pose = pose if pose in POSE_TYPES else "standing"
    if pose in ("lying_back", "lying_side", "lying_front"):
        span = min(.9, max(.35, .72 * aspect))
        cx = min(1 - span / 2, max(span / 2, cx))
        head_x, neck_x = cx - span * .48, cx - span * .38
        hip_x, knee_x, ankle_x = cx + span * .08, cx + span * .31, cx + span * .48
        mid = foot_y + (.025 * h if pose == "lying_side" else 0)
        pts = {1: (neck_x, mid), 2: (cx - span * .28, mid - .06 * h), 5: (cx - span * .28, mid + .06 * h),
               8: (hip_x, mid), 11: (hip_x, mid + .045 * h), 9: (knee_x, mid - .025 * h),
               12: (knee_x, mid + .035 * h), 10: (ankle_x, mid - .035 * h), 13: (ankle_x, mid + .035 * h)}
        pts[0] = None if pose == "lying_front" else (head_x, mid)
        for key, dx, dy in ((14, -.015, -.01), (15, -.015, .01), (16, -.035, -.01), (17, -.035, .01)):
            pts[key] = None if pose == "lying_front" else (head_x + dx, mid + dy * h)
        pts.update({3: (cx - span * .2, mid - .12 * h), 4: (cx - span * .06, mid - .09 * h),
                    6: (cx - span * .2, mid + .12 * h), 7: (cx - span * .06, mid + .09 * h)})
        return [pts.get(k) for k in range(18)]
    head_y, neck_y, hip_y, knee_y = foot_y - 0.93 * h, foot_y - 0.82 * h, foot_y - 0.50 * h, foot_y - 0.25 * h
    side = facing in ("left", "right")
    sh = 0.11 * h if not side else 0.035 * h          # half shoulder width, narrow in profile
    hp = 0.07 * h if not side else 0.025 * h
    dirx = -1 if facing == "left" else 1 if facing == "right" else 0
    # The person's right side is on the viewer's left when they face the camera, on the right when they face away.
    r = -1 if facing == "camera" else 1 if facing == "away" else (1 if facing == "left" else -1)
    shoulder_x = cx
    if pose in ("bending", "reaching"):
        shoulder_x += (-.16 if facing in ("left", "away") else .16) * h
        neck_y += .08 * h
        head_y += .16 * h
    elif pose in ("leaning", "reclining"):
        shoulder_x += (-.10 if facing in ("left", "away") else .10) * h
        neck_y += .04 * h
        head_y += .08 * h
    pt = {1: (shoulder_x, neck_y),
          2: (shoulder_x + r * sh, neck_y), 5: (shoulder_x - r * sh, neck_y),
          8: (cx + r * hp, hip_y), 11: (cx - r * hp, hip_y),
          9: (cx + r * hp, knee_y), 12: (cx - r * hp, knee_y),
          10: (cx + r * hp, foot_y), 13: (cx - r * hp, foot_y)}
    if pose in ("sitting_chair", "sitting_bed", "reclining"):
        pt[9], pt[12] = (cx + .18 * h, hip_y + .10 * h), (cx - .18 * h, hip_y + .10 * h)
        pt[10], pt[13] = (cx + .20 * h, foot_y), (cx - .20 * h, foot_y)
    elif pose == "sitting_floor":
        pt[9], pt[12] = (cx + .22 * h, hip_y + .10 * h), (cx - .22 * h, hip_y + .10 * h)
        pt[10], pt[13] = (cx - .08 * h, hip_y + .20 * h), (cx + .08 * h, hip_y + .20 * h)
    elif pose == "kneeling":
        pt[9], pt[12] = (cx + .15 * h, foot_y - .04 * h), (cx - .15 * h, foot_y - .04 * h)
        pt[10], pt[13] = (cx + .25 * h, foot_y), (cx - .25 * h, foot_y)
    elif pose in ("crouching", "squatting"):
        pt[8], pt[11] = (cx + r * .12 * h, foot_y - .43 * h), (cx - r * .12 * h, foot_y - .43 * h)
        pt[9], pt[12] = (cx + r * .24 * h, foot_y - .18 * h), (cx - r * .24 * h, foot_y - .18 * h)
    elbow_y, wrist_y = neck_y + 0.17 * h, neck_y + 0.33 * h
    for s_, e_, w_ in ((2, 3, 4), (5, 6, 7)):
        x0 = pt[s_][0]
        out = (x0 - cx)
        if arms in ("walk", "run"):
            swing = .10 if arms == "walk" else .17
            pt[e_] = (x0 + (swing if out >= 0 else -swing) * h, neck_y + (.06 if arms == "walk" else -.08) * h)
            pt[w_] = (x0 - (swing if out >= 0 else -swing) * h, neck_y + (.24 if arms == "walk" else .02) * h)
        elif arms == "raised":
            pt[e_] = (x0 + out * 1.7, neck_y - .15 * h)
            pt[w_] = (x0 + out * 2.8, neck_y - .35 * h)
        elif arms == "crossed":
            pt[e_] = (cx + out * 2, neck_y + .22 * h)
            pt[w_] = (cx - out * 1.2, neck_y + .06 * h)
        elif arms == "reach" and s_ == 2:
            sign = -1 if facing == "left" else 1
            pt[e_] = (x0 + sign * .15 * h, neck_y - .18 * h)
            pt[w_] = (x0 + sign * .38 * h, neck_y - .30 * h)
        elif arms == "hips":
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
    if pose == "walking":
        pt[9], pt[12] = (cx - .15 * h, knee_y), (cx + .15 * h, knee_y)
        pt[10], pt[13] = (cx - .27 * h, foot_y), (cx + .23 * h, foot_y)
    elif pose == "running":
        pt[9], pt[12] = (cx - .2 * h, knee_y - .04 * h), (cx + .2 * h, knee_y + .02 * h)
        pt[10], pt[13] = (cx - .35 * h, foot_y - .06 * h), (cx + .33 * h, foot_y + .04 * h)
    return [pt.get(k) for k in range(18)]


def _arms(text: str) -> str:
    t = (text or "").lower()
    if any(x in t for x in ("arms crossed", "crossed arms", "folded arms")):
        return "crossed"
    if any(x in t for x in ("arms raised", "hands up", "raises her arms", "raises his arms", "arms overhead")):
        return "raised"
    if any(x in t for x in ("reaches", "reaching", "reaches for")):
        return "reach"
    if "flex" in t or "bicep" in t:
        return "flex"
    if "hips" in t:
        return "hips"
    if "mug" in t or "coffee" in t or "cup" in t:
        return "mug"
    return "down"


def _person_pose(fact: dict, text: str) -> str:
    pose = fact.get("pose")
    return pose if pose in POSE_TYPES else infer_pose(text)


def _person_text(beat: dict, cid: str, name: str) -> str:
    """The sentences of the beat that are about this person (so one person's pose does not go to another)."""
    text = " ".join([beat.get("frame_prompt") or "", beat.get("text") or ""])
    keys = {cid.lower(), (name or cid).lower()}
    parts = [p for p in re.split(r"(?<=[.;!?])\s+", text) if any(k in p.lower() for k in keys)]
    return " ".join(parts)


def layout(beat: dict, scene: dict, names: dict | None = None) -> list[dict]:
    """Place each person and choose a body pose from beat facts/text, framing, and scene screen sides."""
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
        text = _person_text(beat, cid, (names or {}).get(cid, cid))
        pose = _person_pose(f, text)
        if pose in ("lying_back", "lying_side", "lying_front"):
            foot, height = .56, .22 if framing not in ("close-up", "medium close-up") else .3
        arms = {"arms_raised": "raised", "arms_crossed": "crossed", "reaching": "reach",
                "walking": "walk", "running": "run"}.get(pose, _arms(text))
        out.append({"id": cid, "x": x, "foot_y": foot, "height": height, "facing": facing,
                    "arms": arms, "pose": pose})
    return out


def draw(people: list[dict], size: tuple[int, int], dest: str) -> str:
    """Draw the stick figures on black, OpenPose style."""
    from PIL import Image, ImageDraw
    w, h = size
    img = Image.new("RGB", size, (0, 0, 0))
    d = ImageDraw.Draw(img)
    for p in people:
        aspect = h / max(w, 1)
        pts = figure(p["x"], p["foot_y"], p["height"], p["facing"], p.get("arms", "down"), p.get("pose", "standing"), aspect)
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


def pose_preview(pose: str) -> str:
    """A thumbnail from the same skeleton used for staging."""
    person = layout({"present": ["actor"], "facts": [{"who": "actor", "pose": pose}]}, {})[0]
    points = figure(.5, person["foot_y"], person["height"], arms=person["arms"], pose=pose)
    lines = []
    for index, (a, b) in enumerate(LIMBS):
        if points[a] is None or points[b] is None:
            continue
        x1, y1 = points[a]
        x2, y2 = points[b]
        color = "#%02x%02x%02x" % COLORS[index]
        lines.append(f'<path d="M{x1 * 48:.1f} {y1 * 48:.1f}L{x2 * 48:.1f} {y2 * 48:.1f}" stroke="{color}"/>')
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 48 48">'
            '<rect width="48" height="48" rx="6" fill="#101116"/>'
            '<g fill="none" stroke-width="2" stroke-linecap="round">' + "".join(lines) + "</g></svg>")
