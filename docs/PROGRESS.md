# Reelwright progress notes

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
