# Reelwright progress notes

## Full 3D-location plan completed and audited (2026-12-09)

- Finished the original numbered requirement audit in `docs/locations/ACCEPTANCE-AUDIT.md`; phases0–9 and the specified external moving/dialogue proof, Film/Director integration, reuse and multi-room gates are satisfied. Optional/licence-excluded models and unsupported generalizations remain explicit limits, not claimed runs.
- Implementation commit `bff9b0e0feaffeb1e7910560050d2ecb5953b1d9` pushed to `origin/codex/3d-locations-checkpoint`, remote ref verified. Exact selected tree tests122passed/1optional Blender test skipped; actual native Blender and model proofs remain separately recorded. Unrelated partial-settings test failure is documented, no whole-suite green claim.
- Current API exposes bluev002, warm_reading_roomv003 and housev003; exact approval/Film/cut jobsbd13f08f0f/7669107fe9/43821a45d6 are terminalDONE. Approved152/137/23/68-file trees,9source candidates and9gate evidence hashes freshly verified. `completion-verification.json` records this final state.
- Final normal Film cut preserves576×1024detail, original source SHA and audio timing; MP4/SRT/EDL and desktop/phone playback verified. Room previews/results/logs remain inside the app at `#/location-renders`. Final cut in `#/s/3d_dialogue_cut_verification/e/reviewed_dialogue_export/film/cut`.
- Stop automatic20-minute follow-up after completion; no new development or generation is queued. App8020 stays running. All unrelated pre-existing dirty files/edits remain intact and outside the commits. Earlier entries below are historical checkpoints.

## Multi-room Film native passes/UI verified; real dialogue cut queued (2026-12-09)

- Actual two-scene app Film job7669107fe9 passed all49native frames per scene. Study floor coverage now43.15% with real contact-shadow data; reading42.55%. Correct marks/axes/cameras/lights and frozen house verified. Desktop/phone live Film UI checks passed.
- New isolated dialogue-cut project reuses the reviewed real take, with Director-added title and cut handoff. Original project/media untouched. Fixed detailed3D export canvas preservation;2real FFmpeg export tests passed.
- Normal app export43821a45d6 running; scheduled follow-up will check delivered playback/audio/SRT/EDL, explicit final edit timing and source hashes. No new generation or chat waiting. Full plan still under acceptance audit.

## House approved and registered; actual multi-room Film render queued (2026-12-09)

- Resumed goal after pause. Reverse view reviewed; source-bound final checks passed. Housev003 approved/frozen via appjobbd13f08f0f,23-file tree verifies, and Film/Director location choices now include it.
- Created isolated3Dmulti-room Film verification project through real Director adapters: reading/day and study/study-only-night scenes with their own marks/cameras. Existing projects unchanged.
- Fixed actual study floor-mask omission in transient render semantics and added project CPU background-render selection. Tests116passed,1optional slow skipped. Actual Film job7669107fe9 is now rendering both49native16fps/432×768 plate sets onCPU through normal app queue; no image/video-model generation. Scheduled follow-up will inspect exact job, floor/contact masks, published scenes and UI before further integration work.

## Strong house verification passed; final readiness/reverse-view job queued (2026-12-09)

- Actual source/copy/rebuild schema3 fingerprints match. Both rooms' native passes validate with collision-free actor indices10000..10003 and correct selected proxies/axes; actual blocking previews viewed. Full camera audit checked132combinations. No generated-performance claim.
- Appjob7c960735f0 now checks actual inherited reference projection, complete chair editability and CPU reverse view. It leaves v003 unapproved until that new image is actually reviewed. Scheduled follow-up will inspect exact output, then freeze/register only if all source-bound gates pass. Full Film/Director/cut audit remains.

## Portable topology-order false positive corrected (2026-12-09)

- Fresh verificationbf2e5b5f0a failed because Blender reordered sphere faces/cyclic starts; detailed actual dumps found no other differences and0oriented-topology mismatches after canonicalization. Failed evidence retained; saved set untouched.
- Schema3 canonicalizes face order/start while retaining winding, materials, smoothing and connectivity. Tests114passed,1optional slow skipped. Fresh app verificationfa511996c0 queued for source/copy/rebuild plus actual camera/native-mask checks; scheduled follow-up will inspect it without chat waiting. No approval/full-completion claim.

## V003 mixed lighting reviewed; fresh native/portable proof queued inside app (2026-12-09)

- Completed v003 CPU review:180frames, four correct proxy-head positions, independent three-room light-energy checks, source unchanged. Actual mixed-light stills reviewed: reading stays day while study goes night. Index-collision proof remains separate.
- Added/deployed Verify saved set (CPU) in the review page; actual phone UI queued bf2e5b5f0a. It runs stronger source/copy/rebuild fingerprints, all-camera geometry checks and corrected reading/study native mask passes. Tests111passed,1optional slow skipped. Next scheduled wake will inspect exact job and real outputs, without chat waiting.

## Portable verifier now covers masking and materials (2026-12-09)

- Added schema2 fingerprints for object/pass indices, mark/room/light bindings, camera intrinsics, topology/modifiers, material graph inputs and color management. This prepares a stronger fresh reproduction check; no new passing result is claimed.
- Fresh Blender schema2 scan passed on v003 (179objects,4packedimages, none unpacked); full source/copy/rebuild comparison remains pending. Historical reports/approved artifacts retained. Existing v003 render not polled or restarted; scheduled follow-up must perform fresh schema2 reproduction and actual proxy/index verification after its visual output completes.

## Reviewed housev002; app-queued multi-room v003 build/review (2026-12-09)

- Housev002 actual180frame CPU review passed both doorway transitions, source immutability and visual corrections; retained as draft. New v003 adds four room marks,12cameras and independently selectable room-light states. Room rig restore/private-window behavior implemented; study table/bookcase fit corrected with solver-safe insert optics.
- Tests109passed,1optional slow skipped before deployment; v003 normal appjob29172a84b3 is now building/rendering onCPU with logs/results app-visible. Scheduled monitor will inspect it without chat waiting.
- Found legacy actor/furniture object-index collisions during static inspection; fixed future generator range and runtime in-memory remapping, with22focused checks passing after the change. Fresh actual native-mask verification remains mandatory; do not infer it from current pending v003 preview. All prior/approved sources retained unchanged.

## Room-specific blocking and assigned-axis source fix (2026-12-09)

- Added unique per-mark proxy names for repeated actors, selected-proxy activation shared by native/depth-guide/shadow tools, and scene axes based on assigned marks in stable saved order. Legacy approved sets preserved.
- Tests104passed,1optional slow skipped. Real multi-mark Blender generation and live deployment remain pending; no source being rendered or approved artifact was changed. House CPU job stays with scheduled monitor. Next house draft must add room kits/marks and per-room light selection before full multi-room acceptance.

## Full-scope acceptance audit and remaining multi-room gaps (2026-12-09)

- Added `locations/ACCEPTANCE-AUDIT.md` with inspected evidence, scoped acceptance and concrete remaining work. Fresh approved-room/look tree verification still passes.
- Identified missing useful multi-room actor marks/camera kits, per-mark blocking lookup/assigned-axis handling and selectable per-room light rigs. Three connected meshes alone do not complete app multi-room support.
- Left scheduled house CPU render alone. Next visual review and remaining implementation must preserve its source and all approved versions, using a new draft for changes. Full plan incomplete.

## Extended foreground proofs passed; CPU house preview queued inside app (2026-12-09)

- Moving49native frames and two-proxy5frames pass foreground/rear ordering and exact protected backgrounds; actual sample composites reviewed. Reports `locations/foreground-proof-moving.json` and `foreground-proof-two_actor.json`. These remain blocking-proxy proofs, not likeness/model claims.
- Added/deployed explicit CPU/GPU review choice. Tests99passed,1optional slow skipped. Actual phone browser selected CPU and submitted housev002 through the app as job71d94220da, initial status running; logs/results visible in 3D room renders and Activity. Old GPU-timeout worker retained, no live duplication.
- Next20-minute scheduled check will inspect71d94220da actual180frame walkthrough/day-night/door-crossing evidence, then continue house approval and remaining full-plan audit. No chat waiting/repeated polling.

## Scheduled observation: proofs live, house wait timed out (2026-12-09)

- Checked once: moving proof cbfea9aef8 actually rendering frame17; two-actor92d743cffb queued. Left both intact for next scheduled check.
- House GPU-headroom worker is terminal with its30-minute wait timeout; retained diagnostics, no identical restart. After current queue finishes, next action is an explicit CPU house-preview option through app queue with truthful hardware evidence. Full plan remains incomplete.

## Static foreground proof passed; extended app checks queued (2026-12-09)

- Actual CPU app proof0910558f10 passed:1706foreground overlap pixels restored exactly,1008rear overlap pixels retain actor, exact protected background. Actual composite visually reviewed; all five native passes validate. Proxy-only scope remains explicit.
- Added moving49-frame and two-depth-actor proof modes with per-frame composite checks. Tests98passed,1optional slow skipped; mode wiring deployed and jobs queued through app: [{'mode': 'moving', 'id': 'cbfea9aef8', 'status': 'running'}, {'mode': 'two_actor', 'id': '92d743cffb', 'status': 'queued'}]. Scheduled checks will inspect them; no chat waiting. House worker remains untouched, waiting for GPU space. Full plan unfinished.

## Saved foreground mask correction (2026-12-09)

- Real proof a727e0e1c5 failed foreground restoration:1818pixels computed but empty PNG saved. Fixed Blender image colour-space/pixel assignment order and added metric-depth versus saved-mask validation; it detects all five failed frames. Retained failed outputs.
- App CPU proof `0910558f10` queued with the changed diagnosis. Scheduled follow-up will inspect it; no repeated waiting/polling. House worker unchanged; full plan incomplete.

## Foreground proof manifest correction (2026-12-09)

- App proof ff3f9e376a rendered five frames but failed validation because its live log was included in the immutable manifest. Excluded `.log` files; retained failed evidence.
- Queued a new CPU proof through the app as `a727e0e1c5`. Existing house worker still waits safely for GPU space. Results will be checked on schedule; no repeated chat polling or foreground pass claim.

## Scheduled foreground proof handoff (2026-12-09)

- Added automatic room-versus-blocking depth foreground masks and wired them into native keyframe/video paste-back. Tests98pass,1optional slow skipped; real proof is pending.
- Submitted CPU blocking-proxy proof through the live app queue as `ff3f9e376a`; results/logs are app-visible. Existing house worker left untouched.
- At the user's request, the existing20-minute follow-up now checks these exact jobs and promptly yields while they run/wait. No repeated chat polling. See the current scheduled handoff in `locations/EXECUTION.md` for exact handles and pending validation. Full plan unfinished.

## 3D render results and logs visible in the app (2026-12-09)

