// Reelwright - episode views: story, shots, frames, animatic, takes, cut.
"use strict";

// "Film" is the beat film (film.js): checked keyframes, then video between them. The numbered stages after it are
// the older per-shot workflow, kept for manual work.
const TABS = [["film", "Film", null, "Film"], ["story", "1. Story", null, "Story"], ["shots", "2. Shot list", "shots", "Shots"], ["frames", "3. Multi-shot video", "frames", "Create"],
  ["animatic", "4. Animatic", "animatic", "Animatic"], ["takes", "5. Takes", "takes", "Takes"], ["cut", "6. Cut", null, "Cut"]];
const FRAMINGS = ["extreme wide", "wide", "full", "medium wide", "medium", "medium close-up", "close-up", "extreme close-up", "over-the-shoulder", "two-shot", "insert"];
const POSITIONS = ["left", "right", "center", "background", "foreground"];
const CAMERAS = ["static", "static, eye level", "static, low angle", "slow push-in", "slow push-in, eye level", "slow tilt up", "tracking", "handheld"];
const FF_ENUMS = {
  depth: ["foreground", "midground", "background"],
  space: ["inside", "outside", "other"],
  visibility: ["full_body", "upper_body", "partial", "back_of_head", "silhouette", "offscreen"],
};

// What the planner could not satisfy: a plan longer than the brief asks for, or photos it had to guess about.
function planNotices(e) {
  const check = e.plan_check, warnings = (e.assistant || {}).warnings || [];
  const items = [];
  if (check && !check.ok) {
    const advice = e.gates?.takes
      ? "Approved takes are unchanged. To meet the brief, revise the plan and regenerate affected takes."
      : "Re-plan, or merge shots in the Shot list, before generating takes.";
    items.push(esc(check.message) + " " + advice);
  }
  for (const w of warnings) items.push(esc(w));
  return items.length ? `<div class="notice" role="status">${items.map(x => `<div>⚠ ${x}</div>`).join("")}</div>` : "";
}

// Elements: the characters and locations this episode uses, whether the image models have a reference for each,
// and a lock that keeps an approved identity from changing.
// The panel is drawn at its final height straight away (last result, or a placeholder of the same height) and
// filled in when the readiness check returns, so nothing below it jumps while the page is in use.
const ELEMENTS_HTML = {};
const ELEMENT_TABS = ["story", "shots", "frames"];   // the Film tab shows its own cast and set   // where references are approved; Takes/Cut keep the editor's space
const ELEMENTS_PLACEHOLDER = `<details class="card"><summary><b>Elements</b> <span class="chip">…</span>
  <span class="muted small">Characters and locations are kept consistent by their reference images.</span></summary></details>`;
async function paintElements(host, ctx) {
  if (!host) return;
  let data;
  try { data = await GET(`${ctx.base}/elements`); } catch { return; }
  if (!data.total && !data.unknown.length) { host.innerHTML = ELEMENTS_HTML[ctx.eid] = ""; return; }
  const wasOpen = host.querySelector("details")?.open ?? false;
  const row = (x) => {
    const link = `#/s/${ctx.sid}/${x.kind === "character" ? "c" : "l"}/${encodeURIComponent(x.id)}`;
    const meta = x.kind === "character" ? `${pl(x.refs, "photo")} · outfits: ${esc(x.outfits.join(", "))}` : `${pl(x.plates, "plate")}${x.times.length ? " · " + esc(x.times.join(", ")) : ""}`;
    return `<div class="row small el-row">${x.thumb ? `<img src="${media(x.thumb)}" alt="" style="width:36px;height:36px;object-fit:cover;border-radius:6px">` : `<span style="width:36px;text-align:center">${x.kind === "character" ? "👤" : "🏠"}</span>`}
      <span class="grow"><a href="${link}"><b>${esc(x.name)}</b></a> <span class="muted">${x.kind} · ${pl(x.shots, "shot")} · ${meta}</span>
      ${x.issues.length ? `<br><span style="color:var(--warn,#b45309)">⚠ ${x.issues.map(esc).join("; ")}</span>` : ""}</span>
      <span class="chip ${x.ready ? "good" : "accent"}">${x.ready ? "ready" : "needs work"}</span>
      <button class="small" data-lock="${esc(x.kind)}:${esc(x.id)}" data-locked="${x.locked ? 1 : 0}" title="${x.locked ? "Unlock to change its photos, appearance or plates" : "Lock this identity so nothing changes it"}">${x.locked ? "🔒 Locked" : "🔓 Lock"}</button></div>`;
  };
  host.innerHTML = `<details class="card" ${wasOpen ? "open" : ""}><summary><b>Elements</b> <span class="chip ${data.ok ? "good" : "accent"}">${data.ready}/${data.total} ready</span>
    <span class="muted small">Characters and locations are kept consistent by their reference images.</span></summary>
    ${data.unknown.length ? `<div class="notice small">Shots name elements the bible lacks: ${esc(data.unknown.join(", "))}.</div>` : ""}
    ${data.elements.map(row).join("")}</details>`;
  ELEMENTS_HTML[ctx.eid] = host.innerHTML.replace(/<details class="card" open/, '<details class="card"');
  host.querySelectorAll("[data-lock]").forEach((b) => b.onclick = async () => {
    const [kind, id] = b.dataset.lock.split(":");
    try { await POST(`/api/s/${ctx.sid}/elements/lock`, { kind, id, locked: b.dataset.locked !== "1" }); }
    catch (error) { toast(String(error.message || error), true); }
    paintElements(host, ctx);
  });
}

// The Director: chat about this episode; it proposes changes, you apply them one by one (studio/director.py).
// It opens as a side panel (a full-screen sheet on phones) that stays open while you move between stages.
const Director = { open: false, busy: false, draft: "", moviePoll: null, moviePollBusy: false, movieStateAt: "", chatStamp: "", chatDirty: false };
const DIRECTOR_FIELDS = { action: "What happens", camera: "Camera", framing: "Framing", duration_s: "Length", engine: "Video engine",
  video_model: "Video model", video_mode: "Video mode", location_id: "Location", time_of_day: "Time of day", light: "Light", characters: "Cast",
  image_prompt_extra: "Frame notes", motion_prompt_extra: "Motion notes", sound: "Sound", notes: "Notes", start_mode: "Starts from",
  appearance: "Appearance", acting_notes: "Acting notes", default_outfit: "Default outfit", outfit: "Outfit",
  look: "Look", grade: "Colour grade", negative: "Avoid",
  text: "What happens", frame_prompt: "Picture", motion: "Movement", duration: "Seconds", checks: "Checks" };
const DIRECTOR_EXAMPLES = ["Make shot 3 a close-up", "Maryam wears the red dress from scene 2 on", "We are 6 seconds too long"];
const MOVIE_DIRECTOR_EXAMPLES = ["The current frame is too dark; make the lighting warmer", "The take changes the character's face; keep the approved look", "I want a quieter, slower camera move"];
function directorTarget(ctx, a) {
  const shots = ctx.e.shots, t = String(a.target || "");
  if (a.type === "edit_shot" || a.type === "delete_shot") {
    if (t === "all") return { key: "shots:all", label: "Every shot" };
    const ids = t.split(",").map((x) => x.trim()).filter(Boolean);
    if (ids.length > 1) return { key: `shots:${t}`, label: `${ids.length} shots`, sub: ids.join(", ") };
    const n = shots.findIndex((sh) => sh.id === t);
    return { key: `shot:${t}`, label: n >= 0 ? `Shot ${n + 1}` : t, sub: t, shot: shots[n] };
  }
  if (a.type === "replan_scene") return { key: `scene:${t}`, label: `Scene ${t}`, sub: (ctx.e.scenes || []).find((sc) => sc.id === t)?.summary };
  if (a.type === "edit_character") return { key: `char:${t}`, label: ctx.chars[t]?.name || t, sub: "Character", entity: ctx.chars[t] };
  if (a.type === "edit_location") return { key: `loc:${t}`, label: ctx.locs[t]?.name || t, sub: "Location", entity: ctx.locs[t] };
  if (a.type === "edit_style") return { key: "style", label: "Project style", sub: "Every new frame", entity: ctx.d.bible?.style };
  if (["edit_beat", "redraw_beat", "remake_beat_video"].includes(a.type)) {
    const beat = (ctx.e.film?.scenes || []).flatMap((sc) => sc.beats).find((b) => b.id === t);
    return { key: `beat:${t}`, label: `Beat ${t}`, sub: beat?.text, entity: beat };
  }
  if (a.type === "plan_film") return { key: "film", label: "Film", sub: "Plan the beats from scratch and make it" };
  if (a.type === "make_film") return { key: "film", label: "Film", sub: "Everything still missing, then the cut" };
  const [kind, id] = t.split(":");
  return { key: `el:${t}`, label: (kind === "location" ? ctx.locs[id] : ctx.chars[id])?.name || id || t, sub: kind === "location" ? "Location" : "Character" };
}
function directorValue(ctx, field, v) {
  if (v == null || v === "") return "";
  if (field === "duration_s") return `${Number(v) || v}s`;
  if (field === "location_id") return ctx.locs[v]?.name || String(v);
  if (Array.isArray(v)) return v.map((x) => ctx.chars[x?.id || x]?.name || x?.id || x).join(", ");
  return typeof v === "object" ? "" : String(v);
}
function directorChange(ctx, a, target) {
  const field = a.field || "", label = a.type === "delete_shot" ? "Delete this shot" : a.type === "replan_scene" ? "Re-plan the scene"
    : a.type === "lock_element" ? "Lock" : a.type === "unlock_element" ? "Unlock" : DIRECTOR_FIELDS[field] || field || a.type;
  const before = target.shot ? directorValue(ctx, field, target.shot[field]) : target.entity && field ? directorValue(ctx, field, target.entity[field]) : "";
  const after = a.type === "delete_shot" || a.type.endsWith("_element") ? "" : directorValue(ctx, field, a.value);
  const long = after.length > 140 || before.length > 140;
  const short = !long && after && before;
  const state = a.status === "applied" ? `<span class="dir-state ok">${ic("check")} Applied</span>`
    : a.status === "invalid" ? `<span class="dir-state">Can’t apply</span>`
    : a.status === "waiting" ? `<span class="dir-state">Waiting for the running job to stop…</span>`
    : a.status === "failed" ? `<span class="dir-state" title="${esc(a.error || "")}">Not done</span>`
    : `<button type="button" class="dir-apply" data-apply="${esc(a.id)}">Apply</button>`;
  return `<li class="dir-change ${a.status === "proposed" ? "" : "done"}">
    <div class="dir-change-head"><span class="dir-field">${esc(label)}</span>${state}</div>
    ${short ? `<p class="dir-inline"><s>${esc(before)}</s> ${ic("chev")} <b>${esc(after)}</b></p>`
      : `${before && a.status === "proposed" ? `<details class="dir-before"><summary>Now</summary><p>${esc(before)}</p></details>` : ""}
         ${after ? `<p class="dir-after ${long ? "clamp" : ""}">${esc(after)}</p>${long ? `<button type="button" class="link dir-more">More</button>` : ""}` : ""}`}
    ${a.reason ? `<p class="dir-reason">${esc(a.reason)}</p>` : ""}</li>`;
}
function directorChatStamp(messages) {
  return JSON.stringify((messages || []).map((m) => [m.role, m.content, m.at, m.question_id, !!m.answered,
    (m.choices || []).map((c) => [c.value, c.question_id, c.label, !!m.answered]),
    (m.actions || []).map((a) => [a.id, a.status])]));
}
function directorProgress(state, ctx) {
  const total = state?.completion?.shot_count || ctx.e.shots?.length || 0;
  const frames = state?.completion?.approved_frames || 0, takes = state?.completion?.approved_takes || 0;
  const pct = total ? Math.round(100 * (frames + takes) / (total * 2)) : 0;
  let activity = "Preparing the film";
  const job = state?.active_job;
  if (state?.pending_question) activity = state?.autopilot_enabled ? "Autopilot is deciding" : "Waiting for your choice";
  else if (state?.recovery) activity = "Needs attention";
  else if (job) {
    const labels = { planning: "Planning the film", assets: "Preparing cast and locations", frames: "Generating a frame",
      takes: "Generating a video take", review: "Checking the latest result", audio: "Repairing dialogue audio", assembly: "Assembling the film" };
    activity = labels[job.kind] || "Working on the film";
    if (job.shot_id) activity += ` · ${job.shot_id}`;
    if (job.phase) activity += ` · ${job.phase}`;
    const p = job.progress;
    if (Array.isArray(p) && Number(p[1]) > 0) activity += ` · ${p[0]}/${p[1]}`;
  } else {
    const stages = { planning: "Planning the film", plan_review: "Reviewing the plan", asset_generation: "Preparing cast and locations",
      frame_generation: "Generating movie frames", frame_review: "Reviewing the next frame", frame_stage_review: "Frames ready for approval",
      take_generation: "Generating movie takes", take_review: "Reviewing the next take", take_stage_review: "Takes ready for approval",
      audio_repair: "Repairing dialogue audio", assembly: "Preparing the final cut", complete: "Movie complete", recovery: "Needs attention", user_input: "Waiting for your choice" };
    activity = stages[state?.stage] || "Preparing the film";
    if (state?.next_frame_shot && ["frame_review", "frame_generation"].includes(state?.stage)) activity += ` · ${state.next_frame_shot}`;
    else if (state?.next_take_shot && ["take_review", "take_generation"].includes(state?.stage)) activity += ` · ${state.next_take_shot}`;
  }
  const progress = total ? `Frames ${frames}/${total} · Takes ${takes}/${total}` : "Production starting";
  return { activity, progress, pct };
}
function paintDirectorProgress(host, ctx, state = ctx.e.movie_director) {
  const box = host?.querySelector("#dir-progress");
  if (!box || ctx.d.series.production_type !== "movie") return;
  const p = directorProgress(state, ctx);
  const autopilot = !!state?.autopilot_enabled;
  box.innerHTML = `<div class="dir-progress-row"><div class="dir-progress-top"><b>${esc(p.activity)}</b><span>${esc(p.progress)}</span></div>
      <button type="button" class="dir-autopilot ${autopilot ? "on" : ""}" id="dir-autopilot-toggle" aria-pressed="${autopilot}" aria-describedby="dir-autopilot-note" title="When enabled, the Director uses local models only and never spends generation credits.">${autopilot ? "Autopilot on · local only" : "Autopilot off"}</button></div>
    <p class="dir-progress-note" id="dir-autopilot-note">Autopilot decides and continues on its own with local models only. It never spends generation credits.</p>
    <div class="dir-progress-track ${p.pct >= 100 ? "done" : ""}" role="progressbar" aria-label="Feature film production" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${p.pct}"><i style="width:${p.pct}%"></i></div>`;
  box.classList.toggle("attention", !!state?.pending_question || !!state?.recovery);
  const toggle = $("#dir-autopilot-toggle", box);
  if (toggle) toggle.onclick = async () => {
    const action = autopilot ? "autopilot_off" : "autopilot_on";
    toggle.disabled = true;
    try {
      ctx.e.movie_director = await POST(`${ctx.base}/movie-director/control`, { action });
      Director.movieStateAt = ctx.e.movie_director?.updated_at || Director.movieStateAt;
      await paintDirector(host, ctx, ctx.e.movie_director);
    } catch (error) { toast(String(error.message || error), true); }
  };
}
// Phones: keep the composer above the on-screen keyboard. Fixed sheets stay pinned to the layout viewport,
// which the keyboard covers on iOS Safari and Android Chrome, so lift the sheet by the hidden part.
function directorKeyboardFit() {
  const vv = window.visualViewport;
  if (!vv || directorKeyboardFit.bound) return;
  directorKeyboardFit.bound = true;
  const sync = () => {
    const hidden = Math.max(0, Math.round(window.innerHeight - vv.height - vv.offsetTop));
    document.documentElement.style.setProperty("--dir-kb", `${hidden > 60 ? hidden : 0}px`);
    document.body.classList.toggle("dir-kb-open", hidden > 60);
  };
  vv.addEventListener("resize", sync); vv.addEventListener("scroll", sync); sync();
}
async function paintDirector(host, ctx, workflow = ctx.e.movie_director, suppliedMessages = null) {
  if (!host) return;
  document.body.classList.toggle("director-open", Director.open);
  if (!Director.open) { host.innerHTML = ""; return; }
  const oldThread = host.querySelector("#dir-thread");
  const oldScroll = oldThread?.scrollTop || 0;
  const followBottom = !oldThread || oldThread.scrollHeight - oldThread.clientHeight - oldScroll < 100;
  let messages = suppliedMessages;
  if (!messages) {
    try { messages = (await GET(`${ctx.base}/director`)).messages; }
    catch (error) { toast(String(error.message || error), true); messages = []; }
  }
  if (!Array.isArray(messages)) messages = [];
  Director.chatStamp = directorChatStamp(messages);
  Director.chatDirty = false;
  const pending = messages.flatMap((m) => (m.actions || []).filter((a) => a.status === "proposed"));
  const examples = ctx.d.series.production_type === "movie" ? MOVIE_DIRECTOR_EXAMPLES : DIRECTOR_EXAMPLES;
  const reply = (m) => {
    const groups = new Map();
    for (const a of m.actions || []) {
      const t = directorTarget(ctx, a);
      if (!groups.has(t.key)) groups.set(t.key, { t, items: [] });
      groups.get(t.key).items.push(a);
    }
    const choices = (m.choices || []).map((choice) => `<button type="button" class="dir-choice" data-director-choice="${esc(choice.value)}" ${choice.question_id ? `data-question-id="${esc(choice.question_id)}"` : ""} ${m.answered ? "disabled" : ""}><span>${esc(choice.label)}</span>${choice.description ? `<small>${esc(choice.description)}</small>` : ""}</button>`).join("");
    const artifacts = (m.artifacts || []).map((item) => item.type === "video"
      ? `<figure class="dir-artifact"><video controls playsinline preload="metadata" src="${media(item.file)}"></video><figcaption>${esc(item.label || "Director review")}</figcaption></figure>`
      : `<figure class="dir-artifact"><img loading="lazy" src="${media(item.file)}" alt="${esc(item.label || "Director review")}"><figcaption>${esc(item.label || "Director review")}</figcaption></figure>`).join("");
    return `<div class="dir-msg bot"><p>${esc(m.content).replace(/\n/g, "<br>")}</p>${artifacts ? `<div class="dir-artifacts">${artifacts}</div>` : ""}${choices ? `<div class="dir-choices" aria-label="Director choices">${choices}</div>` : ""}${[...groups.values()].map(({ t, items }) => {
      const open = items.filter((a) => a.status === "proposed");
      return `<section class="dir-group"><header><div><b>${esc(t.label)}</b>${t.sub ? `<span>${esc(t.sub)}</span>` : ""}</div>
        ${open.length > 1 ? `<button type="button" class="dir-apply" data-apply-group="${esc(open.map((a) => a.id).join(","))}">Apply ${open.length}</button>` : ""}</header>
        <ul>${items.map((a) => directorChange(ctx, a, t)).join("")}</ul></section>`;
    }).join("")}</div>`;
  };
  const thread = messages.map((m) => m.role === "user" ? `<div class="dir-msg user"><p>${esc(m.content).replace(/\n/g, "<br>")}</p></div>` : reply(m)).join("");
  host.innerHTML = `<aside class="director-sheet ${messages.length ? "has-messages" : ""}" role="dialog" aria-label="Director" aria-modal="false">
    <header class="dir-head"><div><h2>Director</h2><p>${ctx.d.series.production_type === "movie" ? "Directs the whole film from this chat: plans, generates, and checks each shot, and asks you when a decision needs you." : "Proposes changes to this episode. Nothing changes until you apply it, and it never spends credits."}</p></div>
      ${messages.length ? `<button type="button" class="link" id="dir-clear">Clear</button>` : ""}
      ${document.body.classList.contains("movie-director-mode") ? `<a class="btn dir-tools" href="#/s/${ctx.sid}/e/${ctx.eid}/frames" title="Frames, takes and cut for this film">${ic("image")}<span>Production tools</span></a>` : `<button type="button" class="icon-btn" id="dir-close" aria-label="Close the Director">${ic("x")}</button>`}</header>
    ${ctx.d.series.production_type === "movie" ? `<section class="dir-progress" id="dir-progress" aria-live="polite"></section>` : ""}
    <div class="dir-thread" id="dir-thread">${thread || `<div class="dir-empty"><b>${ctx.d.series.production_type === "movie" ? "Direct the whole feature film, one review at a time" : "Ask for a change in your own words"}</b>
        <div class="dir-examples">${examples.map((x) => `<button type="button" class="dir-example">${esc(x)}</button>`).join("")}</div></div>`}
      ${Director.busy ? `<div class="dir-msg bot dir-thinking"><p>Thinking about it…</p></div>` : ""}
      <button type="button" class="dir-jump" id="dir-jump" hidden aria-label="Jump to the latest message">${ic("chev")}<span>Latest</span></button></div>
    ${pending.length > 1 ? `<div class="dir-applybar"><span>${pending.length} changes waiting</span><button type="button" class="primary" id="dir-apply-all">Apply all ${pending.length}</button></div>` : ""}
    <form class="dir-compose" id="dir-form"><label class="sr-only" for="dir-input">Message the Director</label>
      <textarea id="dir-input" rows="1" maxlength="8000" placeholder="${ctx.d.series.production_type === "movie" ? "Give the Director a note or answer in your own words…" : "Tell the Director what to change…"}" ${Director.busy ? "disabled" : ""}>${esc(Director.draft)}</textarea>
      <button type="submit" class="primary" id="dir-send" ${Director.busy ? "disabled" : ""}>${Director.busy ? "Thinking…" : "Send"}</button></form></aside>`;
  const threadEl = $("#dir-thread", host);
  threadEl.scrollTop = followBottom ? threadEl.scrollHeight : oldScroll;
  if (followBottom) {
    // Fonts and review media settle after the first layout; stay pinned to the newest message while they do.
    const pin = () => { if (threadEl.scrollHeight - threadEl.clientHeight - threadEl.scrollTop < 400) threadEl.scrollTop = threadEl.scrollHeight; };
    requestAnimationFrame(pin); document.fonts?.ready.then(pin);
    threadEl.querySelectorAll("img, video").forEach((m) => m.addEventListener(m.tagName === "IMG" ? "load" : "loadedmetadata", pin, { once: true }));
  }
  // Long threads on a phone: offer a one-tap way back to the newest message once you scroll up.
  const jump = $("#dir-jump", host);
  const syncJump = () => { jump.hidden = threadEl.scrollHeight - threadEl.clientHeight - threadEl.scrollTop < 240; };
  threadEl.onscroll = syncJump; syncJump();
  jump.onclick = () => threadEl.scrollTo({ top: threadEl.scrollHeight, behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
  directorKeyboardFit();
  paintDirectorProgress(host, ctx, workflow);
  const input = $("#dir-input", host);
  const fit = () => { input.style.height = "auto"; input.style.height = `${Math.min(input.scrollHeight, 160)}px`; };
  fit(); input.oninput = () => { Director.draft = input.value; fit(); };
  input.onblur = () => setTimeout(() => {
    if (Director.chatDirty && !host.contains(document.activeElement)) paintDirector(host, ctx, ctx.e.movie_director);
  }, 250);
  const applyOne = async (id) => {
    try { const r = await POST(`${ctx.base}/director/apply`, { id }); if (r.job) toast("Re-planning in the background (Activity)."); return true; }
    catch (error) { toast(String(error.message || error), true); return false; }
  };
  const applyMany = async (button, ids) => {
    button.disabled = true; button.textContent = "Applying…";
    for (const id of ids) if (!await applyOne(id)) break;
    if (typeof route === "function") route();
  };
  host.querySelectorAll("[data-apply]").forEach((b) => b.onclick = () => applyMany(b, [b.dataset.apply]));
  host.querySelectorAll("[data-apply-group]").forEach((b) => b.onclick = () => applyMany(b, b.dataset.applyGroup.split(",")));
  const all = $("#dir-apply-all", host);
  if (all) all.onclick = () => applyMany(all, pending.map((a) => a.id));
  host.querySelectorAll(".dir-more").forEach((b) => b.onclick = () => { const p = b.previousElementSibling; p.classList.toggle("clamp"); b.textContent = p.classList.contains("clamp") ? "More" : "Less"; });
  host.querySelectorAll(".dir-example").forEach((b) => b.onclick = () => { input.value = Director.draft = b.textContent; fit(); input.focus(); });
  const clear = $("#dir-clear", host);
  if (clear) clear.onclick = async () => { if (await ask("Clear this conversation? Changes you already applied stay.", "Clear")) { await POST(`${ctx.base}/director/clear`, {}); paintDirector(host, ctx); } };
  const close = () => {
    if (document.body.classList.contains("movie-director-mode")) { location.hash = `#/s/${ctx.sid}/e/${ctx.eid}/story`; return; }
    Director.open = false; paintDirector(host, ctx); const t = $("#director-toggle"); if (t) { t.classList.remove("on"); t.setAttribute("aria-expanded", "false"); t.focus(); }
  };
  const closeButton = $("#dir-close", host);
  if (closeButton) closeButton.onclick = close;
  host.querySelector(".director-sheet").onkeydown = (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };
  const send = async (e) => {
    e?.preventDefault();
    const text = input.value.trim();
    if (!text || Director.busy) return;
    Director.busy = true; Director.draft = ""; paintDirector(host, ctx);
    try {
      await POST(`${ctx.base}/director/chat`, { message: text });
      if (ctx.d.series.production_type === "movie") {
        try { ctx.e.movie_director = await POST(`${ctx.base}/movie-director/pulse`, {}); }
        catch { /* The status poll will reconnect and reconcile production. */ }
      }
    }
    catch (error) { Director.draft = text; toast(String(error.message || error), true); }
    Director.busy = false; paintDirector(host, ctx);
  };
  host.querySelectorAll("[data-director-choice]").forEach((button) => button.onclick = async () => {
    if (Director.busy) return;
    if (button.dataset.questionId) {
      button.disabled = true;
      try { ctx.e.movie_director = await POST(`${ctx.base}/movie-director/respond`, { question_id: button.dataset.questionId, choice_id: button.dataset.directorChoice }); }
      catch (error) { toast(String(error.message || error), true); button.disabled = false; return; }
      Director.movieStateAt = ctx.e.movie_director?.updated_at || "";
      await paintDirector(host, ctx, ctx.e.movie_director);
      return;
    }
    input.value = button.dataset.directorChoice || "";
    send();
  });
  $("#dir-form", host).onsubmit = send;
  input.onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing && !matchMedia("(pointer: coarse)").matches) send(e); };
  if (!messages.length && !Director.busy) input.focus({ preventScroll: true });
}

