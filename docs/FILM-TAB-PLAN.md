# Plan: the Film tab becomes the app; old tabs become its advanced controls

Written 2026-12-06, for handover. Status: **not started**. Read the "Handover" section at the end first.

## 1. Goal

One way to make a film: the **Film tab**. Everything the older tabs (Story, Shot list, Multi-shot video, Animatic,
Takes, Cut) can still do that is worth keeping moves *into* the Film tab as advanced controls on the film's own data
(`episode["film"]`). Whatever is not needed is removed. The **Director can do everything** a button can do.

Rules that hold throughout (from Hakon, binding):
- Correctness first: a beat that fails its checks **stops** the film; the Director restages it; then it asks Hakon
  with clickable suggestions. Never carry on from a wrong picture.
- Every manual fix must also be a Director action (memory: director-abilities). The Director always writes English.
- Ask before spending credits (OpenArt/Vivix is approved only for the scorecard and when Hakon asks).
- One test project for measuring changes: **The Tap** (`bench_walk`), `python -m studio.bench start|report <label>`.
- Update `docs/PROGRESS.md` with every change. Bump `?v=` in `studio/static/index.html` and `CACHE` in
  `studio/static/sw.js` whenever static files change. Python changes need `systemctl --user restart reelwright`
  (only when no job runs: check `GET /api/jobs`).

## 2. What exists today

### The Film tab (the new flow, keep and grow)
| Piece | Where |
|---|---|
| Plan (brief → scenes → beats with facts/checks), geometry fixes, turn in-betweens | `studio/beatfilm.py` `plan`, `fix_geometry`, `add_turns` |
| Sets (plates), costumes per scene, keyframes per beat with pose maps, checks, Director restaging, stop | `beatfilm.make_plates/make_costumes/make_keyframe(s)`, `studio/staging.py` |
| Checker (Codex batch; local qwen3.6 fallback), face likeness (SFace) | `beatfilm.check_many`, `likeness` |
| Video per beat: LTX-2.3 (lip-sync), Wan 2.2, Vivix W1 (OpenArt, credits) + face/clean-shot retry | `beatfilm.make_clips`, `_render_beat_clip`, `studio/film_video.py` |
| Voices (VoiceStudio), music (ACE-Step), cut, storyboard page | `make_voices`, `make_music`, `cut`, `storyboard_page` |
| API | `POST /api/s/{sid}/e/{eid}/film/{plan,make,plates,keyframes,clips,cut}`, `POST .../film_edit` (app.py, search "Beat film") |
| Director film actions + full control + take-over of running jobs + failure suggestions | `studio/film_director.py`, `director.py`, app.py `_director_take_control`, `_film_take_over`, `_film_job_ended` |
| UI | `studio/static/film.js` (Film tab), picture/video choices on Style & props (`studio.js` viewStyle) |
| Scorecard | `studio/bench.py`, `docs/BENCH.md` |

### The older per-shot workflow (to be absorbed or removed)
Tabs in `studio/static/episode.js` (`TABS`): Story, Shot list, Multi-shot video (frames), Animatic, Takes, Cut; plus
the Elements panel, the Movie Director mode (`movie_director.py`, `production_type == "movie"`), the Assistant
(`assistant.py`: brief/photos/video → plan), ~110 episode endpoints in `app.py` (shots 15, movie-director 11, takes
6, frames 5, ...), job functions in `jobs.py` (4,400 lines), `planner.py`, `prompts.py`, `shot_craft.py`,
`coverage.py`, `reference_rebuild.py`, `lipsync_engine.py`, `timeline.py` + `static/timeline.js`.
Data: `episode["shots"]`, `episode["scenes"]`, `episode["timeline"]`, `episode["gates"]`, `episode["outputs"]`.

## 3. Target: one Film tab with sections

The Film tab gets a section bar (no new top-level tabs). Each section works on `episode["film"]`.