- Added and deployed **3D room renders** (`#/location-renders`): room previews/videos, explicit draft/approved status, final dialogue playback, live room activity, log tails and full-log links. Accessible from sidebar and Film → Cast & sets.
- Existing house-v002 worker is visible in Activity with its actual GPU wait; no job duplicated. Future review renders use the normal app queue and save outside immutable sets. Duplicate submissions are disabled/rejected.
- Restarted the idle app on8020 (PID2385767), deploying prior camera/static fixes too; existing house worker unaffected. Live desktop and phone browser checks pass, including video playback, log polling and no overflow/errors (`locations/live-room-review.json`). Tests:94 passed,1 optional slow skipped. Full plan still unfinished; continue existing worker and remaining audit.

## Moving camera framing and locked-shot eligibility (2026-12-09)

- Actual Blender audit found 16 blue-room camera/move combinations losing their subject. Fixed truck/pedestal target tracking and added per-native-frame shifted projection checks to the solver; retained the rejected evidence. Corrected blue-v002, reading-v003 and house-v002 audits pass all 198 combinations / 9,702 native poses against actual Blender projections, mesh sightlines, bounds and axis (`locations/*camera-coverage*.json`). Foreground compositing remains a separate pending check.
- Locked shots now ignore animation on unused library cameras while rejecting animation in scenery/light data/materials/NLA and time-dependent simulation/textures. Verified on the actual house in fresh Blender: existing camera animation accepted, animated light rejected, saved set unchanged (`locations/house-static-hold.json`).
- Focused tests: 88 passed, 1 optional slow skipped. Live Studio service not restarted; source fixes are not claimed deployed. House visual worker `reelwright-location-house-v002-check.service` remains live, waiting for actual GPU headroom; 20-minute follow-up active. Detailed next steps at top of `locations/EXECUTION.md`.

## Corrected multi-room house and portable proof (2026-12-09)

- Reviewed completed house v001 renders: rejected its down-facing final walkthrough camera, blocked study window and incorrect furniture-part rotations. Kept original draft/reports.
- Built house v002 with the shared saved-spec generator and immutable reading-v003 input. Actual packed-source/portable-copy/saved-generator reproduction passes, including all 180 evaluated 30fps walkthrough camera poses and room-light presets (`locations/house-reproducibility.json`). Draft remains unapproved.
- Existing `reelwright-location-house-v002-check.service` (invocation `6e4cb3a3ad3b4b5b9f8ea9c9815858f8`) completed reproduction and is waiting for free GPU headroom to render native walkthrough/day-night validation. Inspect exact handle before action; do not duplicate. The GPU helper now safely waits for non-ComfyUI VRAM occupancy within its existing deadline. Detailed failed-attempt diagnoses, logs and remaining requirements are in the current checkpoint at the top of `locations/EXECUTION.md`.
- Targeted tests: 75 passed, 1 optional slow test skipped. Approved rooms/look remain hash-verified unchanged. No new image/video inference. Full goal and 20-minute follow-up active, full plan unfinished.
- Earlier implementation checkpoint committed/pushed as `ce842fb` on `codex/3d-locations-checkpoint`; this continuation is not committed yet. Unrelated edits preserved.

## Resumed by the user (2026-12-09) — reading room v003 approved

- Development resumed at the user's explicit request ("Start and continue where it paused"). This entry and the resume checkpoint in [EXECUTION.md](locations/EXECUTION.md) supersede the earlier pause and all older "running"/"not deployed"/"continuation active" entries below. App on 8020 remains running (`reelwright.service` PID 1766941, working dir `/home/hakon/RealAI/Reelwright`).
- On resume, inspected actual units/queue first: all `reelwright-location-*` workers terminal, ComfyUI queue empty, app jobs done — no live job was duplicated or restarted.
- **Reading room v003 APPROVED/FROZEN** (137 hashed files; `versions.verify` passes). Portable reproduction passed: source, .blend-only copy and saved-generator rebuild share scene fingerprint `2443d7f5…` (97 objects, 4 packed images, none unpacked) — `reading-reproducibility.json`. Direct visual review of day/night, chair-moved, rear-door-open and the reverse walkthrough end passed — `reading-visual-review.json`. Reference fit mean 3.639 px (0.21% of diagonal), held-out 3.550 px. Evidence: `reading-v003-approval-evidence.json`, v003 `approval.json`. Blue set v002 + camera look remain frozen and untouched.
- Core 3D UI/backend remains live and verified; the final locked-dialogue demo still passes all 75 native frames (identity/sole contacts/protected background/objective audio). Evidence: `app-wide-final.json`, `live-integration-smoke.json`.
- Latest targeted tests before resume: 72 pass, 1 slow skipped; earlier combined actual Blender run 71 pass. No whole-repository green claim. No commits or unrelated change cleanup.

The implementation is in `/home/hakon/RealAI/Reelwright`. Completed work includes Blender/model inventory, local source generation and route evaluation, the frozen blue set and camera look, camera solving/native passes, actor-only compositing and floor shadows, identity/sole/audio proof, live Film/API/Director controls, shared kit/named prop states, and now the approved reading-room v003. The final reviewed dialogue take is selected in the separate **3D wide dialogue integration demo** project; original takes and history remain available.

