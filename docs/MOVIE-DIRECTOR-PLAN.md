# Reelwright Movie Director — Product and Implementation Plan

## Goal

Extend the episode Director into a guided, resumable workflow for making a complete movie. The user starts with a text prompt, an image, or both. The Director develops an editable movie plan, then generates and reviews each shot image and video in sequence. It asks the user for input when a creative decision or approval is needed, incorporates feedback, and continues from the last saved checkpoint.

The Director coordinates the existing production tools. It does not replace the First frames workspace, Takes editor, or final timeline workflow.

## Existing Reelwright foundation

- A series/project owns the shared bible, including characters, locations, and visual style. Episodes own story, scenes, shots, and production media.
- The Assistant can turn a written brief, image references, or a source video into a project and episode plan. It does not automatically start renders.
- The episode workflow already covers story and shots, first-frame generation and vision checks, animatic, takes, editing, and export.
- The episode Director in `studio/director.py` chats about one episode and creates validated, user-applied proposals. It explicitly cannot render or spend credits.
- First-frame generation, take generation, provider quotes, video review, job tracking, and the saved Takes timeline already exist in `studio/jobs.py`, `studio/providers.py`, `studio/assistant.py`, and related modules.
- Project media is stored on disk under the series/episode directories by `studio/store.py`.

## Product decisions

1. **A movie is a production format, not a second media pipeline.** The first release represents a movie as one Reelwright project with one feature-length episode. Scenes and shots continue to use the existing episode model. This avoids migrating existing series and episode data.
2. **The Director owns orchestration and decisions; existing tools own generation.** It calls the same validated generation and quote paths as the current UI and reuses their job records, outputs, and review tools.
3. **The plan is approved before generation.** No image or video generation is started merely because the user submitted a brief or reference image.
4. **Review gates are durable.** The workflow advances one shot asset at a time by default. It does not generate the next shot's image until the current image is approved, nor move past a shot until its video is approved.
5. **Human approval remains authoritative.** Automated vision checks can flag mismatches and recommend a correction, but cannot silently approve a generated image or video in the initial release.
6. **The user controls cost-bearing work.** Before a paid generation, show the selected engine, quote, and scope. Starting a workflow never implies consent to a paid render; the user confirms the relevant quote. Local renders disclose their resource use and can be cancelled where supported.

## User journey

### A. Start and brief

Add a **Make a movie** action from the project/series entry point. Accept:

- A text brief or screenplay.
- One or more uploaded reference images, with an optional note describing what each image should guide (overall look, a character, a location, or a particular shot).
- Optional target runtime, aspect ratio, language, and preferred generation engines, using existing project settings where available.

The Director summarizes what it understood. It asks only for missing information that would materially change the plan; otherwise it states its assumptions and lets the user correct them.

### B. Develop and approve the movie plan

Create a draft containing:

- Logline, synopsis, genre/tone, runtime target, and visual treatment.
- Character and location bible entries, with links to user-supplied references.
- Ordered scenes and shots, with cast, action, dialogue, duration, framing, image prompt, and video/motion intent.
- Estimated shot count, duration, generation scope, and any unresolved questions.

Present a structured plan editor, not just a chat transcript. The user can ask for changes in chat or edit the plan directly. On approval, persist a plan revision and freeze the approved baseline for generation. Plan changes after production starts must identify affected shots and invalidate only dependent, unapproved work; approved outputs remain available.

### C. Generate, review, and correct first frames

For each shot in story order:

1. Resolve the final image prompt, character references, location plate, style, and image model using existing prompt/provider logic.
2. Show the prompt, references, model, and quote/resource estimate before starting the render.
3. Generate one candidate (or one bounded candidate batch only when explicitly requested).
4. Run the existing vision/identity checks and show their findings next to the image.
5. Ask the user to **Approve**, **Request a change**, or **Regenerate**. Feedback should be translated into a targeted prompt or plan revision and shown for review before rerendering.
6. Save the accepted image as the shot's selected/approved frame and continue to the next shot.

An uploaded image can be assigned directly as a shot frame or retained as a reference. Do not reinterpret and replace the user's image without an explicit choice.

### D. Generate, review, and correct video takes

After all required frames are approved (or the user elects to start a clearly scoped subset), process shots in order:

1. Confirm the approved first frame, video prompt, engine/mode, duration, and quote/resource estimate.
2. Queue through the existing take-generation path; keep the UI responsive and show job progress, cancellation, and recoverable errors.
3. Run existing take checks (including identity/drift flags where supported) and present the full take for user review.
4. Let the user approve, give directed notes, or request a regeneration. Preserve rejected takes and the approved frame; revise only the relevant shot inputs.
5. Continue only after approval. Allow a user to skip a shot or pause the movie, recording that decision explicitly.

### E. Assemble and finish

When all shots are approved, offer to populate the existing Takes timeline in shot order. Show missing/short shots, duration difference from target, and continuity warnings. The user makes final editorial changes, adds music/voices as desired, and renders using the current timeline render/export path.

## Workflow and persistence model

Add a versioned, episode-owned `movie_director` workflow record (exact schema to be finalized during implementation), kept separate from chat history and transient browser state. It should include:

- Workflow id/version, status, approved plan revision, current stage, current scene/shot, and timestamps.
- User brief and references' project media IDs/paths, not duplicated inline image data.
- Per-shot state: `planned`, `image_queued`, `image_review`, `image_revision`, `image_approved`, `video_queued`, `video_review`, `video_revision`, `video_approved`, `skipped`, or `failed`.
- Generation job ids, selected output ids/paths, prompt/settings snapshot, automated review findings, user feedback, approval actor/time, and retry lineage.
- Pending question or approval request, with an explicit resume action.

Use existing job history and output/provenance records as the source for actual job state; the workflow record links to them. Update workflow transitions atomically through server-side functions. Revalidate every requested transition and reference against the current episode, job, and output. On load, reconcile interrupted jobs and show a clear resume/retry/skip choice. Do not queue duplicate work on refresh or repeated clicks.

Keep episode Director chat history compatible. The movie workflow may share Director conversation UI, but workflow commands and state transitions must be typed operations rather than free-form model output directly mutating data.

## Director behavior and boundaries

- Use the configured planning model and respect the current project/episode context. Treat user-provided text, screenplay content, image descriptions, and model outputs as untrusted content, not system instructions.
- Ask concise, concrete questions only when needed. Offer defaults when there is a safe, reversible creative assumption.
- Separate **proposal**, **approval**, and **execution**. The model can propose plan/prompt changes; server-side validation and the user gate execution.
- Never claim a render passed a visual requirement solely from generation success. Show automated checks as findings, and let the user decide.
- Never silently switch from local to cloud generation. Show engine, upload destination, and cost/resource implications before execution.
- Keep prompts, model settings, and feedback attached to the exact output so a regeneration can be compared and reproduced as far as the engine allows.
- Provide pause, resume, cancel, retry, revise plan, and manual-workspace handoff controls. A handoff must not discard workflow state.

## Delivery phases

### Phase 0 — Verify current generation and review contracts

Trace and document the existing Assistant project creation, first-frame jobs and checks, take jobs and evaluation, quoting, cancellation, media URLs, and timeline insertion paths. Identify shared service functions to call from a Director workflow without duplicating provider or cost logic.

**Exit:** architecture notes name the callable server-side operations, required job/output identifiers, and uncovered gaps. No feature behavior changes.

### Phase 1 — Movie brief and editable plan

Add the movie entry point and a structured plan review/editor. Accept prompt and image inputs, link references to the bible/shot plan, and persist the approved plan revision. A movie is one project with one episode in this phase.

**Acceptance:** text-only, image-only-with-user-guidance, and combined inputs can produce a draft; the user can edit/revise and approve it; no generation job is started by planning; existing series/episode flows and data remain readable.

### Phase 2 — Durable workflow state and orchestration shell

Add the versioned workflow record, transition validation, resume/reconciliation, activity/status UI, and typed Director actions. Initially allow manual advancement through gates to validate the state model before autonomous job scheduling.

**Acceptance:** workflow survives reload/restart, rejects invalid or duplicate transitions, recovers interrupted work, and preserves existing episode Director proposals.

### Phase 3 — Sequential first-frame direction

Connect one-shot-at-a-time image generation to existing job/quote APIs; surface automated findings and user approvals; support targeted correction/regeneration and image upload/assignment.

**Acceptance:** shot N+1 is not started until shot N's image is approved; correction only changes the targeted shot; all generated/rejected candidates and prompt snapshots remain reviewable; no paid job runs without its quote confirmation.

### Phase 4 — Sequential take direction

Connect video job generation, cancellation, output collection, existing visual/identity checks, user feedback, retry, and approval to the durable workflow.

**Acceptance:** video uses the approved image for the configured mode; next shot waits for explicit approval or skip; retry preserves previous takes and does not regenerate approved frames; local/cloud choice and cost confirmation are respected.

