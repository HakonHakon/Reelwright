# Reelwright progress notes

Last updated 2026-12-01. These notes record what was built recently, which branch holds it, and what is still open, so
the work can be picked up again from git alone.

## What is live

The studio on port 8020 (`reelwright.service`) runs from the working tree of `~/RealAI/Reelwright`. That checkout is
on branch `claude/project-thread-h4dnzr` and holds **uncommitted** work from several threads. In practice it is
`claude/project-thread-rfpwm7`, plus the dialogue-voicing change (uncommitted, see below) and video-to-plan (copied
in from `claude/project-thread-1u00i7` and restarted 2026-12-01 13:20). Never run `git add -A` or switch branches in
that checkout. Make commits in a separate worktree, then copy them across.

## How the branches stack

```
origin/main (304547a, PR #7 merged)
└─ 741e366, b28110f, 776d3c8      local commits on claude/project-thread-h4dnzr, NOT pushed to its remote
   └─ claude/project-thread-4wyl4d   (+7 commits)  motion, Wan Animate, cut splitting, expressions
      └─ claude/project-thread-7izfij  (+2)  Director frame prompts, Light field
         ├─ claude/project-thread-rfpwm7  (+1)  frame Prompt viewer
         └─ claude/project-thread-1u00i7  (+3)  Assistant video-to-plan, these notes
```

Nothing above `origin/main` is merged yet, and no pull request is open for any of it. `origin/claude/project-thread-h4dnzr` is
already merged into main (PR #7). Its three newer local commits reach the remote only through the branches stacked on top. Merge
in stack order: 4wyl4d, then 7izfij, then rfpwm7 and 1u00i7. The last two both build on 7izfij and touch
`studio/static/studio.css` near the end of the file, so expect a trivial conflict there.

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

### Dialogue voicing before lip-sync (uncommitted)
- `jobs._voice_missing_lines`: unvoiced dialogue is voiced before a lip-sync take renders, so the take is not
  silent. Tests are in `tests/test_lipsync_voicing.py`. This exists only in the live checkout's working tree. It still
  needs committing on a branch.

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