Reading-room native production plates are now verified in portrait (wide/master, single MCU, OTS) through the production path — `reading-plate-review.json`; source-to-first-plates same day, meeting the Phase 8 one-day target. (The app default aspect is 16:9; the demo style was set to the project's 9:16 for these VERTICAL-fit cameras.) Remaining work is the modular multi-room house (Phase 9), broader camera/foreground-occlusion and app/Director/cut verification, and the full requirement audit. Do not mark the overall plan complete or shrink scope to the approved sets.

The entries below are historical development snapshots.

## Production restyle verified; two-person staging and second location (2026-12-09)

- Actual production restyle rendering passes all49native structural checks (minimum95.83%within4px); sampled motion visually reviewed. Frozen look unchanged. Evidence: `docs/locations/app-restyle-proof.json`.
- Extended identity-assigned eye/sole alignment into production. Actual two-person reused-source check: identities0.589/0.618, independent eye errors2.11/3.83px, sole errors4.53/0.75px, exact protected background. Added detailed3D room size for wide faces and matching native InfiniteTalk canvas, with standard/2D behavior preserved. Current code also checks full-body sole contacts in every video frame. **68 targeted tests pass,1slow opt-in skipped**; earlier real Blender/contact check passed67/67.
- Moving trigger-fix take was rejected; no further blind retry. A real locked two-speaker production integration is running in a separate demo project, using new native camera/contact passes, checked aligned actors and existing Maryam audio. All-frame contact/audio/visual review is pending; live8020 deployment still pending.
- Generated and visually selected the second room locally: cream reading room with green chair, bookcase and two right-side doorways. Immutable source and timing/assumption notes saved. Shared CC0 kit already exists and will be reused. New room geometry/first plates, named prop states, house support and full audit remain required. Exact job IDs and next steps are in `docs/locations/EXECUTION.md`; no user action needed.

## Contact passes, actor alignment and a diagnosed video conditioning fix (2026-12-09)

- Added production single-actor physical mark alignment with explicit planar/anatomical assumptions and independent detector checks. A reused reviewed profile now passes all actual app crop/gaze/identity checks: likeness0.741, eye error2.64px and scale error1.02%. New Qwen attempt correctly failed an unwanted extra person; no masking guard relaxed.
- Added native wide/full stand-in contact-shadow rendering, floor-only16-bit factors, manifest validation and keyframe/video use. Actual tiny Blender run has947shadow pixels and preserves every off-floor pixel. **67 targeted tests pass together**, including actual Blender/Chromium/FFmpeg and new alignment/shadow/diagnostic failure checks. Frozen set152files and look68files verify unchanged.
- First real production control video completed but failed segmentation/visual review: frame19 has ghosting and tiny extra figures. Raw take retained. Found that production loaded a character video LoRA without its required trigger; corrected trigger conditioning and suppression of absent identity names. A separate verification is running using the same passed keyframe, plates and calibration, with no new image/Blender inference. No video quality pass claimed.
- Exact live unit/PID/state/logs and failure evidence are in `docs/locations/EXECUTION.md`. Production look rendering, multi-actor/contact staging,8020 deployment, phases8–9 and full audit remain required. Automatic continuation stays active; no user action needed.

## Strict camera looks and diagnosed integration smoke (2026-12-09)

- Added approved restyle selection to Film/Director and backend enforcement of exact geometry/light/size/native range/camera path. Blender checks the evaluated track before applying the frozen surface look. Real existing approval binds successfully; changed light, move, range or texture hashes are rejected. Frozen set/look untouched; actual new production look render remains pending.
- Initial integration smoke stopped correctly before video: identity.77 and room pass, but the reused thigh-cropped proof failed the requested waist-cropped medium checks. The smoke had overridden the standard medium camera with1.5m framing. Failure retained. A separate diagnosed correction uses standard MS and fresh local Qwen actor generation; its new49-frame plate render is complete and image generation/checking is running. No quality success or blind model retry claimed.
- **63 targeted checks pass with1slow opt-in skipped** after restyle changes, including real mobile browser. Fresh combined real-Blender checks run durably behind active work. Exact units/PIDs/logs and remaining work are in `docs/locations/EXECUTION.md`.8020 deployment, contact/actor integration, phases8–9 and full audit remain required. No user action needed.

## Native 3D video dispatch and continuous cameras (2026-12-09)

- Wired actual audio-aware plate preparation, native Wan FLF/Fun Control and actor-only video paste-back into the production dispatcher before existing face/acting checks. Raw takes/audio/history retained. Fun Control is selectable through provider/manual/Style controls, requires3D depth and first-picture input, and passes actual installed-weight/node preflight. Existing LTX/InfiniteTalk paths preserved.
- No-cut cameras inherit the previous endpoint/lens, then solve and check the new physical move. Explicit ending references must match real camera endpoints. Added exact-prompt Comfy cancellation and immediate prompt/client recovery logs; no global interruption in new3D calls.
- **63 targeted tests pass**, including actual Blender/Chromium/FFmpeg, depth tamper/native/no-RIFE, audio-aware dispatch ordering/raw retention, continuous-camera inheritance and scoped cancellation. Original proof artifacts untouched.8020 deployment is still pending.
- Started durable real integration smoke `reelwright-location-app-video-smoke.service` in a separate demo project. It renders49native frames, checks a reused reviewed actor against actual app checks, then exercises production Fun Control/compositing. At last check it was rendering plates; no inference/quality success claimed. Exact PID/log/state and next steps are in `docs/locations/EXECUTION.md`. Contact/restyle/live verification, phases8–9 and full audit remain required. Automatic continuation stays active.

## Phase 7 integration in progress (2026-12-09)

- Added approved location/version/light/mark binding, per-beat solved camera plates, cancellable Blender jobs on the existing film queue, validated cache, map/preview, Film controls and matching Director actions. Elements readiness recognizes approved light presets. Existing media/history/locks and unrelated dirty changes preserved.
- 3D keyframes use their own plate and retain segmented actor pixels before existing checks. Native video paste-back helper has moving-camera guides, protected lossless room/occluder pixels and stream-copied audio; dispatch wiring remains pending. Actual FFmpeg test confirms native slots, rejection of timing mismatches and byte-identical AAC payload. Exact-pixel evidence is retained PNGs, not lossy MP4.
- **59 targeted tests pass together**, including actual tiny Blender native passes/map with cast aliases, real Chromium mobile pick/render/camera flow and real FFmpeg. Wider preexisting tests still contain unrelated failures; no full-suite success claimed.
- New Python APIs are not yet deployed to8020. Fun Control production dispatch, audio-aware video range preparation, video paste-back call sites, no-cut continuity, restyle/contact integration and live verification remain before Phase7 completion. Phases8–9/full audit still required. Full goal and automatic continuation remain active; no user action needed.

## Phase 6 external proof passed (2026-12-09)

- The real two-speaker wide completed at 576×1024, 75 native frames/25 fps in 308 s. Both identities pass all frames (minima Hakon 0.449, Maryam 0.399); maximum sole error 5.53 px; all sampled vision checks pass. Protected background pixels remain exact. Measured wide-camera samples retain 9–11 landmarks. Existing Maryam voice assignment was verified in source episode metadata.
- Wide ASR recognizes the line; waveform correlation 0.9969, zero mux lag, no clipping, voice interval 0.20–1.36 s. Actual image/mouth samples reviewed. Preserved the observed model startup transient and repaired a separate final composite by holding the reviewed source during verified 200 ms silence. All 75 frame slots and encoded audio payload are unchanged; no model rerun or temporal resampling. Final transition and speech/rest samples were reviewed. Direct listening/fine phoneme assessment were not performed or claimed.
- Recorded the finite external proof gate in `docs/locations/external-proof-gate.json`, with checks, artifact hashes, visual findings and limitations. It **passes Phase 6 and permits app integration**; it does not complete the full goal. Rewrote the one-page `S020-bakeoff.md` with actual numbers, defaults and final stills. Moving default: clean-room-depth Fun Control + exact plate composite; locked dialogue: InfiniteTalk + cast/contact composite. Failed FLF/stand-in acting remains explicit evidence.
- Phase 7 is now authorized to proceed without questions, followed by reuse and multi-room work. Current production video code uses LTX 2.3, so integration must preserve that existing path and add native-timed options appropriately. No feature-specific production Studio edits yet. **42 location tests pass**, compilation/diff checks pass; full objective and automatic continuation remain active.

## Wide dialogue and contact proof (2026-12-09)

- Stand-in-depth Fun Control finished: SSIM 0.8654, camera errors 0.24–0.54 px with 12 tracks, all 49 identities pass (minimum 0.591), exact composite backgrounds. It nevertheless turns Maryam frontally and fails sampled gaze checks, so the preferred input remains empty-room depth. Existing temporal vision checks pass that arm at all five samples, while missing some obvious FLF acting failures; direct sampled visual review remains necessary.
- Added actual masked LPIPS using isolated LPIPS 0.1.4 and CPU AlexNet, with recorded weight hashes. All three comparison arms were measured at five native poses; every locked composite scores zero. No shared AI/Comfy packages upgraded.
- Generated a real two-person Qwen 2511 full-body frame, segmented both intended actors, aligned eye/sole anchors to 3D marks, and rendered actual stand-in floor shadows. Added inside-only matte refinement and contact-shadow compositing that preserves every pixel outside the actor/contact union. The first 432×768 wide had 31–32 px face widths below the existing detector cutoff. Increased native plate/model resolution to 576×1024 rather than lowering identity thresholds, reusing the same actual source generation.
- Native locked wide now has 75 validated frames at 25 fps, rendered as an explicitly guarded static-pose hold, with no moving frames resampled. Independent identity scores are Hakon 0.592/Maryam 0.643; eye errors 1.72/2.40 px, sole errors 4.53/0.75 px. Actual image and floor contacts visually reviewed, all existing vision checks pass, and shadow factors are confined to the floor. A source/target canvas-size bug was corrected during CPU retargeting; the model and completed 3D renders were not repeated.
- `reelwright-location-wide-dialogue.service` is running native two-speaker InfiniteTalk with Maryam's existing recorded question and a silent Hakon track, using separate cast masks. It will check native timing, all-frame identity/sole contacts, exact background pixels and sampled vision. A separate durable audio worker waits on that exact job, then performs ASR/mux checks. No audiovisual success claimed before results exist.
- **42 offline tests pass**, including 8/16-bit shadow/occluder preservation and rejection of floating or merged sole measurements. Compilation and diff checks pass. App integration remains gated pending actual wide-video evidence and review; full objective and 20-minute continuation stay active.

## Measured camera proof, full restyle and actual multi-view route (2026-12-09)

- Qwen 2511 repairs now provide usable profile actors. Explicit planar retargeting aligns independently detected eyes within 0.70/3.85 px of projected marks and keeps face scale within about 3%. Existing likeness/gaze/wardrobe checks pass. A full native Wan proof and separate GrabCut matte repair completed; all 49 identities pass (minimum 0.478), all outside-mask lossless pixels exact. This is a 2D actor approximation with stated anatomical assumptions.
- Completed a new fair FLF/Fun Control comparison with the same cleaned keyframes, seed, prompt, LoRA and native timing. FLF: raw SSIM 0.8683, camera errors 0.17–7.52 px, 9–11 tracks, minimum identity 0.537. Fun Control: SSIM 0.8268, errors 0.40–1.29 px, 11–12 tracks, minimum identity 0.635. Both composite backgrounds exact on all frames. Sampled visual review rejects FLF's invented raised arm/phone-like object and camera gaze; control preserves the intended listening profile. Existing identity checks alone miss that failure. The required stand-in-depth control variant is running in `reelwright-location-standin-control.service`; it will process its own metrics automatically.
- Restyle now has a complete 49-frame/16 fps surface-projected preview. All structural checks pass, minimum 95.86% within four pixels. Reviewed five actual moving-camera samples; approved/froze the camera-specific look, 68 files hashed. Frozen set and look both verify unchanged. This artifact approval is separate from the still-closed app gate.
- Generated the plan's actual empty-room walkthrough alternative from the same source (95.31 s). Isolated COLMAP CPU SfM registered 13 views, 1,279 points at 0.76 px error; CUDA dense reconstruction fused 50,747 points. Fusion resumed after an output-format argument repair without rerunning GPU depth. Default Poisson trimming emitted an empty mesh; a separate lower-trim diagnostic produced 170,739 vertices/340,064 faces. Actual identical-camera renders show 89.9%/39.0%/0% coverage and severe smearing/holes; reject this complete-room route. `route-scorecard.md/json` records the assembled winner, actual alternatives, exclusions and timing limits. No real photo walk or prohibited model run claimed.
- **38 offline tests pass**, compilation and diff checks pass. No commits or feature-specific production Studio changes. Latest execution checkpoint records exact jobs, evidence and remaining wide dialogue/contact proof, gated app integration, reuse and multi-room work. Full objective remains active; 20-minute continuation remains enabled.

## 3D locations: restyle and physical actor controls (2026-12-09)

- Shifted-camera native video proof finished: raw Wan background SSIM .88933, locked composite1.0, but only three usable camera tracks. Visual review confirms Qwen's actor placement/scale differs from 3D marks, so proof remains inconclusive and app integration stays gated.
- Installed official pinned/SHA-verified Apache2 ZImage Union2.1 lite control weights, using existing native nodes. Full-photo restyle moved window/additional furniture and was rejected. Material-swatches variant retains 98.8% of measured structural boundaries within4px. Actual five-pose depth-tested surface-projection render completed and was reviewed; frozen source unchanged. Candidate remains unapproved pending full motion review; sampled poses are not a native video.
- Added Comfy-cache-aware Blender worker coordination after diagnosing a cached-model GPU OOM. Actual endpoint stand-in depth renders now succeed. Started durable `reelwright-location-controlled-actor.service` to test physical depth/edge staging with existing image identity LoRA and Qwen face correction. Initial image has improved placement but wrong gaze/orange fragments; no quality acceptance or video submission claimed. Outputs and exact continuation instructions in `docs/locations/EXECUTION.md`.
- **35 offline tests pass**, compilation and diff checks pass; new structural test rejects displaced architecture and covers non-one frame starts. Frozen v002 verifies unchanged. Existing unrelated production changes preserved; no commits or feature-specific production integration edits. Background continuation remains active every20minutes; full plan remains unfinished.

Last updated 2026-12-06. These notes record what was built recently, which branch holds it, and what is still open, so
the work can be picked up again from git alone.

## What is live

Everything below was merged into `main` on 2026-12-01 (PR "Merge recent studio work into main", from
`claude/project-thread-1u00i7`, which fast-forwards over the whole stack and adds the Takes-editor change). The
studio on port 8020 (`reelwright.service`) runs from the working tree of `~/RealAI/Reelwright`; its files match
`main` as of that merge. That checkout is still on the old branch `claude/project-thread-h4dnzr` with the same
changes uncommitted, so switch it to `main` (after checking `git diff main` is empty) rather than committing there.

## How the branches were stacked (all in main now)

```
origin/main before (304547a, PR #7)
└─ 741e366, b28110f, 776d3c8      local commits on claude/project-thread-h4dnzr
   └─ claude/project-thread-4wyl4d   motion, Wan Animate, cut splitting, expressions
      └─ claude/project-thread-7izfij  Director frame prompts, Light field
         ├─ claude/project-thread-rfpwm7  frame Prompt viewer (cherry-picked into gju8t7)
         └─ claude/project-thread-1u00i7  Assistant video-to-plan, these notes
            └─ claude/project-thread-gju8t7  dialogue voicing, two-speaker lip-sync
               └─ c4ad788  Takes editor stays folded until Takes is approved
```

## Work by branch

### On local h4dnzr (inside 4wyl4d)
- 741e366: the Director gets a side panel of proposals you can read before applying them.
- b28110f: local takes measure face drift and cuts the model made itself, and re-roll drifted takes for free.
- 776d3c8: local Wan chains several clips when a shot is longer than one clip, and re-rolls any segment that loses the face.

### claude/project-thread-4wyl4d: motion fixes
- 4eebe4d: lip-sync is used only where a visible face speaks or sings. Adds a Wan motion pass and RIFE interpolation.
- e8c8897: Wan chains hand over on the frame with the best face, and the Jobs log keeps its scroll position.
- 8f1906c: long dances and walks are planned as several cuts of about 5 s, and Wan chains are capped at 2 pieces.
- a3ba962: a new Wan 2.2 Animate engine, where a shot's first frame performs the movement from a reference video.
- 1a54967: a motion library of reusable movement clips (`studio/motion_library.py`) for Wan Animate, picked by the planner and the Director.
- b336ede: Wan takes that wash out into a bright haze are flagged and re-rolled.
- 30517c9: facial expressions are forced per character in frames and takes (`studio/expressions.py`). Wan shift changed from 5 to 8, which fixes the walk.

### claude/project-thread-gju8t7: voicing and two-speaker lip-sync
- 66046cd: rfpwm7's frame Prompt viewer, cherry-picked so this branch matches the live checkout.
- a09db96: `jobs._voice_missing_lines` voices unvoiced dialogue before a lip-sync take renders, so the take is not silent
  (tests in `tests/test_lipsync_voicing.py`). Was uncommitted in the live checkout until now.
- Two-speaker lip-sync: with two people in frame, both mouths moved. A shot where one of two visible people speaks ran
  InfiniteTalk in single-speaker mode, and that mode drives every face with the one track. Now every InfiniteTalk shot
  with two or more visible faces runs in `two_speakers` mode (`lipsync_engine.talk_plan`). Each speaker gets their own
  lines with silence in the other's turns. Listeners share one silent stream, so their mouths stay closed. The region masks
  (`lipsync_engine.speaker_masks`) are drawn around the faces YuNet finds in the first frame. Faces are matched to people
  by reference likeness, or by planned position if likeness is unclear. The masks never overlap, are centre-cropped like
  the node's start image, and fall back to vertical strips only when faces are missing. The take log names who is voiced
  and who is silent. With three or more speakers, only the two who talk most get a stream. InfiniteTalk takes are also
  cut to the shot's frame count instead of running to the end of the last 81-frame chunk. Tests are in
  `tests/test_two_speaker_lipsync.py`.
- The ComfyUI node relies on the local patch in `/mnt/ai/ComfyUI/comfy_extras/nodes_wan.py` (`multi_audio_type = "para"`,
  so the two streams stay time-aligned). Upstream uses "add", which plays speaker 2's stream after speaker 1's. Re-apply
  the patch after a ComfyUI update.

### claude/project-thread-7izfij: Director frame prompts
- 0cd580c: Director frames draw only the shot's cast, with no spoken captions. Close-ups stay close. Each scene gets its own light through the new shot field `light` (`planner.scene_light`). Prompt helpers are `prompts.still_action`, `only_cast_rule` and `CLOSE_CROP`.
- 10723e5: frames of a shot where something changes state draw only the opening pose.

### claude/project-thread-rfpwm7: frame Prompt viewer
- 3f92571: each frame candidate has a Prompt button. It shows the exact model calls that made the image (prompt, negative, model, seed, LoRAs, references), recorded at generation time as `cand.sent`.

### claude/project-thread-1u00i7: Assistant video-to-plan
- OpenAI's chat and Responses APIs take images and audio but not video files. So `studio/video_brief.py` finds the cuts with
  ffmpeg and samples a keyframe from every shot (more in long shots, up to 24). It transcribes the audio with the local
  Whisper in VoiceStudio (`:3900 /v1/audio/transcriptions`, verbose_json). Then the Assistant's chosen model reads the
  timestamped frames and transcript and returns people, places, look, on-screen overlays and a timed shot list.
- The endpoint is `POST /api/assistant/watch`. The chat gets a `VIDEO BREAKDOWN` block and returns `video_plan`, either `recreate` or `inspire`.
  The build panel lets you pick between them. A recreation is planned in planner `reference_mode` from numbered, timecoded shots.
- Codex runs now receive images (`codex exec --image`) instead of silently dropping them. The Claude Code CLI path
  cannot take images, so it falls back to the local vision model.
- Tested with a real 29 s dialogue clip. The project "Beyond the Door" came out with 5 shots, the same lines and 29.0 s.

### claude/project-thread-go2qhs: ComfyUI export (2026-12-01)
- Takes tab → "ComfyUI export…" downloads a zip (`GET /api/s/{sid}/e/{eid}/comfy_export?all=0|1&shots=a,b`) with,
  per frame/take: `stepNN_api.json` (API graph), `stepNN_workflow.json` (UI graph made by ComfyUI's own front end in
  headless Chromium, seeds set to fixed), `result.*` (the studio's file), plus `comfyui/input/rw_<hash>.*` (every input,
  renamed by content), `manifest.json` (status, inputs, models, seeds, steps outside ComfyUI, environment) and a README.
  Code: `studio/comfy_export.py`.
- `studio/provenance.py`: from now on every `Comfy.upload` keeps a copy of the bytes (`studio_data/comfy_provenance/blobs`),
  every `Comfy.run` saves the graph as sent (`runs/<prompt_id>.json`) and every download is indexed by sha256
  (`outputs.jsonl`). Takes store `comfy_runs` (prompt ids). This makes new renders exportable with exact inputs, even
  though the studio reuses upload names such as `studio_<ep>_<shot>_first.png`.
- Older renders: the graph comes from the PNG/MP4 metadata ComfyUI writes, or ComfyUI's `/history` matched by seed and
  shot (InfiniteTalk takes lose the metadata when the studio muxes the dialogue in). Inputs then come from ComfyUI's input
  folder and count as exact only if their hash matches a frame, reference photo, upload or voiced line.
- Not reproducible in ComfyUI: hosted engines (OpenArt, Higgsfield, MiniMax API), uploads, chain frames cut with ffmpeg.
  Outside ComfyUI but listed per item: voice track mixing/16 kHz/per-speaker split and masks (inputs are included), the
  dialogue mux after InfiniteTalk, Wan chaining (segments, likeness re-rolls, ffmpeg join), trims.
- The local ComfyUI core patch (`nodes_wan.py`, `multi_audio_type = "para"`) is included as `environment/comfyui_core.patch`.
- `tools/verify_comfy_export.py export.zip [folders]` re-queues exported items and compares pixels with `result.*`.
- Validated 2026-12-01 on Five More Minutes (old renders, graphs from file metadata): Z-Image frames c001/c004, the Qwen
  2511 reference frame c017 and the Wan take S01_SH01_t003 re-ran bit-identical (max pixel diff 0, 65/65 equal frames).
  24 items: 19 exact, 4 best_effort (pre-logging InfiniteTalk takes whose voice16k upload name is reused), 1 chain frame.
- Run logging and the menu go live only after `systemctl --user restart reelwright` (not done: needs Hakon's OK).

### claude/project-thread-k9exff: Director on phones (2026-12-02)
Audited the Director at 390px and 1440px (movie Director page and the series side panel) and fixed what made it
hard to use on a phone. Frontend only (`studio/static/episode.js`, `studio.css`; cache keys bumped in
`index.html` and `sw.js`).
- The header and progress strip took about 280px of an 844px screen on the movie page, leaving 416px for the chat.
  On phones the header is now one row (title, Clear, Production tools) and its description hides once there are
  messages; the progress strip stacks activity and counts beside the Autopilot toggle, and the autopilot note (which
  the header repeated) shows only on wider screens. The chat now gets about 580px.
- The movie page's 10vw side gutters also applied on phones (39px each side); phones now use 12px.
- On wide screens the movie page's header, progress strip and composer line up with the 900px chat column.
- A "Latest" button appears when you scroll up a long thread; the thread stays pinned to the newest message while
  fonts and review media load.
- The sheet lifts above the on-screen keyboard (visualViewport) so the composer is not covered on iOS or Android.
- Touch targets: Clear, Production tools, Autopilot, More, the "Now" summary and Send are at least 40px on phones;
  choice buttons are 48px; Send matches the 44px textarea on desktop.
- The progress bar turns green at 100%.
Not changed: the Director's behaviour, API calls and message rendering.

### main: realistic look for trained actors (2026-12-05)
In "Musics video" / Test, Maryam's Z-Image LoRA came out as a cartoon. Cause: the project had the app's default style
("stylised 3D animated film", with "photorealistic" in the negative), and the location description repeated it, so
every Z-Image prompt asked for animation twice. Z-Image runs at cfg 1 and ignores the negative.
- Musics video: style set to a photoreal live-action look (negative now lists cartoon/3D/CGI/anime), the concert venue
  description cleaned (backups `*.bak_anim_1718`). New S01_SH01 candidates c007/c008 are photoreal and look like her.
- New projects now default to a photoreal live-action look (`store.DEFAULT_STYLE`); a brief or the Director still
  sets animation when asked.
- Director: new `edit_style` action (target `project`, field look, grade or negative); it sees the negative too and
  knows an animated look turns a trained actor into a cartoon. Labelled "Project style" in the proposal card.
- Needs `systemctl --user restart reelwright` for the Python parts (not done: needs Hakon's OK).

### main: remove generated images for characters and locations (2026-12-05)
- Character page, Character sheet: "Select sheet images…" then tick pictures (tapping a picture ticks it) or All,
  then Delete selected. `POST /api/s/{sid}/characters/{cid}/sheet/remove {files | all: true}`.
- Location page, Candidates: the same for plate candidates. `POST /api/s/{sid}/locations/{lid}/candidates/remove`.
- Images in use stay listed and the toast says how many: references and outfit references; approved plates. For a
  locked character also the views in its current brief look; a locked character with no references keeps its whole
  sheet (frames take the face from it). Refused while that character's sheet or that location's plates render.
- Files stay on disk (new renders number files by what is on disk, so moving them would reuse names).
- `bulkSelect` takes an anchor for its bar and counts only its own boxes, so one page can have several bars (References
  and Character sheet). Tests: `tests/test_generated_images_remove.py`; checked in a browser on a scratch copy.
- Needs the same `reelwright` restart as above for the two endpoints; the page controls are live already.

## Film tab consolidation (2026-12-06)
Plan: `docs/FILM-TAB-PLAN.md`.
- Phase 0 complete: annotated tag `pre-film-consolidation` at `cd804bf`; `studio_data` backed up to
  `/home/hakon/RealAI/backups/studio_data-pre-film-consolidation-20261206` (58G, 48,103 files). An rsync dry run
  found no differences.
- Phase 1 complete: Film now has Story, Cast & sets, Beats, Storyboard, Video and Cut sections, all reading the
  episode's `film` data. Current beat picture editing is in Beats; storyboard and video/cut views have their own
  sections. Old episode tabs remain during this add-first phase.
- Browser check on The Tap: all six sections rendered at 1440px and 390px, with no browser errors or horizontal
  overflow. `.venv/bin/python -m pytest tests/ -q`: 670 passed, 3 skipped.
- Phase 2 complete: Beats shows current and earlier pictures, accepts an uploaded picture (left unapproved until
  explicitly approved), can reuse a picture from another beat or cast/library reference, choose the per-beat video
  engine, and inspect the saved pose map. Video is gated until pictures pass checks or are explicitly approved.
  Matching Director actions: `pick_picture`, `use_picture`, `approve_picture`, and `set_beat_engine`; the Director
  context includes available cast/library photo paths. Vivix runs ask for credit approval first.
- Per-beat engine routing includes the engine in clip freshness checks and preserves older clips whose saved key only
  contains the two picture paths. No generation was launched and no credits were spent.
- Phase 2 checks: 35 targeted Director/beat-film tests passed; full suite had 673 passed and 3 skipped plus one
  existing WebKit mobile timeline timeout. The prescribed isolated rerun passed. The Tap browser check passed at
  1440px and 390px with no page errors or overflow. `reelwright` was restarted after confirming no jobs were active.
- Next: Phase 3, clip history, choose/remake/trim clips and build a stills animatic. Continue to ask before any paid
  run; update this log after each phase.

- Phase 3 complete: the Video section keeps every rendered clip in `beat.clip.history`, with unique output filenames,
  the active clip selected by `beat.clip.selected`, and its engine/check status visible. Each beat can select an older
  clip, remake its video (with the existing Vivix credit confirmation), and set or clear a manual trim. The cut's
  segment builder follows the selected clip and manual trim, falling back to the automatic drift trim when the manual
  trim is cleared. Matching Director actions: `pick_clip`, `trim_clip`, and `remake_beat_video`.
- Storyboard now also makes and plays a stills animatic in MP4: approved beat pictures are held for their beat
  durations, with existing dialogue voice files and existing music mixed in when available. It uses ffmpeg only and
  does not trigger voice, music, video, or paid generation. Director action: `make_animatic`.
- Phase 3 checks: 39 targeted beat-film/Director tests passed, including historical clip selection, trim values
  affecting cut segments, stills animatic playback file output, and refusal to animate an unapproved picture. Full
  suite: 677 passed, 3 skipped, with the known flaky WebKit mobile timeline `readyState` timeout; its isolated rerun
  passed. `node --check studio/static/film.js` and Python compile checks passed. After confirming no active jobs,
  `reelwright` was restarted; Video and Storyboard rendered at 1440px and 390px with no errors or overflow. Made
  The Tap's stills animatic at `series/bench_walk/episodes/the_tap/film/out/animatic_79443.mp4` (10s, no paid or
  generative calls) and verified browser playback at both widths (`readyState=4`, duration 10s).
- Phase 4 complete: the Cut section now uses a Film-specific editor adapter in `static/timeline.js`, backed by
  `film.cut`. It persists beat clip order, source in/out points, gaps, dialogue timing, music selection/mood/volume/
  ducking, and titles. Saving a changed cut keeps the previous render marked as an earlier revision. The editor can
  upload a soundtrack, generate a local ACE-Step score on request, and render through the existing timeline FFmpeg
  pipeline. Exports include MP4, SRT, and EDL; titles use the existing Pillow renderer, and dialogue timing feeds both
  SRT and voice placement. Director actions now cover `edit_cut`, `place_line`, `set_music`, `set_music_volume`,
  `add_title`, `make_music`, and `cut_film`.
- Phase 4 checks: full suite 682 passed, 3 skipped. Focused cut/Director suite 16 passed after the final output-size
  adjustment; JS syntax and Python compile checks passed. The Tap's six existing clips rendered to a 14.54s cut with
  its existing score, no model or paid calls. Browser playback reached `readyState=4`; MP4/SRT/EDL download links
  loaded at 1440px and 390px with no errors or overflow. `reelwright` was restarted after an idle-job check.
- Phase 5 complete: Cast & sets now edits set pictures (history selection, redraw, upload), scene positions, wardrobe,
  costume pictures (history selection, redress, upload), library actors, and character identity locks. The Director has
  corresponding actions for set/costume selection, casting, locks, scene edits, redraw, and redress. Plate redraws and
  costume regeneration preserve earlier candidates for recovery. Uploads use the existing 30 MB / 40 MP image limits.
- Phase 5 checks: focused beat-film/Director tests 41 passed; Python compile and `node --check` passed. Browser
  inventory was empty in this session, so a visible live-browser check was unavailable; the service's `/api/jobs`
  showed no active jobs before restart. Restarting service and proceeding to Phase 6.
- Phase 6 complete: every Film-tab interactive control in `film.js` must declare a Director action (or explicitly
  mark itself as UI-only), and the parity test checks action names against `film_director.ACTIONS`. Added Director
  actions for global picture/video runs and the full-control toggle. Existing full-control integration coverage
  confirms one Director message can edit a beat, start its redraw, and respect autopilot off/on.
- Phase 6 checks: Film Director suite 15 passed, including parity; JS syntax and Python compile checks passed. The
  Take editor remains in the existing episode view and its files/routes were not changed. Browser inventory remains
  unavailable in this session.
- Phase 7 complete: added an on-request converter and read-only legacy preview with a Convert to Film action. Each
  conversion creates `episode.json.bak_film_<HHMM>` before writing, retains the complete old episode under `legacy`
  (and keeps the original shot data live for rollback), then maps each shot to a beat with the selected picture,
  selected take, dialogue, framing, duration and cast. Existing selected take durations are measured from their media
  files so short/partial legacy takes do not overrun the new timeline.
- Converted and re-cut two existing episodes: Pink Kitchen (4 beats, 23.17 s) and The Silent Standoff (14 beats, 13
  saved takes, 20.79 s). Both have timestamped pre-conversion backups and preserved legacy data. The first
  Silent Standoff render exposed stale duration metadata on two partial takes; the converter now probes actual media
  duration, the episode received a second recovery backup, and the re-cut passed the exact frame-count check.
- Phase 7 checks: converter/API/backup tests and Director suite 16 passed; Python and JS syntax checks passed; both
  exported MP4s exist and probe as playable video with audio. Browser inventory remains unavailable. The Take editor
  continues to read the preserved original `shots` data. The explicit Takes route remains editable for legacy
  episodes to preserve the user's existing Take editor; other unconverted legacy views land on the read-only
  conversion screen. The existing Take timeline browser regression passed. Next: Phase 8, remove legacy navigation and only dead code,
  keeping the Take editor and its routes working.
- Phase 8 started: retired Story, Shot list, Multi-shot video, Animatic and old Cut from episode navigation, removed
  the Elements panel, and redirected the old movie-director page to Film. Film and the original Takes editor remain
  the only episode navigation entries. The Takes browser regression passed after keeping its route available for
  legacy episodes. Next, audit and remove only endpoints/jobs/modules no longer used by Film or Takes.
- Phase 8 complete: removed the retired Story/Shot list/Frames/Animatic/old Cut views and the Elements panel; removed
  their readiness/animatic/coverage/lip-sync-cut endpoints and jobs, plus the obsolete shot-based `/cut` endpoint/job.
  Kept Take generation/selection, soundtrack upload, timeline storage/rendering and `shots/{id}/take` for the existing
  Takes editor. Movie assembly now opens its Takes timeline. Converted movie episodes use the Film Director; the legacy
  movie autopilot remained scoped to unconverted legacy episodes. Old tab UI tests were removed. The Linux WebKit build
  does not decode the generated H.264 playback fixture, so frame playback remains
  verified in Chromium while WebKit verifies editing/source assignment.
- Phase 8 checks: focused migration, Director, Film cut, route, Take timeline, mobile, and end-to-end tests passed
  (250 passed, 3 skipped after isolating the WebKit decoder limitation); Python compile, JavaScript syntax and
  `git diff --check` passed. Take timeline editing/export and soundtrack upload paths remain covered. The removed `/cut`
  route returns 404; Film Cut uses `/film/cut` and Takes export uses `/timeline/export`.
- Follow-up at Hakon's direction: retired the legacy Takes tab, its shot-based renderer/library UI and the old
  `TakeTimelineEditor`; Film Video and Film Cut remain the supported editing paths. A `/takes` deep link redirects to
  Film. Legacy shot/take records remain attached for conversion and rollback. The navigation browser check passed.
- Phase 9 complete: the LTX-2.3 local scorecard completed on The Tap: 6 beats, 4 first-batch passes, 64 pictures,
  9 restagings, no stuck beats, 10.4 minutes, and an 8.68-second film. A seven-frame spot check showed the walk,
  shoulder tap and hug in order with no visible double exposure. Hakon's 1-5 score is pending. Beats 4-6 use repaired
  full-shot framing because the image references repeatedly rejected the planned medium crops.
- The Vivix attempt stopped before paid video generation. No OpenArt MCP render or paid video call ran; no credits were
  spent. The existing Vivix outcomes and the local LTX result are recorded in `docs/BENCH.md`. Hakon directed that no
  new image or video generation is needed. Subjective 1–5 ratings are optional and do not block Phase 9.
- Regression after retiring the legacy Takes editor: `.venv/bin/python -m pytest tests/ -q` passed, 651 passed and
  3 skipped in 55.65 seconds. JavaScript syntax checks and `git diff --check` passed.

## main: Beat film, the Film tab (2026-12-05/06)
Local-first replacement for per-shot generation; the per-shot stages stay as the numbered tabs. Code:
`studio/beatfilm.py` (pipeline), `studio/film_director.py` (Director control), `studio/static/film.js` (Film tab).
- Plan: the planner (Codex) writes scenes of BEATS (photographable moments) in English: empty-set description,
  blocking, per-person facts (looks_at, facing camera/away/left/right, feeling, where), soft prop checks, motion,
  duration (turns 2 s, reactions hold 1.5-3 s).
- Pictures: Agnes Image Flash (free) by default, chosen per project on Style & props ("Film tab pictures"), local
  Z-Image/Qwen 2511 as fallback. Each cast member is dressed once per scene in a checked costume picture (kept when
  beats are re-planned). Each beat is an edit of the previous picture, or of the empty set (start_from "set").
- Checks (Codex, all candidates of a beat in one call; local qwen3.6 fallback): fixed questions from the facts
  (eyes on whom, depth-aware "can actually see", facing, feeling, place), costume per person, face likeness (SFace
  >= 0.3), people count, nobody looking into the lens, no text; planner prop checks and "looks like a photo" only
  rank. Measured: Codex 12/12 on a hand-labelled gaze set, local whole-frame 10/12, local face crop 11/12.
- A failing batch (4 pictures) stops drawing: the Director restages the beat (sees the picture, rewrites
  frame_prompt/facts, may start from the set); after 2 restagings the job STOPS at that beat ("stopped here: needs
  you"). Only passed or hand-picked pictures count, so Make film resumes there.
- Video: Wan 2.2 first-last-frame between approved pictures, holds trimmed where frames stop passing; cut with an
  ACE-Step score and voiced lines (no lip-sync yet).
- Director: full control of the film (switch in the Film tab, default on): edit/add/delete/move beats, pick
  pictures, edit scenes/wardrobe/positions, redraw set, redress, cut, make, plan_film (keeps costumes), stop;
  applied at once with jobs started itself; it is shown the beat pictures (stuck/failing first). It always writes
  English. Edits are refused while a film job runs (the job saves its own copy).
- While a film job runs, Director changes are held ("waiting"), the job is stopped, and when it has stopped the
  changes are applied, the Director's own jobs start, and otherwise production resumes (Make film, or planning).
  Jobs gained an on_finish hook (studio/jobs.py) for this.
- Scorecard: `python -m studio.bench start|report <label>` makes three fixed films (bench_entrance, bench_dialogue,
  bench_walk) and appends to docs/BENCH.md. Baseline 2026-12-06: all three stopped early (staging and over-strict
  mild-feeling checks). Then: mild feelings only rank, side/three-quarter both count as facing left/right, no face
  checks for someone seen from behind, and pose maps (studio/staging.py) go with every beat as the last reference.
- Storyboard: a comic-book page of all beat pictures (film["storyboard"]) after every picture pass.
- Video engines (Style & props "Film tab video"): LTX-2.3 (studio/film_video.py: lip-sync from on-screen lines,
  end-picture guide, square render for portrait; built, tested on two clips, not yet scored), Wan 2.2, and Vivix W1
  on OpenArt (25 credits per 5 s clip, fitted to the beat, 400-credit budget per job). Video prompts say who looks at
  whom and that everyone keeps moving; clips must keep the actors' faces and be one clean shot (one retry).
- Scorecard is one film, The Tap (bench_walk). Hakon's earlier scores: Vivix 4, then 3 (froze, faces); the rerun with
  motion and face fixes walked properly but had a Vivix double exposure. Clean-shot and framing checks are now run on
  LTX locally; the Vivix run is pending explicit credit approval. The Envelope scored 5 with Vivix.
- Test project: beat_film_test / pink_kitchen (beats cleared 2026-12-06, costumes kept; backup episode.json.bak_beats_*).
- docs/SCENE-STUDIO-PLAN.md (cloud scene models) was superseded: Hakon chose local models (2026-12-05).

## Open issues
- S02_SH03 (Five More Minutes) still draws a double figure. S02_SH01 (the wake-up shot) also drew a second man; re-plan S02
  with the Director.
- The walk-away clip was removed from the motion library and has no replacement yet.
- The OpenArt path does not send the character's voice or negative prompts yet. The Prompt viewer shows
  "(OpenArt takes no negative prompt)".
- The WebKit browser tests (timeline/mobile) are not passing or have not been run. Check before merging.
- The Claude Code CLI login on this PC had expired (2026-12-01). The `claude_code` AI connection fails until
  `claude auth login` is run again.
- Video-to-plan: characters drafted from a video are new characters. Attach photos in the chat to tie them to saved
  likenesses such as Hakon or Maryam.

## Assistant → Film handoff (2026-12-06)
- Kept the AI Assistant as the new-project entry point for an idea or an uploaded source video, with its chat,
  breakdown, photo-role matching and soundtrack upload.
- Assistant-created projects now draft the shared bible and Film beat plan directly, save soundtrack references into
  Film Cut, and open the Film Story section when planning finishes. The created Film starts with Director control on.
- Removed the old Assistant route into the legacy shot plan/Director. Project creation now stops after text planning;
  it does not render frames, character sheets, images or video. Image/video choices remain in the Film production
  sections.
- Checks: Assistant/video brief/attachment tests passed (21 passed); full suite passed (651 passed, 3 skipped).
  `node --check studio/static/studio.js` and `git diff --check` passed. No image/video generation was run.

## UI/UX review (2026-12-06)
- Reviewed Projects → project → Film Story → Beats/Storyboard, plus the Assistant new-project flow on desktop; checked
  Projects and Film Story at a 390px mobile viewport.
- Replaced the misleading legacy shot/runtime/stage summary with Film beat, approved-picture and clip counts. Removed
  the redundant one-step Film stage bar; Film sections stay available in a bottom bar on phones.
- Episode navigation now shows beat counts for Film episodes. The Projects setup warning uses plain language, links
  to AI models, and keeps file/model identifiers in a disclosure.
- Reduced empty chat space in the Assistant and removed a duplicated planning-only note. Corrected the Film Story
  copy that implied every selected model runs locally.
- Focused checks: 60 passed across Studio features, Assistant and mobile tests. JS syntax, Python compilation and
  whitespace checks passed. Restarted `reelwright.service` with no active jobs to verify the updated Film API.
  No image/video generation or OpenArt calls were made.

## Cast & sets mobile layout (2026-12-06)
- Set and costume pictures now scale up on phone screens while preserving their full aspect ratio. Set details stack below
  the selected picture, and cast members use single-column cards to avoid narrow, cramped controls.
- Reproduced the cramped 120px set thumbnail at a 390px viewport and refreshed the mobile stylesheet cache version.
  No media generation was run.

## Director chat waiting state (2026-12-06)
- While the Director is preparing a reply, chat now shows an animated indeterminate progress bar and an elapsed timer.
  The label changes to “Still working” after 15 seconds. This does not imply partial or backend-reported progress.
- Updated the stylesheet and Director script cache versions. `node --check studio/static/episode.js` and `git diff --check` passed.
  No image/video generation or credit use occurred.

## Mobile pose map (2026-12-06)
- Pose maps now stay within 48% of the phone viewport height while preserving the full image. Tapping opens the full-size
  map in the image viewer. Updated Film script and stylesheet cache versions; no media generation was run.

## Beat pose controls (2026-12-07)
- Beat editing now has per-character body-pose presets: standing, chair/bed/floor sitting, reclining, three lying poses,
  kneeling, crouching, squatting, bending, leaning, walking, running, reaching, arms raised and arms crossed. “Use beat
  text” infers common poses from the beat description.
- Pose selection is saved in beat facts, drawn into the OpenPose reference map and named in the image-generation prompt.
  Verified Python compilation, Film JavaScript syntax, app startup, and delivery of the updated assets. Restarted the user
  service with no queued/running jobs. No image/video generation or credit use occurred.

## Director wait and per-beat image model (2026-12-07)
- Director chat now adds its pending message and timer immediately, before the chat-history or Director request can wait.
- Each beat's image-model picker now lists connected API, OpenArt CLI, and OpenArt MCP image models from the AI registry,
  plus the project default and local editor. Unavailable saved choices remain visible until changed.
- A beat redraw routes to the selected image provider; connected API models can return multiple candidates. OpenArt CLI/MCP
  redraws quote one image and require approval before submitting; their single attempt cannot auto-retry. The Director still
  uses the project chat model. Image/video generation and credit use were not performed.
- Python compilation, app import, Film/Studio JavaScript syntax, and whitespace checks passed. Restarted the user service
  with no queued or running jobs.

## Film credit approvals (2026-12-07)
- OpenArt beat redraws now quote the selected model and reference mode, show the exact credit total and balance, and queue
  only after explicit approval. Fixed the quote path's missing reference-media helpers that prevented redraws from starting.
- Vivix Film clip jobs (including Director/API requests) now require a short-lived, one-use quote approval. The dialog shows
  the current per-clip rate and maximum retry-inclusive total; pricing is rechecked before queueing. Paid OpenArt preferences
  cannot be run through batch/Director jobs without the individual quote path. API models without a pre-generation price quote
  are blocked to prevent an unseen provider charge; Agnes trial images and local generation remain available.
- No images or videos were generated and no credits were used. Python compilation, JavaScript syntax, route registration, and
  whitespace checks passed; the service restarted successfully with no active jobs.

## Film button render race (2026-12-07)
- Reproduced the reported no-op in the browser: Film rendered its controls without attaching any click handlers. Concurrent
  async Film tab renders could leave a stale render as the visible page. A render sequence and mounted-tab guard prevent
  stale renders from replacing the current tab; beat Save and Save-and-redraw now also use a persistent capture-phase action
  so a missing per-render handler cannot make those buttons inert. Redraw still follows the existing quote and explicit
  approval flow for credit models.
- No image/video job was started. Verified Film JavaScript syntax and whitespace; bumped Film and service-worker cache versions.
- Reloaded the cache-busted page and clicked Save on the open beat; the app displayed “Saved” and remained on the Film page.
  No redraw was clicked and the jobs endpoint showed no queued/running jobs.

## Model-specific Film redraw crash (2026-12-07)
- Compared the working Takes image path (`job_frames_once` → `job_frames`) with Film. Film's worker had omitted both
  `source` and `openart_approval` from its accepted arguments even though `_film_start` passes them. It now accepts and
  retains both, matching that established worker contract; Python compilation and whitespace checks pass.
- Restarted while idle, then generated one local, zero-credit test batch for SC1_B1. The worker reached Qwen and created four
  candidates, but all failed the waist-up framing check; the inspected candidate does correctly show Maryam seated on the bed.
  No OpenArt or other credit-based provider was called and no credits were used. No retry was run.

## Illustrated pose picker and uploads

- Each character's pose list shows small previews drawn from the staging skeletons.
- An uploaded pose reference overrides the presets for that beat on its next redraw. Removing the upload restores
  the saved presets. Upload and removal leave the existing keyframe in place.
- Verified all 19 preview endpoints and exercised image validation, upload, staging lookup, and removal on temporary
  project data. No media generation or credit use was required.

## Mobile Film editing

- Moved Edit beat above the media and grouped timing, blocking, checks, and media management into disclosures.
  Phone layouts use larger controls, a two-column pose picker, and a save bar above the six Film navigation links.
- Checked the running app at a 390 px browser viewport. All Film links fit, the expanded beat had 19 pose choices,
  and its save bar sat above the navigation without horizontal page overflow. No generation was started.

## Director soundtrack timing

- The Director uses the episode's existing soundtrack when asked about lyrics or word timing. VoiceStudio provides
  word timestamps from the full mix and short isolated-vocal windows. The chat gets the timed text and the matches
  supported by both passes. Analysis is cached by source file.
- Verified with From Dream to Dance's existing soundtrack. The mix reported six matches for the requested word and
  three overlapped with the isolated vocals pass. Verified the Director model input includes the real timings with
  the model call stubbed. No render or credit use.

## Word-range lip-sync and timed dialogue

- Film Cut can render a separate local LatentSync preview from an existing export and its original soundtrack.
  Only the requested frame ranges use the sync output. The soundtrack stream is copied from the source export.
- Beat dialogue accepts a speaker and a start offset. Film's InfiniteTalk engine reuses the existing two-person
  masks and independent audio streams. Verified that two test voices land in their own streams at their specified offsets.
- Started Maryam's three approved ranges on the existing From Dream to Dance export, Film job 0d85fa6411.

## Word-range sync using isolated vocals

- Compared source and first preview frame by frame at the approved ranges. The mouth changed, but the effect
  was subtle in the full-body shots. Confirmed the first preview copied the original export's audio payload.
- Word sync now uses the cached isolated vocals with stronger local guidance. The guide falls silent outside the
  requested word and a short lead-in and tail. Measured silence and level in the first guide sent to LatentSync.
- Film Cut labels preview versions and offers one play button per range. Started local retry ed77cbe605 with the
  same three approved windows and scheduled verification. No credits used.

## Film Advanced production workspace

- Added Advanced → Shots, Takes, and Timeline beside the standard Film workspace. Both read the same Film beats,
  take history, and revisioned cut. Shot selection follows the workspace, with an unsaved-edit prompt.
- Takes supports comparison, selection, locking, trims, and an explicit replacement in the saved cut. The
  visual timeline adds frame stepping, scrubbing, clip reorder and trims, dialogue lanes, and soundtrack waveforms.
- Soundtrack source in and cut start are saved separately. Local singing takes use the cut's soundtrack window.
  Word-range corrections preserve the export audio and require playback review before approval. Timed dialogue
  and the existing InfiniteTalk two-speaker tracks are available from Advanced Shots.
- Full regression: 655 passed, 3 skipped. Final focused browser and cut checks: 7 passed. Checked word-range frame
  insertion and identical audio using fixture media. No live generation or credits used.

## Film cards and manual model selection

- Beats, Shots, Video, Takes, Cast & sets and Cut now open their editors from cards. Take history and end pictures
  use previews. The advanced timeline retains its playback, trimming, and reorder controls.
- The image and video pickers share their respective catalogs. Manual generation targets one beat, take, set, or
  costume and uses the chosen model. Character sheets and location plates also have a manual model picker.
- OpenArt manual jobs require a fresh model-specific, one-use quote. Film rejects commercial API models with no
  provable pre-generation price. Saved cuts retain their file and timing when a new take is generated.
- The full regression passed with 658 tests and 3 skips. The final focused Film and mobile card tests passed with
  20 tests. Provider tests used mocks. No live media generation or credit use.
- Restarted Reelwright when its queue was idle. Verified the live Beat and Video pop-ups at 390 px on From Dream to Dance.

## Manual generation in beat editors

- Moved the image and video model pickers and their Generate buttons to the top of each beat and shot pop-up.
  Storyboard cards and the Video, Takes, and Cut editors can also open that beat's generation controls.
- Kept model choices across editor refreshes. Video explains when a picture needs generation or approval.
- Restarted the idle app and verified that both actions are visible without scrolling at 390 px. Mocked browser
  checks verified the selected model reaches the job and a paid video requires cost approval before submission.

## Activity with pop-ups

- Activity stays open beside desktop pop-ups and above phone pop-ups. Film editors have their own Activity toggle.
- Verified desktop and phone editors with a confirmation open. The live frontend update loaded while the active
  job continued. The focused Film and mobile suites passed all 27 tests.

## Image-prompt guidance

- The Director and beat planner share rules for copy-ready generation and edit prompts. The rules separate torso,
  face and eye direction, specify crop boundaries, and keep corrective edits focused on visible changes.
- A repair round checks the failed output against the beat before writing a correction. Complete authored edit
  prompts keep their original framing and directions when passed to the renderer.
- Restarted Reelwright after the active Film job finished. Full regression passed with 662 tests and 3 skips.
  Verification did not start media generation or spend credits.

## Lip-sync audio in manual video generation

- InfiniteTalk and LTX Lip Sync now accept visible-character dialogue or the Cut soundtrack. The soundtrack option
  uses the shot's cut timing or an explicit start in the soundtrack for a shot that has no cut segment yet.
- The beat editor links directly to dialogue and visible cast. Manual lip-sync uses the approved first picture
  even where the beat also has an ending picture. Soundtrack take previews include synced audio.
- Restarted Reelwright and verified both model controls on the live phone layout. Full regression passed with
  664 tests and 3 skips. The final focused checks passed 30 tests. No live generation or credits used.

## 3D locations execution: inventory and source (2026-12-08)

- Confirmed TCP 8020 runs `/home/hakon/RealAI/Reelwright/.venv/bin/python -m uvicorn studio.app:app` from this repository. The user approved the full plan, including downloads/installs and automatic phase progression; existing changes are preserved.
- Ran `.venv/bin/python tools/locations/inventory.py`; real ComfyUI inventory is `docs/locations/inventory.json` (1,147 nodes, RTX 3090/24 GB). Wan FLF and InfiniteTalk weights exist; Wan Fun Control has nodes but no matching weights; LTX 2.3 union control LoRA exists. Runtime fit remains unverified until a real run.
- Installed official Blender 4.5.17 LTS user-locally using `tools/locations/install_blender.py`, verifying the official SHA256. The headless render smoke check is running as `reelwright-blender-smoke-v2.service`; no GPU render success claimed yet. First smoke invocation failed on a relative script path, corrected to an absolute path.
- Ran `tools/locations/source_image.py` as `reelwright-location-source.service`: eight real local Z-Image source candidates at 1536×864, seeds 80203000–80203007, through existing `beatfilm.gen_plate` and `prompts.location_plate_prompt`. Source files, prompts and hashes saved in `studio_data/locations/blue_training_room/source/`; reviewed contact sheet and candidate 00. No cloud credits used.
- Added offline camera grammar/solver with per-frame axis/clearance checking; tests and rendered-camera validation still pending. No 3D app integration or Film changes yet. Durable state and exact job/log names: `docs/locations/EXECUTION.md`. Scheduled continuation checks every 20 minutes for background jobs.

## 3D baseline, camera passes and first character proof (2026-12-08)

- Headless EEVEE and Cycles/OPTIX smoke renders passed on the RTX 3090 with Blender 4.5.17 LTS (`docs/locations/blender-smoke.json`). Setup inventory and eight local source images are complete.
- Built an unapproved reproducible baseline room with named geometry, real window/door openings, lights, marks and stand-ins. Reference/side/reverse views were rendered and visually inspected; no off-axis holes observed. Source image corners and held-out window/door corners score 1.94 px mean at 1536×864 (0.11% diagonal). The room still looks CG; production approval and full route bake-off remain pending.
- Rendered S020: 49 native Wan frames at 16 fps, 432×768, 16-bit clean RGB, raw metric EXR depth, fixed-range 16-bit model depth, normals, blocking, actor mattes, evaluated cameras and hashed manifest. `tools/locations/metrics.py` validation passes (`docs/locations/S020-passes.json`). Depth preprocessing calibration remains pending. Added optional OpenEXR dependency for decoding real depth files.
- Added 17 passing offline tests for timing, framing, scene-axis consistency, path/sightline collisions, 16-bit paste-back and background drift metrics. Python compilation and `git diff --check` passed. Existing Beat-film/output tests separately report 13 failures and 16 passes, largely outdated `vision` mock signatures against the existing uncommitted code; no production Studio code was changed by this feature yet.
- Ran real Qwen first/last actor insertion through existing Beat film functions using Maryam's existing reference photos; DeepLabV3 CPU masks and 16-bit composites preserve the background outside the masks exactly. SFace likeness passed (0.818/0.903), but both camera-gaze checks failed. Visual review also found incorrect scale and an orange mannequin torso. Rejected these frames; no video generated from them.
- A diagnosed repair is running as `reelwright-location-proof-repair02.service`: use the blocking render directly as image 1, replace the entire mannequin, and use body/portrait references as images 2/3. It keeps likeness/framing/wardrobe/gaze gates and will proceed to native Wan and compositing only after passing them. Logs, outputs and next steps are recorded in `docs/locations/EXECUTION.md`. No paid/cloud generation, commits or app integration performed.

### Character proof repair checkpoint (2026-12-08)

- Repair02 completed and failed: likeness passed (~0.91), but camera gaze persisted and the first frame retained the orange torso. No video submitted. The blocking-image strategy is not accepted.
- Started `reelwright-location-proof-repair03.service` with `--profile-reference`, seed 80206022: clean plate + the actual left-profile actor photo (reviewed), explicit head scale and placement, no orange mannequin input. Its real output/check state is in `S020/proof_repair03/state.json`; log `.runtime/locations/proof-s020-repair03.log`. This job continues in the background and remains subject to all checks. Follow-up is scheduled every 20 minutes; no user action is needed.

## First measured video proof and route comparison (2026-12-08)

- Repair03 completed real Qwen edits, local checks, a native 49-frame Wan FLF take, CPU person segmentation and locked compositing. The automated keyframe checks passed (likeness 0.841/0.859), but visual review found an unrelated detached hand in the first frame. Added component-based actor-mask selection: small disconnected fragments are removed; substantial extra people cause rejection. Preserved original evidence and made a separate cleaned composite without rerunning a generator.
- Measured masked background SSIM: first Wan FLF take 0.8594 versus locked composite 1.0000, with exact outside-mask equality before encoding. Sampled SFace likeness is 0.777–0.851 on the cleaned video. Landmark tracking has only 1–3 reliable points, so the six-to-eight landmark camera experiment remains inconclusive. Interim report and stills: `docs/locations/S020-bakeoff.md`; app gate remains closed.
- Strengthened pass validation to reject unhashed files, mismatched shot metadata/timing, invalid raw EXRs, depth mapping errors and flat depth disguised by Blender background sentinels. The real S020 passes still validate; 24 offline tests now pass. Python compilation and `git diff --check` pass.
- Checked HunyuanWorld/WorldMirror's published licence, which excludes EU territory; did not download or run their model weights. Cloned source for inspection only. Switched the local geometry experiment to MoGe-2 small (MIT model card), in an isolated environment reusing the existing torch runtime. No ComfyUI packages upgraded. A dependency resolver initially tried a separate torch install in that isolated environment; stopped it and explicitly reused the established runtime instead.
- Ran real MoGe-2 inference on the same source: 5.74 s including loading/download, 756 MB peak allocated GPU memory, 20,736 vertices and 37,880 faces. Rendered the identical reference/side/reverse cameras and visually reviewed all. Opaque coverage: 90.1%, 56.6%, 19.2%; severe side/reverse holes reject this single-view mesh as a complete room. Original assembled set renders all three views without these holes. Real multi-view input and the complete production route decision are still pending; no claim of reconstructing unobserved walls.
- Ran the actual Depth Anything V2 small preprocessor on the clean plate and fitted one fixed transfer for all shot frames (correlation −0.9241; fit MAE 21.17/255). Calibrated control sequence saved separately with hashes; original pass manifest unchanged.
- Downloaded both official Wan Fun Control FP8 experts, pinned revision and verified each LFS SHA256. Started `reelwright-location-video-compare01.service` for a fair FLF versus depth-controlled run using the same cleaned source keyframes, seed, prompt, existing actor LoRA and native timing. Runtime/quality results remain pending. Full execution remains authorized; no further permission requested.
- Final checkpoint of this run: 26 offline tests pass, including native ordered control-frame wiring and missing-frame rejection; compilation and diff checks pass. Verified the comparison process is live (MainPID 4141413), currently rendering the FLF arm. The 20-minute continuation heartbeat remains active. Current authoritative next steps and all completed/failed evidence are consolidated in `docs/locations/EXECUTION.md`.

## Fair control results and production set v002 (2026-12-08)

- The fair comparison completed both real 14B model runs. Native 49-frame/16 fps outputs were decoded, segmented, composited and checked with existing SFace on every frame. Wan FLF background SSIM is 0.8698, Fun Control + calibrated Blender depth is 0.9322; both locked composites are 1.0000 with exact outside-mask pixels. All 49 identity checks pass for both arms (FLF 0.762–0.856; control 0.803–0.853). Visual five-frame comparison shows maintained left profile and natural blinking. Camera tracking remains inconclusive with only 1–3 reliable landmarks. `docs/locations/S020-fair-comparison.json` and the updated bake-off report contain the evidence; app gate remains closed.
- Downloaded and checksum-verified small CC0 floor diffuse/normal/roughness textures through Poly Haven's API. Built v002 with packed assets/source reference, complete bench and clock prop groups, explicit invented clock dressing, six solved library cameras (master, two MCU, two OTS, insert), and improved full-height stand-ins. Actual build + previews took 17.81 seconds. Existing v001 proofs are unchanged.
- Added version approval/hash guards independent of the mutable metadata flag, including nested-file/symlink protections, approved-tree render verification, explicit reproduction into a new empty directory, and self-contained build inputs/generator/helper snapshots. Added named object/detail insert targets and the complete camera library; meaningful new tests cover these behaviours and multi-actor masks.
- Rendered a ten-second/120-frame walkthrough and complete blocking-camera review. The first walkthrough invocation lacked Blender's `--` separator and failed before rendering; corrected argument handling and reran successfully. Reviewed six walkthrough views and all six blocking cameras. No off-axis holes observed. Verified the entire five-part bench moves together.
- Fresh Blender loads of the saved set, a `.blend`-only copy with no asset folder, and a rebuild from the frozen generator/inputs produce the same scene fingerprint. All four image assets are packed. Production set v002 is now artifact-approved under the user's full execution authorization and frozen with hashes for 152 files. Approval does not pass the video/app gate. Evidence: `production-reproducibility.json`, `production-set-v002.json`, and the location's `v002/approval.json`.
- Rendering S010/S020/S030 for the dressed v002 set as `reelwright-location-three-shots-v002.service`; S010 and S020 have passed manifest validation, S030 is running. Improved landmark selection now checks real surface visibility through the whole move, including metric-depth occlusion and actor exclusion; the old insufficient experiment is preserved.
- Queued a native 25 fps/75-frame locked InfiniteTalk single after those renders, using Maryam's existing recorded “You got the tickets?” line. Unit `reelwright-location-locked-dialogue.service` waits on the exact render batch; no duplicate GPU submission. This is explicitly a medium single, not the unfinished wider two-person/contact proof. Audio/picture review remains required after it completes.
- Added cast-guided mask selection so a second intended actor is retained, including when silhouettes touch; missing actors and substantial unrelated components fail. **32 offline tests pass**, Python compilation and diff checks pass. No feature-specific production Studio Python/JS changes or commits yet.
- Final verified state: all three v002 shots S010/S020/S030 completed and pass the strengthened validator, now including floor mattes as required sequences. The v002 push-in has only four stable surface landmarks after whole-move visibility/occlusion filtering, still below the required six; a different framing/angle/composition is needed before that camera experiment can pass. This is selection evidence only, not a measured video camera result (`v002-landmark-selection.json`).
- InfiniteTalk has completed its model generation and is now segmenting the native output, with its exact worker PID 17748 still live. The voice/picture review and final dialogue metrics are pending. The 20-minute continuation remains active, with no user action required.

### Dialogue checks and corrected camera experiment (2026-12-08)

- InfiniteTalk processing completed successfully. All 75 frames pass identity (minimum 0.618), composited backgrounds are exact, and actual silent/muxed video probes confirm native 25 fps at 432×768. Reviewed decoded visual samples during and after speech. Local CPU Whisper on the actual muxed audio recognizes the existing line's words; waveform correlation to expected audio is 0.9969, zero measured lag, no clipping, voiced interval 0.20–1.36 s. Direct listening is unsupported here and was not claimed; fine perceptual lip-sync and wider two-person/contact proof remain pending.
- Added explicit sensor shift to camera grammar, evaluated track export and metric intrinsics/lifting/projection. Verified the actual formulas against Blender's own projector at every pose of six camera scouts; all errors are below 0.00016 px. Scouts render only five sampled poses and are explicitly labelled incomplete geometry scouts, not complete model/native sequences.
- The six scouts yielded 12/8/12/12/12/12 stable genuine surface landmarks across their moves. Selected scout 00 and launched `reelwright-location-native-landmark-proof.service` to render its full native 49-frame sequence, validate it, recheck sufficient features, and only then run Qwen/Wan/compositing. Qwen profile prompts now derive position and head size from the evaluated actor-mark projection, including different start/end scale and sensor shift. This addresses the diagnosed coverage/composition issue before spending video inference.
- **33 offline tests pass**, compilation and diff checks pass. The new proof runs in the background with automatic continuation; app integration remains gated.

## Actual dialogue cut delivered and verified (2026-12-09)

- Existing normal app Film cut job43821a45d6 finished DONE; no duplicate inference/export submitted. The isolated Director/title/cut demonstration exported576×1024 MP4, SRT and EDL. Final3s edit is72frames24fps, explicitly resampled from the checked75frame25fps source. Source take SHA remainsa3ba32dd27895bc61f945dadfcb7d4d3711cd22a7a982c536b4f4868df9ba360.
- Actual desktop1440×1000 and phone390×844 Cut playback advanced past1.25s with readyState4; no page errors or horizontal overflow. Viewed decoded0.25s and1.5s frames: title is present then absent, both actors and room remain coherent. Audio compared against checked source: correlation0.998771, zero lag at16kHz, peak0.824619 and zero clipped samples. SRT contains the actual line, EDL references the retained source. No new ASR, model inference or direct listening claimed. Evidence `docs/locations/dialogue-cut-export.json`; app `#/s/3d_dialogue_cut_verification/e/reviewed_dialogue_export/film/cut`.
- Fresh complete approved-tree verification passes blue152, warm_reading_room137, house23 and camera look68files. `final-artifact-integrity.json`. Updated acceptance audit to reflect actual approved house, per-room marks/lights, Film native plates and delivered cut instead of stale pending work.
- Expanded regression command: `.venv/bin/python -m pytest -q tests/test_locations3d.py tests/test_studio_locations3d.py tests/test_location_reviews.py tests/test_location_plates.py tests/test_film_cut.py`:92passed,1slow skipped,1existing image-only settings-path failure (partial settings lacks video in sizes_for_aspect). No whole-repository green claim. Full final requirement audit and isolated post-checkpoint commit/push remain.

## Isolated multi-room/app checkpoint validation (2026-12-09)

- Prepared the later3D checkpoint using a separate Git index and a reconstructed original mixed-worktree snapshot. Kept pre-existing aspect/checker, cloud, editing and other unrelated changes out of the checkpoint; no worktree files were replaced. Retained committed non3D/Vivix export behavior in the selected Film-cut change.
- Extracted the exact candidate tree into `.runtime/locations/commit-preparation/checkout` and ran all location/camera/foreground/multi-room/review/static/mesh/floor tests, actual FFmpeg Film-cut tests and mobile browser integration: **122passed,1optional Blender test skipped** in5.10s. The same targeted suite on the live worktree passed122/1skip. This is separate from the recorded partial-settings image-only failure and is not a whole-repository claim.
- Rehashed all9external-proof-gate evidence reports and all9recorded source candidates (8blue+1reading): all match original ledgers. Approved set/look trees remain unchanged. Checkpoint includes runtime evidence and documentation; large local media/models stay outside Git. Final exhaustive original-plan audit remains active.

## App-wide UI/UX improvement pass (2026-12-09)

- Reviewed live Projects, project/character/library, Settings/AI/video-models, Assistant, Film/shot-editor and Activity flows on desktop and390×844phone. Screenshot evidence and scoped report in `.runtime/app-ui/audit.json` (23screenshots including before/after).
- Shared UI improvements use existing colours/type: readable notices, consistent cards/forms/touch targets/focus states, page-section navigation, associated labels, invalid-field focus, working Ctrl/Cmd+S bindings and closed-overlay keyboard exclusion. Project search and creation now at top; library searchable with model/usage details collapsed. Bulk selection excludes search-hidden cards, verified1visible/0hiddenselected.
- Shot editor opens on authored action; sticky Beat/Camera/Dialogue/Generate/Checks section controls jump directly to existing controls. Improved progress labels, modal focus containment/return and closed-details Tab filtering. Activity improvement from the prior request is included in the same UI checkpoint. No backend restart or model/data setting changes.
- Actual desktop/mobile checks passed; dark theme inspected and original light theme restored; no horizontal overflow on inspected screens and no final console errors. Live worktree browser tests8passed (11.60s); exact isolated selected commit tree7passed (11.32s), excluding one pre-existing uncommitted test. JavaScript syntax and whitespace passed. This is scoped UI regression coverage, not full accessibility certification or a whole-repository claim.
- Prepared separate UI branch/checkpoint by reconstructing the original mixed worktree into a separate index and staging only subsequent UI edits. Unrelated existing edits and media remain intact; scheduled short-film monitor is independent.

## Someone Upstairs compositing audit (2026-12-09)

- User flagged cut-out actors. Reviewed start/middle/end decoded frames of each selected shot and raw source, aligned composite and matte. All four shots fail believable integration: B1/B4 detached stand-in shadows and shoe fragments; B2 a rectangular coat-edge patch/hard matte; B3 source bottom cut exposed by alignment (selected editorial crop hides the strip but does not fix the source); B4 opaque black padding beside Hakon's coat. Previous “minor issues” assessment was too lenient.
- Verified B4 exact actor/mask pixels: second GrabCut pass grew opacity into black padding after separate cast alignment. Removed this second refit; preserve original refined/transformed actor alpha. Added source-boundary guard to reject a cropped body edge moved inside frame; actual B3 retained source is rejected. Tests:77passed/1skipped across test_studio_locations3d.py and test_locations3d.py.
- Rebuilt B1/B4 still previews without paid generation and reviewed B4 coat fix. Shadows/lighting remain unresolved; no repaired video claim. HTML report and image evidence served inside app at `/media/series/someone_upstairs/episodes/the_voice_in_the_house/film/review/compositing-audit/index.html`. Existing videos/selections unchanged. Current B4 still is newer than delivered B4 video; reviewed exact exported take.
- App service was not restarted, avoiding loading unrelated dirty backend changes; these source fixes need service reload before future generation. No background render submitted, so no scheduled wait is needed.