async function openMovieDirectorForShot(ctx, shotId, asset) {
  Director.open = true;
  Director.draft = `For movie shot ${shotId}, the ${asset} needs this change: `;
  await paintDirector(document.querySelector("#director-panel"), ctx);
  const toggle = document.querySelector("#director-toggle");
  if (toggle) { toggle.classList.add("on"); toggle.setAttribute("aria-expanded", "true"); }
  requestAnimationFrame(() => {
    const input = document.querySelector("#dir-input");
    if (input) { input.focus(); input.setSelectionRange(input.value.length, input.value.length); }
  });
}

async function viewEpisode(view, sid, eid, tab, filmSection = "story") {
  const [d, e] = await Promise.all([getSeries(sid), GET(`/api/s/${sid}/e/${eid}`)]);
  const ctx = { sid, eid, d, e, base: `/api/s/${sid}/e/${eid}`, chars: d.bible.characters, locs: d.bible.locations, filmSection };
  const movieDirectorPage = d.series.production_type === "movie" && tab === "director";
  document.body.classList.toggle("movie-director-mode", movieDirectorPage);
  Director.open = movieDirectorPage;
  Director.movieStateAt = e.movie_director?.updated_at || "";
  crumbs([[d.series.name, `#/s/${sid}`], [e.title, null]]);
  view.innerHTML = `<div id="ep-head"></div><div id="director-panel"></div><div id="tab"></div>`;
  const paintHead = () => {
    const e = ctx.e, g = e.gates || {};
    const done = { film: !!e.film?.output?.file, story: e.shots.length > 0 || (e.scenes || []).length > 0, shots: !!g.shots, frames: !!g.frames, animatic: !!g.animatic, takes: !!g.takes, cut: !!(e.outputs && e.outputs.final) };
    const nDone = Object.values(done).filter(Boolean).length;
    $("#ep-head").innerHTML = `
    <div class="page-head"><div class="grow"><h1>${esc(e.title)}</h1>
      <div class="row sub"><span class="chip">${e.shots.length} shots</span><span class="chip">runtime ${fmtSec(e._runtime)}</span><span class="chip">est. render ${fmtSec(e._estimate_s)} at ${e._settings.takes_per_shot} takes/shot</span><span class="chip ${nDone === TABS.length ? "good" : "accent"}">${nDone}/${TABS.length} stages done</span></div></div></div>
    ${planNotices(e)}
    ${ELEMENT_TABS.includes(tab) ? `<div id="ep-elements">${ELEMENTS_HTML[ctx.eid] ?? ELEMENTS_PLACEHOLDER}</div>` : ""}
    <nav class="tabs" aria-label="Episode stages">${TABS.map(([k, label, gate, short], i) => `<a href="#/s/${sid}/e/${eid}/${k}" class="${k === tab ? "on" : ""} ${done[k] ? "done" : ""}" ${k === tab ? 'aria-current="page"' : ""}><span class="n">${done[k] ? ic("check") : i + 1}</span><span class="tl">${label.replace(/^\d+\.\s*/, "")}</span><span class="ts">${short}</span>${gate && g[gate] ? `<span class="gate chip good">approved</span>` : ""}</a>`).join("")}</nav>
    <div class="progress"><div style="width:${Math.round((nDone / TABS.length) * 100)}%"></div></div>`;
    paintElements($("#ep-elements"), ctx);
    // The Director button lives in the sticky top bar, so it stays in reach however far the page is scrolled.
    const toggle = $("#director-toggle");
    toggle.hidden = false;
    toggle.classList.toggle("on", Director.open);
    toggle.setAttribute("aria-expanded", String(Director.open));
    toggle.onclick = () => { Director.open = !Director.open; paintHead(); paintDirector($("#director-panel"), ctx); };
    pageMenu($("#ep-head"), [["Clone episode…", () => cloneEpisode(sid, eid, e.title)], ["Delete episode…", async () => {
      if (await ask(`Delete episode ${ctx.e.title}? Files are kept in a .deleted folder.`, "Delete", true)) {
        await api("DELETE", ctx.base); location.hash = `#/s/${sid}`;
      }
    }, true]]);
  };
  paintHead();
  paintDirector($("#director-panel"), ctx);
  if (!movieDirectorPage) document.body.classList.add("has-stepper");  // phones: the stage stepper takes the bottom bar
  const el = $("#tab");
  // Keep the Takes editor available for existing episodes; other legacy tabs land on the read-only converter view.
  const legacyEpisode = !movieDirectorPage && tab !== "takes" && e.shots?.length && !e.film?.scenes?.length;
  const fn = { film: tabFilm, story: tabStory, shots: tabShots, frames: tabFrames, animatic: tabAnimatic, takes: tabTakes, cut: tabCut }[tab] || tabStory;
  if (legacyEpisode) {
    const rows = e.shots.map((shot, i) => {
      const candidates = shot.frame?.candidates || [], frame = candidates[shot.frame?.selected] || (shot.first_frame ? { file: shot.first_frame } : null);
      const takes = shot.takes?.items || [], take = takes[shot.takes?.selected] || null;
      return `<article class="card"><h3>${i + 1}. ${esc(shot.action || shot.id)}</h3><p class="muted small">${esc(shot.id)} · ${fmtSec(shot.duration_s || 0)} · ${esc(shot.framing || "")}</p><div class="row">${frame?.file ? `<img class="film-costume-thumb" src="${media(frame.file)}" alt="Selected first frame">` : `<span class="muted">No selected picture</span>`}${take?.file ? `<video class="film-video" controls playsinline preload="metadata" src="${media(take.file)}"></video>` : `<span class="muted">No selected take</span>`}</div></article>`;
    }).join("");
    el.innerHTML = `<section class="card"><h2>Legacy episode · read-only</h2><p>This episode still uses the per-shot format. Convert it to Film to edit it here. A backup is written before conversion, and the original episode data stays attached for rollback.</p><button class="primary" id="convert-film">Convert to Film</button><p class="muted small">${e.shots.length} shots will become beats. Selected pictures and takes will be kept.</p></section><div class="film-scene-list">${rows}</div>`;
    $("#convert-film").onclick = async () => {
      if (!(await ask(`Back up and convert ${e.title} to Film? The original episode data will remain available.`, "Convert to Film", true))) return;
      try { await POST(`${ctx.base}/convert_film`, {}); location.hash = `#/s/${sid}/e/${eid}/film`; }
      catch (error) { toast(String(error.message || error), true); }
    };
  } else if (!movieDirectorPage) await fn(el, ctx);
  else {
    Director.moviePoll = setInterval(async () => {
      if (!location.hash.includes(`/e/${encodeURIComponent(eid)}/director`)) { clearInterval(Director.moviePoll); Director.moviePoll = null; return; }
      if (Director.moviePollBusy) return;
      Director.moviePollBusy = true;
      try {
        const state = await POST(`${ctx.base}/movie-director/pulse`, {});
        if (!location.hash.includes(`/e/${encodeURIComponent(eid)}/director`)) return;
        ctx.e.movie_director = state;
        Director.movieStateAt = state.updated_at || Director.movieStateAt;
        const host = $("#director-panel");
        paintDirectorProgress(host, ctx, state);
        const messages = (await GET(`${ctx.base}/director`)).messages || [];
        if (directorChatStamp(messages) !== Director.chatStamp) {
          if (document.activeElement?.id === "dir-input") Director.chatDirty = true;
          else await paintDirector(host, ctx, state, messages);
        }
      } catch {
        const status = $("#dir-progress", $("#director-panel"));
        if (status) status.innerHTML = `<div class="dir-progress-top"><b>Reconnecting to the Director…</b><span>Progress is saved</span></div><div class="dir-progress-track"><i class="indeterminate"></i></div>`;
      } finally { Director.moviePollBusy = false; }
    }, 2500);
  }
  const bulkRoot = () => (tab === "takes" ? $("#take-library", el) : el);
  const setupBulk = () => {
    if (tab !== "frames" && tab !== "takes") return;
    bulkSelect(bulkRoot(), "[data-rm]", async targets => {
      const items = {};
      for (const t of targets) (items[t.dataset.shot] ||= []).push(+t.dataset.rm);
      await POST(`${ctx.base}/delete_assets`, {kind: tab === "frames" ? "frame" : "take", items});
    }, reload, tab === "frames" ? "frames" : "takes");
  };
  setupBulk();
  // Soft reload: fetch the episode again and repaint only what changed. The page, the scroll position, open panels,
  // playing videos and the timeline editor (with its undo history) stay as they are.
  if (["frames", "takes", "animatic"].includes(tab)) {
    let chain = Promise.resolve();
    const run = async () => {
      let fresh;
      try { fresh = await GET(ctx.base); } catch { return route(); }
      const old = ctx.e;
      if (fresh.shots.length !== old.shots.length || fresh.shots.some((s, i) => s.id !== old.shots[i].id)) return route();  // shots added or removed
      // A render can finish while the user has unsaved prompt/cast edits. Merge generated
      // assets into the live shots without replacing those edits, so candidates appear
      // automatically and the composer stays intact.
      if (App.dirty) {
        // Fields the Frames/Takes buttons save at once (not the shot editor): a Motion pick must show without a reload.
        const assetFields = ["frame", "takes", "end_frame", "motion_preset", "motion_ref", "motion_ref_start", "_motion_prompt"];
        const changed = [];
        fresh.shots.forEach((serverShot, i) => {
          const localShot = old.shots[i];
          let updated = false;
          for (const field of assetFields) {
            if (JSON.stringify(localShot[field]) !== JSON.stringify(serverShot[field])) {
              localShot[field] = serverShot[field]; updated = true;
            }
          }
          if (updated) changed.push(localShot.id);
        });
        if (changed.length && ctx.repaint) ctx.repaint(changed);
        return;
      }
      const changed = fresh.shots.filter((s, i) => JSON.stringify(s) !== JSON.stringify(old.shots[i])).map((s) => s.id);
      old.shots.splice(0, old.shots.length, ...fresh.shots);  // same arrays and object, so open handlers see the new data
      const { shots: _ignored, ...rest } = fresh; Object.assign(old, rest);
      paintHead();
      if (ctx.repaint) {
        ctx.repaint(changed);
        const root = bulkRoot();
        if (root) { $$(".bulk-actions, .bulk-check", root).forEach((x) => x.remove()); root.classList.remove("bulk-off"); App.selecting = false; setupBulk(); }
      }
      $$("[data-gate]", el).forEach((b) => { b.outerHTML = gateBtn(ctx, b.dataset.gate, b.dataset.label); });
      const overall = $("#claude-overall", el); if (overall) overall.innerHTML = claudeOverall(ctx.e);
      App.timelineEditor?.draw();
    };
    App.soft = () => (chain = chain.then(run, run));
  }
}

const reload = () => (App.soft ? App.soft() : route());
async function setGate(ctx, gate, value) { await POST(`${ctx.base}/gate`, { gate, value }); toast(value ? "Approved." : "Gate reopened."); reload(); }
/** Frame-source values for the shot editor: local sources, the cloud image models, and the current value. */
function frameSourceValues(cur) {
  const v = ["", "flux_lora", "zimage", "qwen_refs", "qwen_2511", ...(App.ai?.choices.image || []).map((c) => c.source), "auto", "upload"];
  if (cur && !v.includes(cur)) v.push(cur);
  return v;
}
const isOpenArtMcpImageSource = (source) => String(source || "").startsWith("openart_mcp_image:");
const openArtImagePrefs = () => { try { return JSON.parse(localStorage.getItem("rw-openart-image-options") || "{}"); } catch { return {}; } };
const saveOpenArtImagePrefs = (options) => localStorage.setItem("rw-openart-image-options", JSON.stringify(options));
const charName = (ctx, id) => ctx.chars[id]?.name || `${id} (missing from bible)`;
const selFrame = (sh) => (sh.frame.selected != null ? sh.frame.candidates[sh.frame.selected] : null);
const gateBtn = (ctx, gate, label) => ctx.e.gates[gate]
  ? `<button data-gate="${gate}" data-label="${esc(label)}" data-val="0">Reopen ${label}</button>`
  : `<button class="primary" data-gate="${gate}" data-label="${esc(label)}" data-val="1">Approve ${label}</button>`;

/** Replace just the cards that changed. Untouched cards keep their DOM, scroll position and playing video. */
// Frame and take cards fold to their header, like the shot list. They start folded; what you open stays open
// across repaints and reloads of the tab.
const openCards = { frames: new Set(), takes: new Set() };
function groupShotsByScene(shots, scenes) {
  const byId = new Map((scenes || []).map((scene) => [scene.id, scene]));
  const groups = new Map();
  for (const shot of shots) {
    const id = shot.scene_id || "__unassigned__";
    if (!groups.has(id)) groups.set(id, { id, scene: byId.get(id), shots: [] });
    groups.get(id).shots.push(shot);
  }
  const ordered = (scenes || []).map((scene) => groups.get(scene.id)).filter(Boolean);
  for (const [id, group] of groups) if (id === "__unassigned__" || !byId.has(id)) ordered.push(group);
  return ordered;
}
const foldBtn = (kind, id) => { const on = openCards[kind].has(id);
  return `<button class="sr-toggle" data-card-fold="${esc(id)}" aria-expanded="${on}" aria-label="${on ? "Collapse" : "Expand"} ${esc(id)}">${ic("chev")}</button>`; };
const foldAllLabel = (kind) => (openCards[kind].size ? "Collapse all" : "Expand all");
// Wire the per-card toggles and the "Expand all" button. Returns true when the click was a fold click.
function foldClick(ev, el, ctx, kind, list, make) {
  const t = ev.target.closest("[data-card-fold]"), all = ev.target.closest("[data-fold-all]");
  if (!t && !all) return false;
  const set = openCards[kind];
  if (t) { const id = t.dataset.cardFold; set.has(id) ? set.delete(id) : set.add(id); repaintCards(list, ctx, [id], make); }
  else { const ids = ctx.e.shots.map((s) => s.id); if (set.size) set.clear(); else ids.forEach((id) => set.add(id)); repaintCards(list, ctx, ids, make); }
  $$("[data-fold-all]", el).forEach((b) => { b.textContent = foldAllLabel(kind); });
  return true;
}
function repaintCards(root, ctx, ids, make) {
  if (!root) return;
  for (const id of ids) {
    const shot = ctx.e.shots.find((s) => s.id === id), card = $(`[data-card="${CSS.escape(id)}"]`, root);
    if (!(shot && card)) continue;
    // Keep the panels the user opened (Shot settings, motion prompt): a redraw after picking a Motion folded
    // them shut, so the new choice was out of sight and looked like it had not been applied.
    const open = [...card.querySelectorAll("details")].map((d) => d.open);
    card.outerHTML = make(ctx, shot);
    const fresh = $(`[data-card="${CSS.escape(id)}"]`, root);
    if (fresh) [...fresh.querySelectorAll("details")].forEach((d, i) => { if (open[i]) d.open = true; });
  }
}

// ── 1. Story ────────────────────────────────────────────────────────────
async function tabStory(el, ctx) {
  const { e } = ctx;
  const nChars = Object.keys(ctx.chars).length, nLocs = Object.keys(ctx.locs).length;
  el.innerHTML = `
    <div class="card">
      <label>Title</label><input id="title" value="${esc(e.title)}" style="width:100%">
      <label>Story - a script (INT./EXT. headings, NAME: dialogue) or plain prose</label>
      <textarea id="story" class="story-text">${esc(e.story)}</textarea>
      <div class="row story-save"><button id="save">Save</button><span class="muted small" id="story-count"></span></div>
    </div>
    ${e.source_video_analysis?.source ? `<div class="card"><b>Analyzed source video</b><p class="muted small">${esc(e.source_video_analysis.filename || "Source video")}${e.source_video_analysis.video?.durationSeconds ? ` · ${fmtDur(e.source_video_analysis.video.durationSeconds)}` : ""}</p><a class="btn" href="${media(e.source_video_analysis.source)}" download>Download source video</a></div>` : ""}
    <div class="card story-flow">
      <div class="flow-steps">
        <button class="${e.scenes.length ? "" : "primary"}" id="plan-cards" title="Story spine (theme, arcs, setups and payoffs, continuity) and one card per scene">1. Write spine and scene cards</button>
        <button class="${e.spine && !e.shots.length ? "primary" : ""}" id="plan-shots" ${e.spine ? "" : "disabled title=\"Write the spine and scene cards first\""} title="Design the shots from the cards, then a script-supervisor review">2. Plan shots from the cards</button>
        ${e.shots.length ? `<a class="btn primary" href="#/s/${ctx.sid}/e/${ctx.eid}/shots">Review ${pl(e.shots.length, "shot")} →</a>` : ""}
      </div>
      <div class="row flow-more">
        <label class="row small" style="margin:0;gap:6px">Write with ${textPicker("plan-model", "planner", "Model that writes the bible draft, scenes and shots")}</label>
        <button id="draft">Draft bible from story</button>
        <button id="plan" title="The older one-step planner">Quick plan</button>
        <span class="muted small grow">Bible: ${nChars} characters, ${nLocs} locations. The planner may only use bible ids.</span>
      </div>
    </div>
    ${!nLocs ? `<div class="notice">The bible has no locations yet. Use "Draft bible from story", review the drafts, then plan.</div>` : ""}
    ${e.spine ? `<h2>Story spine</h2><div class="card"><b>${esc(e.spine.logline || "")}</b><div class="muted">Theme: ${esc(e.spine.theme || "")}</div>
      ${(e.spine.characters || []).map((c) => `<div class="small"><b>${esc(charName(ctx, c.id))}</b> wants ${esc(c.want)}; needs ${esc(c.need)}${c.secret ? `; secret: ${esc(c.secret)}` : ""}. <span class="muted">${esc(c.arc || "")}</span></div>`).join("")}
      ${(e.spine.setups || []).length ? `<h3>Setups and payoffs</h3>${e.spine.setups.map((x) => `<div class="small"><b>${esc(x.what)}</b>: ${esc(x.planted)} <span class="muted">→</span> ${esc(x.payoff)}</div>`).join("")}` : ""}</div>` : ""}
    ${e.scenes.length ? `<h2>Scene cards</h2>${e.scenes.map((s) => `<div class="card"><b>${esc(s.id)}</b> · ${esc(ctx.locs[s.location_id]?.name || s.location_id)} ${esc(s.time_of_day || "")}${s.turn ? ` <span class="chip">${esc(s.turn)}</span>` : ""}
      <div class="muted">${esc(s.summary)}</div>${s.purpose ? `<div class="small"><b>Purpose:</b> ${esc(s.purpose)}</div>` : ""}
      ${(s.entrances || []).length || (s.exits || []).length ? `<div class="small muted">In: ${esc((s.entrances || []).join("; ") || "-")} · Out: ${esc((s.exits || []).join("; ") || "-")}</div>` : ""}
      <div class="small muted">${(s.characters || []).map((c) => esc(charName(ctx, c.id) + (c.outfit ? ` (${c.outfit})` : ""))).join(", ")}</div></div>`).join("")}` : ""}
    ${(e.review || []).length ? `<details><summary>Script supervisor: ${e.review.length} fixes</summary>${e.review.map((x) => `<div class="small">${esc(x)}</div>`).join("")}</details>` : ""}`;
  const save = () => PUT(`${ctx.base}/story`, { title: $("#title").value, story: $("#story").value });
  const count = () => { const t = $("#story").value.trim(); $("#story-count").textContent = t ? `${t.split(/\s+/).length} words` : ""; };
  count();
  $("#story").oninput = () => { App.dirty = true; count(); };
  $("#title").oninput = () => { App.dirty = true; };
  $("#save").onclick = async () => { await save(); App.dirty = false; toast("Saved."); };
  saveShortcut(() => $("#save").click());
  const writer = () => ({ model: $("#plan-model")?.value || "" });
  $("#draft").onclick = async () => { await save(); App.dirty = false; await startJob(`${ctx.base}/draft_bible`, writer()); };
  $("#plan-cards").onclick = async () => {
    if (e.scenes.length && !(await ask("Rewrite the spine and scene cards? The current cards are replaced.", "Rewrite", true))) return;
    await save(); App.dirty = false; await startJob(`${ctx.base}/plan_cards`, writer());
  };
  $("#plan-shots").onclick = async () => {
    if (e.shots.length && !(await ask("Replace the whole shot list with shots designed from these cards? Existing frames and takes stay on disk but are detached.", "Replace", true))) return;
    await startJob(`${ctx.base}/plan_shots`, writer());
  };
  $("#plan").onclick = async () => {
    if (e.shots.length && !(await ask("Replace the whole shot list? Existing frames and takes stay on disk but are detached.", "Replace", true))) return;
    await save(); App.dirty = false; await startJob(`${ctx.base}/plan`, writer());
  };
  App.refreshers.push(reload);
}

// ── 2. Shot list ────────────────────────────────────────────────────────
function textToChars(t) {
  return t.split(",").map((x) => x.trim()).filter(Boolean).map((x) => { const [id, position, outfit] = x.split(":").map((y) => (y || "").trim()); return { id, position: position || "", outfit: outfit || "" }; });
}
// Dialogue lines: "speaker [acting direction]: line" (the direction is optional)
function textToDlg(t) {
  return t.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const i = l.indexOf(":"); if (i < 0) return { speaker: "", line: l };
    const head = l.slice(0, i).trim(), m = head.match(/^(.*?)\s*\[([^\]]*)\]$/);
    const d = { speaker: (m ? m[1] : head).trim(), line: l.slice(i + 1).trim() };
    if (m && m[2].trim()) d.emotion = m[2].trim();
    return d;
  });
}

