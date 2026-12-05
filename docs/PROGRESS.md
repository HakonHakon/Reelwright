# Reelwright progress notes

Last updated 2026-12-05. These notes record what was built recently, which branch holds it, and what is still open, so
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

## Plan: Scene Studio (proposed 2026-12-05)
Review of recent exports: films are strings of 1–3 s fragments whose faces, light and rooms drift between seams; the
sound is bolted on afterwards. Leading platforms (Seedance 2.5, Kling 3/4, Veo/Flow, Higgsfield Popcorn, LTX Studio) make
10–30 s scenes in one generation from cast references, with native dialogue audio, after a cheap storyboard. Plan in
`docs/SCENE-STUDIO-PLAN.md`: Story → Cast packs → Board → Scenes (draft ×2 → finalize) → Film. Phase 0 (one hand-made
test scene, Seedance 2.5 vs local LTX-2.5) waits for Hakon's spending choice.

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
