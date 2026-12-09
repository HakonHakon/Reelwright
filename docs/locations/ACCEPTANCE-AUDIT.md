# 3D location acceptance audit

2026-12-09. The full objective is **not complete**. This audit separates verified invariants,
recorded experiment evidence and remaining integration work. An artifact's presence alone is not acceptance.

| Plan requirement | Evidence inspected | Assessment |
| --- | --- | --- |
| 0. Blender LTS, EEVEE and Cycles OPTIX on the 3090 | `blender-smoke.json`: 4.5.17 LTS, both renders passed, OPTIX selected | Recorded real setup/render evidence. No new GPU run during current contention. |
| 0. Installed local model/node inventory, missing alternatives explicit | `inventory.json`, download ledgers, runtime experiment reports | Inventory exists and the used models have actual execution evidence. Unrun alternatives remain explicitly unrun. |
| 0. Versioned room/source/shot layout | Actual `studio_data/locations/` trees and production path adapters | Implemented. Source and approved version immutability are separately checked. |
| 1. Local empty-room generation and source choice | Source ledgers and chosen source hash in `route-scorecard.json`; reading source/selection records | Recorded local generation; no real photo walk supplied. Panorama is an optional preferred input, not claimed produced. |
| 1. Landmarks and visible/inferred/invented provenance | Frozen blue/reading build specs and reference reports | Recorded fitted landmarks and assumed metric scale. Unobserved geometry is not claimed reconstructed truth. |
| 2. Same-source comparison and cheapest passing route | `route-scorecard.json`, MoGe report, actual generated multiview/COLMAP reports | Assembled route selected. MoGe and reconstruction fail off-axis; full world generators were excluded/unrun, not credited as tested. The 17.81s generator runtime is not total operator labour. |
| 3. Stable names, collections, actor marks and grouped props | Saved generators/specs, reproducibility and prop-state tests | Blue/reading/house supported. House v003 carries four explicit actor marks with unique proxy prefixes; native render selects only the assigned room pair and remaps pass-index collisions in memory. |
| 3. Approved .blend, packed assets, reference error <3%, reverse/walkaround | Blue/reading approval evidence and fresh full-tree verification | Blue152files and reading137files match their approved trees. Blue reference error1.9356px; reading3.639px. Blue120frames at12fps provides the required10s walkaround. |
| 3. Saved-generator/portable reproduction and refusal to overwrite approved sets | `production-reproducibility.json`, `reading-reproducibility.json`, `house-reproducibility.json`; version guards | Recorded clean source/copy/rebuild agreement. Approved house v003 includes all180 evaluated camera poses and room-light metadata; schema3 compares canonical oriented faces while retaining material and topology semantics. |
| 3. Deterministic controlled restyle, camera-specific approval | `restyle-look-review.json`, immutable look ledger and native projected preview | Approved look tree68files freshly verifies. Scope is one evaluated camera/light/native range, not arbitrary restyling. Original materials are used where unseen. |
| 4. Lens/height/framing solver, axis, clearance, portrait projection | Original failed `blue-camera-coverage.json`; corrected blue-v2/reading/house coverage reports | Corrected solver independently checked in Blender:198camera/move combinations,9702native poses; actual projections and mesh face/target sightlines pass. Framing loss is now rejected. |
| 4. Every physical preset, native cadence and continuous-shot inheritance | Solver source/tests; actual native manifests and camera tracks | Native arithmetic and continuation covered. Audit does not claim generated-actor performance for every preset or anatomical recovery. |
| 4. Default master/singles/paired OTS/insert | Saved six-camera kits in each current room spec | Single-room kits exist. Approved house v003 has reading and study six-camera kits and paired marks. Hall is the connecting walkway; no hall performance kit is claimed. |
| 5. Native RGB, metric/model depth, blocking, normals, floor/actor mattes, hashes | `production-three-shot-passes.json`, actual manifests; reading portrait plates | Three production shots validate. Timing/polarity calibrated against actual workflow; all passes are required to match native canvas/count. |
| 5. Foreground geometry restoration including unnamed props | `foreground-proof.json`, `foreground-proof-moving.json`, `foreground-proof-two_actor.json` | Actual production-renderer CPU proofs pass static5slots, moving49poses and two-depth-proxy5slots. Front props restored exactly; rear props retained behind actors; protected backgrounds exact. Proxy coverage is approximate body geometry, not generated anatomy. |
| 5. Saved foreground PNG must agree with metric passes | New EXR-versus-PNG validator; retained failed a727e0e1c5 output | Previous all-zero save bug is detected, not accepted by dimensions/hashes alone. New image writer passed actual proof. Mutable logs are excluded from immutable manifests. |
| 6. Per-camera keyframes, costume refs, existing checks, actor-only paste-back | External proof reports and final app-wide review | Recorded actual identity/contact/performance checks and exact protected backgrounds. Broad new-mask regression with generated OTS/back-facing actors remains separate from proxy proofs. |
| 6. Fair Wan FLF/Fun Control/depth-with-stand-ins/locked composite comparison | `S020-bakeoff.md`, retarget comparisons, stand-in comparison, `external-proof-gate.json` | Actual compared runs and rejected behavior retained. FLF identity success did not conceal its failed invented prop/gaze. Gate passed before app integration. |
| 6. InfiniteTalk locked dialogue and objective audio | `locked-dialogue-proof.json`, final app-wide proof/audio ledgers | Actual native25fps dialogue with identities, contacts and exact background. Audio text/mux measured; no direct listening or fine phoneme review claimed. |
| 7. Film/API 3D choices, per-beat plate selection, existing job system | Location-specific tests and `live-integration-smoke.json` | Core pipeline live. Existing user episodes retained. Whole-repository regression is not claimed green. |
| 7. Camera thumbnails, maps, light/state/look controls and mobile flow | Browser tests and actual live integration evidence | Actual UI flow checked. New review page also verified on desktop/phone with playback/logs. |
| 7. Director can perform manual location/camera/render operations | Director source and mutation/job contract tests | Actual Director check/apply assigned house, distinct room marks, lights and cameras in an isolated project; normal Film job7669107fe9 produced both native shots. Director title/cut handoff and real MP4/SRT/EDL export passed in job43821a45d6 (`dialogue-cut-export.json`). |
| 7. Renders/results/logs visible inside app | `live-room-review.json`, current review routes and Activity integration | Deployed. Existing external worker was monitored without duplication; new house review is a normal persistent app job with explicit CPU device. |
| 8. Second location via shared kit, <1day to first native plates | `reading-plate-review.json`, approved reading-v003 and portrait manifests | Same-day source-to-plates evidence; paused time included, not falsely labelled stopwatch labour. |
| 8. Light presets and story prop states without version rebuild | Real reading variants/reload/walkthrough plus prop-state tests | Single-room day/night and grouped door/chair states covered. House mixed room-light state is exposed in Film/Director and actually rendered as study_night; reading stays day. |
| 9. Connected modular house, real doors, plan and walkthrough | Approved house-v003, source/portable/rebuild and readiness/visual/native reports | Housev003 approved by normal app jobbd13f08f0f after actual180frame walkthrough, reverse through both doors, reference, prop, native and portable checks. Old failed drafts retained.23-file frozen tree freshly verifies. |
| 9. Useful multi-room production behavior | `house-film-native-plates.json`, `house-film-live-ui.json`, approved house spec | Actual two-scene Film render passes reading/day and study/study_night, each49native16fps frames at432×768. Correct selected proxies, nonempty floor/contact data, cameras and saved marks verified; desktop/phone controls checked. This is background integration, not new house character/video inference. |
| 16. Immutable sources, truthful logs, no duplicate jobs, background work | Fresh approval tree hashes; app job IDs; scheduled handoff | Approved artifacts unchanged.20-minute follow-up active; long-job outputs are checked on schedule. Full objective remains active/incomplete. |