function entityMentionPicker(root, entities, onChoose) {
  const highlightMentionFields = () => {
    const known = new Set(entities().flatMap((item) => [item.name, item.id].filter(Boolean).map((value) => String(value).toLocaleLowerCase())));
    root.querySelectorAll("textarea[data-entity-mentions]").forEach((field) => {
      let editor = field.parentElement?.classList.contains("mention-editor") ? field.parentElement : null;
      if (!editor) {
        editor = document.createElement("div"); editor.className = "mention-editor";
        field.before(editor);
        const mirror = document.createElement("div"); mirror.className = "mention-highlight"; mirror.setAttribute("aria-hidden", "true");
        editor.append(mirror, field);
      }
      const mirror = editor.querySelector(".mention-highlight"), style = getComputedStyle(field);
      ["fontFamily", "fontSize", "fontWeight", "fontStyle", "lineHeight", "letterSpacing", "wordSpacing", "textAlign", "textIndent", "textTransform", "fontKerning", "fontFeatureSettings", "paddingTop", "paddingRight", "paddingBottom", "paddingLeft", "borderTopWidth", "borderRightWidth", "borderBottomWidth", "borderLeftWidth", "borderRadius", "boxSizing", "tabSize"].forEach((key) => { mirror.style[key] = style[key]; });
      // Copying border widths alone leaves border-style "none", which collapses them to 0 and shifts the text.
      mirror.style.borderStyle = "solid"; mirror.style.borderColor = "transparent";
      mirror.style.width = `${field.offsetWidth}px`; mirror.style.height = `${field.offsetHeight}px`;
      // The textarea's scrollbar narrows its text box; the mirror has none, so pad it by the same amount or lines wrap differently.
      const bars = field.offsetWidth - field.clientWidth - parseFloat(style.borderLeftWidth) - parseFloat(style.borderRightWidth);
      mirror.style.paddingRight = `${parseFloat(style.paddingRight) + Math.max(0, bars)}px`;
      const text = field.value;
      let html = "", cursor = 0;
      for (const match of text.matchAll(/@[\w-]+/gu)) {
        const token = match[0], start = match.index, name = token.slice(1), before = text[start - 1] || "";
        html += esc(text.slice(cursor, start));
        html += (!before || !/[\w-]/u.test(before)) && known.has(name.toLocaleLowerCase())
          ? `<span class="entity-mention-link">${esc(token)}</span>` : esc(token);
        cursor = start + token.length;
      }
      html += esc(text.slice(cursor)) + "\u200b";
      if (mirror.dataset.rendered !== html) { mirror.innerHTML = html; mirror.dataset.rendered = html; }
      mirror.scrollTop = field.scrollTop; mirror.scrollLeft = field.scrollLeft;
      if (!field.dataset.mentionHighlightBound) {
        field.dataset.mentionHighlightBound = "1";
        field.addEventListener("input", highlightMentionFields);
        field.addEventListener("scroll", highlightMentionFields, { passive: true });
        if (window.ResizeObserver) new ResizeObserver(highlightMentionFields).observe(field);
      }
    });
  };
  const observer = new MutationObserver((records) => {
    if (records.some((record) => !record.target.closest?.(".mention-highlight"))) highlightMentionFields();
  });
  observer.observe(root, { childList: true, subtree: true });
  highlightMentionFields();
  const menu = document.createElement("div");
  menu.className = "entity-mention-menu";
  menu.hidden = true;
  document.body.append(menu);
  let target = null, range = null, matches = [], active = 0;
  const close = () => { menu.hidden = true; target = null; range = null; };
  const update = (field) => {
    if (!field || field.tagName !== "TEXTAREA") return close();
    const caret = field.selectionStart, before = field.value.slice(0, caret);
    const found = before.match(/(^|\s)@([\w-]*)$/u);
    if (!found) return close();
    target = field;
    range = { start: caret - found[2].length - 1, end: caret };
    const query = found[2].toLocaleLowerCase();
    matches = entities().filter((item) => {
      const name = String(item.name || "").toLocaleLowerCase(), id = String(item.id || "").toLocaleLowerCase();
      return !query || name.includes(query) || id.includes(query);
    }).slice(0, 10);
    if (!matches.length) return close();
    active = 0;
    menu.innerHTML = matches.map((item, i) => `<button type="button" class="entity-mention-option ${i === active ? "active" : ""}" data-mention-index="${i}"><span>${esc(item.name)}</span><small>${item.kind === "character" ? "Character" : "Location"}</small></button>`).join("");
    const rect = field.getBoundingClientRect();
    menu.style.left = `${Math.max(8, Math.min(rect.left, innerWidth - 300))}px`;
    menu.style.top = `${Math.min(rect.bottom + 4, innerHeight - 220)}px`;
    menu.hidden = false;
  };
  const choose = (index) => {
    if (!target || !range || !matches[index]) return;
    const field = target, item = matches[index];
    const token = /^[\w-]+$/u.test(item.name) ? item.name : item.id;
    const next = `${field.value.slice(0, range.start)}@${token} ${field.value.slice(range.end)}`;
    const caret = range.start + token.length + 2;
    field.value = next;
    field.setSelectionRange(caret, caret);
    field.dispatchEvent(new Event("input", { bubbles: true }));
    close();
    onChoose(item, field, caret);
  };
  root.addEventListener("input", (ev) => { if (ev.target.matches("[data-entity-mentions]")) update(ev.target); });
  root.addEventListener("click", (ev) => { if (ev.target.matches("[data-entity-mentions]")) update(ev.target); });
  root.addEventListener("keydown", (ev) => {
    if (ev.target !== target || menu.hidden) return;
    if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
      ev.preventDefault(); active = (active + (ev.key === "ArrowDown" ? 1 : matches.length - 1)) % matches.length;
      menu.querySelectorAll(".entity-mention-option").forEach((button, i) => button.classList.toggle("active", i === active));
    } else if (ev.key === "Enter" || ev.key === "Tab") { ev.preventDefault(); choose(active); }
    else if (ev.key === "Escape") close();
  });
  menu.addEventListener("mousedown", (ev) => {
    const button = ev.target.closest("[data-mention-index]");
    if (button) { ev.preventDefault(); choose(+button.dataset.mentionIndex); }
  });
  document.addEventListener("click", (ev) => { if (!menu.contains(ev.target) && !root.contains(ev.target)) close(); });
}

function projectMentionEntities(ctx) {
  return [...Object.entries(ctx.chars || {}).map(([id, item]) => ({ kind: "character", id, name: item.name || id })),
    ...Object.entries(ctx.locs || {}).map(([id, item]) => ({ kind: "location", id, name: item.name || id }))];
}

