"""Face detailer: after a frame is composed (Z-Image draws the place, staging and costume well, but invents faces),
each visible character's face is cropped, enlarged, given that character's identity with Qwen Image Edit 2511 from
their front portrait, and blended back. Small faces in wide shots are drawn at crop resolution, so they are neither
deformed nor generic. A face is only replaced when it ends up closer to the character's portrait than before."""
from __future__ import annotations

import os
import tempfile
import uuid

from PIL import Image, ImageDraw, ImageFilter

CROP_SIZE = 1024          # the crop is drawn at this size, whatever the face measured in the frame
CONTEXT = 2.4             # crop side = face size x CONTEXT: hair, ears and some shoulder for Qwen to match
MIN_FACE_PX = 14          # smaller detections are noise
MIN_GAIN = 0.03           # keep a corrected face only when likeness improves at least this much
POSITION_ORDER = {"far left": 0, "left": 1, "center left": 2, "center": 3, "center right": 4, "right": 5,
                  "far right": 6}

PROMPT_REF_FIRST = ("Image 1 is a portrait of {name}; image 2 is a close crop of a head from a film frame. Draw {name} "
                    "from image 1 into image 2's picture: exactly image 1's face, age, facial hair, hairline, hair colour, "
                    "length and style ({look}), with image 2's head angle, head size and position, gaze direction, "
                    "clothing, lighting, colour grade, focus and background. The result has image 2's framing and "
                    "light, and is unmistakably the person in image 1. Photorealistic, natural skin.")

PROMPT = ("Edit image 1. Image 1 is a close crop of a person's head from a film frame; image 2 is a portrait of "
          "{name}. Replace the person in image 1 with {name} from image 2: the same face, age, facial hair, hairline, "
          "hair colour, hair length and hair style as in image 2 ({look}). Keep from image 1 only the head angle, "
          "head size and position in the crop, gaze direction, the clothing, the lighting, colour grade, focus and "
          "background. Do not copy image 2's pose, smile, framing, lighting or background. Photorealistic, natural "
          "skin, no retouching.")


def _order(text: str) -> int:
    text = (text or "").lower()
    for key in sorted(POSITION_ORDER, key=len, reverse=True):
        if key in text:
            return POSITION_ORDER[key]
    return 3


def assign(faces: list[dict], people: list[dict]) -> list[tuple[dict, dict]]:
    """Pair detected faces with characters. faces: [{box}], people: [{id, position}] in cast order.
    One character: their largest face. Several: faces left-to-right against characters ordered by their stated
    frame position (cast order breaks ties); extra faces stay untouched."""
    faces = [f for f in faces if min(f["box"][2], f["box"][3]) >= MIN_FACE_PX]
    if not faces or not people:
        return []
    if len(people) == 1:
        return [(max(faces, key=lambda f: f["box"][2] * f["box"][3]), people[0])]
    biggest = sorted(faces, key=lambda f: -f["box"][2] * f["box"][3])[:len(people)]
    by_x = sorted(biggest, key=lambda f: f["box"][0] + f["box"][2] / 2)
    by_pos = [p for _, p in sorted(enumerate(people), key=lambda ip: (_order(ip[1].get("position")), ip[0]))]
    return list(zip(by_x, by_pos))


def crop_box(box, width: int, height: int, context: float = CONTEXT) -> tuple[int, int, int, int]:
    """Square crop around a face [x, y, w, h], context included, shifted to stay inside the image."""
    x, y, w, h = box
    side = min(int(max(w, h) * context), width, height)
    cx, cy = x + w / 2, y + h / 2 - h * 0.1        # a little above centre: hair matters more than neck
    left = int(min(max(0, cx - side / 2), width - side))
    top = int(min(max(0, cy - side / 2), height - side))
    return left, top, left + side, top + side


def blend_mask(side: int, box, crop, head: tuple[float, float, float] = (1.25, 1.6, 0.35)) -> Image.Image:
    """Soft oval over the whole head inside the crop (face, hair, ears): a face-only oval kept the frame's hair, so
    a curly-haired stranger stayed curly-haired. head = (half-width, half-height, upward shift) in face sizes."""
    x, y, w, h = box
    left, top = crop[0], crop[1]
    mask = Image.new("L", (side, side), 0)
    rx, ry = w * head[0], h * head[1]
    cx, cy = x - left + w / 2, y - top + h / 2 - h * head[2]
    ImageDraw.Draw(mask).ellipse([cx - rx, cy - ry, cx + rx, cy + ry], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(max(2, side * 0.04)))
    # Fade to nothing before the crop's border: a head oval larger than the crop left a hard square seam.
    edge = Image.new("L", (side, side), 0)
    inset = max(2, int(side * 0.08))
    ImageDraw.Draw(edge).rectangle([inset, inset, side - 1 - inset, side - 1 - inset], fill=255)
    edge = edge.filter(ImageFilter.GaussianBlur(inset / 3))
    from PIL import ImageChops
    return ImageChops.multiply(mask, edge)


