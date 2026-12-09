# 3D Locations and Real Cameras — plan

Status: **COMPLETE (2026-12-09).** Phases0–9 and the specified external/app proof gates passed. The app on port8020 remains running. See the [final requirement audit](locations/ACCEPTANCE-AUDIT.md) for evidence and explicit capability limits.

Implementation target: `/home/hakon/RealAI/Reelwright`, not `realWrightV2`. Verified checkpoint: [execution state](locations/EXECUTION.md); completed/pending work: [progress notes](PROGRESS.md).
Hardware this targets: one RTX 3090 (24 GB), local ComfyUI, no paid/cloud services unless you approve them.

### What has been done

| Phase | Latest verified state |
| --- | --- |
| 0 — Setup | Blender installed and tested; local ComfyUI inventory recorded. |
| 1 — Source image | Blue-room source generated locally, selected and preserved. Second reading-room source also generated and selected. |
| 2 — Construction routes | Actual route comparisons and exclusions documented; assembled geometry selected. Unrun or licence-excluded models are not claimed as tested. |
| 3 — Production set | Blue room v002 and one camera-specific surface look approved, frozen and hash-verified. |
| 4 — Cameras | Named cameras, physical move presets, actor marks, axis/clearance checks and continuous-camera inheritance implemented. Actual Blender camera/pose audit passes 198 combinations across three sets; foreground layering proofs also pass. |
| 5 — Passes | Native colour/depth/blocking/mattes/manifests, maps and floor contact shadows implemented and tested. Static, moving and two-depth-proxy foreground cases pass; proxy/anatomy scope is explicit. |
| 6 — External proof | Measured external proof gate passed. Successful and rejected model takes retained with evidence. |
| 7 — App integration | Core Film/API/Director integration is live on 8020; actual mobile UI/job flow verified. Final locked dialogue passes all 75 native frames for identity, sole contacts and protected background, with objective audio checks. Room previews, final dialogue video, live worker logs and app-queued review renders are now visible at `#/location-renders`. Actual Director/title/cut export and desktop/phone playback pass; final requirement audit is complete. |
| 8 — Reuse | DONE: shared prop/material kit + named prop states; reading-room v003 APPROVED/FROZEN (137 files); portrait native plates (wide/MCU/OTS) verified through the production path; source-to-plates same day (one-day target met). |
| 9 — House | Housev003 APPROVED/FROZEN and available in Film/Director, with reading/study marks and cameras, connected hall/doorways and independent room-light states. Portable/native/reverse/prop checks pass. Actual two-scene Film integration passes; final requirement audit is complete. |

Latest targeted tests on the exact candidate checkout: **122 passed, 1 optional Blender test skipped**. An earlier combined run including actual Blender passed 71 tests; this is not a whole-repository test claim. Implementation checkpoint `bff9b0e` is pushed on `codex/3d-locations-checkpoint`. Unrelated pre-existing edits remain uncommitted. The final requirement audit records completion and limitations.

Evidence: [live UI/job check](locations/live-integration-smoke.json), [production restyle](locations/app-restyle-proof.json), [final dialogue proof](locations/app-wide-final.json). The original plan below remains the active full scope.

---

## 1. The problem, in one paragraph

Beat film today goes `plan -> empty set plate (Z-Image) -> keyframe per beat (Qwen 2511 edits) -> Wan 2.2 FLF`.
The room exists only as **one 2D picture per scene**. Every new framing (close-up, reverse, other wall) is a fresh
edit or generation, so the room drifts: windows move, doors appear, furniture changes. And the camera is only a word
in a prompt ("push-in", "wide"), which local models follow loosely. Wan FLF pins the first and last frame, but the
camera and the room can wander in between.

## 2. The idea

**Build each location once as a 3D set. Shoot it with real virtual cameras. Let AI only paint people.**

```
image(s) -> 3D location (versioned .blend) -> named cameras + actor marks -> per-shot plates (RGB, depth, mattes)
                                                                             |
               existing Beat film: Qwen 2511 puts Hakon/Maryam into the plate (keyframes)
                                                                             |
                     video: Wan FLF  |  Wan Fun Control (depth = camera locked)  |  InfiniteTalk on locked shots
```