async function tabShots(el, ctx) {
  const shots = JSON.parse(JSON.stringify(ctx.e.shots));
  const locIds = Object.keys(ctx.locs);
  // Shot cards fold to a one-line summary. Phones start folded, desktops open; the choice survives re-renders.
  const open = new Set(matchMedia("(max-width: 700px)").matches ? [] : shots);
  const summary = (sh) => {
    const who = (sh.characters || []).map((c) => charName(ctx, c.id)).join(", ");
    const n = (sh.dialogue || []).length;
    return `<span class="sr-sum">${esc(sh.framing || "")}${who ? " · " + esc(who) : ""}${n ? ` · ${pl(n, "line")}` : ""}</span>
      <span class="sr-sum-action">${esc(sh.action || "No action yet")}</span>`;
  };
  const sel = (f, i, v, opts, labels) => `<select data-i="${i}" data-f="${f}">${opts.map((o, k) => `<option value="${esc(o)}" ${o === (v || "") ? "selected" : ""}>${esc(labels ? labels[k] : o || "inherit")}</option>`).join("")}</select>`;
  const known = (f, i, value, values, labels) => {
    const vals = [...values], labs = labels ? [...labels] : vals.map((x) => x);
    if (value && !vals.includes(value)) { vals.push(value); labs.push(String(value)); }
    return vals.length ? sel(f, i, value, vals, labs) : `<input data-i="${i}" data-f="${f}" value="${esc(value)}">`;
  };
  const sceneIdsFor = (sh) => {
    const ids = ctx.e.scenes.map((s) => s.id);
    if (sh.scene_id && !ids.includes(sh.scene_id)) ids.unshift(sh.scene_id);
    return ids.length ? ids : [sh.scene_id || "S01"];
  };
  const sceneField = (sh, i) => ctx.e.scenes.length
    ? known("scene_id", i, sh.scene_id, sceneIdsFor(sh), sceneIdsFor(sh).map((id) => {
        const sc = ctx.e.scenes.find((s) => s.id === id);
        return sc?.summary ? `${id} · ${sc.summary}` : id;
      }))
    : `<input data-i="${i}" data-f="scene_id" value="${esc(sh.scene_id)}">`;
  const todValues = (sh) => {
    const vals = Object.keys(ctx.locs[sh.location_id]?.variants || {});
    const sc = ctx.e.scenes.find((s) => s.id === sh.scene_id);
    if (sc?.time_of_day && !vals.includes(sc.time_of_day)) vals.push(sc.time_of_day);
    if (sh.time_of_day && !vals.includes(sh.time_of_day)) vals.push(sh.time_of_day);
    return vals.length ? vals : ["day"];
  };
  const cameraValues = () => [...new Set([...CAMERAS, ...shots.map((s) => s.camera).filter((c) => c && c !== "__custom__")])];
  const cameraField = (sh, i) => {
    const vals = cameraValues();
    const custom = !!sh._camera_custom || (sh.camera && !vals.includes(sh.camera));
    return known("camera", i, custom ? "__custom__" : sh.camera, ["", ...vals, "__custom__"], ["—", ...vals, "Custom…"])
      + (custom ? `<input data-i="${i}" data-f="camera_text" value="${esc(sh.camera)}" placeholder="Describe the camera">` : "");
  };
  const castEditor = (sh, i) => {
    const used = new Set((sh.characters || []).map((c) => c.id));
    const addable = Object.keys(ctx.chars).filter((id) => !used.has(id));
    const rows = (sh.characters || []).map((c, k) => {
      const ch = ctx.chars[c.id];
      const outfits = Object.keys(ch?.outfits || {});
      if (!outfits.length) outfits.push(ch?.default_outfit || c.outfit || "default");
      return `<div class="pick-row"><span class="pick-name">${esc(charName(ctx, c.id))}</span>
        ${known(`cast.${k}.position`, i, c.position || "center", POSITIONS)}
        ${known(`cast.${k}.outfit`, i, c.outfit || ch?.default_outfit || outfits[0], outfits)}
        <button type="button" class="link danger" data-cast-del="${i}" data-k="${k}">remove</button></div>`;
    }).join("");
    const add = addable.length
      ? `<select data-cast-add="${i}" aria-label="Add character"><option value="">Add character…</option>${addable.map((id) => `<option value="${esc(id)}">${esc(charName(ctx, id))}</option>`).join("")}</select>`
      : (Object.keys(ctx.chars).length ? `<span class="muted small">Everyone in the bible is already in this shot.</span>` : `<span class="muted small">Add characters to the project bible first.</span>`);
    return `<div class="pick-list">${rows}${add}</div>`;
  };
  const speakerIds = (line) => {
    const ids = Object.keys(ctx.chars);
    if (line?.speaker && !ids.includes(line.speaker)) ids.unshift(line.speaker);
    return ids;
  };
  const dlgEditor = (sh, i) => {
    const rows = (sh.dialogue || []).map((d, k) => {
      const ids = speakerIds(d);
      return `<div class="pick-row dlg">
        ${ids.length ? known(`dlg.${k}.speaker`, i, d.speaker, ids, ids.map((id) => charName(ctx, id))) : `<input data-i="${i}" data-f="dlg.${k}.speaker" value="${esc(d.speaker)}" placeholder="Speaker">`}
        <input data-i="${i}" data-f="dlg.${k}.line" value="${esc(d.line)}" placeholder="Line" aria-label="Line">
        <input data-i="${i}" data-f="dlg.${k}.emotion" value="${esc(d.emotion || "")}" placeholder="Acting direction" aria-label="Acting direction">
        <button type="button" class="link danger" data-dlg-del="${i}" data-k="${k}">remove</button></div>`;
    }).join("");
    return `<div class="pick-list">${rows}<button type="button" class="link" data-dlg-add="${i}">Add line</button></div>`;
  };
  const ffControl = (sh, i, kind, index, key, value) => {
    const path = `first_frame.${kind}.${index}.${key}`;
    if (kind === "subjects" && FF_ENUMS[key]) return known(path, i, value, FF_ENUMS[key], FF_ENUMS[key].map((v) => v.replaceAll("_", " ")));
    if (kind === "subjects" && key === "gaze_target") {
      const subjects = sh.first_frame.subjects || [], props = sh.first_frame.props || [];
      const vals = [...subjects.map((s) => s.id), ...props.map((p) => p.id), "offscreen", "camera"];
      const labels = [...subjects.map((s) => charName(ctx, s.id)), ...props.map((p) => (p.id || "").replaceAll("_", " ")), "offscreen", "camera"];
      return known(path, i, value, vals, labels);
    }
    if (kind === "props" && key === "holder") {
      const subjects = sh.first_frame.subjects || [];
      return known(path, i, value || "none", [...subjects.map((s) => s.id), "none"], [...subjects.map((s) => charName(ctx, s.id)), "none"]);
    }
    if (kind === "props" && key === "id") {
      const ids = (ctx.d.bible.props || []).map((p) => p.id).filter(Boolean);
      return ids.length ? known(path, i, value, ids) : `<input data-i="${i}" data-f="${path}" value="${esc(value)}">`;
    }
    return `<input data-i="${i}" data-f="${path}" value="${esc(value ?? "")}">`;
  };
  const blankSubject = (id) => ({
    id, position: "center", depth: "midground", space: "inside", zone: "center of frame", pose: "standing",
    facing: "toward camera", gaze_target: "camera", gaze_direction: "forward", expression: "neutral",
    visibility: "full_body", wardrobe_state: "as dressed",
  });
  const syncCast = (sh) => {
    if (!sh.first_frame) return;
    const ids = (sh.characters || []).map((c) => c.id);
    const byId = Object.fromEntries((sh.first_frame.subjects || []).map((s) => [s.id, s]));
    sh.first_frame.subjects = ids.map((id) => byId[id] || blankSubject(id));
    const propIds = new Set((sh.first_frame.props || []).map((p) => p.id));
    const targets = new Set([...ids, ...propIds, "offscreen", "camera"]);
    for (const subject of sh.first_frame.subjects) if (!targets.has(subject.gaze_target)) subject.gaze_target = "camera";
    for (const prop of sh.first_frame.props || []) if (prop.holder !== "none" && !ids.includes(prop.holder)) prop.holder = "none";
  };
  const render = () => {
    let lastScene = null;
    const sceneById = Object.fromEntries(ctx.e.scenes.map((s) => [s.id, s]));
    el.innerHTML = `
      <div class="toolbar"><div class="tb-group"><button class="primary" id="save">Save shot list</button><button id="add">Add shot</button></div>
        <div class="tb-group"><button id="cont" title="master per scene, punch-ins for closer shots, reuse for returns to wide">Auto continuity</button></div>
        ${shots.some((x) => !x.first_frame) ? `<div class="tb-group"><button id="block" title="Write first-frame blocking for shots that have none, keeping their action and dialogue (uses the re-plan model)">Add blocking to ${pl(shots.filter((x) => !x.first_frame).length, "shot")}</button></div>` : ""}
        <div class="tb-group"><label class="row small" style="margin:0;gap:6px">Re-plan scenes with ${textPicker("replan-model", "planner", "Model used by re-plan this scene")}</label></div>
        <span class="grow"></span>${gateBtn(ctx, "shots", "shot list")}</div>
      <div class="list-bar"><button id="fold-all">${open.size ? "Collapse all" : "Expand all"}</button>
        ${ctx.e.scenes.length > 1 ? `<select id="jump-scene" aria-label="Jump to scene"><option value="">Jump to scene…</option>${[...new Set(shots.map((x) => x.scene_id))].map((id) => `<option value="${esc(id)}">${esc(id)} · ${esc(sceneById[id]?.summary || "")}</option>`).join("")}</select>` : ""}
        <span class="muted small">${pl(shots.length, "shot")} · ${fmtSec(shots.reduce((a, x) => a + (+x.duration_s || 0), 0))}</span></div>
      <p class="muted small" style="margin:0 0 16px">Scene, location, time of day, characters, outfits and speakers come from the project — pick them, don't type ids. Editing a duration locks it.</p>
      <div class="shot-rows">
      ${shots.map((sh, i) => {
        let head = "";
        if (sh.scene_id !== lastScene) {
          lastScene = sh.scene_id; const sc = sceneById[sh.scene_id];
          head = `<div class="scene-head" id="scene-${esc(sh.scene_id || "none")}"><b>${esc(sh.scene_id || "no scene")}</b><span>${sc ? esc(sc.summary) : ""}</span>
            ${sc ? `<button class="link" data-replan="${esc(sc.id)}">re-plan this scene</button>` : ""}</div>`;
        }
        const f = (label, html, cls = "") => `<div class="sr-f ${cls}"><label>${label}</label>${html}</div>`;
        const isOpen = open.has(sh);
        return head + `<article class="shot-row ${isOpen ? "" : "folded"}">
          <header class="sr-head"><button class="sr-toggle" data-fold="${i}" aria-expanded="${isOpen}" aria-label="${isOpen ? "Collapse" : "Expand"} ${esc(sh.id || "new shot")}">${ic("chev")}</button><b class="sr-id" data-fold="${i}">${esc(sh.id || "new")}</b>
            ${sh._stale ? `<span class="chip warn">stale</span>` : ""}${sh.frame?.locked ? `<span class="chip good">frame locked</span>` : ""}
            <span class="muted small ${+sh.duration_s ? "" : "warn-text"}" title="${+sh.duration_s ? "" : "No duration yet: voice the dialogue or set one"}">${fmtDur(sh.duration_s)}</span><span class="grow"></span>
            <div class="row sr-acts"><button class="link" data-up="${i}" title="Move up" aria-label="Move shot up">↑</button><button class="link" data-down="${i}" title="Move down" aria-label="Move shot down">↓</button>
              <button class="link" data-dup="${i}" title="Duplicate below">split</button><button class="link" data-merge="${i}" title="Merge with next">merge</button>
              <button class="link danger" data-del="${i}">delete</button></div></header>
          ${isOpen ? "" : `<div class="sr-summary" data-fold="${i}">${summary(sh)}</div>`}
          <div class="sr-body">
          <div class="sr-grid">
            ${f("Scene", sceneField(sh, i))}
            ${f("Framing", known("framing", i, sh.framing || "medium", FRAMINGS))}
            ${f("Camera", cameraField(sh, i))}
            ${f("Location", known("location_id", i, sh.location_id, locIds, locIds.map((l) => ctx.locs[l]?.name || l)))}
            ${f("Time of day", known("time_of_day", i, sh.time_of_day || todValues(sh)[0], todValues(sh)))}
            ${f("Light", `<input data-i="${i}" data-f="light" value="${esc(sh.light || "")}" placeholder="the scene's light and mood, e.g. golden sunset glow">`)}
            ${f("Characters", castEditor(sh, i), "span2")}
            ${f("Action", `<textarea data-i="${i}" data-f="action" data-entity-mentions rows="3" placeholder="Use @ to mention a project character or location">${esc(sh.action)}</textarea>`, "span2 tall")}
            ${f("Dialogue", dlgEditor(sh, i), "span2")}
            ${f("Sound", `<input data-i="${i}" data-f="sound" value="${esc(sh.sound)}" placeholder="sound" list="shot-sounds">`, "span2")}
            ${f(`Duration ${sh.duration_locked ? `<button class="link" data-unlock="${i}" title="Locked - click to auto-compute">🔒 locked</button>` : ""}`, `<input data-i="${i}" data-f="duration_s" type="number" step="0.1" value="${Math.round((+sh.duration_s || 0) * 100) / 100}" aria-label="Duration in seconds">`)}
            ${f("Start", sel("start_mode", i, sh.start_mode, ["new", "punch_in", "reuse", "chain"], ["New frame (master)", "Punch-in from scene master", "Reuse master angle", "Chain: last frame of prev take"]))}
            ${f("Frame source", sel("frame_source", i, sh.frame_source, frameSourceValues(sh.frame_source), frameSourceValues(sh.frame_source).map((v) => v ? sourceLabel(v) : "Inherit (" + sourceLabel(sh._source) + ")")))}
            ${f("Video engine", sel("engine", i, sh.engine, ["", ...VIDEO_ENGINES], ["Project default", ...VIDEO_ENGINES.map(x => ENGINE_NAMES[x])]))}
            ${(sh.engine || "") === "openart_mcp" ? f("OpenArt video starts from", sel("video_mode", i, sh.video_mode || "auto", ["auto", "image2video", "element2video"], ["Auto: approved frame, else references", "The approved first frame", "Character & location references"])) : ""}
            ${f("Speaking face · InfiniteTalk", sel("face", i, typeof sh.face === "string" ? sh.face : "", ["", ...(sh.characters || []).map(ch => ch.id)], ["Auto (one speaker)", ...(sh.characters || []).map(ch => charName(ctx, ch.id))]))}
          </div>
          <details class="sr-blocking"><summary>First-frame blocking${sh.first_frame ? " · planned" : " · legacy prompt"}</summary>
            ${sh.first_frame ? `<p class="muted small">The opening instant controls the still image. Action describes what happens afterward. Each character appears once in the declared zone.</p>
            <div class="sr-grid">${["camera", "layout", "moment", "lighting"].map(key => f(key[0].toUpperCase() + key.slice(1), `<textarea data-i="${i}" data-f="first_frame.${key}" rows="2">${esc(sh.first_frame[key])}</textarea>`, "span2")).join("")}</div>
            ${sh.first_frame.subjects.map((subject, index) => `<h4>${esc(charName(ctx, subject.id))}</h4><div class="sr-grid">${["position", "depth", "space", "zone", "pose", "facing", "gaze_target", "gaze_direction", "expression", "visibility", "wardrobe_state"].map(key => f(key.replaceAll("_", " "), ffControl(sh, i, "subjects", index, key, subject[key]))).join("")}</div>`).join("")}
            ${sh.first_frame.props.map((prop, index) => `<h4>${esc(prop.id.replaceAll("_", " "))}</h4><div class="sr-grid">${f("Prop", ffControl(sh, i, "props", index, "id", prop.id))}${(["placement", "state", "holder"]).map(key => f(key, ffControl(sh, i, "props", index, key, prop[key]))).join("")}</div>`).join("")}
            <label>Required details · one per line</label><textarea data-i="${i}" data-f="first_frame.constraints" rows="3">${esc(sh.first_frame.constraints.join("\n"))}</textarea>`
            : `<p class="muted small">This shot uses a legacy prompt. Re-plan the scene to create explicit camera, position, gaze, prop and visibility plans.</p>`}
          </details>
          ${sh.source_analysis ? `<details class="sr-prompts"><summary>Source video analysis · full shot properties</summary><pre class="prompt">${esc(JSON.stringify(sh.source_analysis, null, 2))}</pre></details>` : ""}
          <details class="sr-prompts"><summary>Prompts${sh.image_prompt_override || sh.motion_prompt_override ? " (overridden)" : ""}</summary>
            <label>Image prompt (auto)</label><pre class="prompt">${esc(sh._image_prompt)}</pre>
            <label>Extra for image${sh.first_frame ? " · edit the blocking plan instead" : ""}</label><input data-i="${i}" data-f="image_prompt_extra" value="${esc(sh.image_prompt_extra)}" ${sh.first_frame ? "disabled" : ""}>
            <label>Motion prompt sent to ${esc(sh._engine)}${sh.motion_manual ? " · written by you, the Director leaves it alone" : ""}</label><pre class="prompt" data-motion-preview="${i}">${esc(sh._motion_prompt)}</pre>
            ${(sh._prompt_issues || []).map((x) => `<p class="chip warn small">${esc(x)}</p>`).join("")}
            <label>Extra for motion</label><textarea rows="2" data-i="${i}" data-f="motion_prompt_extra">${esc(sh.motion_prompt_extra)}</textarea>
            <label>Full image prompt override${sh.first_frame ? " · controlled by blocking" : " (replaces auto)"}</label><textarea data-i="${i}" data-f="image_prompt_override" ${sh.first_frame ? "disabled" : ""}>${esc(sh.image_prompt_override)}</textarea>
            <label>Full motion prompt override</label><textarea data-i="${i}" data-f="motion_prompt_override">${esc(sh.motion_prompt_override)}</textarea>
          </details></div></article>`;
      }).join("")}</div>
      <datalist id="shot-sounds">${[...new Set(shots.map((s) => s.sound).filter(Boolean))].map((s) => `<option value="${esc(s)}">`).join("")}</datalist>`;
    bulkSelect(el, "[data-del]", async targets => {
      const indices = targets.map(t => +t.dataset.del).sort((a,b) => b-a);
      indices.forEach(i => shots.splice(i, 1)); App.dirty = true;
    }, render, "shots");
    const jump = $("#jump-scene", el);
    if (jump) jump.onchange = () => { const h = document.getElementById("scene-" + jump.value); jump.value = ""; if (h) h.scrollIntoView({ behavior: "smooth", block: "start" }); };
  };
  render();
  entityMentionPicker(el, () => projectMentionEntities(ctx), (item, field, caret) => {
    const index = +field.dataset.i, sh = shots[index];
    if (!sh) return;
    if (item.kind === "character") {
      sh.characters ||= [];
      if (!sh.characters.some((entry) => entry.id === item.id)) {
        const ch = ctx.chars[item.id];
        sh.characters.push({ id: item.id, position: "center", outfit: ch?.default_outfit || Object.keys(ch?.outfits || {})[0] || "default" });
        syncCast(sh);
      }
    } else {
      sh.location_id = item.id;
      const variants = Object.keys(ctx.locs[item.id]?.variants || {});
      if (variants.length && !variants.includes(sh.time_of_day)) sh.time_of_day = variants[0];
    }
    App.dirty = true; render();
    const next = el.querySelector(`[data-i="${index}"][data-f="action"]`);
    if (next) { next.focus(); next.setSelectionRange(caret, caret); }
  });
  const payload = () => shots.map((sh) => {
    const out = { ...sh };
    delete out._camera_custom;
    if (!out.time_of_day) out.time_of_day = todValues(out)[0] || "";
    return out;
  });
  el.oninput = (ev) => {
    const t = ev.target; const i = t.dataset.i, f = t.dataset.f; if (i == null || !f) return;
    const sh = shots[+i];
    if (f.startsWith("first_frame.")) {
      const keys = f.split("."), key = keys.pop(); let target = sh;
      for (const part of keys) target = target[part];
      target[key] = key === "constraints" ? t.value.split("\n").map(x => x.trim()).filter(Boolean) : t.value;
    }
    else if (f.startsWith("cast.")) {
      const [, k, key] = f.split(".");
      if (sh.characters[+k]) sh.characters[+k][key] = t.value;
    }
    else if (f.startsWith("dlg.")) {
      const [, k, key] = f.split(".");
      const line = (sh.dialogue || [])[+k];
      if (line) {
        if (key === "emotion") { if (t.value.trim()) line.emotion = t.value; else delete line.emotion; }
        else line[key] = t.value;
      }
    }
    else if (f === "camera") {
      if (t.value === "__custom__") sh._camera_custom = true;
      else { delete sh._camera_custom; sh.camera = t.value; }
    }
    else if (f === "camera_text") sh.camera = t.value;
    else if (f === "scene_id") {
      sh.scene_id = t.value;
      const sc = ctx.e.scenes.find((s) => s.id === t.value);
      if (sc?.location_id) sh.location_id = sc.location_id;
      if (sc?.time_of_day) sh.time_of_day = sc.time_of_day;
    }
    else if (f === "location_id") {
      sh.location_id = t.value;
      const vals = Object.keys(ctx.locs[sh.location_id]?.variants || {});
      if (vals.length && !vals.includes(sh.time_of_day)) sh.time_of_day = vals[0];
    }
    else if (f === "time_of_day") sh.time_of_day = t.value;
    else if (f === "characters") sh.characters = textToChars(t.value);
    else if (f === "dialogue") sh.dialogue = textToDlg(t.value);
    else if (f === "duration_s") { sh.duration_s = parseFloat(t.value) || 0; sh.duration_locked = true; }
    else sh[f] = t.value;
    App.dirty = true;
    if (["action", "camera", "camera_text", "motion_prompt_extra", "motion_prompt_override", "duration_s", "engine"].includes(f)) previewMotion(+i);
  };
  // The motion prompt preview follows typing (it used to change only after saving, so edits looked ignored).
  const previewTimers = {};
  const previewMotion = (i) => {
    clearTimeout(previewTimers[i]);
    previewTimers[i] = setTimeout(async () => {
      const box = el.querySelector(`[data-motion-preview="${i}"]`), sh = shots[i];
      if (!box || !sh) return;
      try {
        const out = await POST(`${ctx.base}/shots/preview`, payload()[i]);
        box.textContent = out.motion_prompt;
        sh._motion_prompt = out.motion_prompt;
      } catch (err) { box.textContent = `(preview unavailable: ${err.message || err})`; }
    }, 500);
  };
  saveShortcut(() => $("#save", el)?.click());
  el.onchange = (ev) => {
    const t = ev.target;
    if (t.dataset.castAdd != null) {
      const id = t.value;
      if (!id) return;
      const sh = shots[+t.dataset.castAdd];
      const ch = ctx.chars[id];
      sh.characters = sh.characters || [];
      sh.characters.push({ id, position: "center", outfit: ch?.default_outfit || Object.keys(ch?.outfits || {})[0] || "default" });
      syncCast(sh);
      App.dirty = true;
      return render();
    }
    if (t.tagName === "SELECT" && t.dataset.i != null) render();
  };
  el.onclick = async (ev) => {
    const t = ev.target, ds = t.dataset;
    const fold = t.closest("[data-fold]");
    if (fold) { const sh = shots[+fold.dataset.fold]; open.has(sh) ? open.delete(sh) : open.add(sh); return render(); }
    if (t.id === "fold-all") { if (open.size) open.clear(); else shots.forEach((x) => open.add(x)); return render(); }
    const move = (i, j) => { if (j < 0 || j >= shots.length) return; [shots[i], shots[j]] = [shots[j], shots[i]]; App.dirty = true; render(); };
    if (ds.up) move(+ds.up, +ds.up - 1);
    if (ds.down) move(+ds.down, +ds.down + 1);
    if (ds.dup) { const src = shots[+ds.dup]; const copy = { ...JSON.parse(JSON.stringify(src)), id: "", _copy_of: src.id, dialogue: [], duration_locked: false }; shots.splice(+ds.dup + 1, 0, copy); open.add(copy); App.dirty = true; render(); }
    if (ds.merge) {
      const i = +ds.merge; if (i + 1 >= shots.length) return;
      const a = shots[i], b = shots[i + 1];
      a.action = [a.action, b.action].filter(Boolean).join(" Then "); a.dialogue = (a.dialogue || []).concat(b.dialogue || []);
      a.duration_locked = false; shots.splice(i + 1, 1); App.dirty = true; render();
    }
    if (ds.castDel != null) { const sh = shots[+ds.castDel]; sh.characters.splice(+ds.k, 1); syncCast(sh); App.dirty = true; return render(); }
    if (ds.dlgAdd != null) {
      const sh = shots[+ds.dlgAdd];
      (sh.dialogue ||= []).push({ speaker: sh.characters[0]?.id || Object.keys(ctx.chars)[0] || "", line: "" });
      App.dirty = true; return render();
    }
    if (ds.dlgDel != null) { shots[+ds.dlgDel].dialogue.splice(+ds.k, 1); App.dirty = true; return render(); }
    if (ds.del) { if (await ask(`Delete ${shots[+ds.del].id || "this shot"}?`, "Delete", true)) { shots.splice(+ds.del, 1); App.dirty = true; render(); } }
    if (ds.unlock) { shots[+ds.unlock].duration_locked = false; App.dirty = true; render(); }
    if (ds.replan) { if (await ask(`Re-plan all shots of ${ds.replan}? Its current shots are replaced.`, "Re-plan", true)) startJob(`${ctx.base}/replan/${ds.replan}`, { model: $("#replan-model")?.value || "" }); }
    if (t.id === "add") {
      const prev = shots.at(-1);
      const location_id = prev?.location_id || locIds[0] || "";
      const variants = Object.keys(ctx.locs[location_id]?.variants || {});
      shots.push({ id: "", scene_id: prev?.scene_id || ctx.e.scenes[0]?.id || "S01", location_id, framing: "medium", camera: "", characters: [], action: "", dialogue: [], sound: "", action_seconds: 3, start_mode: "new", frame_source: "", engine: "", time_of_day: prev?.time_of_day || variants[0] || "" });
      open.add(shots.at(-1)); App.dirty = true; render(); el.querySelector(".shot-row:last-of-type")?.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    if (t.id === "block") { if (App.dirty) await PUT(`${ctx.base}/shots`, payload()); App.dirty = false; return startJob(`${ctx.base}/block_shots`, { model: $("#replan-model")?.value || "" }); }
    if (t.id === "cont") { await PUT(`${ctx.base}/shots`, payload()); await POST(`${ctx.base}/continuity`); App.dirty = false; toast("Continuity assigned: masters, punch-ins, reuses."); return reload(); }
    if (t.id === "save" || ds.gate) {
      await PUT(`${ctx.base}/shots`, payload()); App.dirty = false;
      if (ds.gate) return setGate(ctx, ds.gate, ds.val === "1");
      toast("Shot list saved."); reload();
    }
  };
  App.refreshers.push(reload);
}

// ── 3. First frames ─────────────────────────────────────────────────────
function cropModal(file, aspect) {
  return new Promise((resolve) => {
    const url = URL.createObjectURL(file), urls = [url], controller = new AbortController();
    let done = false, ready = false, triedPreview = false, drag = null, observer;
    let bx = 0, by = 0, bw = 0, bh = 0, cx = 0.5, cy = 0.5;
    modal(`<h3>Crop your photo</h3><p id="crop-status" class="muted small" aria-live="polite">Opening photo…</p>
      <div class="crop-stage"><div class="crop-wrap" id="cw"><img id="ci" alt="Photo to crop" draggable="false"><div class="crop-box" id="cb" tabindex="0" role="group" aria-label="Crop area. Drag or use arrow keys to move."></div></div></div>
      <div class="crop-controls"><label for="cs">Crop size</label><input type="range" id="cs" min="20" max="100" value="100" aria-label="Crop size">
      <p class="muted small">Fit full photo keeps every part of your picture and adds dark padding where needed.</p>
      <div class="row"><button id="cn">Cancel</button><button class="primary" id="cf" disabled>Fit full photo</button><button id="ck" disabled>Use this crop</button></div></div>`);
    $("#modal-body").classList.add("crop-dialog");
    const img = $("#ci"), box = $("#cb"), slider = $("#cs"), confirm = $("#ck"), fitFull = $("#cf"), status = $("#crop-status");
    const finish = (value) => {
      if (done) return;
      done = true; modalCleanup = null; controller.abort(); observer?.disconnect();
      urls.forEach(u => URL.revokeObjectURL(u)); closeModal(); resolve(value);
    };
    modalCleanup = () => finish(null);
    const layout = () => {
      if (!ready || done) return;
      const W = img.clientWidth, H = img.clientHeight, scale = Number(slider.value) / 100;
      if (!W || !H) return;
      if (W / H > aspect) { bh = H * scale; bw = bh * aspect; } else { bw = W * scale; bh = bw / aspect; }
      bx = Math.max(0, Math.min(W - bw, cx * W - bw / 2));
      by = Math.max(0, Math.min(H - bh, cy * H - bh / 2));
      cx = (bx + bw / 2) / W; cy = (by + bh / 2) / H;
      Object.assign(box.style, {left: `${bx}px`, top: `${by}px`, width: `${bw}px`, height: `${bh}px`});
    };
    img.onload = () => {
      if (done) return;
      ready = true; confirm.disabled = false; fitFull.disabled = false;
      status.textContent = "Drag the frame with your finger. Adjust its size below.";
      layout();
    };
    img.onerror = async () => {
      if (done) return;
      ready = false; confirm.disabled = true; fitFull.disabled = true;
      if (triedPreview) { status.textContent = "This photo could not be opened. Choose another photo."; return; }
      triedPreview = true; status.textContent = "Preparing photo…";
      try {
        const fd = new FormData(); fd.append("file", file);
        const response = await fetch("/api/image_preview", {method: "POST", body: fd, signal: controller.signal});
        if (!response.ok) { const data = await response.json(); throw new Error(data.detail || "Could not open photo"); }
        const preview = URL.createObjectURL(await response.blob());
        if (done) { URL.revokeObjectURL(preview); return; }
        urls.push(preview); img.src = preview;
      } catch (error) { if (!done) status.textContent = error.message; }
    };
    box.onpointerdown = (event) => {
      if (!ready || (event.pointerType === "mouse" && event.button !== 0)) return;
      drag = {id: event.pointerId, x: event.clientX, y: event.clientY, cx, cy};
      box.setPointerCapture(event.pointerId); event.preventDefault();
    };
    box.onpointermove = (event) => {
      if (!drag || event.pointerId !== drag.id) return;
      cx = drag.cx + (event.clientX - drag.x) / img.clientWidth;
      cy = drag.cy + (event.clientY - drag.y) / img.clientHeight;
      layout(); event.preventDefault();
    };
    box.onpointerup = box.onpointercancel = box.onlostpointercapture = () => { drag = null; };
    box.onkeydown = (event) => {
      const step = event.shiftKey ? 20 : 5;
      if (event.key === "ArrowLeft") cx -= step / img.clientWidth;
      else if (event.key === "ArrowRight") cx += step / img.clientWidth;
      else if (event.key === "ArrowUp") cy -= step / img.clientHeight;
      else if (event.key === "ArrowDown") cy += step / img.clientHeight;
      else return;
      layout(); event.preventDefault();
    };
    slider.oninput = layout;
    observer = new ResizeObserver(layout); observer.observe(img);
    const tap = (button, action) => {
      let start = null;
      button.onclick = action;
      button.onpointerdown = event => {
        if (event.pointerType !== "mouse") { start = {x: event.clientX, y: event.clientY}; event.preventDefault(); }
      };
      button.onpointercancel = () => { start = null; };
      button.onpointerup = event => {
        if (!start || event.pointerType === "mouse") return;
        const moved = Math.hypot(event.clientX - start.x, event.clientY - start.y); start = null;
        if (moved < 12) {
          event.preventDefault();
          // Closing a touch dialog can otherwise send a compatibility click to the screen underneath.
          const suppress = click => {
            if (click.detail && Math.hypot(click.clientX - event.clientX, click.clientY - event.clientY) < 30) {
              click.preventDefault(); click.stopImmediatePropagation(); document.removeEventListener("click", suppress, true);
            }
          };
          document.addEventListener("click", suppress, true);
          setTimeout(() => document.removeEventListener("click", suppress, true), 600);
          action();
        }
      };
    };
    tap($("#cn"), () => finish(null));
    tap(fitFull, () => { if (ready) finish({fit: "contain"}); });
    tap(confirm, () => {
      layout();
      if (!ready || !img.clientWidth || !img.clientHeight) return;
      finish({x: bx / img.clientWidth, y: by / img.clientHeight, w: bw / img.clientWidth, h: bh / img.clientHeight});
    });
    img.src = url;
  });
}

async function uploadFrame(ctx, shotId, file, end) {
  if (App.interactionBusy) return toast("Finish the current photo first.");
  App.interactionBusy = true;
  try {
    const size = ctx.e._settings.image || ctx.e._settings.video;
    const crop = await cropModal(file, size.width / size.height);
    if (!crop) return;
    modal(`<h3>Uploading photo…</h3><p role="status">Keep this screen open while your photo is saved.</p><progress aria-label="Uploading photo"></progress>`);
    const fd = new FormData(); fd.append("file", file);
    if (crop.fit === "contain") fd.append("fit", "contain");
    else { fd.append("fit", "cover"); fd.append("crop", JSON.stringify(crop)); }
    if (end) fd.append("end", "1");
    await FORM(`${ctx.base}/shots/${shotId}/upload_frame`, fd);
    closeModal(); toast(end ? "End frame set." : "Uploaded and selected."); await reload();
  } catch (error) {
    closeModal();
    if (!document.querySelector(".toast.bad")) toast(error.message || "Upload failed. Please try again.", true);
  } finally { App.interactionBusy = false; }
}

function checkChip(c) {
  if (!c.check) return "";
  if (c.check.score == null) return `<span class="chip" title="${esc((c.check.issues || []).join("\n"))}">check n/a</span>`;
  const cls = c.check.score >= 7 ? "good" : c.check.score >= 4 ? "warn" : "bad";
  return `<span class="chip ${cls}" title="${esc((c.check.issues || []).join("\n") || "no issues")}">check ${c.check.score}/10</span>`;
}

function framesStatus(ctx) {
  const needs = ctx.e.shots.filter((s) => s.start_mode !== "chain" && s.frame.selected == null).length;
  return { needs, html: `${needs ? `<span class="chip warn">${pl(needs, "shot")} without a frame</span>` : `<span class="chip good">${ic("check")} Every shot has a frame</span>`}
      <span class="muted small">Local models: ${ctx.e._settings.candidates_per_shot} candidates per render; OpenArt CLI/MCP: 1 image per shot. Chained shots get their frame from the previous take in Takes.</span>` };
}

async function tabFrames(el, ctx) {
  await loadExpressions(); wireExpressions(el, ctx);
  const shots = ctx.e.shots;
  const isMovie = ctx.d.series.production_type === "movie";
  const movieFrameCurrent = isMovie ? shots.find((shot) => shot.start_mode !== "chain" && (!shot.frame?.locked || shot._stale)) : null;
  let activeShotId = shots[0]?.id || "";
  let composerDirty = false;
  const needs = shots.filter((s) => s.start_mode !== "chain" && s.frame.selected == null).length;
  const aspectOf = () => {
    const v = ctx.e._settings.video || {};
    const current = ctx.e.style_override?.aspect || ctx.e.reference_rebuild?.style_override?.aspect || ctx.d.bible.style?.aspect;
    if (["16:9", "9:16", "1:1", "4:5", "4:3", "3:4"].includes(current)) return current;
    const ratio = (+v.width || 16) / (+v.height || 9);
    return ratio > 1.6 ? "16:9" : ratio > 1.2 ? "4:3" : ratio < 0.75 ? "9:16" : ratio < 0.9 ? "4:5" : ratio < 1.15 ? "1:1" : "3:4";
  };
  const resolutionOf = () => (Math.max(ctx.e._settings.video?.width || 0, ctx.e._settings.video?.height || 0) >= 1200 ? "720p" : "standard");
  const cleanShots = () => shots.map((shot) => {
    const out = { ...shot };
    Object.keys(out).filter((key) => key.startsWith("_")).forEach((key) => delete out[key]);
    return out;
  });
  const saveComposer = async () => {
    const updated = await PUT(`${ctx.base}/shots`, cleanShots());
    shots.splice(0, shots.length, ...updated.shots);
    composerDirty = false;
    App.dirty = false;
    toast("Shot prompts and elements saved.");
    reload();
  };
  const syncComposerCast = (shot) => {
    if (!shot.first_frame) return;
    const ids = (shot.characters || []).map((c) => c.id);
    const previous = Object.fromEntries((shot.first_frame.subjects || []).map((s) => [s.id, s]));
    shot.first_frame.subjects = ids.map((id) => previous[id] || {
      id, position: "center", depth: "midground", space: "inside", zone: "center of frame", pose: "standing",
      facing: "toward camera", gaze_target: "camera", gaze_direction: "forward", expression: "neutral",
      visibility: "full_body", wardrobe_state: "as dressed",
    });
    const valid = new Set([...ids, ...(shot.first_frame.props || []).map((p) => p.id), "camera", "offscreen"]);
    for (const subject of shot.first_frame.subjects) if (!valid.has(subject.gaze_target)) subject.gaze_target = "camera";
    for (const prop of shot.first_frame.props || []) if (prop.holder !== "none" && !ids.includes(prop.holder)) prop.holder = "none";
  };
  const shotLabel = (_shot, index) => `Shot ${index + 1}`;
  const sceneGroups = () => groupShotsByScene(shots, ctx.e.scenes);
  const configureOpenArtOptions = async (source) => {
    const box = $("#oa-image-options", el);
    if (!box) return;
    if (!isOpenArtMcpImageSource(source)) { box.hidden = true; box.innerHTML = ""; return; }
    box.hidden = false; box.innerHTML = `<span class="muted small">Loading OpenArt options…</span>`;
    try {
      const params = new URLSearchParams({source, mode: "image2image", aspect: aspectOf()});
      const data = await GET(`/api/openart/image-options?${params}`), prefs = openArtImagePrefs();
      const supported = data.supported || {}, defaults = data.defaults || {};
      const specs = [["resolutionTier", "Size"], ["resolution", "Size"], ["quality", "Quality"]]
        .filter(([key]) => Array.isArray(supported[key]));
      if (!specs.length) { box.innerHTML = `<span class="muted small">This model has no adjustable size or quality options.</span>`; return; }
      box.innerHTML = specs.map(([key, label]) => {
        const choices = supported[key], value = choices.includes(prefs[key]) ? prefs[key] : defaults[key] ?? choices[0];
        return `<label class="small">${label}<select data-openart-option="${key}">${choices.map(v => `<option value="${esc(v)}" ${v === value ? "selected" : ""}>${esc(String(v).toUpperCase())}</option>`).join("")}</select></label>`;
      }).join("");
    } catch (error) { box.innerHTML = `<span class="chip warn">${esc(error.message || "Could not load OpenArt settings")}</span>`; }
  };
  const selectedOpenArtOptions = () => {
    const options = {};
    $$('[data-openart-option]', el).forEach((select) => { options[select.dataset.openartOption] = select.value; });
    if (Object.keys(options).length) saveOpenArtImagePrefs(options);
    return options;
  };
  const renderComposer = () => {
    const root = $("#ms-composer", el);
    if (!root) return;
    const index = Math.max(0, shots.findIndex((shot) => shot.id === activeShotId));
    const shot = shots[index];
    if (!shot) { root.innerHTML = `<div class="card ms-empty"><p class="muted">Add a shot to begin your sequence.</p><button type="button" class="primary" data-ms-add>＋ Add shot</button></div>`; return; }
    activeShotId = shot.id;
    const selected = shot.frame?.selected != null ? shot.frame.candidates?.[shot.frame.selected] : null;
    const characters = Object.entries(ctx.chars || {});
    const locations = Object.entries(ctx.locs || {}).sort(([a], [b]) => (b === shot.location_id) - (a === shot.location_id));
    const activeCharacters = new Set((shot.characters || []).map((ch) => ch.id));
    const activeLoc = shot.location_id || "";
    const thumbs = (shot.frame?.candidates || []).map((candidate, k) => `<button class="ms-candidate ${shot.frame.selected === k ? "selected" : ""}" data-pick="${k}" data-shot="${esc(shot.id)}" title="${shot.frame.selected === k ? "Selected first frame" : "Use as first frame"}"><img src="${media(candidate.file)}" alt="First frame candidate ${k + 1}" loading="lazy"><span>${shot.frame.selected === k ? "Selected" : `Frame ${k + 1}`}</span></button>`).join("");
    const charCards = characters.map(([id, ch]) => {
      const thumb = charThumb(ch), on = activeCharacters.has(id);
      return `<button type="button" class="ms-element ${on ? "active" : ""}" data-ms-char="${esc(id)}" aria-pressed="${on}">${thumb ? `<img src="${thumb}" alt="" loading="lazy">` : `<span class="ms-element-ph">${esc((ch.name || id).slice(0, 1))}</span>`}<span>${esc(ch.name || id)}</span></button>`;
    }).join("");
    const locCards = locations.map(([id, loc]) => {
      const thumb = locThumb(loc), on = activeLoc === id;
      return `<button type="button" class="ms-element ${on ? "active" : ""}" data-ms-location="${esc(id)}" aria-pressed="${on}">${thumb ? `<img src="${thumb}" alt="" loading="lazy">` : `<span class="ms-element-ph">${esc((loc.name || id).slice(0, 1))}</span>`}<span>${esc(loc.name || id)}</span></button>`;
    }).join("");
    const aspect = aspectOf(), resolution = resolutionOf();
    const outputDims = { standard: { "16:9": "1024 × 576", "9:16": "576 × 1024", "1:1": "1024 × 1024", "4:5": "800 × 1000", "4:3": "1024 × 768", "3:4": "768 × 1024" },
      "720p": { "16:9": "1280 × 720", "9:16": "720 × 1280", "1:1": "1280 × 1280", "4:5": "1024 × 1280", "4:3": "1280 × 960", "3:4": "960 × 1280" } };
    const standardValue = outputDims.standard[aspect], hdValue = outputDims["720p"][aspect];
    const activeSceneGroup = sceneGroups().find((group) => group.shots.includes(shot)) || sceneGroups()[0];
    const groups = sceneGroups();
    const status = (s) => {
      const pick = s.frame?.selected != null ? s.frame.candidates?.[s.frame.selected] : null;
      if (pick) return `<img src="${media(pick.file)}" alt="" loading="lazy">`;
      return s.start_mode === "chain" ? `<span title="Continues the previous take">↪</span>` : "";
    };
    const needsFrame = (s) => s.start_mode !== "chain" && s.frame?.selected == null;
    const sceneName = (group) => group.id === "__unassigned__" ? "Unassigned" : `Scene ${group.id}`;
    const frameState = selected ? ["good", "First frame picked"] : shot.start_mode === "chain" ? ["", "Continues the previous take"] : ["warn", "Needs a first frame"];
    root.innerHTML = `
      <div class="ms-layout">
        <nav class="ms-rail" aria-label="Shots">
          ${groups.map((group) => `<div class="ms-rail-scene"><b>${esc(sceneName(group))}</b>${group.scene?.summary ? `<span>${esc(group.scene.summary)}</span>` : ""}</div>
            ${group.shots.map((s) => { const i = shots.indexOf(s), on = s.id === activeShotId;
              return `<button type="button" class="ms-rail-shot ${on ? "on" : ""} ${needsFrame(s) ? "needs" : ""}" data-ms-shot="${esc(s.id)}" ${on ? 'aria-current="true"' : ""}><span class="ms-rail-thumb">${status(s)}</span><span class="ms-rail-name">${esc(shotLabel(s, i))}</span><span class="ms-rail-dur">${fmtDur(s.duration_s)}</span></button>`; }).join("")}`).join("")}
          <button type="button" class="ms-rail-add" data-ms-add>${ic("plus")} Add shot</button>
        </nav>
        <section class="ms-editor card" aria-label="${esc(shotLabel(shot, index))}">
          <div class="ms-picker"><button type="button" class="icon-btn" data-ms-step="-1" aria-label="Previous shot" ${index === 0 ? "disabled" : ""}>${ic("left")}</button><label><span class="sr-only">Shot</span><select id="ms-shot">${groups.map((group) => `<optgroup label="${esc(sceneName(group) + (group.scene?.summary ? ` · ${group.scene.summary}` : ""))}">${group.shots.map((s) => `<option value="${esc(s.id)}" ${s.id === shot.id ? "selected" : ""}>${esc(shotLabel(s, shots.indexOf(s)))}${needsFrame(s) ? " · needs frame" : ""}</option>`).join("")}</optgroup>`).join("")}</select></label><button type="button" class="icon-btn" data-ms-step="1" aria-label="Next shot" ${index === shots.length - 1 ? "disabled" : ""}>${ic("chev")}</button></div>
          <header class="ms-shot-head">
            <button type="button" class="icon-btn ms-head-step" data-ms-step="-1" aria-label="Previous shot" ${index === 0 ? "disabled" : ""}>${ic("left")}</button>
            <div class="ms-shot-title"><h2>${esc(shotLabel(shot, index))} <span class="ms-shot-id">${esc(shot.id)}</span></h2>
              <p>${esc(activeSceneGroup ? sceneName(activeSceneGroup) : "")} · ${esc(shot.framing || "medium")} · ${esc(shot.camera || "camera not set")} · ${fmtDur(shot.duration_s)}</p></div>
            <button type="button" class="icon-btn ms-head-step" data-ms-step="1" aria-label="Next shot" ${index === shots.length - 1 ? "disabled" : ""}>${ic("chev")}</button>
            <a class="ms-detail-link" href="#/s/${ctx.sid}/e/${ctx.eid}/shots">Shot details</a>
          </header>
          <div class="ms-block">
            <label class="ms-block-label" for="ms-action">What happens</label>
            <textarea id="ms-action" data-ms-action data-entity-mentions placeholder="Describe the shot. Type @ to mention a character or location." rows="4">${esc(shot.action || "")}</textarea>
          </div>
          <div class="ms-block">
            <div class="ms-block-head"><span class="ms-block-label">Cast &amp; location</span><a href="#/s/${ctx.sid}/style">Manage</a></div>
            <div class="ms-element-row"><span class="ms-row-label">Cast</span><div class="ms-element-strip">${charCards || `<span class="muted small">Add characters in the project bible.</span>`}</div></div>
            <div class="ms-element-row"><span class="ms-row-label">Location</span><div class="ms-element-strip">${locCards || `<span class="muted small">Add locations in the project bible.</span>`}</div></div>
          </div>
          <div class="ms-block">
            <div class="ms-block-head"><span class="ms-block-label">Frames</span><span class="chip ${frameState[0]}">${frameState[1]}</span></div>
            <div class="ms-frame-slots ${["9:16", "4:5", "3:4"].includes(aspect) ? "portrait" : ""}" style="--ar:${aspect.replace(":", "/")}">
              <label class="ms-frame-slot ${selected ? "has-image" : ""}">${selected ? `<img src="${media(selected.file)}" alt="Selected first frame">` : `<span class="ms-frame-empty">${ic("image")}<span>First frame</span><small>Upload, or generate below</small></span>`}
                <span class="ms-frame-label">First</span><input type="file" accept="image/*,.heic,.heif" data-upframe="${esc(shot.id)}" aria-label="Upload first frame for ${esc(shot.id)}"></label>
              <label class="ms-frame-slot ${shot.end_frame ? "has-image" : ""}">${shot.end_frame ? `<img src="${media(shot.end_frame)}" alt="Selected end frame">` : `<span class="ms-frame-empty">${ic("image")}<span>Last frame</span><small>Optional</small></span>`}
                <span class="ms-frame-label">Last</span><input type="file" accept="image/*,.heic,.heif" data-upend="${esc(shot.id)}" aria-label="Upload end frame for ${esc(shot.id)}"></label>
            </div>
            ${thumbs ? `<div class="ms-candidates" aria-label="First frame options">${thumbs}</div>` : ""}
          </div>
          <footer class="ms-actions">
            <div class="ms-output" title="These apply to the whole episode">
              <label>Aspect<select id="ms-aspect"><option value="16:9" ${aspect === "16:9" ? "selected" : ""}>16:9 widescreen</option><option value="9:16" ${aspect === "9:16" ? "selected" : ""}>9:16 portrait</option><option value="1:1" ${aspect === "1:1" ? "selected" : ""}>1:1 square</option><option value="4:5" ${aspect === "4:5" ? "selected" : ""}>4:5 portrait</option><option value="4:3" ${aspect === "4:3" ? "selected" : ""}>4:3 classic</option><option value="3:4" ${aspect === "3:4" ? "selected" : ""}>3:4 portrait</option></select></label>
              <label>Size<select id="ms-resolution"><option value="standard" ${resolution === "standard" ? "selected" : ""}>${esc(standardValue)}</option><option value="720p" ${resolution === "720p" ? "selected" : ""}>${esc(hdValue)} HD</option></select></label>
            </div>
            <button type="button" data-ms-save>Save</button>
            <button class="primary ms-generate" type="button" data-ms-generate>${selected || shot.start_mode === "chain" ? "Generate video take" : "Generate first frame"}</button>
          </footer>
        </section>
      </div>`;
  };
  el.innerHTML = `
    ${isMovie && ctx.e.movie_director?.recovery ? `<div class="notice" role="status">A movie ${esc(ctx.e.movie_director.recovery.kind === "frames" ? "frame" : ctx.e.movie_director.recovery.kind === "takes" ? "take" : "planning")} job stopped (${esc(ctx.e.movie_director.recovery.status)}): ${esc(ctx.e.movie_director.recovery.message)} Saved outputs are kept; review them or retry the current shot.</div>` : ""}
    <div id="ms-composer"></div>
    ${!ctx.e.gates.shots ? `<div class="notice">${ctx.d.series.production_type === "movie" ? "Approve the feature film shot list before rendering its first frames." : "The shot list isn't approved yet. You can still render frames, but edits to shots later will mark them stale."}</div>` : ""}
    ${isMovie && ctx.e.gates.shots ? `<div class="notice">${ctx.e.movie_director?.active_job ? `Director is generating ${ctx.e.movie_director.active_job.kind === "takes" ? "a take" : "a first frame"} for <b>${esc(ctx.e.movie_director.active_job.shot_id || "the plan")}</b>${ctx.e.movie_director.active_job.phase ? ` — ${esc(ctx.e.movie_director.active_job.phase)}` : ""}.` : movieFrameCurrent ? `Director's next frame: <b>${esc(movieFrameCurrent.id)}</b> — ${movieFrameCurrent.frame?.selected != null ? "review the selected candidate, then Lock it to approve and continue" : (movieFrameCurrent.frame?.candidates || []).length ? "review the candidates and pick the frame that matches this shot" : "generate candidates, inspect the visual check, and pick the frame that matches this shot"}.` : "Every required feature-film frame is approved. Approve the frame stage, then continue to Takes."} ${movieFrameCurrent ? "Frames are generated one shot at a time." : ""} <button type="button" data-movie-director="${ctx.e.movie_director?.paused ? "resume" : "pause"}">${ctx.e.movie_director?.paused ? "Resume directing" : "Pause directing"}</button></div>` : ""}
    <details class="ms-library"><summary>All frames &amp; advanced tools</summary><div class="toolbar">
      <div class="tb-group">
        <button class="${needs ? "primary" : ""}" id="render-missing" ${isMovie ? "disabled title=\"Feature-film frames are generated one shot at a time\"" : needs ? "" : "disabled title=\"Every shot already has a frame\""}>Render missing frames</button>
        <select id="src-override" aria-label="Frame source"><option value="">Per-shot source</option><option value="flux_lora">Force Flux + LoRA</option><option value="zimage">Force Z-Image</option><option value="qwen_refs">Force Z-Image + Qwen identity</option><option value="qwen_2511">Force Qwen 2511 from photos</option>${imageOptions("Force ")}</select>
        <label class="row small" style="margin:0;gap:6px">Check with ${textPicker("check-model", "vision", "Model that checks rendered frames")}</label>
      </div>
      <div class="tb-group">
        <button id="render-all" ${isMovie ? "disabled title=\"Feature-film frames are reviewed one shot at a time\"" : ""}>Re-render unlocked</button><button id="vision" ${isMovie ? "disabled title=\"Each frame is checked when its candidates are generated\"" : ""}>Vision check</button>
        <label class="btn file-pick" title="Files named by shot id, e.g. S01_SH02.png">Bulk upload…<input type="file" id="bulk" multiple accept="image/*" aria-label="Bulk upload frames named by shot id"></label>
      </div>
      <span class="grow"></span>
      ${gateBtn(ctx, "frames", "frames")}
    </div>
    <div id="oa-image-options" class="row" hidden aria-label="OpenArt image quality and size"></div>
    <p class="status-line">${framesStatus(ctx).html}</p>
    <p class="muted small">Z-Image + Qwen identity: Z-Image Turbo composes the shot from text, then Qwen Edit applies the reference faces while preserving pose, gaze and framing.</p>
    <div class="list-bar"><button data-fold-all="1">${foldAllLabel("frames")}</button><label class="row small" style="margin:0"><input type="checkbox" id="only-needs"> Only shots that still need a frame</label></div>
    <div id="frames-list">${sceneGroups().map((group) => `<section class="frame-scene-group"><div class="scene-head"><b>${esc(group.id === "__unassigned__" ? "Unassigned scene" : `Scene ${group.id}`)}</b>${group.scene?.summary ? `<span>${esc(group.scene.summary)}</span>` : ""}</div>${group.shots.map((sh) => frameCard(ctx, sh)).join("")}</section>`).join("")}</div></details>`;
  renderComposer();
  configureOpenArtOptions(shots[0]?._source || shots[0]?.frame_source || "");
  entityMentionPicker(el, () => projectMentionEntities(ctx), (item, _field, caret) => {
    const shot = shots.find((s) => s.id === activeShotId);
    if (!shot) return;
    if (item.kind === "character") {
      shot.characters ||= [];
      if (!shot.characters.some((entry) => entry.id === item.id)) {
        const ch = ctx.chars[item.id];
        shot.characters.push({ id: item.id, position: "center", outfit: ch?.default_outfit || Object.keys(ch?.outfits || {})[0] || "default" });
        syncComposerCast(shot);
      }
    } else {
      shot.location_id = item.id;
      const variants = Object.keys(ctx.locs[item.id]?.variants || {});
      if (variants.length && !variants.includes(shot.time_of_day)) shot.time_of_day = variants[0];
    }
    App.dirty = true; composerDirty = true; renderComposer();
    const next = $("#ms-action", el);
    if (next) { next.focus(); next.setSelectionRange(caret, caret); }
  });
  ctx.repaint = (ids) => {
    repaintCards($("#frames-list", el), ctx, ids, frameCard);
    renderComposer();
    const s = framesStatus(ctx), b = $("#render-missing", el);
    $(".status-line", el).innerHTML = s.html; b.disabled = isMovie || !s.needs; b.className = s.needs ? "primary" : ""; b.title = isMovie ? "Feature-film frames are generated one shot at a time" : s.needs ? "" : "Every shot already has a frame";
  };
  const checker = () => $("#check-model")?.value || "";
  const submitFrames = async (body, fixedNote = "") => {
    const selected = new Set(body.shot_ids || []), explicit = selected.size > 0;
    const targets = shots.filter(shot => (!explicit || selected.has(shot.id))
      && !(shot.frame?.locked && !body.force)
      && (body.force || explicit || !(shot.frame?.candidates || []).length)
      && !["chain", "reuse", "punch_in"].includes(shot.start_mode));
    const optionSource = body.source || (targets.length === 1 ? (targets[0]._source || targets[0].frame_source) : "");
    if (isOpenArtMcpImageSource(optionSource)) body.image_options = selectedOpenArtOptions();
    const paid = source => String(source || "").startsWith("openart_cli_image:") || String(source || "").startsWith("openart_mcp_image:");
    if (!paid(body.source) && !targets.some(shot => paid(shot._source || shot.frame_source)))
      return startJob(`${ctx.base}/frames`, body);
    let quote;
    try { quote = await POST(`${ctx.base}/frames/quote`, body); }
    catch (error) { return toast(error.message || "Could not check the OpenArt image cost.", true); }
    if (!quote.required) return startJob(`${ctx.base}/frames`, body);
    const breakdown = quote.lines.map(line => `${line.shot_id}: ${line.model} (${line.mode}${Object.values(line.image_options || {}).length ? ", " + Object.values(line.image_options).join(" / ") : ""}), ${Number(line.credits_per_generation).toLocaleString()} × ${quote.count}`).join("; ");
    const warnings = fixedNote ? [] : (quote.warnings || []);
    if (warnings.length) {
      const fixes = warnings.flatMap(w => w.risks.map(r => r.fix).filter(Boolean));
      const list = warnings.map(w => `<li><b>${esc(w.shot_id)}</b>: ${w.risks.map(r => esc(r.text) + (r.fix ? ` <span class="muted">→ fix: ${esc(r.fix.label)}</span>` : "")).join("; ")}</li>`).join("");
      const choice = await choose(`<h3 style="margin:0 0 6px;font-size:16px">These frames will probably not look like your characters</h3>
        <ul style="margin:6px 0 0 18px;padding:0">${list}</ul>
        ${fixes.length ? `<p class="muted small" style="margin:10px 0 0">“Fix and continue” applies the fixes above, then shows the price again before anything is spent.</p>` : ""}`,
        [["as_is", "Render as is", ""], ...(fixes.length ? [["fix", "Fix and continue", "primary"]] : [])]);
      if (choice !== "as_is") POST(`/api/openart/quotes/${quote.quote_id}/cancel`, {}).catch(() => {});
      if (!choice) return;
      if (choice === "fix") {
        let fixed;
        try { fixed = await POST(`${ctx.base}/frames/fix`, { fixes }); }
        catch (error) { return toast(String(error.message || error), true); }
        toast(`Fixed: ${fixed.applied.join("; ")}.`);
        return submitFrames(body, fixed.applied.join("; "));
      }
    }
    const ok = await ask(`${fixedNote ? `Fixed: ${fixedNote}. ` : ""}Approve up to ${Number(quote.total_credits).toLocaleString()} OpenArt credits for ${Number(quote.total_images).toLocaleString()} image candidate(s)? ${breakdown}. Balance: ${Number(quote.balance).toLocaleString()}. Monthly limit: ${Number(quote.limits.monthly).toLocaleString()}, episode limit: ${Number(quote.limits.episode).toLocaleString()}, protected reserve: ${Number(quote.limits.reserve).toLocaleString()}. The app will submit the selected prompts and reference images only after approval. No automatic paid retries will run.`, `Approve ${Number(quote.total_credits).toLocaleString()} credits`);
    if (!ok) { POST(`/api/openart/quotes/${quote.quote_id}/cancel`, {}).catch(() => {}); return; }
    return startJob(`${ctx.base}/frames`, {...body, quote_id: quote.quote_id, candidates: quote.count});
  };
  $("#only-needs").onchange = (ev) => $("#frames-list", el).classList.toggle("only-needs", ev.target.checked);
  $("#render-missing").onclick = () => submitFrames({ source: $("#src-override").value, check_model: checker() });
  $("#render-all").onclick = async () => { if (await ask("Render new candidates for every unlocked shot?", "Render")) submitFrames({ force: true, source: $("#src-override").value, check_model: checker(), shot_ids: shots.filter((s) => !s.frame.locked).map((s) => s.id) }); };
  $("#vision").onclick = () => startJob(`${ctx.base}/vision`, { model: checker() });
  $("#bulk").onchange = async () => {
    const files = $("#bulk").files; if (!files.length) return;
    const fd = new FormData(); [...files].forEach((f) => fd.append("files", f));
    const r = await FORM(`${ctx.base}/bulk_upload`, fd);
    toast(`Matched ${r.matched.length}${r.skipped.length ? `, skipped ${r.skipped.join(", ")}` : ""}`); reload();
  };
  el.onclick = async (ev) => {
    const ms = ev.target.closest("[data-ms-shot], [data-ms-add], [data-ms-char], [data-ms-location], [data-ms-save], [data-ms-generate]");
    if (ms?.dataset.msShot) { activeShotId = ms.dataset.msShot; renderComposer(); return; }
    const step = ev.target.closest("[data-ms-step]");
    if (step) { const i = shots.findIndex((s) => s.id === activeShotId) + +step.dataset.msStep; if (shots[i]) { activeShotId = shots[i].id; renderComposer(); $(".ms-editor", el)?.scrollIntoView({ block: "nearest" }); } return; }
    if (ms?.dataset.msChar) {
      const shot = shots.find((s) => s.id === activeShotId), id = ms.dataset.msChar;
      if (!shot) return;
      const at = (shot.characters || []).findIndex((c) => c.id === id);
      if (at >= 0) shot.characters.splice(at, 1);
      else { const ch = ctx.chars[id]; (shot.characters ||= []).push({ id, position: "center", outfit: ch?.default_outfit || Object.keys(ch?.outfits || {})[0] || "default" }); }
      syncComposerCast(shot); App.dirty = true; composerDirty = true; renderComposer(); return;
    }
    if (ms?.dataset.msLocation) {
      const shot = shots.find((s) => s.id === activeShotId), id = ms.dataset.msLocation;
      if (!shot) return;
      shot.location_id = id;
      const variants = Object.keys(ctx.locs[id]?.variants || {});
      if (variants.length && !variants.includes(shot.time_of_day)) shot.time_of_day = variants[0];
      App.dirty = true; composerDirty = true; renderComposer(); return;
    }
    if (ms?.hasAttribute("data-ms-add")) {
      const prev = shots.at(-1), location_id = prev?.location_id || Object.keys(ctx.locs)[0] || "";
      const variants = Object.keys(ctx.locs[location_id]?.variants || {});
      shots.push({ id: "", scene_id: prev?.scene_id || ctx.e.scenes[0]?.id || "S01", location_id, framing: "medium", camera: "", characters: [], action: "", dialogue: [], sound: "", action_seconds: 3, duration_s: 0, duration_locked: false, start_mode: "new", frame_source: "", engine: "", time_of_day: prev?.time_of_day || variants[0] || "", end_frame: "", first_frame: null, frame: { candidates: [], selected: null, locked: false, bible_sig: "" }, takes: { items: [], selected: null, locked: false, trim_in: 0, trim_out: 0 } });
      activeShotId = ""; App.dirty = true; composerDirty = true;
      const created = await PUT(`${ctx.base}/shots`, cleanShots());
      shots.splice(0, shots.length, ...created.shots); activeShotId = shots.at(-1)?.id || ""; App.dirty = false; composerDirty = false;
      await reload(); return;
    }
    if (ms?.hasAttribute("data-ms-save")) { await saveComposer(); return; }
    if (ms?.hasAttribute("data-ms-generate")) {
      const shot = shots.find((s) => s.id === activeShotId); if (!shot) return;
      if (App.dirty) await saveComposer();
      if (shot.frame?.selected == null && shot.start_mode !== "chain") submitFrames({ shot_ids: [shot.id], force: true, source: "", check_model: checker() });
      else startJob(`${ctx.base}/takes`, { shot_ids: [shot.id], takes: 1 });
      return;
    }
    if (foldClick(ev, el, ctx, "frames", $("#frames-list", el), frameCard)) return;
    const t = ev.target.closest("[data-pick], [data-zoom], [data-gate], [data-lock], [data-clearend], [data-render], [data-qwenface], [data-refine], [data-asend], [data-sentprompt], [data-movie-director]") || ev.target, ds = t.dataset;
    if (ds.movieDirector) {
      t.disabled = true;
      let state;
      try { state = await POST(`${ctx.base}/movie-director/control`, { action: ds.movieDirector }); }
      catch (error) { t.disabled = false; toast(String(error.message || error), true); return; }
      ctx.e.movie_director = state;
      el.querySelectorAll("[data-movie-director]").forEach((button) => {
        button.dataset.movieDirector = state.paused ? "resume" : "pause";
        button.textContent = state.paused ? "Resume directing" : "Pause directing";
        button.disabled = false;
      });
      if (ds.movieDirector === "resume" && !state.active_job && !state.recovery && movieFrameCurrent
        && !(movieFrameCurrent.frame?.candidates || []).length) {
        await submitFrames({ shot_ids: [movieFrameCurrent.id], force: true, source: "", check_model: checker() });
      }
      if (ds.movieDirector === "resume") reload();
      return;
    }
    if (ds.directReview && ds.shot) { await openMovieDirectorForShot(ctx, ds.shot, ds.directReview === "frame" ? "first-frame image" : "video take"); return; }
    if (ds.sentprompt != null && ds.shot) { const s = shots.find((x) => x.id === ds.shot); if (s) showSentPrompt(s, +ds.sentprompt); return; }
    if (composerDirty && t.matches("[data-pick], [data-rm], [data-gate], [data-lock], [data-clearend], [data-render], [data-qwenface], [data-refine], [data-asend]")) await saveComposer();
    if (ds.zoom) zoom(ds.zoom);
    if (t.classList.contains("shot-desc")) t.classList.toggle("open");
    if (ds.gate) setGate(ctx, ds.gate, ds.val === "1");
    if (ds.pick != null && ds.shot) { await POST(`${ctx.base}/shots/${ds.shot}/frame`, { select: +ds.pick }); reload(); }
    if (ds.rm != null && ds.shot) { await POST(`${ctx.base}/shots/${ds.shot}/frame`, { remove: +ds.rm }); reload(); }
    if (ds.qwenface != null && ds.shot) startJob(`${ctx.base}/shots/${ds.shot}/frame_correction`, { index: +ds.qwenface });
    if (ds.refine && ds.shot) startJob(`${ctx.base}/shots/${ds.shot}/refine`, { index: +ds.idx, engine: ds.refine, denoise: parseFloat($(`#dn-${ds.shot}`)?.value || "0.3") });
    if (ds.lock && ds.shot) {
      await POST(`${ctx.base}/shots/${ds.shot}/frame`, { lock: ds.lock === "1" });
      if (isMovie && ds.lock === "1" && !ctx.e.movie_director?.paused) {
        const index = shots.findIndex((shot) => shot.id === ds.shot);
        const next = shots.slice(index + 1).find((shot) => shot.start_mode !== "chain" && (!shot.frame?.locked || shot._stale));
        if (next && !(next.frame?.candidates || []).length) {
          toast(`Frame approved for ${ds.shot}. Generating the next frame, ${next.id}.`);
          await submitFrames({ shot_ids: [next.id], force: true, source: "", check_model: checker() });
          reload();
          return;
        }
        if (next) toast(`Frame approved for ${ds.shot}. Review the existing candidates for ${next.id}.`);
        else toast("All feature-film frames are approved. Approve the frame stage to continue to Takes.");
      }
      reload();
    }
    if (ds.render && ds.shot) submitFrames({ shot_ids: [ds.shot], force: true, source: $(`#src-${ds.shot}`).value, check_model: checker() });
    if (ds.clearend && ds.shot) { await POST(`${ctx.base}/shots/${ds.shot}/frame`, { clear_end: true }); reload(); }
    if (ds.asend && ds.shot) { await POST(`${ctx.base}/shots/${ds.shot}/frame`, { set_end: ds.asend }); toast("Set as end frame."); reload(); }
  };
  el.onchange = async (ev) => {
    const t = ev.target;
    if (t.id?.startsWith("src-")) {
      if (t.id === "src-override") { configureOpenArtOptions(t.value); return; }
      const shotId = t.id.slice(4), shot = shots.find((item) => item.id === shotId);
      const button = el.querySelector(`[data-render][data-shot="${shotId}"]`);
      if (shot && button) {
        const source = t.value || shot._source || shot.frame_source;
        configureOpenArtOptions(source);
        button.textContent = `Render ${isOpenArtImageFrameSource(source) ? 1 : ctx.e._settings.candidates_per_shot} more`;
      }
      return;
    }
    if (t.matches?.("[data-openart-option]")) { selectedOpenArtOptions(); return; }
    if (t.id === "ms-shot") { activeShotId = t.value; renderComposer(); return; }
    if (t.dataset.upframe) { const f = t.files[0]; if (f) { if (composerDirty) await saveComposer(); uploadFrame(ctx, t.dataset.upframe, f, false); } t.value = ""; }
    if (t.dataset.upend) { const f = t.files[0]; if (f) { if (composerDirty) await saveComposer(); uploadFrame(ctx, t.dataset.upend, f, true); } t.value = ""; }
    if (t.id === "ms-aspect" || t.id === "ms-resolution") {
      const aspect = $("#ms-aspect").value, resolution = $("#ms-resolution").value;
      if (composerDirty) await saveComposer();
      PUT(`${ctx.base}/output`, { aspect, resolution }).then((updated) => {
      const freshShots = updated.shots || [];
      Object.assign(ctx.e, updated); ctx.e.shots = shots; shots.splice(0, shots.length, ...freshShots); App.dirty = composerDirty; renderComposer(); toast("Episode output settings saved.");
      }).catch((error) => { App.dirty = composerDirty; renderComposer(); toast(error.message || "Could not save output settings.", true); });
    }
  };
  el.oninput = (ev) => {
    const t = ev.target;
    if (t.id === "ms-action") {
      const shot = shots.find((s) => s.id === activeShotId);
      if (shot) { shot.action = t.value; App.dirty = true; composerDirty = true; }
    }
  };
  App.refreshers.push(reload);
}

function isOpenArtImageFrameSource(source) {
  return String(source || "").startsWith("openart_cli_image:") || String(source || "").startsWith("openart_mcp_image:");
}

// ── Facial expressions forced per character (frames: Qwen edit; takes: prompt + negative) ──
let EXPRESSIONS = null;
async function loadExpressions() {
  if (!EXPRESSIONS) EXPRESSIONS = await GET("/api/expressions").catch(() => ({ expressions: [], strengths: [] }));
  return EXPRESSIONS;
}
function expressionRow(ctx, sh, withApply) {
  const cast = sh.characters || [];
  if (!cast.length || !EXPRESSIONS) return "";
  const opts = (cur) => `<option value="">auto (from the story)</option>` + EXPRESSIONS.expressions.map((x) =>
    `<option value="${esc(x.id)}" ${cur === x.id ? "selected" : ""}>${esc(x.label)}</option>`).join("");
  const str = (cur) => EXPRESSIONS.strengths.map((x) => `<option value="${x}" ${(cur || "clear") === x ? "selected" : ""}>${x}</option>`).join("");
  return `<div class="row small expr-row" style="margin:4px 0;gap:6px;flex-wrap:wrap">Face:
    ${cast.map((c) => `<span class="row" style="gap:4px"><b>${esc(charName(ctx, c.id))}</b>
      <select data-expr-shot="${esc(sh.id)}" data-expr-char="${esc(c.id)}" aria-label="Expression for ${esc(charName(ctx, c.id))}">${opts(c.expression)}</select>
      <select data-expr-shot="${esc(sh.id)}" data-expr-char="${esc(c.id)}" data-expr-strength="1" aria-label="Strength" ${c.expression ? "" : "disabled"}>${str(c.expression_strength)}</select></span>`).join("")}
    ${withApply && cast.some((c) => c.expression) && sh.frame.selected != null ? `<button data-expr-apply="${esc(sh.id)}" title="Edit the selected frame so the faces show the chosen expressions">Apply to frame</button>` : ""}</div>`;
}
function wireExpressions(el, ctx) {
  el._exprCtx = ctx;
  if (el._exprWired) return;
  el._exprWired = true;
  el.addEventListener("change", async (ev) => {
    const t = ev.target, x = el._exprCtx;
    if (!t.dataset.exprShot) return;
    const row = t.closest(".expr-row");
    const pick = row.querySelector(`select[data-expr-char="${t.dataset.exprChar}"]:not([data-expr-strength])`);
    const strength = row.querySelector(`select[data-expr-char="${t.dataset.exprChar}"][data-expr-strength]`);
    try {
      await POST(`${x.base}/shots/${t.dataset.exprShot}/expression`, { character: t.dataset.exprChar, expression: pick.value, strength: strength.value });
      toast(pick.value ? "Expression set. New frames and takes use it; Apply to frame changes the current frame." : "Expression back to auto.");
      reload();
    } catch (err) { toast(String(err.message || err), true); }
  });
  el.addEventListener("click", (ev) => {
    const id = ev.target.dataset?.exprApply;
    if (id) startJob(`${el._exprCtx.base}/shots/${id}/frame_expression`, {});
  });
}

function frameCard(ctx, sh) {
  const who = (sh.characters || []).map((c) => esc(charName(ctx, c.id) + (c.position ? ` (${c.position})` : ""))).join(", ");
  const cands = sh.frame.candidates || [];
  const chained = sh.start_mode === "chain";
  const needs = !chained && sh.frame.selected == null;
  const folded = !openCards.frames.has(sh.id);
  return `<div class="shot-card ${sh.frame.locked ? "locked" : ""} ${needs ? "needs" : ""} ${folded ? "folded" : ""}" data-card="${esc(sh.id)}">
    <div class="shot-head">${foldBtn("frames", sh.id)}<span class="id" data-card-fold="${esc(sh.id)}">${esc(sh.id)}</span>${folded && cands.length ? `<span class="muted small">${pl(cands.length, "candidate")}</span>` : ""}<span class="muted">${esc(sh.framing)} · ${who || "no characters"} · ${fmtDur(sh.duration_s)}</span>
      <span class="chip accent">${sourceLabel(sh._source)}</span>${sh._loras.length ? `<span class="chip" title="${esc(sh._loras.map((l) => l.name + " @" + l.strength).join("\n"))}">${sh._loras.length} LoRA</span>` : ""}
      ${sh._stale ? `<span class="chip warn" title="bible changed since these frames were made">stale</span>` : ""}
      ${sh.frame.locked ? `<span class="chip good">locked</span>` : ""}${needs ? `<span class="chip warn">pick a frame</span>` : ""}<span class="grow"></span>
      ${chained ? "" : `<select id="src-${sh.id}"><option value="">${sourceLabel(sh._source)}</option><option value="flux_lora">Flux + LoRA</option><option value="zimage">Z-Image</option><option value="qwen_refs">Z-Image + Qwen identity</option><option value="qwen_2511">Qwen 2511 from photos</option>${imageOptions()}</select>
      <button data-render="1" data-shot="${sh.id}">Render ${isOpenArtImageFrameSource(sh._source || sh.frame_source) ? 1 : ctx.e._settings.candidates_per_shot} more</button>
      <label class="btn file-pick" style="margin:0;color:var(--ink)">Upload photo<input type="file" accept="image/*,.heic,.heif" data-upframe="${sh.id}" aria-label="Upload photo for ${esc(sh.id)}"></label>`}
      ${ctx.d.series.production_type === "movie" ? `<button data-direct-review="frame" data-shot="${sh.id}">Tell Director</button>` : ""}<button data-lock="${sh.frame.locked ? 0 : 1}" data-shot="${sh.id}">${sh.frame.locked ? "Unlock" : "Lock"}</button></div>
    <div class="muted small shot-desc" title="Click to show all">${esc(sh.action)}${(sh.dialogue || []).length ? " · " + sh.dialogue.map((d) => esc(charName(ctx, d.speaker) + ": " + d.line)).join(" / ") : ""}</div>
    ${chained ? `<p class="muted">Chained: this shot starts from the last frame of ${esc("the previous shot's")} selected take (made at the Takes stage).</p>` : ""}
    ${expressionRow(ctx, sh, true)}
    <details class="frame-opts"><summary>Prompt, end frame &amp; refine${sh.end_frame ? " · end frame set" : ""}</summary>
      ${sh.first_frame ? `<p class="muted small">This prompt is compiled from the opening-frame blocking in Shot list. Later actions and portrait poses do not set the opening positions.</p>` : ""}
      <pre class="prompt">${esc(sh._image_prompt)}</pre>
      <div class="row small" style="margin:6px 0">End frame (optional, LTX):
        ${sh.end_frame ? `<img src="${media(sh.end_frame)}" style="height:44px;border-radius:4px" data-zoom="${media(sh.end_frame)}"><button class="link" data-clearend="1" data-shot="${sh.id}">clear</button>` : `<span class="muted">none</span>`}
        <label class="btn file-pick" style="margin:0">Upload end frame<input type="file" accept="image/*,.heic,.heif" data-upend="${sh.id}" aria-label="Upload end frame for ${esc(sh.id)}"></label>
        <span class="grow"></span>refine strength <input id="dn-${sh.id}" type="number" min="0.1" max="0.8" step="0.05" value="0.3" style="width:64px"></div>
    </details>
    <div class="cands"><div class="cands-in">${cands.map((c, k) => `<div class="cand ${sh.frame.selected === k ? "sel" : ""}">
      <div class="frame"><img src="${media(c.file)}" data-zoom="${media(c.file)}" loading="lazy"></div>
      <div class="meta"><span class="code">${esc(sh.id)}/${String.fromCharCode(65 + k)}</span>${sh.frame.selected === k ? `<span class="pick">picked</span>` : ""}<span>${sourceLabel(c.source)}${c.plate ? ", on location plate" : ""}</span> ${checkChip(c)}</div>
      <div class="acts">${sh.frame.selected === k ? ""  : `<button data-pick="${k}" data-shot="${sh.id}">Pick this</button>`}
        ${(sh.characters || []).length === 1 ? `<button data-qwenface="${k}" data-shot="${sh.id}" title="Correct this single character using the uploaded portrait">Correct face</button>` : ""}
        <button data-sentprompt="${k}" data-shot="${sh.id}" title="The exact prompt, negative prompt, model, seed and references that made this image">Prompt</button>
        <details class="cand-more"><summary aria-label="More actions for ${esc(sh.id)}/${String.fromCharCode(65 + k)}">More</summary><div class="cand-pop">
          ${c.composition ? `<button data-zoom="${media(c.composition)}">View composition before identity</button>` : ""}
          <button data-refine="flux_lora" data-idx="${k}" data-shot="${sh.id}" title="img2img with the character LoRA">Refine with Flux + LoRA</button>
          <button data-refine="zimage" data-idx="${k}" data-shot="${sh.id}" title="img2img to match style">Refine with Z-Image</button>
          <button data-asend="${esc(c.file)}" data-shot="${sh.id}">Use as end frame</button></div></details>
        <button class="danger" data-rm="${k}" data-shot="${sh.id}" aria-label="Delete candidate ${String.fromCharCode(65 + k)}" title="Delete">✕</button></div></div>`).join("") || `<p class="muted" style="padding:20px">No candidates yet.</p>`}</div></div></div>`;
}

// The exact model call(s) behind one frame candidate, as recorded at generation time (cand.sent), or what an older
// candidate kept (its prompt, seed, LoRAs, references) with a note that the full call was not recorded.
const SENT_NOT_PROMPTED = { upload: "an uploaded photo", chain: "the last frame of the previous shot's take", reuse: "a copy of the scene master's frame" };
function sentPromptStages(c) {
  if (c.sent?.stages?.length) return { exact: true, stages: c.sent.stages };
  if (!c.prompt && !(c.identity_prompts || []).length) return { exact: false, stages: [] };
  const stages = [{ label: c.identity_prompts?.length ? "Step 1: composition" : "", engine: c.source, positive: c.prompt || "",
    negative: "", models: [], loras: c.loras || [], input_images: c.refs || [], ref_labels: c.ref_labels || [],
    settings: { seed: c.seed, ...(c.image_options || {}) } }];
  (c.identity_prompts || []).forEach((p, i) => stages.push({ label: `Qwen edit pass ${i + 1}`, engine: "qwen_edit", positive: p, settings: {} }));
  return { exact: false, stages };
}
function sentPromptText(sh, letter, c, info) {
  const lines = [`${sh.id}/${letter} - ${c.file}`];
  info.stages.forEach((st, i) => {
    if (info.stages.length > 1 || st.label) lines.push("", `## ${st.label || `Call ${i + 1}`}`);
    lines.push("", "PROMPT:", st.positive || "(none recorded)");
    if (st.negative) lines.push("", "NEGATIVE:", st.negative);
    const meta = [["Engine", st.engine], ["Model", (st.models || []).join(", ")],
      ["LoRAs", (st.loras || []).map((l) => `${l.name} @${l.strength}`).join(", ")],
      ...Object.entries(st.settings || {}).filter(([, v]) => v != null && v !== "").map(([k, v]) => [k, typeof v === "object" ? JSON.stringify(v) : v]),
      ["References", (st.ref_labels?.length ? st.ref_labels : st.input_images || []).join("; ")]].filter(([, v]) => v !== undefined && v !== "");
    if (meta.length) lines.push("", ...meta.map(([k, v]) => `${k}: ${v}`));
  });
  if (c.batch_index != null) lines.push("", `Batch index: ${c.batch_index} (image ${c.batch_index + 1} of the batch made with this seed)`);
  return lines.join("\n");
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true; } catch { /* not a secure origin (LAN address): fall back */ }
  const area = document.createElement("textarea"); area.value = text; area.style.position = "fixed"; area.style.opacity = "0";
  document.body.appendChild(area); area.select(); let ok = false; try { ok = document.execCommand("copy"); } catch { ok = false; } area.remove(); return ok;
}
function showSentPrompt(sh, k) {
  const c = (sh.frame.candidates || [])[k]; if (!c) return;
  const letter = String.fromCharCode(65 + k), info = sentPromptStages(c);
  const kv = (label, value) => value === undefined || value === null || value === "" ? "" : `<dt>${esc(label)}</dt><dd>${esc(String(value))}</dd>`;
  const stageHtml = info.stages.map((st, i) => {
    const settings = Object.entries(st.settings || {}).filter(([, v]) => v != null && v !== "").map(([key, v]) => kv(key.replace(/_/g, " "), typeof v === "object" ? JSON.stringify(v) : v)).join("");
    const refs = st.ref_labels?.length ? st.ref_labels : st.input_images || [];
    return `<section class="sent-stage">${info.stages.length > 1 || st.label ? `<h4>${esc(st.label || `Call ${i + 1}`)}</h4>` : ""}
      <div class="row sent-h"><b>Prompt</b><span class="grow"></span><button class="link" data-copystage="${i}">Copy prompt</button></div>
      <pre class="prompt">${esc(st.positive || "(none recorded)")}</pre>
      ${st.negative ? `<div class="sent-h"><b>Negative prompt</b></div><pre class="prompt">${esc(st.negative)}</pre>` : ""}
      <dl class="sent-meta">${kv("engine", st.engine)}${kv("model", (st.models || []).join(", "))}${kv("LoRAs", (st.loras || []).map((l) => `${l.name} @${l.strength}`).join(", "))}${settings}${kv("references", refs.join("\n"))}</dl></section>`;
  }).join("");
  const why = info.exact ? `<p class="muted small">Exactly what was sent to the model${info.stages.length > 1 ? "s, call by call" : ""}${c.sent.recorded ? `, recorded ${esc(c.sent.recorded.replace("T", " ").slice(0, 16))}` : ""}.</p>`
    : info.stages.length ? `<p class="notice small">This frame was made before full prompts were recorded. Shown is the prompt the studio kept for it; the negative prompt, model and sampler settings were not saved.</p>`
    : `<p class="notice small">No prompt was recorded for this frame${SENT_NOT_PROMPTED[c.source] ? `: it is ${SENT_NOT_PROMPTED[c.source]}` : ` (source: ${esc(sourceLabel(c.source))})`}.${c.from || c.source_frame ? ` Made from ${esc(c.from || c.source_frame)}.` : ""}</p>`;
  const full = sentPromptText(sh, letter, c, info);
  modal(`<div class="sent-prompt"><div class="row"><h3 class="grow" style="margin:0">${esc(sh.id)}/${letter} prompt</h3>
      ${info.stages.length ? `<button id="sent-copy-all" class="primary">Copy all</button>` : ""}<button id="sent-close">Close</button></div>
    <div class="row small muted" style="margin:6px 0">${esc(sourceLabel(c.source))}${c.seed != null ? ` · seed ${esc(String(c.seed))}` : ""}${c.batch_index != null ? ` · batch image ${c.batch_index + 1}` : ""}</div>
    ${why}${stageHtml}</div>`);
  const body = $("#modal-body");
  $("#sent-close").onclick = closeModal;
  if ($("#sent-copy-all")) $("#sent-copy-all").onclick = async () => toast(await copyText(full) ? "Prompt details copied." : "Could not copy; select the text instead.", false);
  body.querySelectorAll("[data-copystage]").forEach((b) => { b.onclick = async () => toast(await copyText(info.stages[+b.dataset.copystage].positive || "") ? "Prompt copied." : "Could not copy; select the text instead."); });
}