| Section | Replaces | Contents |
|---|---|---|
| **Story** | Story tab, Assistant planning | Brief; "Plan beats"; Assistant inputs kept: photos → cast, a source video → brief (`video_brief.py`), writer help. Planner model shown. |
| **Cast & sets** | Elements panel, character/location pages for this film | Per scene: the set picture (choose/redraw/upload), each person's wardrobe + costume picture (redress, upload, pick), library actors, identity locks, positions (left/center/right). |
| **Beats** (exists) | Shot list, Multi-shot video (frames) | Beat cards (picture, checks, facts, edit, redraw, pick). **Advanced per beat:** all pictures drawn (incl. `earlier`), prompt + images sent, pose map, check answers, manual picture upload, "approve as is", start-from, engine override for this beat. Add/delete/move beats. |
| **Storyboard** (exists) | Animatic (stills part) | Comic page; plus an **animatic**: the pictures timed to beat durations with voices/music, made without video (cheap preview, ffmpeg only). |
| **Video** | Takes tab | Per beat: all clips made (keep history in `clip["history"]`), pick one, remake with engine/seed, trim in/out, face + clean-shot results, credits spent. |
| **Cut** | Cut tab, Takes timeline editor | The cut as a timeline: reuse `static/timeline.js` with an adapter that reads/writes `film["cut"]` (segments: beat, file, in/out, gaps), dialogue placement, music (choose/regenerate/mood/volume, ducking), titles, export (mp4 + srt + EDL from `timeline.py`). |
| **Director** (panel, exists) | Movie Director mode | Chat with full control; autopilot switch = existing `director_control`. |

Style & props stays a project page (already has the Film picture/video model choices).

## 4. Data model changes (`episode["film"]`, all optional, normalized in `beatfilm.normalize`)
- `beat.keyframe.manual` (uploaded picture), `beat.engine` (per-beat video override), `beat.clip.history[]`
  (all clips: file, engine, seed, faces, clean, credits), `beat.clip.selected`.
- `film.cut`: `{segments: [{beat, file, in, out}], music: {file, tags, volume, duck}, titles: [], made}`; `cut()`
  builds it from `segments()` the first time, then respects edits.
- `film.animatic`: file of the stills preview.
- Keep `scene.cast[].costume`, `film.costumes` bank, `film.credits_spent`, `film.director_control`, `film.running`,
  `film.director_queue` as they are.

## 5. Director: control over everything
Principle: **every Film-tab control maps to one Director action**, and a test enforces it.
- Existing film actions (`film_director.ACTIONS`): edit/add/delete/move beat, pick picture, redraw beat, remake
  video, edit scene/wardrobe/positions, redraw set, redress, edit film brief/music, cut, make, plan, stop; plus
  `edit_style` film_images/film_video.
- **Add:** `upload`-free equivalents (`use_picture` from another beat or a library photo), `set_beat_engine`,
  `pick_clip`, `trim_clip`, `edit_cut` (segment order/in/out/gap), `place_line` (dialogue timing), `make_music`
  (mood/length), `set_music_volume`, `add_title`, `make_animatic`, `set_budget`, `lock_element/unlock_element`
  (exists), `add_library_character` (exists), `edit_character` (exists: appearance/acting notes/outfits).
- Shot-list actions (`edit_shot`, `split_shot`, `delete_shot`, `replan_scene`) are retired with the old tabs.
- Movie-mode autopilot (`movie_director.py`) is replaced by the Film flow + full control; its useful parts
  (pending questions as choices, auto-continue) already exist in the film code (`suggest_after_failure`,
  `_film_job_ended`).
- Test: `tests/test_film_director.py::test_every_film_control_has_a_director_action` – a list of UI controls
  (data attributes in film.js) mapped to action types; fails when a control has no action.

## 6. Migration of existing episodes
- One-time converter `studio/migrate_film.py` (+ endpoint and a "Convert to Film" button on old episodes):
  scenes → scenes; each shot → one beat (`text` = action, `framing`, `present` = characters, `dialogue`,
  `duration` = duration_s, `cut` = True); the shot's selected first frame → the beat's picture (`manual`, approved);
  its selected take → `clip` (engine from take). Old fields stay in the episode under `legacy` for rollback.
- Back up `episode.json` before converting (`episode.json.bak_film_<HHMM>`). Converting is per episode, on request.
- Episodes not converted open in a read-only "Legacy" view until converted.

## 7. Removal (after migration works)
Remove from the UI: the six numbered tabs, Elements panel, movie-director page. Remove from `app.py`: endpoints
under `/e/{eid}/shots|frames|takes|animatic|movie-director|plan_shots|plan_cards|coverage_cut|lipsync_cut|reference_render|continuity|replan|gate`
(keep anything the Film tab or Director still calls – grep before deleting). Remove job functions in `jobs.py` that
only those endpoints use, then modules that become unused (`movie_director.py`, `coverage.py`, `shot_craft.py`,
`reference_rebuild.py`, most of `planner.py`/`prompts.py`; keep `lipsync_engine.pad_square/template`, `timeline.py`
export helpers, `dialogue.py`, `voices.py`, `workflows.py` builders used by beatfilm). Delete tests of removed code;
keep the suite green at every step. Do removals in small commits, one area at a time.

