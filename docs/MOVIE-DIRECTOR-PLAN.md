# Reelwright Movie Director — Product and Implementation Plan

## Goal

Make the Director chat the primary interface for producing a movie, following OpenArt Director's conversation-led approach. The user submits a brief and optional image/video/audio references once. The Director develops the story, characters, look, scenes, and shots; runs image and video generation; checks results; fixes local problems; and keeps production moving. It asks only when a meaningful creative decision, ambiguous feedback, or paid generation approval needs the user's choice. Questions appear as clickable options with an optional free-text response. The user can still give ordinary notes such as “change the ending” or “make this shot warmer,” and the Director applies only the relevant revision.

The user should not have to move between Assistant, Frames, Takes, and Cut to direct production. Those existing workspaces remain available as advanced/manual tools. The conversation shows progress, storyboard/media results, pending questions, and the final cut handoff.

## Existing Reelwright foundation

- A series/project owns the shared bible, including characters, locations, and visual style. Episodes own story, scenes, shots, and production media.
- The Assistant can turn a written brief, image references, or a source video into a project and episode plan. It does not automatically start renders.
- The episode workflow already covers story and shots, first-frame generation and vision checks, animatic, takes, editing, and export.
- The episode Director in `studio/director.py` chats about one episode and creates validated, user-applied proposals. It explicitly cannot render or spend credits.
- First-frame generation, take generation, provider quotes, video review, job tracking, and the saved Takes timeline already exist in `studio/jobs.py`, `studio/providers.py`, `studio/assistant.py`, and related modules.
- Project media is stored on disk under the series/episode directories by `studio/store.py`.

## Product decisions

1. **Chat owns the workflow.** The Director conversation is where the user starts, answers questions, gives notes, sees outputs, and resumes work. Background jobs and deterministic services do the actual rendering and persistence.
2. **The Director proceeds by default.** It uses safe project defaults for reversible choices. It asks with 2–4 clickable options only when an unresolved choice materially changes the result. Offer “use your best judgment” where appropriate.
3. **Automated review drives iteration.** Check each generated frame/take against its shot brief and continuity constraints. If it clearly passes, keep moving. If it clearly fails and a targeted correction is available, revise and retry within a bounded policy. Ask the user when checks are inconclusive, repeated retries fail, or the issue is subjective. Never present a model check as certainty.
4. **Only paid work interrupts for approval.** A cloud quote is shown in chat with model, scope, and credits; a clickable approval starts that exact work. Local jobs follow the selected resource settings. Never silently switch providers or run unbounded paid retries.
5. **A movie is one feature-length episode.** Keep scenes/shots and existing project storage. Preserve series and current manual workspaces.
6. **The workflow is resumable and typed.** Model output may propose a question or a validated operation; only server-side typed transitions may queue jobs, accept outputs, alter the plan, or spend credits.

## User journey

### A. Start in Director chat

The movie entry point opens a conversation composer that accepts a natural-language brief plus multiple image/video/audio references. Ask for a one-line reference note only when an image's role cannot be inferred. Offer a short **Ask me first / Use your best judgment** choice for creative questions. Remember uploads as references; never silently assign or overwrite a reference as a finished frame.

### B. Develop the film conversationally

The Director responds with its understanding, asks only material questions using clickable choices, and then drafts the characters, locations, visual treatment, story, and storyboard. Show the draft inline in chat with **Looks good**, **Change something**, and optional **Use best judgment** actions. Natural-language notes target only the affected story/scene/shot. The Director explains assumptions briefly and continues once the draft is coherent; do not make the user visit a separate shot-list page to approve routine details.

### C. Produce frames and video in the background

The Director selects configured providers, generates one shot asset at a time, runs existing checks, and posts progress/output cards in the same chat. Clearly passing outputs are accepted automatically in run mode and production advances. When a targeted retry can plausibly fix a failed check, it revises only that shot and retries within a bounded policy. If a check is inconclusive, a retry does not fix it, or the decision is subjective, pause at that shot and ask with options such as **Use this**, **Try a targeted fix**, **Tell me what to change**, or **Skip this shot**. Preserve all prior attempts and notes.

In ask-first mode, ask before key creative phases and show paid quotes before submission. In run mode, use defaults and keep local work moving, but still ask before paid work unless the user has set a spend limit and enabled automatic spending. Clicking a choice resumes the exact saved workflow step.

### D. Finish in the conversation

Once the scenes are complete, the Director assembles approved takes in order and posts a preview/final-cut card with runtime, missing/skipped shots, and check summary. Offer chat-based edit notes for targeted changes. Keep the existing Cut timeline as an optional advanced handoff, not a required step.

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
- Unbounded generation retries or paid retries without a fresh user approval.
- New image/video models, model installation, billing systems, or video editor features.
- Automatically rewriting the approved movie plan in response to one bad generated output without presenting the change to the user.

## Implementation progress

The earlier feature-film slice supplies the generation, review, storage, and manual editing services. The chat-led Director follow-up connects those services to the movie conversation:

- Assistant project creation now distinguishes a feature film from a series episode, labels feature-film projects in the library, and represents the movie as one feature-length episode.
- Movie setup does not queue first frames or character sheets. Style/location reference images are analyzed locally when the configured vision engine is Ollama, and their notes inform visual planning.
- Feature-film first-frame generation requires shot-list approval and is restricted server-side to the next unapproved shot. Locking a selected frame approves it; the browser then offers the next frame automatically, with the existing paid-generation quote confirmation where applicable.
- Feature-film take generation requires frame-stage approval and runs one take for one shot at a time. Locking the selected take approves it and advances to the next shot. Existing frame/take locks and selected outputs provide durable progress across reloads.
- The existing Director receives movie type and approval progress in its context, and the First frames/Takes pages show the next movie shot. Editing a shot reopens its approvals.
- Movie progress is now stored separately from chat: plan revision, per-shot frame/take status, next shot, active/last job, recovery information, and pause state. The chat-led follow-up starts after planning, tracks each queued job, advances one shot at a time, and resumes or asks for a retry after a failed job.
- Once all movie takes are approved, the Takes page shows an assembly summary and can seed the existing timeline with the selected takes in story order. Replacing an existing timeline requires an explicit confirmation; the cut remains editable in the existing Cut workspace.
- Movie Director context now includes the current frame's saved vision findings, the selected take's QC/identity flags, and any recovery state. In movie chat, validated shot changes apply directly and invalidate only affected outputs. The workflow automatically accepts frames/takes that pass existing checks, tries one targeted local retry for a failed check, and asks with clickable options when a result remains uncertain or a paid render needs approval.
- Each movie frame and take card now has a **Tell Director** action that opens the conversation with that shot and review type prefilled, so notes stay attached to the right creative decision.

The Director chat is the movie production surface. The First frames, Takes, and Cut workspaces remain available as manual tools and for final edit adjustments. A new cut is assembled and exported through the existing timeline renderer; if a cut already exists, the Director asks whether to rebuild it from approved takes or keep the current cut.