// ── 4. Animatic ─────────────────────────────────────────────────────────
async function tabAnimatic(el, ctx) {
  const items = ctx.e.shots.map((sh) => {
    const f = selFrame(sh) || sh.frame.candidates[0];
    const cap = (sh.dialogue || []).map((d) => `${charName(ctx, d.speaker)}: ${d.line}`).join("  /  ");
    return { id: sh.id, src: f ? media(f.file) : "", dur: +sh.duration_s || 2, cap, action: sh.action, missing: !f };
  });
  const total = items.reduce((a, b) => a + b.dur, 0);
  const nMissing = items.filter((i) => i.missing).length;
  const v = ctx.e._settings.video || {}, ratio = v.width && v.height ? `${v.width} / ${v.height}` : "16 / 9";
  const starts = items.map((_, i) => items.slice(0, i).reduce((a, b) => a + b.dur, 0));
  el.innerHTML = `
    <div class="row anim-bar"><span class="muted">${fmtSec(total)} · ${pl(items.length, "shot")}</span>${nMissing ? `<span class="chip warn">${pl(nMissing, "shot")} without a frame</span>` : ""}
      <span class="grow"></span>
      <button id="export">Export animatic.mp4</button>${ctx.e.outputs?.animatic ? `<a href="${media(ctx.e.outputs.animatic)}" target="_blank">open animatic.mp4</a>` : ""}
      ${gateBtn(ctx, "animatic", "pacing")}</div>
    <div class="anim-stage">
      <div class="player ${v.height > v.width ? "portrait" : ""}" id="player" style="aspect-ratio:${ratio};--ar:${v.width && v.height ? v.width / v.height : 16 / 9}" title="Click to play or pause"><img id="pimg" alt=""><div class="tag" id="ptag"></div><div class="cap" id="pcap"></div>
        <div class="pbar"><div id="pbar"></div></div></div>
      <div class="anim-controls">
        <button id="prev" aria-label="Previous shot" title="Previous shot (←)">${ic("left")}</button>
        <button class="primary" id="play" title="Play / pause (Space)">Play</button>
        <button id="next" aria-label="Next shot" title="Next shot (→)">${ic("chev")}</button>
        <button id="restart" title="Back to the first shot (Home)">Restart</button>
        <label class="row small" style="margin:0"><input type="checkbox" id="showact"> show action text</label>
        <span class="muted small" id="ptime"></span>
      </div>
    </div>
    <div class="timeline" id="tl">${items.map((it, k) => `<div data-k="${k}" class="${it.missing ? "missing" : ""}" style="flex:${it.dur}" title="${esc(it.id)} ${fmtDur(it.dur)}">${esc(it.id.replace(/^.*_SH/, "SH"))}</div>`).join("")}</div>
    <p class="muted small">Change durations in the Shot list tab (editing a duration locks it).</p>`;
  let k = 0, timer = null, playing = false;
  const show = (i) => {
    if (!el.isConnected) { playing = false; clearTimeout(timer); return; }  // left the page while playing
    k = i; const it = items[i]; if (!it) return;
    $("#pimg").src = it.src || ""; $("#pimg").style.visibility = it.src ? "visible" : "hidden";
    $("#ptag").textContent = `${it.id} · ${fmtDur(it.dur)}${it.missing ? " · no frame" : ""}`;
    $("#pcap").textContent = $("#showact").checked && it.action ? `${it.cap ? it.cap + "\n" : ""}[${it.action}]` : it.cap;
    $$("#tl div").forEach((d, j) => d.classList.toggle("on", j === i));
    $("#ptime").textContent = `${k + 1} / ${items.length} · ${fmtSec(starts[k])} of ${fmtSec(total)}`;
    $("#pbar").style.width = `${total ? (starts[k] / total) * 100 : 0}%`;
  };
  const step = () => { if (!playing) return; timer = setTimeout(() => { if (k + 1 < items.length) { show(k + 1); step(); } else { playing = false; $("#play").textContent = "Play"; } }, items[k].dur * 1000); };
  const player = $("#player");
  const go = (i) => { if (i < 0 || i >= items.length) return; clearTimeout(timer); show(i); if (playing) step(); };
  const toggle = () => { playing = !playing; $("#play").textContent = playing ? "Pause" : "Play"; clearTimeout(timer); if (playing) step(); };
  $("#play").onclick = toggle;
  $("#player").onclick = toggle;
  $("#prev").onclick = () => go(k - 1);
  $("#next").onclick = () => go(k + 1);
  $("#restart").onclick = () => go(0);
  $("#tl").onclick = (e) => { const i = e.target.dataset.k; if (i != null) go(+i); };
  // Swipe on the player for the previous/next shot.
  let sx = null;
  $("#player").addEventListener("touchstart", (e) => { sx = e.touches[0].clientX; }, { passive: true });
  $("#player").addEventListener("touchend", (e) => { if (sx == null) return; const dx = e.changedTouches[0].clientX - sx; sx = null; if (Math.abs(dx) > 40) { e.preventDefault(); go(k + (dx < 0 ? 1 : -1)); } });
  const keys = (e) => {
    if (!player.isConnected) return document.removeEventListener("keydown", keys);
    if (e.target.closest("input, textarea, select") || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "ArrowRight") go(k + 1); else if (e.key === "ArrowLeft") go(k - 1); else if (e.key === "Home") go(0);
    else if (e.key === " ") { if (e.target.closest("button")) return; toggle(); } else return;
    e.preventDefault();
  };
  document.addEventListener("keydown", keys);
  $("#export").onclick = () => startJob(`${ctx.base}/animatic`);
  el.addEventListener("click", (e) => { if (e.target.dataset.gate) setGate(ctx, e.target.dataset.gate, e.target.dataset.val === "1"); });
  show(0);
}

