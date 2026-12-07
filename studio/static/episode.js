// Reelwright - Film episode workflow.
"use strict";

// Film is the sole episode workflow. Legacy episodes use the read-only conversion view.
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

// The Director: chat about this episode; it proposes changes, you apply them one by one (studio/director.py).
// It opens as a side panel (a full-screen sheet on phones) that stays open while you move between stages.
const Director = { open: false, busy: false, draft: "", waitingSince: 0, waitingTimer: null, moviePoll: null, moviePollBusy: false, movieStateAt: "", chatStamp: "", chatDirty: false };
const isLegacyMovie = (ctx) => ctx.d.series.production_type === "movie" && !ctx.e.film?.scenes?.length;
const DIRECTOR_FIELDS = { action: "What happens", camera: "Camera", framing: "Framing", duration_s: "Length", engine: "Video engine",
  video_model: "Video model", video_mode: "Video mode", location_id: "Location", time_of_day: "Time of day", light: "Light", characters: "Cast",
  image_prompt_extra: "Frame notes", motion_prompt_extra: "Motion notes", sound: "Sound", notes: "Notes", start_mode: "Starts from",
  appearance: "Appearance", acting_notes: "Acting notes", default_outfit: "Default outfit", outfit: "Outfit",
  look: "Look", grade: "Colour grade", negative: "Avoid",
  text: "What happens", frame_prompt: "Picture", motion: "Movement", duration: "Seconds", checks: "Checks" };
