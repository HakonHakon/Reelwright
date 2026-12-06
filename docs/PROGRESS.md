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
  (and keeps the original shot data live for the Take editor), then maps each shot to a beat with the selected picture,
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
  movie autopilot remains scoped to unconverted Takes episodes. Old tab UI tests were removed; the Take editor browser
  suite remains. The Linux WebKit build does not decode the generated H.264 playback fixture, so frame playback remains
  verified in Chromium while WebKit verifies editing/source assignment.
- Phase 8 checks: focused migration, Director, Film cut, route, Take timeline, mobile, and end-to-end tests passed
  (250 passed, 3 skipped after isolating the WebKit decoder limitation); Python compile, JavaScript syntax and
  `git diff --check` passed. Take timeline editing/export and soundtrack upload paths remain covered. The removed `/cut`
  route returns 404; Film Cut uses `/film/cut` and Takes export uses `/timeline/export`.
- Phase 9 partial: the LTX-2.3 local scorecard completed on The Tap: 6 beats, 4 first-batch passes, 64 pictures,
  9 restagings, no stuck beats, 10.4 minutes, and an 8.68-second film. A seven-frame spot check showed the walk,
  shoulder tap and hug in order with no visible double exposure. Hakon's 1-5 score is pending. Beats 4-6 use repaired
  full-shot framing because the image references repeatedly rejected the planned medium crops.
- The Vivix attempt stopped before paid video generation. No OpenArt MCP render or paid video call ran; the OpenArt
  balance stayed at 3,006 credits. Phase 9 remains
  open because the user requires explicit approval before credits are spent. Current quote: 25 credits per 5-second
  segment, five planned segments (about 125 credits), and a 400-credit job cap including retries.
- Exact next step after approval: keep the existing passing The Tap pictures, switch `bench_walk` to Vivix, set a fresh
  `film.bench` label/start time, then queue `/api/s/bench_walk/e/the_tap/film/make`; do not run `studio.bench start`,
  which resets the repaired pictures. Report the `vivix-cleanframe-approved` row in `docs/BENCH.md` and ask Hakon to
  score both finished films. No Vivix generation has run yet.
- Final regression for the current plan state: `.venv/bin/python -m pytest tests/ -q` passed, 677 passed and 3 skipped
  in 136.35 seconds. `git diff --check` passed.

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