What this buys:
- **Location consistency**: every shot of the room comes from the same geometry, so the background can't contradict itself.
- **Camera control**: the camera is a real object with a focal length, position and path. Moves are actual moves
  (parallax correct). The video model is *guided by* a depth sequence of that move instead of guessing it.
- **Reverse angles for free**: S030 reverse is just another camera in the same room.
- **Reuse across episodes**: `location_id + version + camera` instead of re-prompting the place.

What it does *not* buy: faces, bodies and performance still come from your identity pipeline (LoRAs `h4k0n`,
`m4ry4m`, Qwen edits, likeness checks). Don't replace that.

## 3. Non-goals (for now)

- No full multi-room house in the first pass. One room + one doorway/adjacent glimpse. Houses come in Phase 9.
- No photoreal path tracing as a requirement. The 3D only has to be good enough to hold layout; the "look" can be
  painted by image models on top (see 7.2).
- No 3D characters/rigs. Characters stay 2D/AI. Stand-in mannequins only for blocking and scale.
- No change to the Film timeline/cut until the external proof passes (Phase 6 gate).
- No credits, cloud GPUs, or account sign-ups without explicit approval.

---

## 4. Phase 0 — Setup and inventory (half a day)

1. **Install Blender** (current LTS, 4.5 LTS or newer) from the official tarball into `~/apps/blender/`; symlink
   `~/.local/bin/blender`. Needs your OK (download). Verify `blender -b --version` and a headless Cycles + EEVEE
   render on the 3090 (`--cycles-device OPTIX`).
2. **ComfyUI inventory script** `tools/locations/inventory.py`: list what is actually installed and reachable at
   `:8188` — custom nodes, Wan 2.2 FLF, Wan 2.2 Fun Control / Fun Camera, any Uni3C / camera nodes, LTX 2.3 and its
   control LoRAs (depth/canny/pose), Depth Anything / depth preprocessors, ControlNets for Z-Image/Flux/Qwen,
   InfiniteTalk. Output `docs/locations/inventory.json`. The plan adapts to what exists; missing pieces are listed,
   not silently assumed.
3. **Folder layout** (inside `studio_data/`, so the Studio can serve it later):

```
studio_data/locations/
  <location_id>/
    location.json              # identity, scale, evidence (visible/inferred/invented), versions
    source/                    # original images, never modified; licence notes
    notes/reference_notes.md   # landmarks, annotated image, assumptions
    v001/
      <location_id>_v001.blend # the approved set, never edited after approval
      build.py                 # exact generator used (copied in), so v001 is reproducible
      previews/                # overview, REF_MATCH overlay, walkaround turntable
    v002/ ...
  _shots/<series>/<episode>/<shot_id>/
    shot.json                  # points at location_id + version + camera; never a copy of the room
    rgb_clean/  depth_raw/  depth_model/  mattes/  blocking/
    first.png  last.png  preview.mp4  manifest.json
tools/locations/
  inventory.py  build_location.py  render_shot.py  camera_solver.py  passes.py  metrics.py
```

Rule: **a version is immutable once approved.** Changes -> new version. Shots pin a version.

---

## 5. Phase 1 — Get a location image (since you have none yet)

