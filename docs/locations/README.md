# Offline 3D location proof

This feature is under development. No 3D app integration has been enabled. See [execution state](EXECUTION.md) for active job names and the next steps; the full design is [LOCATION-3D-PLAN](../LOCATION-3D-PLAN.md).

## Evidence so far

- `inventory.json`: real installed/reachable node and model inventory. Dropdown entries may name models that download on first use; disk entries and successful runtime evidence are distinct.
- `blender-smoke.json`: real EEVEE and Cycles/OPTIX render results on the RTX 3090.
- `reference-match.json`: eight structural/window/door landmarks, with camera-fit and held-out points separated. The current mean is 1.94 px at 1536×864, or 0.11% of the diagonal. Assumed scale is not a measurement.
- `S020-passes.json`: validation of the 49-frame 432×768, 16 fps push-in. Metric depth EXRs are decoded using OpenEXR, not accepted merely because a file exists. Model depth bounds are fixed at 0.1–15 m, near white; preprocessor calibration is still pending.
- Source images, original generation metadata, room `.blend`, three view previews, reference overlay and rendered passes live under `studio_data/locations/`. They are intentionally ignored by Git.

## Commands

From the Reelwright repository:

```bash
.venv/bin/python tools/locations/inventory.py
.venv/bin/python tools/locations/source_image.py
.venv/bin/python tools/locations/prepare_demo.py
~/.local/bin/blender -b --python-exit-code 1 -P "$PWD/tools/locations/build_location.py" -- --spec "$PWD/studio_data/locations/blue_training_room/location.json"
~/.local/bin/blender -b "$PWD/studio_data/locations/blue_training_room/v001/blue_training_room_v001.blend" --python-exit-code 1 -P "$PWD/tools/locations/render_shot.py" -- --shot "$PWD/studio_data/locations/_shots/demo/e1/S020/shot.json"
.venv/bin/python tools/locations/metrics.py --shot studio_data/locations/_shots/demo/e1/S020
.venv/bin/python -m pytest tests/test_locations3d.py -q
```

Run renders and generations through a durable background job, not the HTTP request thread. The demo preparation command writes only unapproved demo specs; it refuses to replace an approved version. The builder refuses approved versions, and the renderer refuses to overwrite a completed shot manifest. Use new revisions instead.

Raw Blender Z is optical-axis depth in metres. Model depth is a linear shot-wide mapping; PNG output has been checked against the raw EXR (about 0.25 of one 16-bit unit mean rounding error). Do not normalize per frame. Far-background sentinel depth must not be interpreted as a physical wall.

## Actual proof and its limits

`tools/locations/proof.py` reuses local `beatfilm.gen_edit`, existing reference photos, the existing SFace identity model, the existing local vision checker, the existing Wan rendering path and the actor's existing video LoRA. Native Wan output disables RIFE interpolation so its 49 frames align exactly with Blender. Actor segmentation uses official torchvision DeepLabV3 weights on CPU. Paste-back operates on 16-bit arrays and verifies that pixels outside its mask remain exactly unchanged before video encoding. Occluder mattes are reapplied when present. The medium shot has no visible foot contact, so no contact shadow is fabricated.

The first real attempt failed camera-gaze checks and was visually rejected for framing and an orange mannequin torso. No video was submitted from it. `proof_repair02` tests using the blocking render as image 1 and body/portrait photos as images 2/3. Failed attempts are retained for comparison, not silently overwritten.

Repair02 also failed gaze and retained an orange torso in its first frame. The current `proof_repair03` uses only the clean plate and the actual left-profile reference, with explicit actor scale/placement. It has not yet passed the proof gate.

Update: repair03 has finished its first real Wan/composite comparison. See [the measured interim bake-off](S020-bakeoff.md). Disconnected hand pixels were removed in a separate mask-repair revision; source evidence is preserved. The fair cleaned-keyframe FLF/Fun Control comparison is now running. HunyuanWorld/WorldMirror are excluded from the local shortlist because their [published licence](https://github.com/Tencent-Hunyuan/HunyuanWorld-1.0/blob/main/LICENSE) excludes EU territory. MoGe-2 was actually run and rendered from the same three cameras; side/reverse holes reject its single-view mesh as a complete set. The app gate remains closed.

After an accepted proof completes, run:

```bash
.venv/bin/python tools/locations/evaluate_proof.py --shot studio_data/locations/_shots/demo/e1/S020 --attempt proof_repair02 --out docs/locations/S020-proof-metrics.json
```

The evaluator measures masked SSIM/MAE at five native frames and lifts background texture features from metric depth into 3D, projects them through evaluated camera matrices, and uses forward/backward optical-flow consistency to measure image landmark displacement. Fewer than six reliable landmarks is inconclusive, not a pass. LPIPS, identity throughout the video, contact/eyeline review, control-model comparison and static dialogue proof remain required before the app gate.

Depth guidance and fixed seeds do not guarantee that a generative model preserves layout or camera motion. Independently restyling moving-camera frames also does not guarantee temporal consistency. Pixel-exact background preservation comes only from checked compositing against the untouched clean sequence.

## Current route comparison

| Route | Reference | Side/reverse | Metric depth | Editable | Runtime evidence | Status |
|---|---|---|---|---|---|---|
| Assembled baseline | 0.11% diagonal mean | Both rendered and visually clean | Real EXR + fixed-range PNG | Named box geometry | Blender GPU renders and 49-frame shot | Provisional baseline; dressing, prop-edit proof, walkaround and production approval pending |
| World generator | Not run | Not run | Not run | Not verified | HunyuanWorld researched; 3090 compatibility not demonstrated | Pending; 4090/FP8 claims do not establish RTX 3090 compatibility |
| Multi-view reconstruction | Not run | Not run | Not run | Not verified | Only one source view exists | Input missing; generated unrelated reverse views are not reconstruction evidence |

HunyuanWorld sources: [official repository](https://github.com/Tencent-Hunyuan/HunyuanWorld-1.0), [WorldMirror](https://github.com/Tencent-Hunyuan/HunyuanWorld-Mirror). CC0 dressing source under consideration: [Poly Haven licence](https://polyhaven.com/license). No paid model or cloud route has run.
