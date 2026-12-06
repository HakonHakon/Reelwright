// Reelwright - Film and the existing Take editor.
"use strict";

// Film is the main workflow. Keep the established Takes editor available during and after migration.
const TABS = [["film", "Film", null, "Film"], ["takes", "Takes editor", "takes", "Takes"]];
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
const Director = { open: false, busy: false, draft: "", moviePoll: null, moviePollBusy: false, movieStateAt: "", chatStamp: "", chatDirty: false };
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
      ${document.body.classList.contains("movie-director-mode") ? `<a class="btn dir-tools" href="#/s/${ctx.sid}/e/${ctx.eid}/takes" title="Open the Takes editor">${ic("image")}<span>Takes</span></a>` : `<button type="button" class="icon-btn" id="dir-close" aria-label="Close the Director">${ic("x")}</button>`}</header>
    ${isLegacyMovie(ctx) ? `<section class="dir-progress" id="dir-progress" aria-live="polite"></section>` : ""}
    <div class="dir-thread" id="dir-thread">${thread || `<div class="dir-empty"><b>${isLegacyMovie(ctx) ? "Direct the whole feature film, one review at a time" : "Ask for a change in your own words"}</b>
        <div class="dir-examples">${examples.map((x) => `<button type="button" class="dir-example">${esc(x)}</button>`).join("")}</div></div>`}
      ${Director.busy ? `<div class="dir-msg bot dir-thinking"><p>Thinking about it…</p></div>` : ""}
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
  const legacyEpisode = !!(e.shots?.length && !e.film?.scenes?.length);
  if (tab === "director" || (!legacyEpisode && !["film", "takes"].includes(tab))) { location.hash = `#/s/${sid}/e/${eid}/film`; return; }
  document.body.classList.remove("movie-director-mode");
  Director.open = false;
  Director.movieStateAt = e.movie_director?.updated_at || "";
  crumbs([[d.series.name, `#/s/${sid}`], [e.title, null]]);
  view.innerHTML = `<div id="ep-head"></div><div id="director-panel"></div><div id="tab"></div>`;
  const paintHead = () => {
    const e = ctx.e, g = e.gates || {};
    const done = { film: !!e.film?.output?.file, takes: !!g.takes };
    const nDone = Object.values(done).filter(Boolean).length;
    $("#ep-head").innerHTML = `
    <div class="page-head"><div class="grow"><h1>${esc(e.title)}</h1>
      <div class="row sub"><span class="chip">${e.shots.length} shots</span><span class="chip">runtime ${fmtSec(e._runtime)}</span><span class="chip">est. render ${fmtSec(e._estimate_s)} at ${e._settings.takes_per_shot} takes/shot</span><span class="chip ${nDone === TABS.length ? "good" : "accent"}">${nDone}/${TABS.length} stages done</span></div></div></div>
    ${planNotices(e)}
    <nav class="tabs" aria-label="Episode stages">${TABS.map(([k, label, gate, short], i) => `<a href="#/s/${sid}/e/${eid}/${k}" class="${k === tab ? "on" : ""} ${done[k] ? "done" : ""}" ${k === tab ? 'aria-current="page"' : ""}><span class="n">${done[k] ? ic("check") : i + 1}</span><span class="tl">${label.replace(/^\d+\.\s*/, "")}</span><span class="ts">${short}</span>${gate && g[gate] ? `<span class="gate chip good">approved</span>` : ""}</a>`).join("")}</nav>
    <div class="progress"><div style="width:${Math.round((nDone / TABS.length) * 100)}%"></div></div>`;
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
  document.body.classList.add("has-stepper");  // phones: the stage stepper takes the bottom bar
  const el = $("#tab");
  // Keep the Takes editor available for existing episodes; other legacy tabs land on the read-only converter view.
  const fn = tab === "takes" ? tabTakes : tabFilm;
  if (legacyEpisode && tab !== "takes") {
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
  } else await fn(el, ctx);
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
// Legacy Story, Shot list, Multi-shot video and Animatic views were retired into Film.
async function tabTakes(el, ctx) {
  const shots = ctx.e.shots;
  const EDITOR_OPEN_KEY = "reelwright-take-editor-open";
  let editorOpen = true;
  try { editorOpen = localStorage.getItem(EDITOR_OPEN_KEY) !== "0"; } catch { /* private mode */ }
  const isMovie = isLegacyMovie(ctx);
  const movieTakeCurrent = isMovie ? shots.find((shot) => !shot.takes?.locked) : null;
  const spf = ctx.e.stats?.spf || {};
  const models = await GET("/api/models");
  ctx.motionLib = await GET("/api/motion_library").catch(() => []);
  await loadExpressions(); wireExpressions(el, ctx);
  el.innerHTML = `
    ${isMovie && ctx.e.movie_director?.recovery ? `<div class="notice" role="status">A movie ${esc(ctx.e.movie_director.recovery.kind === "frames" ? "frame" : ctx.e.movie_director.recovery.kind === "takes" ? "take" : "planning")} job stopped (${esc(ctx.e.movie_director.recovery.status)}): ${esc(ctx.e.movie_director.recovery.message)} Saved outputs are kept; review them or retry the current shot.</div>` : ""}
    ${isMovie ? `<div class="notice">${ctx.e.movie_director?.active_job ? `Director is generating a take for <b>${esc(ctx.e.movie_director.active_job.shot_id || "the plan")}</b>${ctx.e.movie_director.active_job.phase ? ` — ${esc(ctx.e.movie_director.active_job.phase)}` : ""}.` : movieTakeCurrent ? `Director's next take: <b>${esc(movieTakeCurrent.id)}</b> — review generated candidates and click “Approve take” before continuing.` : "Every feature-film take is approved. Review the edit in the Takes editor."} Takes render after all first frames are approved — one shot or several at once — and each take waits for your approval. <button type="button" data-movie-director="${ctx.e.movie_director?.paused ? "resume" : "pause"}">${ctx.e.movie_director?.paused ? "Resume directing" : "Pause directing"}</button></div>` : ""}
    ${isMovie && ctx.e.gates?.takes ? `<div class="card"><div class="row"><b class="grow">Feature film assembly</b><span class="muted small">${ctx.e.movie_director?.completion?.approved_takes || 0}/${shots.length} approved takes · ${fmtSec(ctx.e.movie_director?.completion?.planned_seconds || 0)} planned</span><button class="primary" id="movie-assemble">Build movie timeline from approved takes</button></div><p class="muted small">Builds or refreshes the Takes editor timeline in story order. Your take library and source files stay available.</p></div>` : ""}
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
        toast("Movie timeline assembled in story order. Open the Takes editor to review and export it.");
        const panel = el.querySelector(".take-editor-panel");
        if (panel) { panel.open = true; editor.draw(); }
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
      ${isLegacyMovie(ctx) ? `<button data-direct-review="take" data-shot="${sh.id}">Tell Director</button>` : ""}<button data-lock="${sh.takes.locked ? 0 : 1}" data-shot="${sh.id}" class="${sh.takes.locked ? "on" : ""}" title="${isLegacyMovie(ctx) ? (sh.takes.locked ? "Approved take; unlock to revise it." : "Approve this shot's selected take and continue to the next shot.") : (sh.takes.locked ? "Locked: batch renders skip this shot. Click to unlock." : "Lock the picked take so batch renders skip this shot")}">${isLegacyMovie(ctx) ? (sh.takes.locked ? "Approved" : "Approve take") : (sh.takes.locked ? "Unlock" : "Lock")}</button>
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
// The Take editor owns timeline editing; final Film exports live in the Film Cut section.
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