// ── 5. Takes ────────────────────────────────────────────────────────────
// The takes editor starts folded until the Takes stage is approved. After approval, opening or closing it is remembered on this device.
const EDITOR_OPEN_KEY = "reelwright.takesEditorOpen";
let editorOpen = (() => { try { return localStorage.getItem(EDITOR_OPEN_KEY) === "1"; } catch { return false; } })();
async function tabTakes(el, ctx) {
  const shots = ctx.e.shots;
  const isMovie = ctx.d.series.production_type === "movie";
  const movieTakeCurrent = isMovie ? shots.find((shot) => !shot.takes?.locked) : null;
  const spf = ctx.e.stats?.spf || {};
  const models = await GET("/api/models");
  ctx.motionLib = await GET("/api/motion_library").catch(() => []);
  await loadExpressions(); wireExpressions(el, ctx);
  el.innerHTML = `
    ${isMovie && ctx.e.movie_director?.recovery ? `<div class="notice" role="status">A movie ${esc(ctx.e.movie_director.recovery.kind === "frames" ? "frame" : ctx.e.movie_director.recovery.kind === "takes" ? "take" : "planning")} job stopped (${esc(ctx.e.movie_director.recovery.status)}): ${esc(ctx.e.movie_director.recovery.message)} Saved outputs are kept; review them or retry the current shot.</div>` : ""}
    ${isMovie ? `<div class="notice">${ctx.e.movie_director?.active_job ? `Director is generating a take for <b>${esc(ctx.e.movie_director.active_job.shot_id || "the plan")}</b>${ctx.e.movie_director.active_job.phase ? ` — ${esc(ctx.e.movie_director.active_job.phase)}` : ""}.` : movieTakeCurrent ? `Director's next take: <b>${esc(movieTakeCurrent.id)}</b> — review generated candidates and click “Approve take” before continuing.` : "Every feature-film take is approved. Review the edit in the Takes editor."} Takes render after all first frames are approved — one shot or several at once — and each take waits for your approval. <button type="button" data-movie-director="${ctx.e.movie_director?.paused ? "resume" : "pause"}">${ctx.e.movie_director?.paused ? "Resume directing" : "Pause directing"}</button></div>` : ""}
    ${isMovie && ctx.e.gates?.takes ? `<div class="card"><div class="row"><b class="grow">Feature film assembly</b><span class="muted small">${ctx.e.movie_director?.completion?.approved_takes || 0}/${shots.length} approved takes · ${fmtSec(ctx.e.movie_director?.completion?.planned_seconds || 0)} planned</span><button class="primary" id="movie-assemble">Build movie cut from approved takes</button><a class="btn" href="#/s/${ctx.sid}/e/${ctx.eid}/cut">Open Cut</a></div><p class="muted small">Builds or refreshes the Takes timeline in story order. Your take library stays intact; edit the cut and render it in Cut.</p></div>` : ""}
    ${(() => { const n = ctx.e.shots.filter((s) => s.takes?.openart_pending?.history_id).length; return n ? `<div class="notice row"><span class="grow">⚠ ${pl(n, "paid OpenArt video")} from an interrupted render ${n === 1 ? "was" : "were"} never downloaded. Collecting ${n === 1 ? "it" : "them"} spends no credits.</span><button class="primary" id="oa-resume">Collect</button></div>` : ""; })()}
    ${ctx.e.reference_rebuild?.source ? `<div class="card"><div class="row"><b class="grow">Reference film</b><button class="primary" id="reference-render">Resume reference render</button><button id="reference-activity">Show queue</button></div><p class="muted small">Recreate the reference performance with this project's characters. Completed shots are kept; dialogue and timing follow the original. ${ctx.e.reference_rebuild.shots_done || 0}/${ctx.e.shots.length} shots saved · ${esc(ctx.e.reference_rebuild.status || "ready")}</p></div>` : !ctx.e.gates.frames ? `<div class="notice">First frames aren't approved yet. Shots without a selected frame are skipped.</div>` : ""}
    <div id="take-history"></div>
    <div id="claude-overall">${claudeOverall(ctx.e)}</div>
    <details class="take-editor-panel" ${ctx.e.gates?.takes && editorOpen ? "open" : ""}><summary>Takes editor</summary><div id="take-timeline"></div></details>
    <details class="take-library-panel" open><summary>Take library &amp; batch generation</summary>
    <div class="card take-toolbar">
      <div class="tt-fields">
        <label class="tt-field">Takes per shot <input id="ntakes" type="number" min="1" max="8" value="${ctx.e._settings.takes_per_shot}"></label>
        <label class="tt-field tt-model">Video model <select id="take-model"><option value="">Per-shot / project default</option>${models.map(m => `<option value="${esc(m.id)}" data-engine="${m.engine}" ${m.available === false ? `disabled title="${esc(m.note)}"` : ""}>${esc(m.name)}${m.available === false ? " (unavailable)" : ""}</option>`).join("")}</select></label>
      </div>
      <div class="take-cost-estimate" id="take-cost-estimate" hidden aria-live="polite"></div>
      <div class="tt-actions">
        <button class="primary" id="render-missing" ${isMovie ? "title=\"Renders a take for every unapproved shot without one; you still approve each take\"" : ""}>Render shots without takes</button>
        <button id="render-checked" title="Render only the shots ticked on their cards">Render checked shots</button>
        <label class="row small check-all" style="margin:0"><input type="checkbox" id="chk-all" data-chk-all aria-label="Select all shots for batch render"> Select all</label>
        ${songFile(ctx.e) ? `<button id="sing-song" title="Music video: InfiniteTalk takes whose mouths follow the singer's isolated vocals from each shot's window in the song">Lip-sync to the song</button>` : ""}
        ${songFile(ctx.e) ? `<button id="fix-song-lipsync" title="Keep each shot's selected take (e.g. a Higgsfield clip) but correct only its mouth to the song's vocals, with a local LatentSync pass">Fix lip-sync on selected takes</button>` : ""}
        <span class="grow"></span>
        <details class="more-menu tt-comfy"><summary class="btn" title="Download ComfyUI workflows (plus their input files) that reproduce this episode's frames and takes">ComfyUI export…</summary><div class="more-pop">
          <button data-comfy-export="0" title="Each shot's selected frame and take (the newest where none is selected). Ticked shots only, if any are ticked.">Selected frame + take per shot</button>
          <button data-comfy-export="1" title="Every frame candidate and every take. Ticked shots only, if any are ticked.">Every frame and take</button></div></details>
        <details class="more-menu tt-delete"><summary class="btn" title="Remove takes from shots. The video files stay on disk.">Delete…</summary><div class="more-pop">
          <button class="danger" id="delete-checked" disabled title="Remove the takes of the ticked shots from their cards. The video files stay on disk.">Delete checked</button>
          <button class="danger" id="delete-all" title="Remove every take from every shot. The video files stay on disk.">Delete all takes</button></div></details>
        ${gateBtn(ctx, "takes", "takes")}
      </div>
      <p class="muted small tt-note">${(() => { const done = shots.filter((s) => (s.takes.items || []).length).length; return `${done} of ${pl(shots.length, "shot")} have takes`; })()} · measured speed: ${Object.entries(spf).map(([k, v]) => `${k} ${v} s/frame`).join(", ") || "not measured yet"} · est. ${fmtSec(ctx.e._estimate_s)} for all</p>
    </div>
    <h2>Take library</h2><p class="muted small">Generate candidates here, then add them to the timeline or replace its selected clip. Library picks and source files stay available.</p>
    <div class="list-bar"><button data-fold-all="1">${foldAllLabel("takes")}</button></div>
    <div id="take-library">${shots.map((sh) => takeCard(ctx, sh)).join("")}</div></details>`;
  const projectEngine = ctx.d.bible.style?.default_engine || "ltx";
  if (isMovie) { $("#ntakes").value = "1"; $("#ntakes").disabled = true; }
  if (shots.some((sh) => ["openart", "openart_mcp"].includes(sh.engine || projectEngine))) { $("#ntakes").value = "1"; $("#ntakes").max = "2"; }
  // "All shots" ticks every shot card; the button shows how many are ticked. Ticks survive in-place updates of the cards.
  const boxes = () => $$("input[data-chk]", el);
  const refreshChecks = () => {
    const all = $("#chk-all", el), count = boxes().filter((b) => b.checked).length;
    all.checked = count > 0 && count === boxes().length; all.indeterminate = count > 0 && count < boxes().length;
    $("#render-checked", el).textContent = count ? `Render checked shots (${count})` : "Render checked shots";
    const del = $("#delete-checked", el); del.disabled = !count; del.textContent = count ? `Delete checked (${count})` : "Delete checked";
  };
  $$("[data-comfy-export]", el).forEach((btn) => btn.onclick = () => {
    btn.closest("details").open = false;
    const ticked = boxes().filter((b) => b.checked).map((b) => b.dataset.chk);
    const url = `${ctx.base}/comfy_export?all=${btn.dataset.comfyExport}${ticked.length ? `&shots=${encodeURIComponent(ticked.join(","))}` : ""}`;
    // Fetch + blob buffers the full archive in JS memory, and blob downloads are unreliable on mobile.
    // Let the browser download the FileResponse directly from the attachment URL instead.
    const link = Object.assign(document.createElement("a"), { href: url, download: "comfyui_export.zip" });
    link.hidden = true;
    document.body.append(link);
    toast("Building the ComfyUI export. Check your browser downloads when it is ready.");
    link.click();
    link.remove();
  });
  const delMenu = $(".tt-delete", el);
  if (delMenu) delMenu.addEventListener("click", (ev) => { if (ev.target.closest("button")) delMenu.open = false; });
  $("#chk-all", el).onchange = (ev) => { boxes().forEach((b) => { b.checked = ev.target.checked; }); refreshChecks(); };
  el.addEventListener("change", async (ev) => {
    if (ev.target.matches("input[data-chk]")) { refreshChecks(); estimateTakeCosts(); }
    const preset = ev.target.dataset.motionPreset;
    if (preset) {
      const fd = new FormData(); fd.append("preset", ev.target.value);
      try {
        const fresh = await FORM(`${ctx.base}/shots/${preset}/motion_ref`, fd);
        const local = ctx.e.shots.find((s) => s.id === preset), saved = (fresh.shots || []).find((s) => s.id === preset);
        if (local && saved) {
          for (const k of ["motion_preset", "motion_ref", "motion_ref_start", "_motion_prompt"]) local[k] = saved[k];
          if (ctx.repaint) ctx.repaint([preset]);
        }
        toast(ev.target.value ? "Motion set: this shot renders with Wan 2.2 Animate." : "Motion removed."); reload();
      }
      catch (err) { toast(String(err.message || err), true); }
      return;
    }
    const bv = ev.target.dataset.beatsvid;
    if (bv && ev.target.files[0]) {
      const fd = new FormData(); fd.append("file", ev.target.files[0]);
      try { await FORM(`${ctx.base}/shots/${bv}/beats_from_video`, fd); toast(`Reading the video for ${bv}; its timed prompt appears when done.`); }
      catch (err) { toast(String(err.message || err), true); }
      ev.target.value = "";
      return;
    }
    const up = ev.target.dataset.upmotion;
    if (up && ev.target.files[0]) {
      const fd = new FormData(); fd.append("file", ev.target.files[0]);
      try {
        const fresh = await FORM(`${ctx.base}/shots/${up}/motion_ref`, fd);
        const local = ctx.e.shots.find((s) => s.id === up), saved = (fresh.shots || []).find((s) => s.id === up);
        if (local && saved) {
          for (const k of ["motion_preset", "motion_ref", "motion_ref_start", "_motion_prompt"]) local[k] = saved[k];
          if (ctx.repaint) ctx.repaint([up]);
        }
        toast("Motion reference set. Render this shot with Wan 2.2 Animate."); reload();
      }
      catch (err) { toast(String(err.message || err), true); }
      ev.target.value = "";
    }
  });
  // Delete takes of the ticked shots, or of all shots. Locked shots are skipped. Only the lists change: the files stay on disk.
  const deleteTakes = async (ids) => {
    const items = {}; let takes = 0, locked = 0;
    for (const sh of ctx.e.shots) {
      if (ids && !ids.includes(sh.id)) continue;
      const count = (sh.takes.items || []).length;
      if (!count) continue;
      if (sh.takes.locked) { locked++; continue; }
      items[sh.id] = [...Array(count).keys()]; takes += count;
    }
    const shotCount = Object.keys(items).length;
    if (!takes) return toast(locked ? `${pl(locked, "shot")} with takes ${locked === 1 ? "is" : "are"} locked. Unlock ${locked === 1 ? "it" : "them"} first.` : "There are no takes to delete.", true);
    const note = locked ? ` ${pl(locked, "locked shot")} will be skipped.` : "";
    if (!(await ask(`Delete ${pl(takes, "take")} from ${pl(shotCount, "shot")}? The video files stay on disk, but the shots lose these takes, the Takes approval is reopened, and the rendered films listed in Cut are cleared (you can render again).${note}`, `Delete ${pl(takes, "take")}`, true))) return;
    try {
      await POST(`${ctx.base}/delete_assets`, { kind: "take", items });
      boxes().forEach((b) => { b.checked = false; }); refreshChecks();
      toast(`Deleted ${pl(takes, "take")}.`); await reload();
    } catch { /* the server's reason is already shown */ }
  };
  $("#delete-checked", el).onclick = () => deleteTakes($$("input[data-chk]:checked", el).map((x) => x.dataset.chk));
  $("#delete-all", el).onclick = () => deleteTakes(null);
  const n = () => isMovie ? 1 : parseInt($("#ntakes").value) || 1;
  const modelChoice = () => {
    const option = $("#take-model").selectedOptions[0];
    return { engine: option.dataset.engine || "", model: option.value };
  };
  let estimateRequest = 0;
  const estimateTakeCosts = async () => {
    const box = $("#take-cost-estimate", el), choice = modelChoice();
    const selected = boxes().filter((input) => input.checked).map((input) => input.dataset.chk);
    const force = selected.length > 0;
    const targeted = shots.filter((sh) => (!force || selected.includes(sh.id))
      && !(sh.takes?.locked && !force)
      && (force || !(sh.takes?.items || []).length && !(sh.takes?.remote_pending || []).length));
    if (!box) return;
    if (!["openart", "openart_mcp"].includes(choice.engine) || !choice.model || !targeted.length) {
      box.hidden = true; box.replaceChildren(); return;
    }
    const request = ++estimateRequest;
    box.hidden = false;
    box.innerHTML = `<b>Credit estimate</b><span>Checking ${esc(choice.model)} pricing…</span>`;
    try {
      const estimate = await POST(`${ctx.base}/takes/estimate`, {
        ...choice, shot_ids: force ? selected : [], force, takes: n(),
      });
      if (request !== estimateRequest) return;
      const details = estimate.lines.map((line) => `<span><b>${esc(line.shot_id)}</b> · ${line.seconds}s · ${Number(line.credits_per_generation).toLocaleString()} credits/video${estimate.takes > 1 ? ` × ${estimate.takes} = ${(Number(line.credits_per_generation) * estimate.takes).toLocaleString()}` : ""}</span>`).join("");
      const balance = estimate.lines.find((line) => line.balance != null)?.balance;
      box.innerHTML = `<b>Estimate · ${esc(choice.engine === "openart_mcp" ? "OpenArt MCP" : "OpenArt CLI")}</b>${details}<strong>${Number(estimate.total_credits).toLocaleString()} credits total for ${pl(estimate.lines.length * estimate.takes, "video")}</strong>${balance == null ? "" : `<small>Balance: ${Number(balance).toLocaleString()} credits</small>`}<small>Price lookup only; the final approval shows a fresh quote before generation.</small>`;
    } catch (error) {
      if (request !== estimateRequest) return;
      box.innerHTML = `<b>Credit estimate unavailable</b><span>${esc(error.message || "Could not retrieve model pricing.")}</span>`;
    }
  };
  const submitTakeBatch = async (body) => {
    const selected = new Set(body.shot_ids || []), explicit = selected.size > 0;
    const targeted = shots.filter((sh) => (!explicit || selected.has(sh.id))
      && !(sh.takes?.locked && !body.force)
      && (body.force || explicit || !(sh.takes?.items || []).length && !(sh.takes?.remote_pending || []).length));
    const engineOverride = body.engine || "";
    const openShots = targeted.filter((sh) => ["openart", "openart_mcp"].includes(engineOverride || sh.engine || projectEngine));
    if (!openShots.length) return startJob(`${ctx.base}/takes`, body);
    const count = Number(body.takes || n());
    if (count > 2) return toast("OpenArt batches are limited to two approved generations per shot. Set takes per shot to 1 or 2.", true);
    let quote;
    try { quote = await POST(`${ctx.base}/takes/quote`, body); }
    catch (error) { return toast(error.message || "Could not estimate OpenArt credits.", true); }
    const breakdown = quote.lines.map((line) => `${line.shot_id}: ${line.model} via ${line.engine === "openart_mcp" ? "MCP" : "CLI"}, ${line.seconds}s · ${Number(line.credits_per_generation).toLocaleString()} × ${quote.takes}`).join("; ");
    const message = `Approve an estimated ${Number(quote.total_credits).toLocaleString()} OpenArt credits for ${quote.lines.length} shot(s) (${breakdown}). Current balance: ${Number(quote.balance).toLocaleString()}. Monthly approved estimates: ${Number(quote.monthly_used).toLocaleString()} / ${Number(quote.limits.monthly).toLocaleString()}. This episode: ${Number(quote.episode_used).toLocaleString()} / ${Number(quote.limits.episode).toLocaleString()}. Protected reserve: ${Number(quote.limits.reserve).toLocaleString()}. This is a fresh model-specific image-to-video quote. OpenArt will receive the approved first frames and prompts only after approval. No automatic paid retries will run.`;
    const approved = await ask(message, `Approve ${Number(quote.total_credits).toLocaleString()} credits`);
    if (!approved) {
      POST(`/api/openart/quotes/${quote.quote_id}/cancel`, {}).catch(() => {});
      return;
    }
    return startJob(`${ctx.base}/takes`, {...body, quote_id: quote.quote_id});
  };
  $("#take-model").onchange = () => {
    const isOpenArt = ["openart", "openart_mcp"].includes(modelChoice().engine);
    if (isOpenArt) $("#ntakes").value = "1";
    $("#ntakes").max = isOpenArt ? "2" : "8";
    estimateTakeCosts();
  };
  $("#ntakes").oninput = estimateTakeCosts;
  $("#ntakes").onchange = estimateTakeCosts;
  estimateTakeCosts();
  ctx.repaint = (ids) => {
    const ticked = new Set($$("input[data-chk]:checked", el).map((b) => b.dataset.chk));
    repaintCards($("#take-library", el), ctx, ids, takeCard);
    $$("input[data-chk]", el).forEach((b) => { b.checked = ticked.has(b.dataset.chk); });
    refreshChecks();  // the "All shots" state and the count follow the restored ticks
  };
  const editor = await mountTakeTimeline($("#take-timeline"), ctx, shotId =>
    submitTakeBatch({shot_ids: [shotId], takes: n(), force: true, ...modelChoice()}));
  // Render history lives outside the editor so it is visible while the editor is folded.
  const history = $("#take-timeline .edit-results", el); if (history) $("#take-history", el).appendChild(history);
  const panel = $(".take-editor-panel", el);
  // The editor measures its own size, so redraw it once it is shown.
  panel.ontoggle = () => { if (ctx.e.gates?.takes) { editorOpen = panel.open; try { localStorage.setItem(EDITOR_OPEN_KEY, editorOpen ? "1" : "0"); } catch { /* private mode */ } } if (panel.open) requestAnimationFrame(() => editor.draw()); };
  const openEditor = () => { if (!panel.open) panel.open = true; };
  const oaResume = $("#oa-resume", el);
  if (oaResume) oaResume.onclick = async () => {
    oaResume.disabled = true;
    try { await POST(`${ctx.base}/takes/openart_resume`, {}); toast("Collecting the interrupted OpenArt videos (Activity)."); }
    catch (error) { toast(String(error.message || error), true); oaResume.disabled = false; }
  };
  const referenceRender = $("#reference-render", el);
  if (referenceRender) referenceRender.onclick = async () => { await startJob(`${ctx.base}/reference_render`, {}); openJobs(true); };
  const referenceActivity = $("#reference-activity", el);
  if (referenceActivity) referenceActivity.onclick = () => openJobs(true);
  $("#render-missing").onclick = () => ctx.e.reference_rebuild?.source
    ? startJob(`${ctx.base}/reference_render`, {}).then(() => openJobs(true))
    : submitTakeBatch({ takes: n(), ...modelChoice() });
  const sing = $("#sing-song", el);
  if (sing) sing.onclick = async () => {
    const ticked = $$("input[data-chk]:checked", el).map((x) => x.dataset.chk);
    const ids = ticked.length ? ticked : ctx.e.shots.filter((sh) => sh.engine === "infinitetalk" && sh.face).map((sh) => sh.id);
    if (!ids.length) return toast("No InfiniteTalk shots with a face. Tick the singing shots, or set their engine to InfiniteTalk and choose the face.", true);
    const which = ticked.length ? `the ${pl(ids.length, "ticked shot")}` : `all ${pl(ids.length, "InfiniteTalk shot")}`;
    if (!(await ask(`Lip-sync ${which} to the song? The singer's vocals are isolated from the song once (cached), then each shot gets a new InfiniteTalk take whose mouth follows the vocals of its own window in the song (shots play back to back from the song's start, each for its planned duration). The new take is selected and placed on the timeline at its planned length, muted so the song plays, with LatentSync off. Existing takes stay in the library. This renders ${pl(ids.length, "take")} on the GPU.`, "Lip-sync to the song"))) return;
    startJob(`${ctx.base}/takes/song`, ticked.length ? { shot_ids: ids } : {});
  };
  const fixSync = $("#fix-song-lipsync", el);
  if (fixSync) fixSync.onclick = async () => {
    const ticked = $$("input[data-chk]:checked", el).map((x) => x.dataset.chk);
    const ids = ticked.length ? ticked : ctx.e.shots.filter((sh) => (sh.takes.items || []).length).map((sh) => sh.id);
    if (!ids.length) return toast("No shots have a take to fix. Render takes first, then tick the shots to correct.", true);
    const which = ticked.length ? `the ${pl(ids.length, "ticked shot")}` : `all ${pl(ids.length, "shot")} with a take`;
    if (!(await ask(`Fix lip-sync on ${which}? Each shot keeps its selected take's video, but its mouth is corrected to the song's isolated vocals for that shot's window, with a local LatentSync pass on the GPU. The corrected take is added, selected and placed on the timeline (muted, so the song plays); the original take stays in the library. This runs ${pl(ids.length, "pass")} on the GPU.`, "Fix lip-sync to the song"))) return;
    startJob(`${ctx.base}/takes/song_correct`, ticked.length ? { shot_ids: ids } : {});
  };
  $("#render-checked").onclick = () => {
    const ids = $$("input[data-chk]:checked").map((x) => x.dataset.chk);
    if (!ids.length) return toast("Tick some shots first", true);
    submitTakeBatch({ shot_ids: ids, takes: n(), force: true, ...modelChoice() });
  };
  el.onclick = async (ev) => {
    if (foldClick(ev, el, ctx, "takes", $("#take-library", el), takeCard)) return;
    const t = ev.target.closest("button") || ev.target, ds = t.dataset;
    if (ds.movieDirector) {
      t.disabled = true;
      let state;
      try { state = await POST(`${ctx.base}/movie-director/control`, { action: ds.movieDirector }); }
      catch (error) { t.disabled = false; toast(String(error.message || error), true); return; }
      ctx.e.movie_director = state;
      el.querySelectorAll("[data-movie-director]").forEach((button) => {
        button.dataset.movieDirector = state.paused ? "resume" : "pause";
        button.textContent = state.paused ? "Resume directing" : "Pause directing";
        button.disabled = false;
      });
      if (ds.movieDirector === "resume" && ctx.e.gates.frames && !state.active_job && !state.recovery && movieTakeCurrent
        && !(movieTakeCurrent.takes?.items || []).length && !(movieTakeCurrent.takes?.remote_pending || []).length) {
        await submitTakeBatch({ shot_ids: [movieTakeCurrent.id], takes: 1, force: true, ...modelChoice() });
      }
      if (ds.movieDirector === "resume") reload();
      return;
    }
    if (ds.directReview && ds.shot) { await openMovieDirectorForShot(ctx, ds.shot, "video take"); return; }
    if (t.id === "movie-assemble") {
      const existingClips = (ctx.e.timeline?.clips || []).length;
      const note = existingClips ? " This replaces the current Takes timeline clips with approved feature-film takes; your take library and source files remain available." : " This creates the Takes timeline from approved feature-film takes.";
      if (!(await ask(`Assemble ${pl(shots.length, "approved take")} in story order?${note}`, "Build movie cut"))) return;
      try {
        await POST(`${ctx.base}/movie-director/assemble`, { replace_existing: existingClips > 0 });
        toast("Movie cut assembled in story order. Opening Cut.");
        location.hash = `#/s/${ctx.sid}/e/${ctx.eid}/cut`;
      } catch (error) { toast(String(error.message || error), true); }
      return;
    }
    if (ds.timelineAdd != null || ds.timelineReplace != null || ds.timelineOverlay != null) openEditor();
    if (ds.timelineAdd != null && ds.shot) return editor.addTake(ds.shot, +ds.timelineAdd);
    if (ds.timelineReplace != null && ds.shot) return editor.addTake(ds.shot, +ds.timelineReplace, true);
    if (ds.timelineOverlay != null && ds.shot) return editor.addOverlay(ds.shot, +ds.timelineOverlay);
    if (editor.dirty && ds.shot) await editor.flush();
    if (ds.zoom) zoom(ds.zoom);
    if (ds.gate) setGate(ctx, ds.gate, ds.val === "1");
    if (ds.pick != null && ds.shot) { await POST(`${ctx.base}/shots/${ds.shot}/take`, { select: +ds.pick }); reload(); }
    if (ds.rm != null && ds.shot) { if (await ask("Remove this take from the list?", "Remove", true)) { await POST(`${ctx.base}/shots/${ds.shot}/take`, { remove: +ds.rm }); reload(); } }
    if (ds.claudeRetry) { await POST(`/api/claude-bridge/takes/${encodeURIComponent(ds.claudeRetry)}/retry`, {}); reload(); }
    if (ds.claudeCancel) { if (await ask("Remove this take from the Claude chat queue?", "Cancel take", true)) { await api("DELETE", `/api/claude-bridge/takes/${encodeURIComponent(ds.claudeCancel)}`); reload(); } }
    if (ds.lock && ds.shot) {
      try { await POST(`${ctx.base}/shots/${ds.shot}/take`, { lock: ds.lock === "1" }); }
      catch (err) { toast(String(err.message || err), true); return; }   // say why (it failed silently before)
      if (isMovie && ds.lock === "1" && !ctx.e.movie_director?.paused) {
        const index = shots.findIndex((shot) => shot.id === ds.shot);
        const next = shots.slice(index + 1).find((shot) => !shot.takes?.locked);
        if (next && !(next.takes?.items || []).length && !(next.takes?.remote_pending || []).length) {
          toast(`Take approved for ${ds.shot}. Generating the next take, ${next.id}.`);
          await submitTakeBatch({ shot_ids: [next.id], takes: 1, force: true, ...modelChoice() });
          reload();
          return;
        }
        if (next) toast(`Take approved for ${ds.shot}. Review the existing takes for ${next.id}.`);
        else toast("All feature-film takes are approved. Review the edit in the Takes editor.");
      }
      reload();
    }
    if (ds.more && ds.shot) submitTakeBatch({ shot_ids: [ds.shot], takes: n(), force: true, ...modelChoice() });
    if (ds.face != null && ds.shot) startJob(`${ctx.base}/shots/${ds.shot}/face_correction`, { index: +ds.face, model: $(`#face-${ds.shot}`).value });
    if (ds.next && ds.shot) { await POST(`${ctx.base}/shots/${ds.shot}/next_from_last`); toast("Next shot's first frame set from this take."); reload(); }
    if (ds.motionStarter) { startJob("/api/motion_library/starter", {}); toast("Rendering about 19 basic moves locally (Activity panel)."); }
    if (ds.motionSave != null && ds.shot) {
      const name = prompt("Name for this move in the motion library:", `${ds.shot} take ${+ds.motionSave + 1}`);
      if (name) {
        const tags = prompt("Tags (comma separated, e.g. walk, dance, talk, gesture, sit, turn):", "") ?? "";
        await POST("/api/motion_library/from_take", { sid: ctx.sid, eid: ctx.eid, shot_id: ds.shot, index: +ds.motionSave, name, tags });
        toast("Saved to the motion library."); reload();
      }
    }
    if (ds.endframe) {
      try { await POST(`${ctx.base}/shots/${ds.endframe}/end_frame_auto`); toast(`Drawing the end frame of ${ds.endframe} (local).`); }
      catch (err) { toast(String(err.message || err), true); }
      return;
    }
    if (ds.motionClear) {
      const fd = new FormData(); fd.append("clear", "1");
      const fresh = await FORM(`${ctx.base}/shots/${ds.motionClear}/motion_ref`, fd);
      const local = ctx.e.shots.find((s) => s.id === ds.motionClear), saved = (fresh.shots || []).find((s) => s.id === ds.motionClear);
      if (local && saved) { for (const k of ["motion_preset", "motion_ref", "motion_ref_start", "_motion_prompt"]) local[k] = saved[k]; if (ctx.repaint) ctx.repaint([ds.motionClear]); }
      toast("Motion reference removed."); reload();
    }
    if (ds.trim && ds.shot) { await POST(`${ctx.base}/shots/${ds.shot}/take`, { trim_in: parseFloat($(`#ti-${ds.shot}`).value) || 0, trim_out: parseFloat($(`#to-${ds.shot}`).value) || 0 }); App.dirty = false; toast("Trim saved."); }
  };
  // Takes queued for Claude chat finish outside any Studio job, so poll while some are waiting. Poll quickly
  // when a render is actually in flight (a request past "queued"), slowly when takes are only waiting.
  let claudeTick = 0;
  const claudePoll = setInterval(() => {
    if (!document.body.contains(el)) return clearInterval(claudePoll);
    if (document.hidden || App.dirty || App.selecting || App.interactionBusy) return;
    const reqs = ctx.e.shots.flatMap((sh) => sh.takes.remote_pending || []);
    if (!reqs.length) return;
    const fast = reqs.some((r) => !["queued", "failed"].includes(r.stage || r.status));
    if (++claudeTick % (fast ? 1 : 3) === 0) reload();  // ~4s while rendering, ~12s while only waiting
    const banner = $("#claude-overall", el); if (banner) banner.innerHTML = claudeOverall(ctx.e);
  }, 4000);
  App.refreshers.push(reload);
}