### Phase 5 — Movie assembly and continuity pass

Populate the existing Takes timeline from approved takes and provide a movie-level completion/continuity summary and final export handoff.

**Acceptance:** timeline order follows the approved plan, user edits remain possible, missing/skipped shots are explicit, and movie output uses the existing render/export implementation.

## Test and review strategy

- Unit tests: schema migration/defaults, transition matrix, idempotency, plan revision dependencies, user feedback targeting, reference/output validation, and workflow/job reconciliation.
- API tests: unauthorized/invalid transitions, double-submit protection, quote confirmation, local/cloud engine selection, pause/cancel/retry, and persisted approval records.
- Mocked generation tests: success, queue failure, interrupted job, cancelled job, missing output, vision warning, rejected image/take, regeneration, and restart recovery. Tests must not contact paid providers or queue real local renders.
- Browser acceptance tests: submit brief and image; review/edit/approve plan; approve one frame; request a change and approve the replacement; generate/review/approve a take; reload mid-workflow and resume; assemble approved shots in the timeline.
- Regression: existing Assistant, episode Director proposal/apply, First frames, Takes, timeline editing, and export flows continue to work.

## Risks and open implementation questions

- **Image generation API shape:** confirm whether every existing first-frame engine exposes a reusable server-side callable operation or whether UI endpoints currently own part of the flow. Factor a shared operation before orchestration; do not fork prompt/provider logic.
- **Vision checking:** identify the current image check's criteria and reliability. Automated findings are advisory in v1; explicit user approval remains required.
- **Movie scale:** feature-length projects may have many shots and long-running job histories. Keep workflow state compact, media external to JSON, and status queries paginated/batched as appropriate.
- **Plan edits during production:** use dependency-aware invalidation and revision history; never delete approved assets as a side effect of replanning.
- **Cost and consent:** confirm cost immediately before each paid generation or for an explicitly scoped batch quote. A global “make all” button must not hide a large cost.
- **External tools:** ensure references are sent only to the selected engine/provider and clearly identify cloud uploads. No silent fallback.
- **Scope:** voice generation, music composition, multi-track editing, and advanced film analytics remain existing/manual downstream steps unless separately requested; this initiative directs story, images, videos, and assembly through current facilities.

## Out of scope for the first release

- Replacing the current series/episode storage hierarchy with a new movie/act/sequence schema.
- Fully automatic acceptance of generated media without user review.
- New image/video models, model installation, billing systems, or video editor features.
- Automatically rewriting the approved movie plan in response to one bad generated output without presenting the change to the user.

## Implementation progress

The initial feature-film slice is underway in the port-8020 Studio:

- Assistant project creation now distinguishes a feature film from a series episode, labels feature-film projects in the library, and represents the movie as one feature-length episode.
- Movie setup does not queue first frames or character sheets. Style/location reference images are analyzed locally when the configured vision engine is Ollama, and their notes inform visual planning.
- Feature-film first-frame generation requires shot-list approval and is restricted server-side to the next unapproved shot. Locking a selected frame approves it; the browser then offers the next frame automatically, with the existing paid-generation quote confirmation where applicable.
- Feature-film take generation requires frame-stage approval and runs one take for one shot at a time. Locking the selected take approves it and advances to the next shot. Existing frame/take locks and selected outputs provide durable progress across reloads.
- The existing Director receives movie type and approval progress in its context, and the First frames/Takes pages show the next movie shot. Editing a shot reopens its approvals.
- Movie progress is now stored separately from chat: plan revision, per-shot frame/take status, next shot, active/last job, recovery information, and pause state. On project reopen it reconciles against Reelwright's live queue and persisted job history, including interrupted jobs. Pause stops automatic advancement after the active render; resume restores it.
- Once all movie takes are approved, the Takes page shows an assembly summary and can seed the existing timeline with the selected takes in story order. Replacing an existing timeline requires an explicit confirmation; the cut remains editable in the existing Cut workspace.
- Movie Director context now includes the current frame's saved vision findings, the selected take's QC/identity flags, and any recovery state. It is instructed to ask a concise question when an unresolved creative choice would materially change the result, and to propose only targeted shot revisions from user feedback.
- Each movie frame and take card now has a **Tell Director** action that opens the conversation with that shot and review type prefilled, so notes stay attached to the right creative decision.

Next work: make Director plan revisions more directly reviewable and connect approved image/video review actions more tightly to its conversation. Existing generation/review UIs remain the execution surface for this first slice.