## 8. Phases (each ends with tests green, PROGRESS.md updated, a commit, and a check in the browser)
| # | Phase | Done when |
|---|---|---|
| 0 | Freeze & safety: tag `pre-film-consolidation`, back up `studio_data` (rsync to `backups/`). | tag + backup exist |
| 1 | Film tab sections (Story, Cast & sets, Beats, Storyboard, Video, Cut) as views of `film`; move current UI into Beats/Storyboard. | all sections render on The Tap; no page errors (Playwright, desktop + 390px) |
| 2 | Beats advanced: picture history, manual upload, approve-as-is, per-beat engine, pose map view. | each control works + has a Director action |
| 3 | Video section: clip history, pick, remake, trim; storyboard animatic. | pick/trim change the cut; animatic plays |
| 4 | Cut section on `timeline.js` + `film.cut`; music controls; titles; export with srt/EDL. | edit → re-cut keeps edits; export plays |
| 5 | Cast & sets section (sets, costumes, library, locks, positions). | redress/redraw from the section and from the Director |
| 6 | Director parity: new actions + parity test; movie-mode autopilot folded into full control. | parity test passes; Director drives a whole film from one message |
| 7 | Migration converter + legacy read-only view. | convert two old episodes (backups first) and re-cut them |
| 8 | Removal of old tabs/endpoints/modules (small commits), including the legacy Takes editor. | suite green; Film Video/Cut remain; legacy takes retained only as migration data |
| 9 | Scorecard on The Tap; compare available Vivix and local LTX-2.3 results. | runs and objective results recorded in docs/BENCH.md; no new media generation required |

Order matters: 1→6 add without removing; 7 before 8; 9 can run any time the GPU is free.

## 9. Risks
- `app.py`/`jobs.py` are large and interlinked: delete by grep, endpoint by endpoint, tests after each.
- Running film jobs save their own copy of the film: UI/Director edits must go through the take-over path
  (`_film_take_over`) while a job runs; new edit endpoints must refuse or queue the same way.
- Vivix spends credits: keep the per-job budget; never let the Director switch to it unasked.
- WebKit browser tests are flaky under load (rerun the single test before calling a failure).

## Handover

**Where things are**
- Repo `/home/hakon/RealAI/Reelwright`, branch `main` (all committed; last commits: Film tab work 2026-12-05/06).
- Service `reelwright` (user systemd) serves the working tree on :8020; restart: `systemctl --user restart reelwright`.
- ComfyUI `127.0.0.1:8188` (one RTX 3090), Ollama `:11434`, VoiceStudio `:3900`, Codex CLI (planner + checker),
  Agnes API key saved (free Flash images), OpenArt MCP connected (3,006 credits after the local LTX scorecard,
  checked 2026-12-06; no credits spent in this session).
- Notes: `docs/PROGRESS.md` (log), `docs/BENCH.md` (scores), this file (plan). Memory: `beat-film.md`.

**State of the film flow (2026-12-06)**
- Works end to end. Best: The Envelope 5/5 (Vivix). The Tap: 4 → 3 → walking fixed, Vivix double exposure;
  clean-shot and framing checks have now been exercised on a local LTX-2.3 scorecard. The 8.68-second output shows the
  planned walk, shoulder tap and hug in order on a seven-frame spot check; Hakon's 1-5 score is pending in `BENCH.md`.
- The latest clean-shot/framing checks were exercised with local LTX-2.3. The Vivix picture-stage attempt was stopped
  before paid generation; no OpenArt MCP render or paid video call ran, and no credits were spent. The user has directed
  that no additional image or video generation is needed for this plan.
- LTX-2.3 has now rendered The Tap locally. Beats 4-6 were adjusted to full-shot framing after medium crops repeatedly
  failed the picture checks; this keeps the two actors, their positions and the action visible.
- Open: the 6.7 GB Z-Image pose ControlNet download was proposed, never approved (pose maps work through Agnes).

**How to verify quickly**
- `.venv/bin/python -m pytest tests/ -q` (≈670 tests, ~2.5 min; rerun the WebKit timeline test alone if it flakes).
- Open `http://<host>:8020/#/s/bench_walk/e/the_tap/film`.
- Scorecard: `.venv/bin/python -m studio.bench start <label>` then `report <label>` after the job; ask Hakon for a
  1-5 score and record it in `docs/BENCH.md`.

**Last verified phase:** Phases 0–9 complete. The user later directed retirement of the legacy Takes editor; that follow-up
is implemented, with a browser regression confirming `/takes` redirects to Film and the legacy editor is absent. Existing
Vivix results and the local LTX clean-shot/framing scorecard are recorded in `docs/BENCH.md`; no new media generation was
needed. The full regression after this cleanup passed: 651 passed, 3 skipped in 55.65 seconds.

**Next action:** none for this plan. Additional subjective 1–5 ratings are optional and do not block completion.