// A single "Higgsfield via Claude chat" request on a take card: stage, a progress bar and controls.
const CLAUDE_STAGE_LABELS = { queued: "waiting for Claude chat", preparing: "preparing", uploading: "uploading frame",
  generating: "generating video", downloading: "downloading", failed: "failed" };
function claudeQueueRow(r) {
  const stage = r.stage || (r.status === "failed" ? "failed" : "queued");
  const failed = stage === "failed";
  const active = !failed && stage !== "queued";
  const pct = Math.max(0, Math.min(100, r.percent || 0));
  return `<div class="row small claude-req">
      <span class="chip ${failed ? "bad" : active ? "accent" : ""}">${esc(CLAUDE_STAGE_LABELS[stage] || stage)}</span>
      <span class="muted">${esc(r.model)}, ${r.seconds}s${r.remote_job_id ? ` · job ${esc(r.remote_job_id.slice(0, 8))}` : ""}${r.error ? ` · ${esc(r.error)}` : ""}</span>
      <span class="grow"></span>
      ${active ? `<span class="claude-bar"><span style="width:${pct}%"></span></span><span class="muted small">${pct}%</span>` : ""}
      ${failed ? `<button data-claude-retry="${esc(r.id)}">Retry</button>` : ""}
      <button class="danger" data-claude-cancel="${esc(r.id)}" title="Remove this request from the queue">Cancel</button></div>`;
}