def options(s: dict) -> dict:
    """settings['face_detail'] overrides: prompt, context, crop_size, min_gain, seed (tunable without a restart)."""
    o = s.get("face_detail") or {}
    return {"prompt": o.get("prompt") or PROMPT, "context": float(o.get("context") or CONTEXT),
            "crop_size": int(o.get("crop_size") or CROP_SIZE), "min_gain": float(o.get("min_gain", MIN_GAIN)),
            "seed": int(o.get("seed") or 4242),
            "head": tuple(float(v) for v in (o.get("head") or (1.25, 1.6, 0.35))),
            "debug_dir": o.get("debug_dir") or "",
            "ref_first": bool(o.get("ref_first", True))}


def detail(job, s: dict, client, frame_path: str, people: list[dict], out_path: str, seed: int | None = None) -> dict:
    """Correct every assigned face in frame_path; writes out_path. people: [{id, name, position, ref, skip?}] where
    ref is an absolute path to a front portrait; a person with skip is matched to a face but not redrawn.
    Returns {faces: [{id, before, after, kept}]}."""
    import cv2
    from . import detect, workflows

    img = cv2.imread(frame_path)
    if img is None:
        raise ValueError(f"Cannot read {frame_path}")
    opt = options(s)
    seed = opt["seed"] if seed is None else seed
    size = opt["crop_size"]
    found = [{"box": [float(v) for v in f[:4]], "raw": f} for f in detect.faces(img)]
    pairs = assign(found, people)
    frame = Image.open(frame_path).convert("RGB")
    W, H = frame.size
    report = []
    token = uuid.uuid4().hex[:10]
    with tempfile.TemporaryDirectory(prefix="reelwright_face_detail_") as work:
        for n, (face, person) in enumerate(pairs):
            job.check()
            if person.get("skip"):
                continue        # assigned so the others match their faces, but drawn by its own LoRA: left as is
            ref_emb = detect.reference_embedding(person["ref"])
            before = detect.similarity(detect.embedding(img, face["raw"]), ref_emb) if ref_emb is not None else None
            if person.get("only_below") is not None and before is not None and before >= person["only_below"]:
                # a LoRA actor whose face already holds: not redrawn
                report.append({"id": person["id"], "before": round(before, 3), "after": round(before, 3),
                               "kept": False, "face_px": int(face["box"][2]), "already": True})
                continue
            crop = crop_box(face["box"], W, H, opt["context"])
            side = crop[2] - crop[0]
            crop_path = os.path.join(work, f"crop{n}.png")
            frame.crop(crop).resize((size, size), Image.Resampling.LANCZOS).save(crop_path)
            job.say(f"Face detailer: {person['name']} ({int(face['box'][2])} px face, likeness "
                    f"{before if before is None else round(before, 2)})…")
            crop_name = client.upload(crop_path, f"fd_{token}_crop{n}.png")
            ref_name = client.upload(person["ref"], f"fd_{token}_ref{n}{os.path.splitext(person['ref'])[1]}")
            # Portrait first: with the frame crop as image 1, Qwen redrew the crop almost unchanged.
            prompt = (opt["prompt"] if (s.get("face_detail") or {}).get("prompt") else
                      PROMPT_REF_FIRST if opt["ref_first"] else PROMPT)
            images = [ref_name, crop_name] if opt["ref_first"] else [crop_name, ref_name]
            wf = workflows.qwen2511_image(
                s, prompt.format(name=person["name"], look=person.get("look") or ""), seed + n, size, size, 1,
                images, "studio/face_detail")
            result = client.run(wf, cancel=lambda: job.cancel_flag)
            if len(result.get("images") or []) != 1:
                raise RuntimeError("Face detailer: Qwen returned no image")
            fixed_path = os.path.join(work, f"fixed{n}.png")
            client.download(result["images"][0], fixed_path)
            fixed = Image.open(fixed_path).convert("RGB").resize((side, side), Image.Resampling.LANCZOS)
            candidate = frame.copy()
            candidate.paste(fixed, crop[:2], blend_mask(side, face["box"], crop, opt["head"]))
            if opt["debug_dir"]:
                os.makedirs(opt["debug_dir"], exist_ok=True)
                Image.open(crop_path).save(os.path.join(opt["debug_dir"], f"{token}_{person['id']}_in.png"))
                Image.open(fixed_path).save(os.path.join(opt["debug_dir"], f"{token}_{person['id']}_qwen.png"))
            cand_path = os.path.join(work, f"cand{n}.png")
            candidate.save(cand_path)
            after = None
            if ref_emb is not None:
                cimg = cv2.imread(cand_path)
                near = [f for f in detect.faces(cimg)
                        if abs(f[0] - face["box"][0]) < face["box"][2] and abs(f[1] - face["box"][1]) < face["box"][3]]
                if near:
                    after = detect.similarity(detect.embedding(cimg, near[0]), ref_emb)
            kept = before is None or (after is not None and after >= before + opt["min_gain"])
            if kept:
                frame = candidate
                img = cv2.imread(cand_path)
            report.append({"id": person["id"], "before": None if before is None else round(before, 3),
                           "after": None if after is None else round(after, 3), "kept": kept,
                           "face_px": int(face["box"][2])})
    frame.save(out_path)
    return {"faces": report}