Goal: one high-quality, *usable* source. What makes an image usable for 3D:
- empty (no people), eye-level, wide (≈24–28 mm look), deep focus, no fisheye/heavy distortion;
- clear structure: visible floor/wall junctions, at least 2 walls, a corner, straight verticals;
- even, readable light; no text/logos;
- ideally **several views of the same place** (that's what makes reconstruction good).

Three ways to get it, in order of preference:

**1A. Generate it locally (recommended, free, you own it).** Reelwright already does this: `beatfilm.gen_plate`
with `PLATE_RULES` in `prompts.py`. Reuse that code path from a small CLI (`tools/locations/source_image.py`) rather
than writing a new prompt system. Generate 8–12 candidates at high res (≥1536 on the long side, landscape even if the
film is 9:16 — you want room coverage), pick one. Then try to get *extra views of the same room*:
  - Qwen 2511 edit: "the same room seen from the opposite corner" — usually inconsistent; accept only if landmarks agree.
  - Better: a **360° equirectangular panorama** of the room (a panorama LoRA on Flux/Z-Image if installed, or the
    panorama stage of HunyuanWorld, see 6B). One panorama = every direction from one point, consistent by construction.

**1B. Real photos** you take yourself (a real room you can use): shoot 20–60 overlapping photos walking around.
This is the best input for reconstruction (6C) and gives real scale. Measure one thing (door height) with a tape.

**1C. Stock/licensed** images: only CC0 or properly licensed; record licence in `source/LICENSE.txt`. Single images
from the web are the weakest input.

Deliverable: `source/` with the chosen image(s), `location.json` draft, and `notes/reference_notes.md` with 5–8
landmarks (pixel coords), light direction, and a **visible / inferred / invented** list.

---

## 6. Phase 2 — Image -> 3D. Try three routes, keep the winner

This is the uncertain part, so it's a **bake-off with a fixed scorecard**, not a bet on one tool. Run each route on
the *same* source, render the *same* three test cameras, and score them (6E).

### 6A. Assembled set (baseline — always works, most controllable)

Build the room in Blender by script, using the image as a camera-matched reference:
1. Meters, Z-up, origin at a named floor point (`ORIGIN_room_center`).
2. Camera-match `REF_MATCH` to the photo: fit from line convergence (two vanishing directions) + 5–8 landmarks.
   Optional helper: fSpy (export -> Blender importer). Target: mean landmark error < 3% of image diagonal.
3. Graybox structure: floor, walls with real thickness, ceiling, door/window openings, big furniture as boxes.
4. Dress it with **free CC0 assets** (Poly Haven models/HDRIs/textures — no account needed) and procedural
   materials. BlenderKit/Sketchfab need accounts -> ask first.
5. Optionally project the photo onto *individual* surfaces it truly shows (one wall, the floor) with people removed —
   never a single full-image projection; it breaks on the first new angle.

Pros: clean geometry, exact depth, perfect mattes, easy to edit. Cons: needs dressing work; looks "CG" unless
restyled (7.2) — which is fine for us.

### 6B. Image -> 3D world generators (fast, uneven quality)

Candidates (verify current version, licence and VRAM before installing; record in `inventory.json`):
- **HunyuanWorld 1.0** (open source): image/text -> panorama -> layered, explorable 3D mesh. Most relevant because
  its output is a mesh Blender can import. Check whether it fits 24 GB (may need offloading/lower res).
- **HunyuanWorld-Mirror / WorldMirror, VGGT-style feed-forward reconstruction**: images -> point cloud/depth/cameras.
  Useful when you have several views (panorama crops count).
- **World Labs Marble** (cloud, account, credits): exports Gaussian splats/meshes. **Only with your approval.**

Expected result: good from near the original viewpoint, breaks down as you move far or look behind objects. Use it
for the *background shell* (far walls, view out of windows) and rebuild hero areas with 6A geometry.

### 6C. Multi-view reconstruction (best realism if you have many views)

Inputs: your own photo walk (1B), or an **AI "walkthrough video"** of the room (Wan i2v from the chosen image with a
slow orbit/dolly prompt — free, local, but the room may drift; keep only frames that agree).
Pipeline: frames -> camera poses (COLMAP or VGGT) -> **Gaussian splat** (gsplat/nerfstudio) or mesh (2DGS/
SuGaR-style surface). Bring into Blender via a splat add-on, or convert to mesh. Splats can render RGB + depth from
any camera; mattes are harder (you'll mask foreground objects by adding simple proxy meshes in Blender).

### 6D. Hybrid (likely final answer)

Assembled 6A geometry for **everything near the actors** (floor, the wall behind them, posts/ropes/doorframes,
furniture they touch) + 6B/6C as far background/window views. Depth and mattes always come from the clean proxy
geometry, so they're exact even when the beauty comes from a splat.

### 6E. Scorecard (pick the route with data)

Render cameras: `REF_MATCH`, a 90° side view, and the reverse (≈180°). For each route record:

| Check | How | Pass |
|---|---|---|
| Reference match | landmark reprojection error on REF_MATCH | < 3% of diagonal |
| Holds off-axis | side + reverse renders: no holes, smears, floating junk | visual pass on both |
| Depth is real | depth not flat, walls planar, floor monotonic | automated + visual |
| Editable | can move/replace one prop and re-render | yes |
| Time to build | wall-clock hours | record |
| Runs local | no cloud/credits | yes (or approved) |

Decision gate: **pick the cheapest route that passes all rows.** Write the result into `location.json` (`"route"`).

---

## 7. Phase 3 — Make it a production set

### 7.1 Structure in the .blend (stable names; scripts depend on them)

Collections: `SET_STRUCTURE`, `SET_PROPS`, `SET_BACKGROUND` (splat/world shell), `SET_LIGHTS`, `CAMERAS`,
`ACTOR_MARKS`, `STANDINS` (never in clean renders), `OCCLUDERS` (objects that can be in front of actors), `REF`
(reference image, never rendered).

Names like `prop.bench.near`, `struct.door.hall`, `occ.rope.front`, `mark.enzo.seat`, `cam.S020_PUSH`.
Each `mark.*` empty carries custom props: `actor`, `pose` (stand/sit/kneel), `eye_height_m`, `facing_deg`.

### 7.2 Look: two render modes (decide per location)

- **Beauty mode**: EVEE/Cycles render with HDRI + window light + practicals. Use when the 3D already looks right.
- **Restyle mode** (recommended default for AI-built or graybox sets): render *structure* passes (depth, normals,
  line art, flat albedo) and let an image model paint the look with ControlNet (depth + lineart) on the local image
  model, **plus the approved source image as a style reference**. Layout is locked by geometry; only surface detail
  can vary. Approve one restyled plate per camera and treat that as the clean plate from then on.
  Make restyle deterministic: fixed seed, fixed prompt, fixed reference, recorded in the manifest.

Lock color management (AgX/Filmic + fixed exposure) and a named light preset per time of day
(`light.day`, `light.night`) — this maps to the existing `loc["variants"]` / time-of-day plates.

### 7.3 Build reproducibly

`tools/locations/build_location.py --spec studio_data/locations/<id>/location.json --out v00N/`
- idempotent: rerun does not duplicate objects;
- refuses to write into an approved version;
- copies itself into `v00N/build.py`; packs textures (`bpy.ops.file.pack_all()`) so the .blend is portable;
- writes `previews/overview.png`, `previews/ref_overlay.png`, and a 10–12 s turntable/walkaround MP4.

### 7.4 location.json (minimum)

```json
{
  "id": "blue_corner",
  "name": "Blue Corner boxing gym",
  "route": "hybrid",
  "units": "m",
  "scale_source": "assumed: ring rope height 1.0 m (invented)",
  "origin": "ORIGIN_ring_center_floor",
  "versions": {"v001": {"blend": "v001/blue_corner_v001.blend", "approved": true, "date": "2026-12-xx"}},
  "light_presets": ["day", "night"],
  "evidence": {"visible": ["blue post", "north windows"], "inferred": ["ceiling height"], "invented": ["back wall", "hallway"]},
  "playable_area": "ring corner + 3 m around it; doorway to locker room as a glimpse only",
  "reelwright_location_id": null
}
```

Gate (end of Phase 3): open the .blend on a clean start -> no missing files; walk it with F3 "Walk Navigation";
reverse angle has no holes; v001 marked approved.

---

## 8. Phase 4 — Cameras (the part you said you have no idea about)

You shouldn't have to place cameras by hand every time. Build a **camera library + solver**:

### 8.1 Shot grammar -> camera, computed from actor marks

`tools/locations/camera_solver.py` takes a description and the marks, and places the camera:

```json
{"subject": ["mark.maryam.kneel"], "size": "MCU", "side": "right_of_axis",
 "axis": ["mark.enzo.seat", "mark.maryam.kneel"], "height": "eye", "lens_mm": 50}
```

- **Size -> distance**: from lens + sensor + target framing height (WS ≈ full body+room, MS ≈ waist up, MCU ≈ chest
  up, CU ≈ head). Distance = framing_height / (2·tan(vFOV/2)).
- **Axis (180° rule)**: the line between the two actors' marks; the solver keeps all cameras of a scene on one side
  unless the shot explicitly crosses (and the manifest says so). This automates consistent eyelines.
- **Height**: eye level from the mark's `eye_height_m`; "low"/"high" = ±0.4 m and tilt.
- **Collision/clearance**: raycast from camera to subjects; reject positions inside walls or with an occluder covering
  the face; nudge along the arc until clear.
- **9:16 framing**: solve for vertical frame; headroom rule (eyes at ~1/3 from top).

### 8.2 Moves as presets (all physical — the camera moves through the room)

`locked`, `push_in` (dolly toward subject, fixed focal), `pull_out`, `truck_left/right`, `arc_15/30` (small orbit),
`pedestal_up/down`, `pan` (rotation only), `handheld_lite` (low-amplitude noise, seeded). Each preset is parameterized
by duration, distance/angle, and easing. The solver gives start pose; the preset gives end pose; Blender interpolates.

### 8.3 Timing that matches the video model (important — avoids resampling)

Render plates at the **target model's native rate and frame count**:
- Wan 2.2 14B: 16 fps, frames = 4n+1 (49 ≈ 3 s, 81 ≈ 5 s).
- LTX 2.3: frames = 8n+1 at its fps (24/25) — check the installed workflow.
- Keep an optional 24 fps "edit" render for the final cut if needed; never compare a 16 fps take to a 24 fps plate
  without explicit resampling.

### 8.4 Default camera kit per scene (auto-created)

`cam.<scene>.MASTER` (wide, locked), one `MCU` per actor on the correct side of the axis, one `OTS` (over-the-
shoulder) pair, one `INSERT` slot. The Director/planner then picks from these instead of inventing cameras.

### 8.5 shot.json

```json
{
  "shot_id": "S020",
  "location": {"id": "blue_corner", "version": "v001"},
  "camera": {"name": "cam.S020_PUSH", "preset": "push_in", "lens_mm": 35, "sensor_fit": "VERTICAL",
             "shift": [0, 0], "start": "solver:...", "end": "solver:..."},
  "light": "day",
  "range": {"first": 1, "last": 49, "fps": 16},
  "image": {"width": 432, "height": 768},
  "marks": {"enzo": "mark.enzo.seat", "maryam": "mark.maryam.kneel"},
  "axis": ["mark.enzo.seat", "mark.maryam.kneel"], "axis_side": "right",
  "evaluated_camera": "camera_track.json"
}
```

`camera_track.json` = per-frame world matrix + focal (evaluated after constraints/parenting). This is also what
camera-conditioned video models need (8.6).

### 8.6 Using the camera in local video models

Ranked by how tightly they hold your camera:
1. **Locked compositing** (Blender plate stays pixel-exact; only the actor layer is generated) — total lock, most work.
2. **Wan 2.2 Fun Control with depth** — feed the Blender depth sequence of the move + the first keyframe as start
   image. The model follows the depth, so camera and room geometry follow Blender.
3. **Camera-conditioned models** (Wan Fun Camera, Uni3C-style nodes if installed) fed with `camera_track.json`.
4. **LTX 2.3 + depth/canny control LoRA** if installed.
5. **Wan FLF** (current) — first/last frames rendered from the same camera's start/end — good when moves are small.
6. **InfiniteTalk**: use only on `locked` cameras; the plate is static so nothing can drift except the speaker.

---

## 9. Phase 5 — Passes per shot

`tools/locations/render_shot.py --shot .../shot.json` renders, for the shot's exact camera/size/frames:

| Pass | Format | Notes |
|---|---|---|
| Clean RGB | PNG sequence (16-bit) + review MP4 | no stand-ins, no REF |
| Blocking | PNG first/last (+ sequence if moving) | stand-in mannequins at marks, sized to each actor's height |
| Depth raw | EXR (Z, meters) | ground truth |
| Depth for model | 8/16-bit PNG sequence | **one fixed near/far for the whole shot**; polarity = what the target workflow's preprocessor produces (calibrate: run the workflow's Depth Anything on the clean RGB, match polarity and rough range) |
| Mattes | PNG per occluder (`occ.*`), plus floor/contact | from object index / holdouts; Cryptomatte optional |
| Normal/lineart | PNG | only if restyle mode or ControlNet needs them |
| Manifest | `manifest.json` | versions, camera, frames/fps, sizes, which passes exist, hashes |

Checks (automated in `metrics.py`): all passes same size and frame count; depth not flat; mattes non-empty where
expected; frame numbering contiguous; manifest lists only files that exist.

Headless commands (target shape):

```bash
blender -b --python-exit-code 1 -P tools/locations/build_location.py -- --spec studio_data/locations/blue_corner/location.json
blender -b studio_data/locations/blue_corner/v001/blue_corner_v001.blend --python-exit-code 1 -P tools/locations/render_shot.py -- --shot studio_data/locations/_shots/demo/e1/S020/shot.json
```

---

## 10. Phase 6 — Characters into plates, then video (the proof)

### 10.1 Keyframes (reuse Beat film, don't rebuild it)

Today `_beat_inputs` uses `sc["plate"]["selected"]` (one plate per scene) as image 1 for Qwen 2511. Change for the
proof (outside the app first, via a script that calls the same functions):
- image 1 = **the clean plate rendered from this beat's camera** (start frame for first keyframe, end frame for last);
- image 2/3 = costume/reference photos as today;
- optional pose guidance: the **blocking render** (stand-ins at marks) so the model puts people at the right spot,
  size and facing — this directly fixes "wrong side / wrong size" errors;
- keep all existing checks (likeness ≥ 0.3, gaze, eye-contact, framing).

**Paste-back rule:** after the edit, keep the model's pixels only inside a dilated actor mask (from the stand-in
silhouette + segmentation of the result); everything else = the original plate. Then put `occ.*` mattes back on top
and add a contact shadow. This guarantees the room in the keyframe is exactly the 3D room.