## Current completion audit and remaining work

- Actual final dialogue cut delivered:576×1024,72frames24fps,3s, audio present, MP4/SRT/EDL exported.
  Source75frame25fps performance is explicitly resampled for the final edit. Source SHA unchanged.
  Desktop and phone playback advance with readyState4, no page errors or horizontal overflow.
  Audio correlation0.998771, lag0 at16kHz, peak0.824619, no clipped samples. No direct listening claimed.
  Actual decoded title-on/title-off frames reviewed. Evidence: `dialogue-cut-export.json`.
- Fresh full-tree integrity: blue152files, reading137files, house23files and approved camera look68files all pass
  (`final-artifact-integrity.json`). An initial wrong reading alias was corrected to actual `warm_reading_room`;
  a missing guessed path was not treated as a damaged approved set.
- Current expanded regression:92passed,1optional slow skipped,1failure in existing image-only `frame_size`/
  `sizes_for_aspect` path (`test_location_plates.py::test_punch_in_frames_the_face_at_the_project_aspect`).
  Failure is missing `video` in the test's partial settings dictionary. This is outside the new room/cut path;
  it is recorded rather than presenting a whole-suite green claim.
- Finish a requirement-by-requirement source/runtime audit of the full plan, including the exact scope of
  restyle controls, route exclusions, source candidate/landmark deliverables, camera crossing and continuous
  inheritance, readiness handling and generated-actor masking. Passing proxy tests do not prove arbitrary
  generated OTS/back-facing performance. The plan requires a specific external moving/dialogue proof,
  already recorded; do not silently expand that requirement into every shot/model permutation.
- Isolate this work from pre-existing dirty changes and commit/push the requested branch checkpoint.
  Earlier commitce842fb is pushed; later implementation is not yet committed. Do not blanket-stage the worktree.

This remains an audit in progress, not a full completion certificate.