// One-line summary across every shot's Claude-chat queue, shown above the take library.
function claudeOverall(e) {
  const reqs = e.shots.flatMap((sh) => sh.takes.remote_pending || []);
  if (!reqs.length) return "";
  const failed = reqs.filter((r) => (r.stage || r.status) === "failed");
  const active = reqs.filter((r) => (r.stage || r.status) !== "failed");
  const avg = active.length ? Math.round(active.reduce((s, r) => s + Math.max(0, Math.min(100, r.percent || 0)), 0) / active.length) : 0;
  const parts = [];
  if (active.length) parts.push(`${pl(active.length, "take")} rendering with Claude chat · ~${avg}%`);
  if (failed.length) parts.push(`${failed.length} failed`);
  return `<div class="card claude-overall"><div class="row small"><b class="grow">${parts.join(" · ")}</b></div>
    ${active.length ? `<span class="claude-bar big"><span style="width:${avg}%"></span></span>` : ""}
    <p class="muted small" style="margin:6px 0 0">Keep a Claude chat open on "render pending RealWright takes"; new takes appear here as they finish.</p></div>`;
}

// The episode's song (music videos): uploaded with the episode, or placed on the Cut timeline.
const songFile = (e) => (e.music && e.music.file) || (e.timeline && e.timeline.music && e.timeline.music.file) || "";

// The move a Wan Animate take followed, and a warning when the shot's Motion choice changed after it was rendered:
// changing the dropdown does not re-render, so the old take kept playing the old move.
const motionNow = (sh) => sh.motion_ref ? `upload:${sh.motion_ref}` : sh.motion_preset ? `preset:${sh.motion_preset}` : "";
const motionLabel = (ctx, m) => {
  if (!m) return "no motion";
  if (m === "source") return "source video";
  if (m.startsWith("upload:")) return "uploaded " + m.slice(7).split("/").pop();
  const id = m.slice(7);
  return ((ctx.motionLib || []).find((x) => x.id === id) || {}).name || id;
};
function motionChip(ctx, sh, t) {
  if (!t.motion) return "";
  const now = motionNow(sh);
  if (t.motion === now || (t.motion === "source" && !now)) return `<span class="chip">move: ${esc(motionLabel(ctx, t.motion))}</span>`;
  return `<span class="chip warn" title="Render the shot again to use the new move">made with ${esc(motionLabel(ctx, t.motion))}, shot now uses ${esc(motionLabel(ctx, now))}</span>`;
}

function takeCard(ctx, sh) {
  const f = selFrame(sh);
  const items = sh.takes.items || [];
  const pending = sh.takes.remote_pending || [];
  const folded = !openCards.takes.has(sh.id);
  const picked = items.length ? (sh.takes.selected ?? 0) : -1;
  const vw = ctx.e._settings?.video?.width || 16, vh = ctx.e._settings?.video?.height || 9;
  const portrait = vh > vw;
  const flagged = items.reduce((n, t) => n + ((t.flags || []).length ? 1 : 0), 0);
  // At a glance: what the shot has (picked take, flags, queue), then its two common actions; the rest is in "…".
  const status = items.length
    ? `<span class="chip good" title="The take the cut uses">T${picked + 1} of ${items.length} picked</span>${flagged ? `<span class="chip warn">${pl(flagged, "flagged take")}</span>` : ""}`
    : pending.length ? "" : `<span class="chip">no takes yet</span>`;
  return `<div class="shot-card take-card ${sh.takes.locked ? "locked" : ""} ${folded ? "folded" : ""}" data-card="${esc(sh.id)}">
    <div class="shot-head">${foldBtn("takes", sh.id)}<input type="checkbox" data-chk="${sh.id}" aria-label="Select ${esc(sh.id)} for batch render" title="Select for batch render">
      ${f ? `<img class="take-thumb ${portrait ? "portrait" : ""}" src="${media(f.file)}" data-zoom="${media(f.file)}" alt="">` : `<span class="take-thumb ${portrait ? "portrait" : ""} empty" title="${sh.start_mode === "chain" ? "Starts from the previous take's last frame" : "No first frame"}">${sh.start_mode === "chain" ? "chain" : "no frame"}</span>`}
      <div class="take-title"><span class="id" data-card-fold="${esc(sh.id)}">${esc(sh.id)}</span>
        <span class="take-sub"><span class="chip accent">${esc(sh._engine)}</span><span class="muted">${fmtDur(sh.duration_s)} · ${esc(sh.start_mode)}</span>${sh.end_frame ? `<span class="chip">end frame</span>` : ""}${pending.length ? `<span class="chip accent" title="Queued for Higgsfield via Claude chat">${pending.length} via Claude</span>` : ""}${status}</span></div>
      <span class="grow"></span>
      <div class="take-head-acts">
      <button data-more="1" data-shot="${sh.id}" title="Render ${items.length ? "more takes" : "takes"} of this shot">${items.length ? "More takes" : "Render"}</button>
      ${ctx.d.series.production_type === "movie" ? `<button data-direct-review="take" data-shot="${sh.id}">Tell Director</button>` : ""}<button data-lock="${sh.takes.locked ? 0 : 1}" data-shot="${sh.id}" class="${sh.takes.locked ? "on" : ""}" title="${ctx.d.series.production_type === "movie" ? (sh.takes.locked ? "Approved take; unlock to revise it." : "Approve this shot's selected take and continue to the next shot.") : (sh.takes.locked ? "Locked: batch renders skip this shot. Click to unlock." : "Lock the picked take so batch renders skip this shot")}">${ctx.d.series.production_type === "movie" ? (sh.takes.locked ? "Approved" : "Approve take") : (sh.takes.locked ? "Unlock" : "Lock")}</button>
      <details class="more-menu"><summary class="icon-btn" aria-label="More actions for ${esc(sh.id)}" title="More actions">${ic("dots")}</summary><div class="more-pop">
        <label for="face-${sh.id}" style="margin:6px 8px 2px">Face correction model</label>
        <select id="face-${sh.id}" style="margin:0 8px 6px;width:calc(100% - 16px)" aria-label="Face correction model"><option value="qwen_identity" ${ctx.e._settings.face_model === "qwen_identity" ? "selected" : ""}>Qwen Image Edit · every frame</option><option value="minimax_identity" ${ctx.e._settings.face_model === "minimax_identity" ? "selected" : ""}>Match character references · MiniMax H3</option><option value="keep" ${ctx.e._settings.face_model === "keep" ? "selected" : ""}>KEEP (main face, temporal)</option><option value="codeformer" ${ctx.e._settings.face_model === "codeformer" ? "selected" : ""}>CodeFormer (all faces)</option></select>
        <button data-next="1" data-shot="${sh.id}" title="Extract the last frame of the selected take as the next shot's first frame">Last frame → next shot's first frame</button></div></details></div></div>
    <div class="take-body">
    <div class="cands take-cands ${portrait ? "portrait" : ""}" style="--ar:${vw} / ${vh}"><div class="cands-in">${items.map((t, k) => `<div class="cand ${picked === k ? "sel" : ""}">
      <div class="frame"><video playsinline preload="none" controls ${t.first_frame || f?.file ? `poster="${media(t.first_frame || f.file)}"` : ''} src="${media(t.file)}"></video></div>
      <div class="meta"><span class="code">${esc(sh.id)}/T${k + 1}</span>${picked === k ? `<span class="pick">picked</span>` : ""}<span>${esc(t.model || t.engine)}${t.face_correction ? " · " + esc(t.face_correction) + " corrected" : ""}, ${t.seconds}s, ${t.render_s}s render</span> ${motionChip(ctx, sh, t)} ${(t.flags || []).map((x) => `<span class="chip warn">${esc(x)}</span>`).join(" ")}</div>
      ${t.prompt ? `<details class="small take-prompt"><summary>Prompt used</summary><pre class="prompt">${esc(t.prompt)}</pre></details>` : ""}
      <div class="acts">${picked === k ? "" : `<button data-pick="${k}" data-shot="${sh.id}">Pick this</button>`}
        <button data-timeline-add="${k}" data-shot="${sh.id}">Add to timeline</button>
        <details class="cand-more"><summary aria-label="More actions for ${esc(sh.id)}/T${k + 1}">More</summary><div class="cand-pop">
          <button data-timeline-replace="${k}" data-shot="${sh.id}">Replace selected clip</button>
          <button data-timeline-overlay="${k}" data-shot="${sh.id}" title="Picture-in-picture / B-roll on top of the main track">Add as overlay</button>
          <button data-face="${k}" data-shot="${sh.id}">Correct faces</button>
          <button data-motion-save="${k}" data-shot="${sh.id}" title="Keep this take's movement as a reusable motion reference">Save to motion library</button></div></details>
        <button class="danger" data-rm="${k}" data-shot="${sh.id}" aria-label="Delete take T${k + 1}" title="Delete this take">✕</button></div></div>`).join("") || (pending.length ? "" : `<p class="muted take-empty">No takes yet. Use <b>Render</b> above, or tick shots and render them together.</p>`)}</div></div>
    ${pending.length ? `<div class="claude-queue">${pending.map(claudeQueueRow).join("")}
      <p class="muted small">Queued takes render when you ask Claude chat to "render pending RealWright takes".</p></div>` : ""}
    ${items.length ? `<div class="take-trim small"><span>Trim T${picked + 1}</span>
      <label>in <input id="ti-${sh.id}" type="number" step="0.05" min="0" value="${sh.takes.trim_in || 0}" aria-label="Seconds cut from the start"> s</label>
      <label>end <input id="to-${sh.id}" type="number" step="0.05" min="0" value="${sh.takes.trim_out || 0}" aria-label="Seconds cut from the end"> s</label>
      <button data-trim="1" data-shot="${sh.id}">Save trim</button></div>` : ""}
    <details class="take-settings" ${items.length ? "" : "open"}><summary>Shot settings <span class="muted small">face, motion, prompt</span></summary>
    ${expressionRow(ctx, sh, false)}
    <div class="row small motion-ref">Motion <span class="muted">(Wan Animate copies it)</span>:
      <select data-motion-preset="${esc(sh.id)}" aria-label="Motion library move for ${esc(sh.id)}" ${sh.motion_ref ? "disabled title=\"An uploaded video is used\"" : ""}>
        <option value="">${(sh.reference && sh.reference.start_s != null) ? "source video's window" : "none (plain Wan)"}</option>
        ${(ctx.motionLib || []).map((m) => `<option value="${esc(m.id)}" ${sh.motion_preset === m.id ? "selected" : ""}>${esc(m.name)} · ${m.people > 1 ? m.people + " people" : "1 person"}, ${esc(m.framing.replace("_", " "))}</option>`).join("")}
        ${sh.motion_preset && !(ctx.motionLib || []).some((m) => m.id === sh.motion_preset) ? `<option value="${esc(sh.motion_preset)}" selected>${esc(sh.motion_preset)} (missing)</option>` : ""}
      </select>
      ${sh.motion_preset && !sh.motion_ref ? (() => { const m = (ctx.motionLib || []).find((x) => x.id === sh.motion_preset); return m ? `<a href="${media(m.file)}" target="_blank">preview</a>` : ""; })() : ""}
      ${sh.motion_ref ? `<a href="${media(sh.motion_ref)}" target="_blank">${esc(sh.motion_ref.split("/").pop())}</a>${sh.motion_ref_start ? ` from ${sh.motion_ref_start}s` : ""}
        <button class="link" data-motion-clear="${esc(sh.id)}">remove upload</button>` : ""}
      <label class="btn file-pick" style="margin:0">Upload video<input type="file" accept="video/*,.mp4,.mov,.webm,.m4v" data-upmotion="${esc(sh.id)}" aria-label="Upload a motion reference video for ${esc(sh.id)}"></label>
      ${(ctx.motionLib || []).length ? "" : `<button class="link" data-motion-starter="1">Build the starter library</button>`}</div>
    <div class="row small">Prompt:
      <label class="btn file-pick" style="margin:0" title="The vision model reads the video about once a second and writes this shot's timed prompt">From a reference video<input type="file" accept="video/*,.mp4,.mov,.webm,.m4v" data-beatsvid="${esc(sh.id)}" aria-label="Write ${esc(sh.id)}'s prompt from a reference video"></label>
      <button data-endframe="${esc(sh.id)}" title="Draw the last frame from the cast's photos (local, free); OpenArt models with an end frame and LTX end on it">${sh.end_frame ? "Redraw end frame" : "Draw end frame"}</button>
      ${sh.end_frame ? `<a href="${media(sh.end_frame)}" target="_blank"><img src="${media(sh.end_frame)}" alt="End frame of ${esc(sh.id)}" style="height:48px;vertical-align:middle;border-radius:4px"></a>` : ""}</div>
    ${(sh._prompt_issues || []).map((x) => `<p class="chip warn small">${esc(x)}</p>`).join("")}
    <details><summary>motion prompt</summary><pre class="prompt">${esc(sh._motion_prompt)}</pre></details>
    </details></div></div>`;
}

// ── 6. Cut ──────────────────────────────────────────────────────────────
async function tabCut(el, ctx) {
  const e = ctx.e, o = e.outputs || {}, m = e.music || {};
  const missing = e.shots.filter((s) => !(s.takes.items || []).length).map((s) => s.id);
  el.innerHTML = `
    ${missing.length ? `<div class="notice">${pl(missing.length, "shot")} without takes will be left out: ${esc(missing.join(", "))}. <a href="#/s/${ctx.sid}/e/${ctx.eid}/takes">Render takes</a></div>` : ""}
    ${o.final ? `<section class="final-film"><h2>Final film ${o.runtime ? "· " + fmtSec(o.runtime) : ""}</h2>
      <video class="film-video" playsinline preload="metadata" controls src="${media(o.final)}#t=0.5" style="aspect-ratio:${e._settings.video.width} / ${e._settings.video.height}"></video>
      <div class="row" style="margin-top:8px"><a href="${media(o.final)}" download>final.mp4</a>${o.srt ? `<a href="${media(o.srt)}" download>subtitles (.srt)</a>` : ""}
        ${o.edl ? `<a href="${media(o.edl)}" download>edit list (.edl for DaVinci Resolve)</a>` : ""}${o.animatic ? `<a href="${media(o.animatic)}" download>animatic.mp4</a>` : ""}</div>
      <p class="muted small">In Resolve: import the takes folders as media, then File > Import > Timeline > the .edl.</p></section>` : `<div class="card empty-film"><b>No final film yet.</b> <span class="muted">Render it below once the takes are ready.</span></div>`}

    <div class="card render-card">
      ${e.timeline ? `<div class="row"><button class="primary" id="render-edit">${o.final ? "Re-render" : "Render"} saved timeline</button><span class="muted small grow">Uses the clip order, trims, mute settings, music placement and lip-sync choices saved in Takes. <a href="#/s/${ctx.sid}/e/${ctx.eid}/takes">Edit them in Takes</a>.</span></div>`
        : `<p class="muted small" style="margin-top:0">Each selected take is trimmed, scaled to ${e._settings.video.width}x${e._settings.video.height} @ ${e._settings.video.fps} fps and loudness-normalised, then joined. Wan takes (silent) get a silent track.</p>`}
    </div>
    <div class="card form-grid ${e.timeline ? 'hidden' : ''}">
      <div><label>Music or voice recording</label><input type="file" id="mfile" accept="audio/*,.mp3,.wav,.m4a,.flac,.ogg,.aac">
        <div id="music-current" class="small muted">${m.file ? "current: " + esc(m.file.split("/").pop()) : "none"}</div></div>
      <div><label>Music volume (0-1)</label><input id="mvol" type="number" step="0.05" min="0" max="1" value="${m.volume ?? 0.25}">
        <label class="row" style="margin-top:8px"><input type="checkbox" id="mduck" ${m.duck !== false ? "checked" : ""}> duck music under dialogue</label></div>
      <div class="full row" style="margin-top:10px"><button id="msave">Save music settings</button>
        <button id="lip-setup" ${m.file ? "" : "disabled"}>Lip-sync to uploaded audio</button><span class="grow"></span>
        <button class="primary" id="cut">Render final cut</button></div>
    </div>
    <h2>Dialogue &amp; sound</h2>
    <div class="card tool-card">
      <div class="tool-row"><button id="voice-dialogue">Voice all dialogue</button><span class="muted small">VoiceStudio voices every line with its acting direction, checks the words, and puts each line on the timeline as its own lip-sync guide. Unchanged lines are reused.</span></div>
      <div class="tool-row"><button id="voice-eleven">Voice with ElevenLabs</button>
        <label for="eleven-model" class="small">Model</label><select id="eleven-model" aria-label="ElevenLabs speech model">
          <option value="eleven_v4">Eleven v4 · expressive</option><option value="eleven_v3">Eleven v3 · expressive</option>
          <option value="eleven_multilingual_v2">Multilingual v2 · steady</option><option value="eleven_flash_v2_5">Flash v2.5 · fast</option></select>
        <span class="muted small">Uses each character's assigned voice and acting direction. Adds the lines to Cut; ElevenLabs charges your account.</span></div>
      <div class="tool-row"><button id="make-sfx">Generate sound effects</button><span class="muted small">From each shot's sound description.</span></div>
      <details><summary>Build a cut automatically</summary>
        <p class="muted small">Rebuilds the Takes timeline from scratch. Lip-sync cut: each shot speaks its own lines, timed by the pause before each line and the shot's action seconds. Coverage cut: cuts between singles, inserts and the master with the dialogue running underneath.</p>
        <div class="row"><button id="lipsync-cut">Build cut from lip-sync takes</button><button id="coverage-cut">Build coverage cut</button></div></details>
    </div>
    ${(o.lipsync_versions || []).map((version, i) => `<div class="card"><h2>Lip-sync preview ${i + 1}</h2>
      <p class="muted small">${esc(version.model)} · ${fmtSec(version.runtime)} · ${esc((version.audio_file || "").split("/").pop())} · ${version.isolated_vocals ? "isolated vocal guide" : "uploaded audio guide"}. The full uploaded music mix is used in this export.</p>
      <video playsinline preload="metadata" controls src="${media(version.file)}" style="width:100%;max-width:1024px;border-radius:8px"></video>
      <div class="row"><a href="${media(version.file)}" download>Download MP4</a>
        ${o.final === version.file ? `<span class="chip good">current final</span>` : `<button data-use-lipsync="${i}">Use as final</button>`}</div></div>`).join("")}
    ${o.before_lipsync ? `<p><a href="${media(o.before_lipsync)}" download>Download original final before lip-sync</a></p>` : ""}`;
  $("#msave").onclick = async () => {
    const button = $("#msave"); button.disabled = true;
    const fileInput = $("#mfile");
    const fd = new FormData(); const f = fileInput.files[0]; if (f) fd.append("file", f);
    fd.append("volume", $("#mvol").value); fd.append("duck", $("#mduck").checked ? "true" : "false");
    let saved;
    App.interactionBusy = true;
    try { saved = await FORM(`${ctx.base}/music`, fd); }
    finally { button.disabled = false; App.interactionBusy = false; }
    if (!fileInput.isConnected) return toast("Music saved.");
    ctx.e.music = saved; App.dirty = false;
    if (f && $("#mfile").files[0] === f) $("#mfile").value = "";
    $("#music-current").textContent = saved.file ? "current: " + saved.file.split("/").pop() : "none";
    $("#lip-setup").disabled = !saved.file; toast("Music saved.");
    if (f) {
      const choice = ask("Would you like to lip-sync the video to the voice in this upload?", "Choose shots");
      $("#ask-no").textContent = "Not now";
      if (await choice) openLipSync(ctx);
    }
  };
  $("#lip-setup").onclick = () => openLipSync(ctx);
  $$('[data-use-lipsync]', el).forEach(button => button.onclick = async () => {
    await POST(`${ctx.base}/lipsync/select`, {index: +button.dataset.useLipsync}); reload();
  });
  $("#cut").onclick = () => startJob(`${ctx.base}/cut`);
  if ($("#voice-dialogue")) $("#voice-dialogue").onclick = () => startJob(`${ctx.base}/dialogue`, {});
  if ($("#voice-eleven")) $("#voice-eleven").onclick = () => startJob(`${ctx.base}/dialogue_elevenlabs`, { model_id: $("#eleven-model").value });
  if ($("#make-sfx")) $("#make-sfx").onclick = () => startJob(`${ctx.base}/sfx`, {});
  if ($("#lipsync-cut")) $("#lipsync-cut").onclick = () => startJob(`${ctx.base}/lipsync_cut`, {});
  if ($("#coverage-cut")) $("#coverage-cut").onclick = () => startJob(`${ctx.base}/coverage_cut`, {});
  if ($('#render-edit')) $('#render-edit').onclick = () => startJob(`${ctx.base}/cut`);
  App.refreshers.push(reload);
}

function openLipSync(ctx) {
  const shots = ctx.e.shots.filter(sh => sh.characters?.length === 1 && sh.takes.items?.length);
  if (!shots.length) return toast("Add takes to single-character shots first.", true);
  const characters = [...new Set(shots.map(sh => sh.characters[0].id))];
  modal(`<h2 style="margin-top:0">Lip-sync to your music or voice</h2>
    <p>Choose who sings or speaks. Only checked shots are changed. A separate preview keeps your original takes and final available.</p>
    <label for="lip-character">Character</label><select id="lip-character">${characters.map(id => `<option value="${esc(id)}">${esc(charName(ctx, id))}</option>`).join("")}</select>
    <div style="max-height:30vh;overflow:auto;margin:12px 0">${shots.map(sh => `<label class="row" style="margin:6px 0"><input type="checkbox" data-lip-shot="${esc(sh.id)}" data-character="${esc(sh.characters[0].id)}" ${sh.characters[0].id === characters[0] ? "checked" : ""}>${esc(sh.id)} · ${esc(charName(ctx, sh.characters[0].id))}</label>`).join("")}</div>
    <label for="lip-offset">Start in uploaded audio (seconds)</label><input id="lip-offset" type="number" min="0" step="0.1" value="0" style="width:100%">
    <label class="row" style="margin:12px 0"><input type="checkbox" id="lip-vocals" checked> Isolate the singing voice from music</label>
    <p class="muted small">Local LatentSync 1.6. The export replaces take audio with this upload at full volume. Vocal isolation guides the mouth; the full music mix stays in the export. Turn isolation off for a clean voice recording. Long audio is trimmed; short audio is padded with silence. Check the preview before using it as final.</p>
    <div class="row"><button id="lip-cancel">Not now</button><button id="lip-run" class="primary">Run lip-sync</button></div>`);
  $("#lip-character").onchange = ev => $$('[data-lip-shot]').forEach(box => { box.checked = box.dataset.character === ev.target.value; });
  $("#lip-cancel").onclick = closeModal;
  $("#lip-run").onclick = async () => {
    const shot_ids = $$('[data-lip-shot]:checked').map(box => box.dataset.lipShot);
    if (!shot_ids.length) return toast("Choose at least one shot.", true);
    const audio_offset = Number($("#lip-offset").value);
    if (!Number.isFinite(audio_offset) || audio_offset < 0) return toast("Enter a valid audio start.", true);
    const isolate_vocals = $("#lip-vocals").checked;
    const button = $("#lip-run"); button.disabled = true;
    try {
      await startJob(`${ctx.base}/lipsync`, {shot_ids, audio_offset, isolate_vocals}); closeModal();
    } finally { button.disabled = false; }
  };
}