### 10.2 Video bake-off on ONE shot (S020 push-in, ~3 s)

Same keyframes, same seed, same prompt:
- **A. Wan 2.2 FLF** (current path) with first/last from 10.1.
- **B. Wan 2.2 Fun Control (depth)** with the Blender depth sequence + first keyframe. Depth of room only (actors
  not in depth) first; second variant with stand-ins in depth to test whether it helps or hurts acting.
- **C. Locked composite**: generate the actor motion (A or B), matte the actor per frame (SAM2-style segmentation),
  composite over the Blender clean sequence, reapply occluders/shadow.
- (D. InfiniteTalk on S010 locked wide with one line of dialogue — proves static-camera talking shots.)

### 10.3 Measure, don't eyeball (`metrics.py`)

For each take, at frames 0, ¼, ½, ¾, end (time-resampled correctly):
- **Background drift**: masked SSIM/LPIPS between take and the Blender clean frame *outside* the actor mask.
- **Camera adherence**: track 6–8 landmarks (window corners, post top) in the take vs their projected positions from
  `camera_track.json`; report mean px error.
- **Identity**: existing SFace likeness per actor.
- **Contacts/eyelines**: existing vision-model checks.
- For C: pixels outside allowed masks must be identical to the clean plate (lossless, before encoding).