const DIRECTOR_EXAMPLES = ["Make shot 3 a close-up", "Maryam wears the red dress from scene 2 on", "We are 6 seconds too long"];
const MOVIE_DIRECTOR_EXAMPLES = ["The current frame is too dark; make the lighting warmer", "The take changes the character's face; keep the approved look", "I want a quieter, slower camera move"];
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
  return `<div class="row small expr-row" style="margin:4px 0;gap:6px;flex-wrap:wrap">Face: ${cast.map((c) => `<span class="row" style="gap:4px"><b>${esc(charName(ctx, c.id))}</b><select data-expr-shot="${esc(sh.id)}" data-expr-char="${esc(c.id)}" aria-label="Expression for ${esc(charName(ctx, c.id))}">${opts(c.expression)}</select><select data-expr-shot="${esc(sh.id)}" data-expr-char="${esc(c.id)}" data-expr-strength="1" aria-label="Strength" ${c.expression ? "" : "disabled"}>${str(c.expression_strength)}</select></span>`).join("")}${withApply ? `<button data-expr-apply="${esc(sh.id)}">Apply to frame</button>` : ""}</div>`;
}
function wireExpressions(el, ctx) {
  el._exprCtx = ctx;
  if (el._exprWired) return;
  el._exprWired = true;
  el.addEventListener("change", async (ev) => {
    const t = ev.target, x = el._exprCtx;
    if (!t.dataset.exprShot) return;
    const row = t.closest(".expr-row"), pick = row.querySelector(`select[data-expr-char="${t.dataset.exprChar}"]:not([data-expr-strength])`);
    const strength = row.querySelector(`select[data-expr-char="${t.dataset.exprChar}"][data-expr-strength]`);
    try { await POST(`${x.base}/shots/${t.dataset.exprShot}/expression`, { character: t.dataset.exprChar, expression: pick.value, strength: strength.value }); reload(); }
    catch (err) { toast(String(err.message || err), true); }
  });
  el.addEventListener("click", (ev) => { const id = ev.target.dataset?.exprApply; if (id) startJob(`${el._exprCtx.base}/shots/${id}/frame_expression`, {}); });
}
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
  if (!box || !isLegacyMovie(ctx)) return;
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
function syncDirectorWaiting(host) {
  if (!Director.busy) {
    clearInterval(Director.waitingTimer);
    Director.waitingTimer = null;
    Director.waitingSince = 0;
    return;
  }
  if (!Director.waitingSince) Director.waitingSince = Date.now();
  const update = () => {
    const elapsed = host?.querySelector("#dir-wait-elapsed");
    if (!elapsed) return;
    const seconds = Math.floor((Date.now() - Director.waitingSince) / 1000);
    elapsed.textContent = `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}`;
    const label = host.querySelector("#dir-wait-label");
    if (label) label.textContent = seconds >= 15 ? "Still working on your request…" : "Working on your request…";
  };
  update();
  if (!Director.waitingTimer) Director.waitingTimer = setInterval(update, 1000);
}
function showDirectorWaiting(host, message) {
  const thread = host?.querySelector("#dir-thread");
  if (!thread) return;
  thread.querySelector(".dir-empty")?.remove();
  const user = document.createElement("div");
  user.className = "dir-msg user";
  user.innerHTML = `<p>${esc(message).replace(/\n/g, "<br>")}</p>`;
  const wait = document.createElement("div");
  wait.className = "dir-msg bot dir-thinking";
  wait.setAttribute("role", "status");
  wait.innerHTML = `<div class="dir-wait-copy"><b id="dir-wait-label" aria-live="polite">Working on your request…</b><span id="dir-wait-elapsed">0:00</span></div><div class="dir-wait-track" role="progressbar" aria-label="Waiting for the Director's response"><i></i></div>`;
  thread.append(user, wait);
  const input = host.querySelector("#dir-input"), send = host.querySelector("#dir-send");
  if (input) { input.value = ""; input.disabled = true; }
  if (send) { send.disabled = true; send.textContent = "Thinking…"; }
  thread.scrollTop = thread.scrollHeight;
  syncDirectorWaiting(host);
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
  const examples = isLegacyMovie(ctx) ? MOVIE_DIRECTOR_EXAMPLES : DIRECTOR_EXAMPLES;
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
    <header class="dir-head"><div><h2>Director</h2><p>${isLegacyMovie(ctx) ? "Directs the whole film from this chat: plans, generates, and checks each shot, and asks you when a decision needs you." : "Proposes changes to this episode. Nothing changes until you apply it, and it never spends credits."}</p></div>
      ${messages.length ? `<button type="button" class="link" id="dir-clear">Clear</button>` : ""}
      <button type="button" class="icon-btn" id="dir-close" aria-label="Close the Director">${ic("x")}</button></header>
    ${isLegacyMovie(ctx) ? `<section class="dir-progress" id="dir-progress" aria-live="polite"></section>` : ""}
    <div class="dir-thread" id="dir-thread">${thread || `<div class="dir-empty"><b>${isLegacyMovie(ctx) ? "Direct the whole feature film, one review at a time" : "Ask for a change in your own words"}</b>
        <div class="dir-examples">${examples.map((x) => `<button type="button" class="dir-example">${esc(x)}</button>`).join("")}</div></div>`}
      ${Director.busy ? `<div class="dir-msg bot dir-thinking" role="status"><div class="dir-wait-copy"><b id="dir-wait-label" aria-live="polite">Working on your request…</b><span id="dir-wait-elapsed">0:00</span></div><div class="dir-wait-track" role="progressbar" aria-label="Waiting for the Director's response"><i></i></div></div>` : ""}
      <button type="button" class="dir-jump" id="dir-jump" hidden aria-label="Jump to the latest message">${ic("chev")}<span>Latest</span></button></div>
    ${pending.length > 1 ? `<div class="dir-applybar"><span>${pending.length} changes waiting</span><button type="button" class="primary" id="dir-apply-all">Apply all ${pending.length}</button></div>` : ""}
    <form class="dir-compose" id="dir-form"><label class="sr-only" for="dir-input">Message the Director</label>
      <textarea id="dir-input" rows="1" maxlength="8000" placeholder="${isLegacyMovie(ctx) ? "Give the Director a note or answer in your own words…" : "Tell the Director what to change…"}" ${Director.busy ? "disabled" : ""}>${esc(Director.draft)}</textarea>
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
  syncDirectorWaiting(host);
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
    Director.busy = true; Director.waitingSince = Date.now(); Director.draft = ""; showDirectorWaiting(host, text);
    try {
      await POST(`${ctx.base}/director/chat`, { message: text });
      if (isLegacyMovie(ctx)) {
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

const reload = () => (App.soft ? App.soft() : route());

async function viewEpisode(view, sid, eid, tab, filmSection = "story") {
  const [d, e] = await Promise.all([getSeries(sid), GET(`/api/s/${sid}/e/${eid}`)]);
  const ctx = { sid, eid, d, e, base: `/api/s/${sid}/e/${eid}`, chars: d.bible.characters, locs: d.bible.locations, filmSection };
  const legacyEpisode = !!(e.shots?.length && !e.film?.scenes?.length);
  if (tab !== "film") { location.hash = `#/s/${sid}/e/${eid}/film`; return; }
  document.body.classList.remove("movie-director-mode");
  Director.open = false;
  Director.movieStateAt = e.movie_director?.updated_at || "";
  crumbs([[d.series.name, `#/s/${sid}`], [e.title, null]]);
  view.innerHTML = `<div id="ep-head"></div><div id="director-panel"></div><div id="tab"></div>`;
  const paintHead = () => {
    const e = ctx.e;
    const scenes = e.film?.scenes || [];
    const beats = scenes.flatMap(sc => sc.beats || []);
    const passed = beats.filter(b => b.keyframe?.status === "passed" || b.keyframe?.approved).length;
    let clips = 0, clipsDone = 0;
    for (const sc of scenes) (sc.beats || []).forEach((b, i) => {
      const next = sc.beats[i + 1];
      if ((next && !next.cut) || (b.duration || 0) >= 0.4) {
        clips++;
        if (b.clip?.file) clipsDone++;
      }
    });
    const filmSummary = legacyEpisode
      ? `${e.shots.length} legacy shots · read-only`
      : beats.length
        ? `${beats.length} beats · ${passed}/${beats.length} pictures passed · ${clipsDone}/${clips} clips`
        : "No beats yet · start with the story";
    $("#ep-head").innerHTML = `
    <div class="page-head film-page-head"><div class="grow"><div class="eyebrow">FILM</div><h1>${esc(e.title)}</h1>
      <div class="row sub"><span class="chip">${filmSummary}</span></div></div></div>
    ${planNotices(e)}`;
    // The Director button lives in the sticky top bar, so it stays in reach however far the page is scrolled.
    const toggle = $("#director-toggle");
    toggle.hidden = legacyEpisode;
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
  if (!legacyEpisode) paintDirector($("#director-panel"), ctx);
  document.body.classList.add("has-stepper");  // phones: Film sections replace the global bottom navigation
  const el = $("#tab");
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
  } else await tabFilm(el, ctx);

}

const charName = (ctx, id) => ctx.chars[id]?.name || `${id} (missing from bible)`;