Gate (end of Phase 6): write a one-page result in `docs/locations/S020-bakeoff.md` with numbers and stills. Pick the
default per shot type, e.g. "locked/dialogue -> InfiniteTalk on plate; small move -> Wan FLF; real move -> Fun
Control depth; hero shot -> locked composite". **Only if this passes do we touch the app.**

---

## 11. Phase 7 — Reelwright integration (after the proof)

Fit into what exists; don't add a parallel system.

Data (bible location already has `id`, `name`, `description`, `variants`, `palette`, `plates`, `locked`):
- add `loc["set3d"] = {"location_id": "blue_corner", "version": "v001", "light_by_time": {"day": "day"}}`;
- add per-scene `sc["set3d"] = {"axis": [...], "marks": {cid: mark}, "cameras": [...]}`;
- add per-beat `b["camera"] = {"name": "...", "preset": "push_in", ...}` (falls back to today's `framing` word).

Backend (`studio/locations3d.py`, new):
- `list_locations()`, `location_versions(id)`;
- `solve_camera(scene, beat)` -> camera spec (wraps `camera_solver.py`);
- `render_plates(episode, scene, beats)` -> background job via `jobs.py`, runs Blender headless, writes passes,
  returns paths; never blocks the request;
- in `beatfilm._beat_inputs`: when the scene has `set3d`, base image = that beat's camera plate instead of the
  scene plate. `make_plates` becomes "render" instead of "generate" for 3D scenes.
- `film_video.py`: add the Fun Control (depth) engine as an option fed by the depth pass.

UI (Film tab): location/version picker per scene; per-beat camera dropdown (from the default kit) with a thumbnail of
the clean plate; "re-solve camera"; a top-down mini-map (marks, axis, camera frusta) rendered by Blender as a PNG.

Elements (`elements.py`): a 3D-backed location counts as "approved plate for every time of day it has a light
preset" — the readiness issue "no approved plate: every shot redraws the place" disappears for it.

Director ability (per your rule that every manual fix becomes something the Director can do): Director tools
`set_scene_location3d`, `set_beat_camera(preset/size/side)`, `render_plates`; the Director picks cameras from the
grammar, and only asks you when the axis must be crossed or a location has no 3D version.

Tests: solver math (distance for size, axis side, clearance), manifest validation, `_beat_inputs` choosing the 3D plate,
job wiring with Blender mocked. One slow opt-in test that actually runs Blender headless on a tiny scene.

---

## 12. Phase 8 — Hardening and reuse

- Second location built with the *winning route* end-to-end, timed. Target: new room to first plates in < 1 day.
- Location "kit" reuse: shared materials/props library (`studio_data/locations/_kit/`), light presets.
- Time-of-day variants via light presets (no rebuild).
- Prop states (door open/closed, chair moved) as named variants, not new versions, when they are story changes.

## 13. Phase 9 — Multi-room house (later)

Modular approach: rooms as separate collections in one .blend with real doorways (wall thickness, both sides
modeled); a house plan `plan.json` (rooms, doors, connections); walkthrough cameras that pass through doors;
per-room light presets. Built only after one room proves its value in real episodes.

---

## 14. Risks and mitigations

| Risk | Mitigation |
|---|---|
| 3D set looks CG next to AI people | Restyle mode (7.2): geometry fixed, look painted once and approved per camera |
| Image->3D tools give holes behind objects | Hybrid (6D): hero area always proxy geometry; scorecard rejects routes that fail reverse angle |
| Qwen edit repaints the room anyway | Paste-back rule (10.1): only actor pixels survive |
| Wan ignores depth or acting suffers | Bake-off variants with/without stand-ins in depth; fall back to FLF or locked composite |
| Depth polarity/range mismatch | Calibrate against the workflow's own depth preprocessor on the clean RGB |
| fps mismatch (16 vs 24) | Render plates at the model's native fps/frame count (8.3) |
| VRAM (24 GB) for world models | Check before install; offload/lower res; skip the route if it can't run locally |
| Scope creep into a game engine | Non-goals (3); Phase 6 gate before any app work |

## 15. Milestones and acceptance

| # | Milestone | Done when |
|---|---|---|
| M0 | Setup | Blender headless render works on GPU; `inventory.json` lists real ComfyUI capabilities |
| M1 | Source | Chosen image(s) + landmarks + visible/inferred/invented notes |
| M2 | Route bake-off | Scorecard filled for 6A/6B/6C; route chosen with numbers |
| M3 | Set v001 | Approved .blend, packed, ref overlay < 3% error, reverse angle clean, walkaround MP4 |
| M4 | Cameras | Solver places S010/S020/S030 from marks; axis respected; `camera_track.json` exported |
| M5 | Passes | RGB/depth/mattes/blocking for 3 shots, all checks green |
| M6 | Proof | S020 bake-off doc with metrics; default method per shot type chosen |
| M7 | App | Film tab uses 3D plates per beat; Director can pick cameras; tests pass |
| M8 | Reuse | Second location built in < 1 day with the same tools |

## 16. Rules for the implementer

- Run approved phases straight through; **stop and ask only** for downloads/installs, accounts, credits/cloud.
- Every phase writes a dated entry in `docs/PROGRESS.md` (what ran, commands, results, what's blocked).
- Never claim a model run without logs/output files; report skipped checks separately.
- Never modify an approved location version or the original source images.
- Long renders/generations run as background jobs; don't block the chat or the Studio request thread.
