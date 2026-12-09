// Reelwright - core shell, router, project and bible views. Episode views live in episode.js.
"use strict";

const APP_NAME = "Reelwright";
const $ = (sel, root = document) => root.querySelector(sel);
const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const media = (rel) => (rel ? "/media/" + rel.split("/").map(encodeURIComponent).join("/") : "");
const fmtSec = (s) => { s = Math.round(s || 0); const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), r = s % 60; return h ? `${h}h ${m}m` : m ? `${m}m ${r}s` : `${r}s`; };
const pl = (n, w) => `${n} ${w}${n === 1 ? "" : "s"}`;
const ic = (name) => `<svg class="i"><use href="#i-${name}"/></svg>`;
const store = {
  get(k) { try { return localStorage.getItem(k); } catch { return null; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
};

const App = { status: null, loras: [], route: [], refreshers: [], lastJobs: {}, jobLogOpen: {}, jobsHtml: "", refreshPending: false, sd: {}, series: [] };
document.title = APP_NAME;
$("#app-name").textContent = APP_NAME;

async function api(method, url, body, isForm) {
  const opt = { method, headers: {} };
  if (body !== undefined) {
    if (isForm) opt.body = body;
    else { opt.body = JSON.stringify(body); opt.headers["Content-Type"] = "application/json"; }
  }
  let r;
  try { r = await fetch(url, opt); }
  catch (error) {
    const message = error instanceof TypeError
      ? `Connection to Reelwright at ${location.host} failed. Check the device’s Wi-Fi connection and reload before retrying.`
      : String(error?.message || error || "Network request failed.");
    throw new Error(message);
  }
  const text = await r.text();
  let data; try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!r.ok) { const msg = (data && data.detail) || text || r.statusText; toast(typeof msg === "string" ? msg : JSON.stringify(msg), true); throw new Error(msg); }
  return data;
}
const GET = (u) => api("GET", u), POST = (u, b) => api("POST", u, b ?? {}), PUT = (u, b) => api("PUT", u, b);
const FORM = (u, fd) => api("POST", u, fd, true);

// A shared selection control for every deletable collection.
// Hidden behind a quiet "Select" toggle so checkboxes only appear when the user asks for them.
// Targets are re-read live: cards that repaint (fold, soft reload) get fresh checkboxes instead of losing them.
function bulkSelect(root, selector, remove, refresh = route, label = "items", anchor = null) {
  root._bulkObs?.disconnect();
  if (!$$(selector, root).length) return;
  const bar = document.createElement("div");
  bar.className = "row bulk-actions";
  bar.innerHTML = `<button class="bulk-toggle" aria-pressed="false">Select ${esc(label)}…</button>
    <span class="bulk-tools"><label><input type="checkbox" aria-label="Select all ${esc(label)}"> All</label><span class="muted small"></span><button class="danger" disabled>Delete selected</button></span>`;
  const head = anchor || $(":scope > .page-head", root);
  if (head) head.after(bar); else root.prepend(bar);
  root.classList.add("bulk-off");
  const all = $(".bulk-tools input", bar), button = $(".bulk-tools button", bar), count = $(".bulk-tools span", bar);
  const boxes = () => $$(".bulk-check", root).filter((b) => b._target?.isConnected && b._target.matches(selector) && !b._target.closest("[hidden]"));
  // Ticks survive a card repaint: remember them by the target's data attributes.
  const keyOf = (t) => JSON.stringify(t.dataset);
  let picked = new Set();
  const attach = () => {
    $$(selector, root).forEach((target, i) => {
      if (target._bulkBox?.isConnected) return;
      const box = document.createElement("input"); box.type = "checkbox";
      box.className = "bulk-check"; box.setAttribute("aria-label", `Select ${label} ${i + 1}`);
      box._target = target; target._bulkBox = box; box.checked = picked.has(keyOf(target));
      box.addEventListener("click", e => e.stopPropagation());
      box.addEventListener("change", sync);
      if (target.tagName === "A") {
        const wrap = document.createElement("div"); target.replaceWith(wrap); wrap.append(box, target);
      } else target.before(box);
    });
  };
  const sync = () => {
    const bs = boxes(), on = bs.filter(b => b.checked), n = on.length;
    picked = new Set(on.map(b => keyOf(b._target)));
    button.disabled = !n; count.textContent = `${n} selected`;
    all.checked = n > 0 && n === bs.length; all.indeterminate = n > 0 && n < bs.length;
    App.selecting = n > 0;
  };
  attach();
  const obs = new MutationObserver(() => { obs.disconnect(); if (!bar.isConnected) return; attach(); sync(); obs.observe(root, { childList: true, subtree: true }); });
  obs.observe(root, { childList: true, subtree: true });
  root._bulkObs = obs;
  const toggle = $(".bulk-toggle", bar);
  toggle.onclick = () => {
    const on = root.classList.toggle("bulk-off") === false;
    toggle.setAttribute("aria-pressed", String(on)); toggle.textContent = on ? "Done" : `Select ${label}…`;
    if (!on) boxes().forEach(b => { b.checked = false; });
    sync();
  };
  all.onchange = () => { boxes().forEach(b => { b.checked = all.checked; }); sync(); };
  button.onclick = async (event) => {
    event.stopPropagation();
    const selected = boxes().filter(b => b.checked).map(b => b._target);
    if (!selected.length) return;
    if (!(await ask(`Delete ${selected.length} selected ${label}?`, "Delete selected", true))) return;
    button.disabled = true;
    try { await remove(selected); App.selecting = false; await refresh(); }
    catch { App.selecting = false; await refresh(); }
  };
}
// While a section is in select mode, tapping a selectable picture ticks it instead of opening it.
function bulkPick(t) {
  const box = t._bulkBox;
  if (!box?.isConnected || t.closest(".bulk-off")) return false;
  box.checked = !box.checked; box.dispatchEvent(new Event("change"));
  return true;
}
// Generated images (character sheets, plate candidates) leave the list; files stay on disk, in-use ones stay listed.
async function removeGenerated(sid, url, files, keptWhy) {
  try {
    const r = await POST(url, { files });
    toast(`Removed ${pl(r.removed, "image")}.` + (r.kept.length ? ` Kept ${r.kept.length} ${keptWhy}.` : ""));
  } catch (err) { toast(String(err.message || err), true); throw err; }
  Reflect.deleteProperty(App.sd, sid);
}
// Destructive page actions live in a quiet overflow menu instead of a red button beside every title.
function pageMenu(view, actions) {
  const menu = document.createElement("details");
  menu.className = "more-menu";
  menu.innerHTML = `<summary class="icon-btn" aria-label="More actions" title="More actions">${ic("dots")}</summary><div class="more-pop" role="menu"></div>`;
  for (const [text, fn, danger] of actions) {
    const b = document.createElement("button");
    b.textContent = text; b.setAttribute("role", "menuitem"); if (danger) b.className = "danger";
    b.onclick = () => { menu.open = false; fn(); };
    $(".more-pop", menu).append(b);
  }
  $(".page-head", view).append(menu);
  return menu;
}
document.addEventListener("click", (e) => { $$(".more-menu[open]").forEach((m) => { if (!m.contains(e.target) || e.target.closest(".more-pop button")) m.open = false; }); });
// Seconds for humans: 1.1666667 -> "1.2s".
const fmtDur = (s) => `${Math.round((+s || 0) * 10) / 10}s`;
const LOCAL_VIDEO_CHOICES = [
  ["ltx", "LTX-2.3"], ["wan", "Wan 2.2"], ["wan_fun_control", "Wan Fun Control · 3D depth"], ["infinitetalk", "InfiniteTalk"], ["ltx_lipsync", "LTX-2.3 lip-sync"],
  ["wan_animate", "Wan 2.2 Animate"], ["minimax_local", "MiniMax H3"],
].map(([value, label]) => ({value, label: `${label} · local`}));
const LOCAL_IMAGE_CHOICES = [
  ["zimage", "Z-Image"], ["flux_lora", "Flux"], ["flux2_klein", "Flux 2 Klein"],
  ["qwen_refs", "Qwen Image Edit 2509"], ["qwen_2511", "Qwen Image Edit 2511"],
].map(([value, label]) => ({value, label: `${label} · local`}));
let videoCatalogRequest;
function loadVideoModels() {
  if (App.videoModels) return Promise.resolve(App.videoModels);
  if (!videoCatalogRequest) videoCatalogRequest = GET("/api/models")
    .then(models => App.videoModels = models).catch(() => []).finally(() => { videoCatalogRequest = null; });
  return videoCatalogRequest;
}
const splitVideoModel = value => {
  const boundary = value.indexOf(":");
  return boundary < 0 ? {engine: value, model: ""} : {engine: value.slice(0, boundary), model: value.slice(boundary + 1)};
};
function videoModelChoices() {
  const local = new Set(LOCAL_VIDEO_CHOICES.map(item => item.value));
  const discovered = App.videoModels?.map(item => ({
    value: local.has(item.engine) ? item.engine : `${item.engine}:${item.id || ""}`,
    label: item.name, note: item.available === false ? item.note || "Unavailable" : "",
  })) || [];
  const items = [...new Map([...LOCAL_VIDEO_CHOICES, ...discovered].map(item => [item.value, item])).values()];
  return [...items, {value: "vivix", label: "Vivix W1 · OpenArt · fit to beat"}];
}
function imageModelChoices() {
  return [...LOCAL_IMAGE_CHOICES, ...(App.ai?.choices?.image || []).map(model => ({
    value: model.source, label: model.label, note: model.ready === false ? "Connection required" : "",
  }))];
}
function modelOptions(choices, current, inherited) {
  const items = inherited ? [{value: "", label: inherited}, ...choices] : [...choices];
  if (current && !items.some(item => item.value === current))
    items.unshift({value: current, label: current, note: "Saved selection"});
  return items.map(({value, label, note}) =>
    `<option value="${esc(value)}" ${value === current ? "selected" : ""} ${note ? `title="${esc(note)}"` : ""}>${esc(label)}${note ? " · " + esc(note.length > 40 ? "Unavailable" : note) : ""}</option>`).join("");
}


// ── toasts ───────────────────────────────────────────────────────────────
function toast(msg, bad) {
  const d = document.createElement("div");
  d.className = "toast " + (bad ? "bad" : "ok");
  d.innerHTML = `${ic(bad ? "alert" : "check")}<span></span>`;
  d.lastChild.textContent = msg;
  const kill = () => { d.classList.add("leaving"); setTimeout(() => d.remove(), 200); };
  d.onclick = kill;
  $("#toasts").appendChild(d);
  while ($("#toasts").children.length > 4) $("#toasts").firstChild.remove();
  setTimeout(kill, bad ? 9000 : 3600);
}

// ── modal + lightbox gallery ─────────────────────────────────────────────
let modalCleanup = null;
function modal(html) {
  const opener = $("#modal").contains(document.activeElement) ? App.modalOpener : document.activeElement;
  closeModal(); App.modalOpener = opener;
  $("#lightbox").classList.remove("on"); document.body.classList.add("modal-open");
  $("#modal-body").innerHTML = html; $("#modal").classList.remove("hidden"); syncActivityControls();
  $("#modal-body").querySelector('input:not([type=hidden]),textarea,select,button')?.focus();
}
let askDone = null;
function closeModal() {
  const restoreFocus = $("#modal").contains(document.activeElement);
  document.body.classList.remove("modal-open");
  const cleanup = modalCleanup; modalCleanup = null;
  if (cleanup) cleanup();
  $("#modal-body").classList.remove("crop-dialog");
  $("#modal").classList.add("hidden"); $("#modal-body").innerHTML = "";
  if (restoreFocus && App.modalOpener?.isConnected && !App.modalOpener.closest("[inert]")) App.modalOpener.focus({preventScroll:true});
  if (askDone) { const f = askDone; askDone = null; f(false); }
}
function ask(msg, okLabel = "Confirm", danger = false) {
  return new Promise((resolve) => {
    modal(`<h3 style="margin:0 0 4px;font-size:16px;max-width:420px">${esc(msg)}</h3><div class="row" style="justify-content:flex-end;margin-top:20px">
      <button id="ask-no">Cancel</button><button class="${danger ? "danger" : "primary"}" id="ask-yes">${esc(okLabel)}</button></div>`);
    askDone = resolve;
    $("#ask-no").onclick = closeModal;
    $("#ask-yes").onclick = () => { askDone = null; closeModal(); resolve(true); };
    $("#ask-yes").focus();
  });
}
function promptText(msg, value = "", okLabel = "OK") {
  return new Promise((resolve) => {
    modal(`<h3 style="margin:0 0 8px;font-size:16px;max-width:420px">${esc(msg)}</h3>
      <input id="ask-input" value="${esc(value)}" style="width:100%" aria-label="${esc(msg)}">
      <div class="row" style="justify-content:flex-end;margin-top:16px">
        <button id="ask-no">Cancel</button><button class="primary" id="ask-yes">${esc(okLabel)}</button></div>`);
    const finish = (v) => { askDone = null; closeModal(); resolve(v); };
    askDone = () => resolve(null);
    $("#ask-no").onclick = () => finish(null);
    $("#ask-yes").onclick = () => finish($("#ask-input").value.trim());
    $("#ask-input").onkeydown = (e) => { if (e.key === "Enter") { e.preventDefault(); $("#ask-yes").click(); } };
    $("#ask-input").focus();
    $("#ask-input").select();
  });
}
// A dialog with several choices: buttons = [[key, label, "primary"|"danger"|""], ...]; resolves to a key, or null.
function choose(messageHtml, buttons) {
  return new Promise((resolve) => {
    modal(`<div style="max-width:520px">${messageHtml}</div><div class="row" style="justify-content:flex-end;margin-top:18px;gap:8px">
      <button id="ask-no">Cancel</button>${buttons.map(([key, label, kind]) => `<button class="${kind || ""}" data-choice="${esc(key)}">${esc(label)}</button>`).join("")}</div>`);
    const finish = (v) => { askDone = null; closeModal(); resolve(v); };
    askDone = () => resolve(null);
    $("#ask-no").onclick = () => finish(null);
    document.querySelectorAll("[data-choice]").forEach((b) => b.onclick = () => finish(b.dataset.choice));
    (document.querySelector("[data-choice].primary") || $("#ask-no")).focus();
  });
}
async function cloneEpisode(sid, eid, title) {
  const name = await promptText("Name the copy", `${title || "Episode"} copy`, "Clone");
  if (name == null) return;
  const e = await POST(`/api/s/${sid}/e/${eid}/clone`, { title: name || `${title || "Episode"} copy` });
  toast("Episode cloned.");
  delete App.sd[sid];
  location.hash = `#/s/${sid}/e/${e.id}/story`;
}
$("#modal").addEventListener("click", (e) => { if (e.target.id === "modal") closeModal(); });

const LB = { items: [], i: 0 };
function zoom(src) {
  const seen = new Set(); LB.items = [];
  for (const el of $$("[data-zoom]", $("#view"))) { const s = el.dataset.zoom; if (s && !seen.has(s)) { seen.add(s); LB.items.push(s); } }
  if (!seen.has(src)) LB.items = [src];
  LB.i = Math.max(0, LB.items.indexOf(src));
  lbShow(); $("#lightbox").classList.add("on");
}
function lbShow() {
  $("#lb-img").src = LB.items[LB.i];
  $("#lb-count").textContent = `${LB.i + 1} / ${LB.items.length}`;
  $("#lb-prev").style.visibility = $("#lb-next").style.visibility = LB.items.length > 1 ? "visible" : "hidden";
}
const lbStep = (d) => { LB.i = (LB.i + d + LB.items.length) % LB.items.length; lbShow(); };
$("#lb-prev").onclick = (e) => { e.stopPropagation(); lbStep(-1); };
$("#lb-next").onclick = (e) => { e.stopPropagation(); lbStep(1); };
$("#lb-close").onclick = () => $("#lightbox").classList.remove("on");
$("#lightbox").addEventListener("click", (e) => { if (e.target.id === "lightbox") $("#lightbox").classList.remove("on"); });

function crumbs(parts) {
  const all = parts.length ? [["Projects", "#/"], ...parts] : [["Projects", null]];
  $("#crumbs").innerHTML = all.map(([t, h], i) => {
    const last = i === all.length - 1;
    return (i ? `<span class="sep">/</span>` : "") + (last ? `<b>${esc(t)}</b>` : `<a href="${h}">${esc(t)}</a>`);
  }).join("");
  document.title = `${all[all.length - 1][0]} · ${APP_NAME}`;
}

// ── AI models: connections, defaults and the per-job pickers ──────────────
async function loadAI() { try { App.ai = await GET("/api/ai"); } catch { /* keep the last copy */ } return App.ai; }
const aiImageLabel = (src) => (App.ai?.choices.image || []).find((c) => c.source === src)?.label;
/** A model picker for one job. role: "planner" (writing) or "vision" (frame checks). */
function textPicker(id, role, title) {
  const ai = App.ai; if (!ai) return "";
  const def = ai.defaults[role], opts = ai.choices.text.slice();
  if (def && !opts.some((o) => o.ref === def)) opts.unshift({ ref: def, label: ai.labels[role] });
  return `<select id="${id}" class="model-pick" aria-label="${esc(title)}" title="${esc(title)} (default set on the AI models page)">${opts.map((o) =>
    `<option value="${esc(o.ref)}" ${o.ref === def ? "selected" : ""}>${esc(o.label)}${o.ref === def ? " · default" : ""}${o.ready === false ? " · no key yet" : ""}</option>`).join("")}</select>`;
}
async function startImageJobWithApproval(quoteUrl, runUrl, body) {
  const source = String(body?.source || "");
  const cli = source.startsWith("openart_cli_image:");
  const mcp = source.startsWith("openart_mcp_image:");
  try {
    const quote = cli || mcp || source.startsWith("img:") ? await POST(quoteUrl, body) : null;
    if (!quote?.required) return await startJob(runUrl, body);
    const total = Number(quote.total_credits || 0).toLocaleString();
    const name = mcp ? "OpenArt MCP" : "OpenArt CLI";
    const breakdown = (quote.lines || []).map(line =>
      `${line.model} · ${Number(line.credits_per_generation).toLocaleString()} credits per image`
    ).filter((line, index, lines) => lines.indexOf(line) === index).join(", ");
    if (!(await ask(`Generate ${quote.total_images} image(s) for ${total} ${name} credits? ${breakdown}.`, `Approve ${total} credits`))) {
      POST(`/api/openart/quotes/${quote.quote_id}/cancel`, {}).catch(() => {});
      return;
    }
    return await startJob(runUrl, {...body, quote_id: quote.quote_id, candidates: quote.count});
  } catch (error) { toast(String(error.message || error), true); }
}

function sourceLabel(s) {
  if (s && s.startsWith("img:")) return aiImageLabel(s) || s.slice(4).replace(":", " · ");
  if (s && (s.startsWith("openart_cli_image:") || s.startsWith("openart_mcp_image:"))) return aiImageLabel(s) || s.replace(":", " · ");
  return { flux_lora: "Flux + LoRA", zimage: "Z-Image", qwen_refs: "Z-Image + Qwen identity", qwen_edit: "Qwen Edit from photo", qwen_2511: "Qwen 2511 from photos", qwen_identity: "Qwen face correction", auto: "Auto (LoRA > Qwen 2511 from photos > Z-Image)", upload: "Upload", reuse: "Reuse master angle", chain: "Last frame of prev take", punch_in: "Punch-in from master", openai_image: "ChatGPT image (OpenAI)", gemini_image: "Gemini image (Google)" }[s] || s || "inherit";
}

// ── sidebar ──────────────────────────────────────────────────────────────
function renderNav() {
  const [a, sid, kind, id] = App.route;
  const d = a === "s" ? App.sd[sid] : null;
  const item = (href, icon, label, extra = "", sub = false) => {
    const on = location.hash.replace(/\/(story|shots|frames|animatic|takes|cut)$/, "") === href.replace(/\/(story|shots|frames|animatic|takes|cut)$/, "");
    return `<a class="nav-item ${sub || ""} ${on ? "on" : ""}" href="${href}" ${on ? 'aria-current="page"' : ""} data-i="${esc(label.trim().charAt(0).toUpperCase())}" title="${esc(label)}"><span class="lbl">${esc(label)}</span>${extra}</a>`;
  };
  let html = item("#/", "folder", "Projects", "", "top") + item("#/assistant", "clapper", "AI assistant", "", "top") + item("#/library", "folder", "Character library", "", "top") + item("#/location-renders", "pin", "3D room renders", "", "top");
  if (d) {
    const chars = Object.values(d.bible.characters), locs = Object.values(d.bible.locations);
    html += `<div class="nav-sec">${esc(d.series.name)}</div>` +
      item(`#/s/${sid}`, "folder", "Overview") + item(`#/s/${sid}/style`, "palette", "Style & props") +
      `<div class="nav-sec">Episodes</div>` + d.episodes.map((e) => {
        const count = e.has_film ? (e.film_beats ? `${e.film_beats} beats` : "Film") : (e.shots ? `${e.shots} shots` : "");
        return item(`#/s/${sid}/e/${e.id}/story`, "clapper", e.title, count ? `<span class="count">${esc(count)}</span>` : "");
      }).join("") +
      `<div class="nav-sec">Characters</div>` + chars.slice(0, 10).map((c) => item(`#/s/${sid}/c/${c.id}`, "user", c.name, c.draft ? `<span class="count">draft</span>` : "")).join("") +
      `<div class="nav-sec">Locations</div>` + locs.slice(0, 10).map((l) => item(`#/s/${sid}/l/${l.id}`, "pin", l.name, l.draft ? `<span class="count">draft</span>` : "")).join("");
  }
  html += `<div class="nav-sec">Studio</div>` + item("#/ai", "settings", "AI models", "", "top") + item("#/models", "settings", "Video models", "", "top") + item("#/settings", "settings", "Settings", "", "top");
  $("#nav").innerHTML = html;
}
async function getSeries(sid) {
  const d = await GET(`/api/s/${sid}`);
  App.sd[sid] = d; renderNav();
  return d;
}
function setCollapsed(c) { $("#app").classList.toggle("collapsed", c); store.set("rw-collapse", c ? "1" : "0"); }
$("#collapse-btn").onclick = () => setCollapsed(!$("#app").classList.contains("collapsed"));
function setMenu(open) {
  $("#app").classList.toggle("menu", open); $("#menu-backdrop").hidden = !open;
  $("#menu-btn").setAttribute("aria-expanded", String(open));
}
$("#menu-btn").onclick = () => setMenu(!$("#app").classList.contains("menu"));
$("#menu-backdrop").onclick = () => setMenu(false);
if (store.get("rw-collapse") === "1") setCollapsed(true);
function setTheme(t) {
  document.documentElement.dataset.theme = t; store.set("rw-theme", t);
  $("#theme-btn").innerHTML = ic(t === "dark" ? "moon" : "sun");
}
$("#theme-btn").onclick = () => setTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
setTheme(document.documentElement.dataset.theme || "light");
const narrow = window.matchMedia("(max-width: 980px)");
const syncNarrow = () => { $("#menu-btn").style.display = narrow.matches ? "" : "none"; if (!narrow.matches) setMenu(false); };
narrow.addEventListener("change", syncNarrow); syncNarrow();

// ── status + jobs drawer ─────────────────────────────────────────────────
async function refreshStatus() {
  try {
    const s = await GET("/api/status");
    App.status = s; App.loras = s.loras || [];
    const line = (ok, text, title) => `<div class="line" title="${esc(title || text)}"><span class="dot ${ok ? "ok" : "bad"}"></span><span class="lbl">${esc(text)}</span></div>`;
    $("#status").innerHTML = line(s.comfy, s.comfy ? "ComfyUI online" : "ComfyUI offline", s.comfy_host) +
      (s.planner_provider && s.planner_provider !== "ollama" ? line(!s.missing.includes(s.planner_provider + ":api_key"), "Shots · " + s.planner, s.planner) : line(s.ollama_models.length > 0, s.ollama_models.length ? "Ollama · " + s.planner_model : "Ollama offline", s.planner_model)) +
      (s.voices ? line(s.voices.ok, s.voices.ok ? "Voices · VoiceStudio" : "VoiceStudio offline", s.voices.device || "systemctl --user start reelwright-voice") : "") +
      (s.missing.length ? `<div class="line"><span class="chip warn" title="${esc(s.missing.join("\n"))}">${s.missing.length} missing models</span></div>` : "");
  } catch { $("#status").innerHTML = `<div class="line"><span class="dot bad"></span><span class="lbl">Server unreachable</span></div>`; }
}

/** Reload the whole app: fetches fresh scripts and data. Asks first if there is something unsaved. */
async function reloadApp(clearCaches = false) {
  const button = $("#refresh-btn"); button.classList.add("spinning");
  try {
    let lost = App.dirty;
    if (lost && !(await ask("You have changes that are not saved. Reload anyway?", "Reload", true))) return;
    App.dirty = false;  // we have asked; do not let the browser ask again
    try {
      const registration = await navigator.serviceWorker?.getRegistration();
      await registration?.update();
      if (clearCaches) { for (const key of await caches.keys()) await caches.delete(key); await registration?.unregister(); }
    } catch { /* reloading still works without the service worker */ }
    location.reload();
  } finally { button.classList.remove("spinning"); }
}
$("#refresh-btn").onclick = (event) => reloadApp(event.shiftKey || event.altKey);

function syncActivityControls() {
  const open = $("#jobs").classList.contains("on");
  for (const button of document.querySelectorAll("#jobs-btn, #mobile-jobs, [data-film-activity]")) {
    button.setAttribute("aria-expanded", String(open));
  }
  for (const dialog of document.querySelectorAll("#modal, [data-film-editor]")) {
    dialog.setAttribute("aria-modal", String(!open));
  }
}

const activityMobile = matchMedia("(max-width: 800px)");
function syncActivityLayout() {
  const open = $("#jobs").classList.contains("on"), modal = open && activityMobile.matches;
  $("#activity-backdrop").hidden = !modal;
  $("#jobs").setAttribute("role", modal ? "dialog" : "complementary");
  if (modal) $("#jobs").setAttribute("aria-modal", "true");
  else $("#jobs").removeAttribute("aria-modal");
  if (modal && !App.activityInert) {
    App.activityInert = { element: $("#app"), previous: $("#app").inert };
    $("#app").inert = true;
  } else if (!modal && App.activityInert) {
    App.activityInert.element.inert = App.activityInert.previous;
    App.activityInert = null;
  }
}
activityMobile.addEventListener("change", syncActivityLayout);
function openJobs(on = true) {
  const panel = $("#jobs"), wasOpen = panel.classList.contains("on");
  if (on && !wasOpen) App.activityOpener = document.activeElement;
  panel.classList.toggle("on", on);
  panel.inert = !on;
  document.body.classList.toggle("activity-open", on);
  syncActivityControls();
  syncActivityLayout();
  if (on && !wasOpen) $("#jobs-close").focus({preventScroll:true});
  if (!on && wasOpen) {
    const opener = App.activityOpener;
    const fallback = activityMobile.matches ? $("#mobile-jobs") : $("#jobs-btn");
    (opener?.isConnected && !opener.closest('[inert]') ? opener : fallback).focus({preventScroll:true});
  }
}
$("#activity-backdrop").onclick = () => openJobs(false);
$("#jobs").addEventListener("keydown", event => {
  if (event.key === "Escape") { event.preventDefault(); event.stopPropagation(); openJobs(false); }
  if (event.key === "Tab" && activityMobile.matches) {
    const items = [...$("#jobs").querySelectorAll('button:not([disabled]), a[href], summary, [tabindex="0"]')].filter(el => el.getClientRects().length && !(el.closest('details:not([open])') && !el.matches('summary')));
    const first = items[0], last = items.at(-1);
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last?.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first?.focus(); }
  }
});
function renderActivityJobs(jobs) {
  App.activityJobs = jobs;
  const active = jobs.filter(j => ["running", "queued"].includes(j.status));
  const history = jobs.filter(j => !["running", "queued"].includes(j.status));
  App.activityFilter ??= active.length ? "active" : "history";
  $("#jobs-title").textContent = "Activity";
  const status = active.length ? `${active.filter(j => j.status === 'running').length} running · ${active.filter(j => j.status === 'queued').length} queued` : "No jobs running";
  if ($("#jobs-status").textContent !== status) $("#jobs-status").textContent = status;
  $$('[data-job-filter]').forEach(button => button.setAttribute('aria-pressed', String(button.dataset.jobFilter === App.activityFilter)));
  $$('[data-job-count]').forEach(el => { el.textContent = el.dataset.jobCount === 'active' ? active.length : history.length; });
  const visible = App.activityFilter === 'active' ? active : App.activityFilter === 'history' ? history : [...active, ...history];
  const list = $("#jobs-list"), listTop = list.scrollTop, logs = {};
  list.querySelectorAll('.job[data-job]').forEach(el => {
    const pre = el.querySelector('pre');
    if (pre) logs[el.dataset.job] = {top:pre.scrollTop, end:pre.scrollTop + pre.clientHeight >= pre.scrollHeight - 4};
  });
  const focused = list.contains(document.activeElement) ? document.activeElement : null;
  const focusJob = focused?.closest('[data-job]')?.dataset.job;
  const focusControl = focused?.matches('pre') ? 'pre' : focused?.matches('summary') ? 'summary' : focused?.hasAttribute('data-cancel') ? '[data-cancel]' : focused?.hasAttribute('data-copy-log') ? '[data-copy-log]' : null;
  const limit = App.activityLimit || 20;
  const shown = App.activityFilter === 'active' ? visible : visible.slice(0, Math.max(limit, active.length));
  const html = shown.map(j => {
    const progress = Array.isArray(j.progress) ? j.progress : [0,0];
    const measurable = progress[1] > 0 && (progress[0] > 0 || typeof j.phase_progress === 'number');
    const pct = Math.max(0, Math.min(100, progress[1] ? Math.round(100 * (progress[0] + (j.phase_progress || 0)) / progress[1]) : 0));
    const running = j.status === 'running', live = running || j.status === 'queued';
    const labels = {done:'Completed', error:'Failed', running:'Running', queued:'Queued', cancelled:'Cancelled', interrupted:'Interrupted'};
    const cls = {done:'good',error:'bad',running:'accent',cancelled:'warn',interrupted:'warn'}[j.status] || '';
    const lines = Array.isArray(j.log) ? j.log : [];
    const summary = j.phase || lines.at(-1) || (running ? 'Starting…' : j.status === 'queued' ? 'Waiting for a worker' : '');
    const params = j.params || {};
    const href = j.review_url || (params.sid && params.eid ? `#/s/${encodeURIComponent(params.sid)}/e/${encodeURIComponent(params.eid)}/film/beats` : '');
    const stamp = j.finished || j.started || j.created;
    const time = stamp ? new Date(stamp * 1000).toLocaleTimeString([], {hour:'2-digit',minute:'2-digit'}) : '';
    return `<article class="job ${esc(j.status)}" data-job="${esc(j.id)}">
      <div class="job-heading"><b>${esc(j.title.replace(/_/g,' '))}</b><span class="chip ${cls}">${esc(labels[j.status] || j.status)}</span></div>
      ${live ? `<div class="job-progress-label"><span>${esc(j.status === 'queued' ? 'In queue' : measurable ? `${pct}% complete` : 'Working…')}</span>${progress[1] ? `<span>${progress[0]} of ${progress[1]} completed</span>` : ''}</div><div class="bar ${running && !measurable ? 'indeterminate' : ''}" ${measurable ? `role="progressbar" aria-label="Job progress" aria-valuenow="${pct}" aria-valuemin="0" aria-valuemax="100"` : ''}><div style="width:${pct}%"></div>${running && !measurable ? '<i class="activity"></i>' : ''}</div>` : ''}
      ${j.error ? `<p class="job-error">${esc(j.error)}</p>` : summary ? `<p class="job-summary" title="${esc(summary)}">${esc(summary)}</p>` : ''}
      <div class="job-meta">${time ? `<time>${esc(time)}</time>` : ''}${href ? `<a href="${esc(href)}">${j.review_url ? 'View renders' : 'Open film'}</a>` : ''}${!j.external && live ? `<button type="button" class="link" data-cancel="${esc(j.id)}">Cancel job</button>` : ''}</div>
      <details ${App.jobLogOpen[j.id] ? 'open' : ''}><summary>View log <span>${lines.length} ${lines.length === 1 ? 'line' : 'lines'}</span></summary><div class="job-log-tools"><button type="button" class="link" data-copy-log="${esc(j.id)}">Copy log</button></div><pre tabindex="0" aria-label="Job log">${esc(lines.join('\n')) || 'No log messages yet.'}</pre></details>
    </article>`;
  }).join('') || `<div class="activity-empty">${ic('activity')}<b>${App.activityFilter === 'active' ? 'All quiet for now' : 'No activity yet'}</b><p>${App.activityFilter === 'active' ? 'Your renders will appear here while they run. Finished jobs are in History.' : 'Your render results and logs will appear here.'}</p>${App.activityFilter === 'active' && history.length ? '<button type="button" data-job-filter="history">View history</button>' : ''}</div>`;
  const rendered = html + (shown.length < visible.length ? `<button type="button" class="activity-more" data-job-more>Show more · ${visible.length - shown.length} remaining</button>` : '');
  if (rendered !== App.jobsHtml) {
    App.jobsHtml = rendered; list.innerHTML = rendered;
    list.querySelectorAll('.job[data-job]').forEach(el => {
      const pre = el.querySelector('pre'), was = logs[el.dataset.job];
      if (pre) pre.scrollTop = !was || was.end ? pre.scrollHeight : was.top;
    });
    list.scrollTop = listTop;
    if (focusJob && focusControl) list.querySelector(`[data-job="${CSS.escape(focusJob)}"] ${focusControl}`)?.focus({preventScroll:true});
  }
}
$("#jobs").addEventListener('click', event => {
  if (event.target.closest('a[href^="#"]') && activityMobile.matches) openJobs(false);
  if (event.target.closest('[data-job-more]')) { App.activityLimit = (App.activityLimit || 20) + 20; renderActivityJobs(App.activityJobs || []); }
  const filter = event.target.closest('[data-job-filter]');
  if (filter) { App.activityFilter = filter.dataset.jobFilter; renderActivityJobs(App.activityJobs || []); }
  const copy = event.target.closest('[data-copy-log]');
  if (copy) {
    const job = (App.activityJobs || []).find(j => j.id === copy.dataset.copyLog);
    navigator.clipboard.writeText((job?.log || []).join('\n')).then(() => toast('Log copied.')).catch(() => toast('Could not copy. Select the log text to copy it.', true));
  }
});
function toggleJobs() { openJobs(!$("#jobs").classList.contains("on")); }
$("#jobs-btn").onclick = toggleJobs;
$("#jobs-close").onclick = () => openJobs(false);
$("#scrim").onclick = () => openPalette(false);

async function pollJobs() {
  try {
    const jobs = await GET("/api/jobs");
    if (typeof updateFilmEditorProgress === "function") updateFilmEditorProgress(jobs);
    const active = jobs.filter((j) => j.status === "running" || j.status === "queued");
    $("#jobs-badge").hidden = !active.length; $("#jobs-badge").textContent = active.length;
    $("#jobs-btn").classList.toggle("busy", active.length > 0);
    renderActivityJobs(jobs);
    let finished = false;
    for (const j of jobs) {
      const prev = App.lastJobs[j.id];
      if (prev && prev !== j.status && ["done", "error", "cancelled"].includes(j.status)) {
        finished = true;
        toast(j.status === "done" ? `Finished: ${j.title}` : j.status === "error" ? `Failed: ${j.title}\n${j.error || ""}` : `Cancelled: ${j.title}`, j.status === "error");
      }
      if (j.status === "running" && j.progress[0] !== (App.lastJobs[j.id + ":p"] || 0)) { finished = true; App.lastJobs[j.id + ":p"] = j.progress[0]; }
      App.lastJobs[j.id] = j.status;
    }
    if (finished || App.route[0] === "location-renders") App.refreshPending = true;
    if (App.refreshPending && App.refreshers.length) {
      // Keep the refresh queued while a user interaction is in progress. In the Frames,
      // Takes and Animatic views the soft refresher merges new assets without discarding edits.
      if (App.selecting || App.interactionBusy || !$("#modal").classList.contains("hidden") || (App.dirty && !App.soft)) return;
      App.refreshPending = false;
      App.refreshers.forEach((f) => f());
    }
  } catch { /* ignore */ }
}
$("#jobs-list").addEventListener("click", async (e) => {
  const summary = e.target.closest("summary"), job = e.target.closest(".job[data-job]");
  if (summary && job) App.jobLogOpen[job.dataset.job] = !summary.parentElement.open;   // the reader's choice sticks
  const id = e.target.dataset.cancel;
  if (id) { await POST(`/api/jobs/${id}/cancel`); pollJobs(); }
});
async function startJob(url, body) {
  const j = await POST(url, body);
  App.lastJobs[j.id] = ["done", "error", "cancelled"].includes(j.status) ? "running" : (j.status || "queued");
  toast(`Queued: ${j.title}`);
  pollJobs();
  return j;
}

// ── command palette ──────────────────────────────────────────────────────
const PAL = { items: [], shown: [], sel: 0 };
async function buildPalette() {
  const items = [
    { g: "Go to", label: "Projects", icon: "folder", href: "#/" },
    { g: "Go to", label: "Settings", icon: "settings", href: "#/settings" },
    { g: "Actions", label: "Toggle light / dark theme", icon: "sun", run: () => $("#theme-btn").click() },
    { g: "Actions", label: "Toggle sidebar", icon: "panel", run: () => $("#collapse-btn").click() },
    { g: "Actions", label: "Open activity", icon: "activity", run: () => openJobs(true) },
    { g: "Actions", label: "Reload the app", icon: "refresh", run: () => reloadApp(false) },
    { g: "Actions", label: "Keyboard shortcuts", icon: "info", run: showShortcuts },
  ];
  try { App.series = await GET("/api/series"); } catch { /* offline */ }
  for (const s of App.series) items.push({ g: "Projects", label: s.name, icon: "folder", href: `#/s/${s.id}` });
  for (const [sid, d] of Object.entries(App.sd)) {
    for (const e of d.episodes) items.push({ g: "Episodes", label: e.title, hint: d.series.name, icon: "clapper", href: `#/s/${sid}/e/${e.id}/story` });
    for (const c of Object.values(d.bible.characters)) items.push({ g: "Characters", label: c.name, hint: d.series.name, icon: "user", href: `#/s/${sid}/c/${c.id}` });
    for (const l of Object.values(d.bible.locations)) items.push({ g: "Locations", label: l.name, hint: d.series.name, icon: "pin", href: `#/s/${sid}/l/${l.id}` });
  }
  PAL.items = items;
}
function paintPalette() {
  const q = $("#pal-input").value.trim().toLowerCase();
  const score = (it) => { const t = (it.label + " " + (it.hint || "")).toLowerCase(); if (!q) return 1; const i = t.indexOf(q); if (i >= 0) return 100 - i; let p = 0; for (const ch of q) { p = t.indexOf(ch, p); if (p < 0) return 0; p++; } return 1; };
  PAL.shown = PAL.items.map((it) => [score(it), it]).filter(([s]) => s > 0).sort((a, b) => b[0] - a[0]).map(([, it]) => it).slice(0, 40);
  PAL.sel = Math.min(PAL.sel, Math.max(0, PAL.shown.length - 1));
  let last = "";
  $("#pal-list").innerHTML = PAL.shown.map((it, k) => {
    const head = it.g !== last ? `<div class="pal-group">${esc(it.g)}</div>` : ""; last = it.g;
    return `${head}<div class="pal-item ${k === PAL.sel ? "on" : ""}" data-k="${k}">${ic(it.icon)}<span>${esc(it.label)}</span><span class="hint">${esc(it.hint || "")}</span></div>`;
  }).join("") || `<div class="empty">Nothing matches</div>`;
  $("#pal-list .on")?.scrollIntoView({ block: "nearest" });
}
async function openPalette(on = true) {
  $("#palette").classList.toggle("on", on); $("#scrim").classList.toggle("on", on);
  if (!on) return;
  $("#pal-input").value = ""; PAL.sel = 0;
  await buildPalette(); paintPalette(); $("#pal-input").focus();
}
function palGo(it) {
  openPalette(false);
  if (!it) return;
  if (it.href) location.hash = it.href; else it.run();
}
$("#pal-input").addEventListener("input", () => { PAL.sel = 0; paintPalette(); });
$("#pal-input").addEventListener("keydown", (e) => {
  if (e.key === "ArrowDown") { PAL.sel = Math.min(PAL.sel + 1, PAL.shown.length - 1); paintPalette(); e.preventDefault(); }
  else if (e.key === "ArrowUp") { PAL.sel = Math.max(PAL.sel - 1, 0); paintPalette(); e.preventDefault(); }
  else if (e.key === "Enter") palGo(PAL.shown[PAL.sel]);
});
$("#pal-list").addEventListener("click", (e) => { const k = e.target.closest(".pal-item")?.dataset.k; if (k != null) palGo(PAL.shown[+k]); });
$("#search-btn").onclick = () => openPalette(true);

function showShortcuts() {
  const k = (x) => `<span class="kbd">${x}</span>`;
  modal(`<h2 style="margin-top:0">Keyboard shortcuts</h2><div class="shortcuts">
    <span>${k("Ctrl")} ${k("K")} or ${k("/")}</span><span>Search and jump anywhere</span>
    <span>${k("[")}</span><span>Collapse the sidebar</span>
    <span>${k("g")} then ${k("h")}</span><span>Go to projects</span>
    <span>${k("g")} then ${k("a")}</span><span>Open activity</span>
    <span>${k("←")} ${k("→")}</span><span>Previous / next image in the viewer</span>
    <span>${k("?")}</span><span>This help</span><span>${k("Esc")}</span><span>Close any panel</span></div>`);
}
let gPending = 0;
document.addEventListener("keydown", (e) => {
  const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(e.target.tagName) || e.target.isContentEditable;
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openPalette(true); return; }
  if (e.key === "Escape") {
    if (!$("#modal").classList.contains("hidden")) closeModal();
    else if ($("#lightbox").classList.contains("on")) $("#lightbox").classList.remove("on");
    else if ($("#palette").classList.contains("on")) openPalette(false);
    else if ($("#jobs").classList.contains("on")) openJobs(false);
    else { setMenu(false); closeModal(); }
    return;
  }
  if ($("#lightbox").classList.contains("on")) { if (e.key === "ArrowLeft") lbStep(-1); if (e.key === "ArrowRight") lbStep(1); return; }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === "/") { e.preventDefault(); openPalette(true); }
  else if (e.key === "[") setCollapsed(!$("#app").classList.contains("collapsed"));
  else if (e.key === "?") showShortcuts();
  else if (e.key === "g") gPending = Date.now();
  else if (Date.now() - gPending < 900) { if (e.key === "h") location.hash = "#/"; if (e.key === "a") openJobs(true); gPending = 0; }
});

// ── router ───────────────────────────────────────────────────────────────
const SKELETON = `<div class="skel h1"></div><div class="skel row-card"></div><div class="skel row-card"></div>`;
async function route() {
  if (Director.moviePoll) { clearInterval(Director.moviePoll); Director.moviePoll = null; }
  closeModal();
  App.refreshers = []; App.soft = null; App.selecting = false; App.dirty = false; App.dirtyWarned = false; App.saveKey = null;
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean).map(decodeURIComponent);
  const first = !App.route.length || App.route.join("/") !== parts.join("/");
  App.route = parts;
  setMenu(false);
  document.body.classList.remove("has-stepper", "director-open", "movie-director-mode");
  const directorToggle = $("#director-toggle");
  if (directorToggle) directorToggle.hidden = true;     // the episode page shows it again
  const view = $("#view");
  view.setAttribute("aria-busy", "true");
  // Moving to another page keeps the current one on screen while the next one loads, so a click does not look like a
  // full reload. The placeholder appears only when loading takes long enough to notice.
  const shown = view.firstElementChild;
  const placeholder = first ? setTimeout(() => {
    if (view.firstElementChild === shown) { view.innerHTML = SKELETON; window.scrollTo({ top: 0, behavior: "instant" }); }
  }, 300) : null;
  renderNav();
  const navOn = !parts.length || parts[0] === "s" ? "projects" : parts[0];
  document.querySelectorAll(".mobile-nav [data-mnav]").forEach((a) => { if (a.dataset.mnav === navOn) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current"); });
  // Re-rendering the page you are already on must not throw away where you were in it.
  const keep = first ? null : { y: window.scrollY, open: $$("details", view).map((d) => d.open) };
  const dispatch = async () => {
    if (!parts.length) return await viewHome(view);
    if (parts[0] === "assistant") return await viewAssistant(view);
    if (parts[0] === "models") return await viewModels(view);
    if (parts[0] === "library") return await viewLibrary(view);
    if (parts[0] === "location-renders") return await viewLocationRenders(view);
    if (parts[0] === "ai") return await viewAI(view);
    if (parts[0] === "settings") return await viewSettings(view);
    if (parts[0] === "s") {
      const sid = parts[1];
      if (parts.length === 2) return await viewSeries(view, sid);
      if (parts[2] === "c") return await viewCharacter(view, sid, parts[3]);
      if (parts[2] === "l") return await viewLocation(view, sid, parts[3]);
      if (parts[2] === "style") return await viewStyle(view, sid);
      if (parts[2] === "e") return await viewEpisode(view, sid, parts[3], parts[4] || "film", parts[5] || "story");
    }
    crumbs([["Not found", null]]);
    view.innerHTML = `<div class="empty"><b>Page not found</b><a href="#/">Back to projects</a></div>`;
  };
  try { await dispatch(); }
  catch (err) { view.innerHTML = `<div class="notice">${ic("alert")}<span>${esc(err.message)}</span></div>`; }
  finally { clearTimeout(placeholder); if (App.route === parts) view.setAttribute("aria-busy", "false"); }
  if (App.route === parts && typeof enhanceWorkspace === "function") enhanceWorkspace(view, parts);
  if (first && App.route === parts) window.scrollTo({ top: 0, behavior: "instant" });
  if (keep) {
    $$("details", view).forEach((d, i) => { if (i < keep.open.length) d.open = keep.open[i]; });
    window.scrollTo({ top: keep.y, behavior: "instant" });
  }
}
window.addEventListener("hashchange", route);
$("#view").addEventListener("input", (e) => { if (!e.target.matches("input[type=file], [data-ui-only], .bulk-check, .bulk-actions input, input[data-chk], input[data-chk-all], #take-model, #ntakes, #src-override, [data-edit-model]")) App.dirty = true; });
window.addEventListener("beforeunload", (e) => { if (App.dirty) { e.preventDefault(); e.returnValue = ""; } });

// ── shared bits ──────────────────────────────────────────────────────────
const firstImg = (...rels) => media(rels.find(Boolean) || "");
const charThumb = (c) => firstImg((c.refs || [])[0], ((c.sheet || [])[0] || {}).file);
const locThumb = (l) => firstImg(Object.values(l.plates || {})[0], ((l.candidates || [])[0] || {}).file);
const cover = (src, icon = "image", sq = false) => `<div class="cover ${sq ? "sq" : ""}">${src ? `<img src="${src}" loading="lazy" alt="">` : `<div class="ph">${ic(icon)}</div>`}</div>`;
function addCard(id, placeholder, btnId, btnLabel, primary) {
  return `<div class="addrow"><input id="${id}" placeholder="${placeholder}"><button class="${primary ? "primary" : ""}" id="${btnId}">${btnLabel}</button></div>`;
}
const printFig = (src, name, href, sub) => `<a class="print" href="${href}"><figure style="margin:0">${src ? `<img src="${src}" loading="lazy" alt="">` : `<div class="ph">${esc(name.charAt(0).toUpperCase())}</div>`}<figcaption><span class="nm">${esc(name)}</span><div class="muted small" style="font-weight:400">${esc(sub)}</div></figcaption></figure></a>`;
// Ctrl/Cmd+S runs the current page's save (set per page with saveShortcut, cleared on navigation).
const saveShortcut = (fn) => { App.saveKey = fn; };
document.addEventListener("keydown", (e) => {
  if ((e.ctrlKey || e.metaKey) && !e.altKey && e.key.toLowerCase() === "s" && App.saveKey) { e.preventDefault(); App.saveKey(); }
});
const onEnter = (sel, fn) => $(sel).addEventListener("keydown", (e) => { if (e.key === "Enter") fn(); });

// ── home ────────────────────────────────────────────────────────────────
async function viewHome(view) {
  crumbs([]);
  const list = await GET("/api/series");
  App.series = list;
  const st = App.status || {};
  const details = await Promise.all(list.map((s) => getSeries(s.id).catch(() => null)));
  view.innerHTML = `
    <div class="page-head"><div><h1>${list.length ? "Projects" : "Start your first project"}</h1>
      <p class="sub">${list.length ? `${pl(list.length, "project")}, ${pl(details.reduce((a, d) => a + (d ? d.episodes.length : 0), 0), "episode")}, ${pl(details.reduce((a, d) => a + (d ? Object.keys(d.bible.characters).length : 0), 0), "character")} · Recently edited first by default; use the arrows to set a custom order.` : "A project holds a story world: its characters, locations and episodes."}</p></div></div>
    ${st.comfy === false ? `<div class="notice">${ic("alert")}<span>ComfyUI is not reachable at ${esc(st.comfy_host)}. Start Comfy Desktop - planning works without it, rendering doesn't.</span></div>` : ""}
    ${(st.missing || []).length ? `<div class="notice" role="status">${ic("alert")}<div><b>Some configured AI models or files are unavailable.</b> Some planning or rendering actions may need setup. <a href="#/ai">Review AI models</a>.<details><summary>Show missing items</summary><ul>${st.missing.map(x => `<li><code>${esc(x)}</code></li>`).join("")}</ul></details></div></div>` : ""}
    <div class="sheets">${list.map((s, k) => {
      const d = details[k];
      const imgs = d ? [...Object.values(d.bible.characters).map(charThumb), ...Object.values(d.bible.locations).map(locThumb)].filter(Boolean).slice(0, 3) : [];
      const cells = [0, 1, 2].map((i) => `<i>${imgs[i] ? `<img src="${imgs[i]}" loading="lazy" alt="">` : ""}</i>`).join("");
      return `<div class="project-card"><a class="sheet" href="#/s/${esc(s.id)}"><div class="strip">${cells}</div><h3>${esc(s.name)}</h3>
        <div class="muted small">${s.production_type === "movie" ? "Feature film · " : ""}${d ? `${pl(d.episodes.length, "episode")}, ${pl(Object.keys(d.bible.characters).length, "character")}, ${pl(Object.keys(d.bible.locations).length, "location")}` : ""}</div></a>
        <div class="project-order" aria-label="Project position">
          <button type="button" data-project-move="${k}" data-direction="-1" aria-label="Move ${esc(s.name)} up" title="Move up" ${k === 0 ? "disabled" : ""}>↑</button>
          <span>${k + 1}</span>
          <button type="button" data-project-move="${k}" data-direction="1" aria-label="Move ${esc(s.name)} down" title="Move down" ${k === list.length - 1 ? "disabled" : ""}>↓</button>
        </div></div>`;
    }).join("")}</div>
    <div class="addrow" style="margin-top:34px"><input id="new-series" placeholder="New project name, e.g. Summer Stories"><button class="primary" id="add-series">Create project</button></div>`;
  const create = async () => {
    const name = $("#new-series").value.trim(); if (!name) return toast("Give the project a name", true);
    const s = await POST("/api/series", { name }); location.hash = `#/s/${s.id}`;
  };
  bulkSelect(view, ".sheet", async targets => {
    for (const target of targets) {
      const sid = target.getAttribute("href").split("/").at(-1);
      await api("DELETE", `/api/s/${sid}`); delete App.sd[sid];
    }
  }, route, "projects");
  $$("[data-project-move]", view).forEach(button => {
    button.onclick = async (event) => {
      event.preventDefault(); event.stopPropagation();
      const from = Number(button.dataset.projectMove), to = from + Number(button.dataset.direction);
      if (to < 0 || to >= list.length) return;
      const ids = list.map(item => item.id);
      [ids[from], ids[to]] = [ids[to], ids[from]];
      button.disabled = true;
      try {
        await PUT("/api/series/order", { ids });
        toast("Project order saved");
        await route();
      } catch { await route(); }
    };
  });
  $("#add-series").onclick = create; onEnter("#new-series", create);
}

async function viewSeries(view, sid) {
  const d = await getSeries(sid);
  const isMovie = d.series.production_type === "movie";
  crumbs([[d.series.name, null]]);
  const chars = Object.values(d.bible.characters), locs = Object.values(d.bible.locations);
  view.innerHTML = `
    <div class="page-head"><div><h1>${esc(d.series.name)}</h1>
      <p class="sub">${isMovie ? "Feature film · " : ""}${pl(d.episodes.length, "episode")}, ${pl(d.episodes.reduce((a, e) => a + e.shots, 0), "shot")}, ${pl(chars.length, "character")}, ${pl(locs.length, "location")}. <a href="#/s/${sid}/style">Style &amp; props</a></p></div></div>
    ${isMovie ? "" : `<div class="card" style="margin:16px 0"><h2 style="margin-top:0">Create an episode from video</h2>
      <p class="muted small">Analyze a video locally, then add its characters, locations, shots and dialogue to a new episode in this project.</p>
      <div class="row"><input id="shotparser-video" type="file" accept="video/*,.mp4,.mov,.mkv,.webm,.avi,.m4v,.mpeg,.mpg" aria-label="Choose a video to analyze" style="flex:2;min-width:240px">
      <button id="shotparser-import" class="primary">Analyze video</button></div>
      <p id="shotparser-status" class="muted small" role="status" aria-live="polite"></p></div>`}
    <div class="section-head"><h2>${isMovie ? "Feature film" : "Episodes"}</h2></div>
    ${d.episodes.length ? `<div class="eplist">${d.episodes.map((e, k) => `<a class="eprow" href="#/s/${sid}/e/${e.id}/${isMovie ? "director" : "story"}"><span class="n">${isMovie ? "FILM" : `EP ${String(k + 1).padStart(2, "0")}`}</span><span class="t">${esc(e.title)}</span><span class="muted small">${pl(e.shots, "shot")}</span>${isMovie ? "" : `<button type="button" class="link ep-clone" data-clone="${esc(e.id)}" data-title="${esc(e.title)}">Clone</button>`}</a>`).join("")}</div>` : `<div class="empty"><b>${isMovie ? "No film plan yet" : "No episodes yet"}</b>${isMovie ? "Create the feature film plan from Assistant." : "Name one below to start writing."}</div>`}
    ${isMovie ? "" : addCard("new-ep", "Episode title", "add-ep", "New episode", true)}
    <div class="section-head"><h2>Characters</h2><a class="small" href="#/library">Character library</a></div>
    <div class="prints">${chars.map((c) => printFig(charThumb(c), c.name, `#/s/${sid}/c/${c.id}`, `${c.library?.trained ? "trained · " : c.library ? "library · " : ""}${c.draft ? "draft, " : ""}${c.image_lora?.name ? "LoRA" : "no LoRA"}, ${pl((c.refs || []).length, "photo")}`)).join("")}</div>
    ${addCard("new-char", "Character name", "add-char", "Add character")}
    <div id="lib-add" class="row small" style="margin:6px 0 14px"></div>
    <div class="section-head"><h2>Locations</h2></div>
    <div class="prints wide">${locs.map((l) => printFig(locThumb(l), l.name, `#/s/${sid}/l/${l.id}`, `${l.draft ? "draft, " : ""}${Object.keys(l.variants || {}).join(", ") || "no variants"}`)).join("")}</div>
    ${addCard("new-loc", "Location name", "add-loc", "Add location")}`;
  pageMenu(view, [["Style & props", () => { location.hash = `#/s/${sid}/style`; }], ["Delete project…", async () => {
    if (await ask(`Delete ${d.series.name} and all its episodes? Files are kept in a .deleted folder.`, "Delete project", true)) {
      await api("DELETE", `/api/s/${sid}`); delete App.sd[sid]; location.hash = "#/";
    }
  }, true]]);
  bulkSelect(view, ".eprow, .prints a", async targets => {
    for (const target of targets) {
      const parts = target.getAttribute("href").split("/");
      const kind = parts[3], id = parts[4];
      await api("DELETE", kind === "e" ? `/api/s/${sid}/e/${id}` : `/api/s/${sid}/${kind === "c" ? "characters" : "locations"}/${id}`);
    }
  }, route, "episodes, characters and locations");
  const addEp = async () => { const e = await POST(`/api/s/${sid}/episodes`, { title: $("#new-ep").value || "New episode" }); location.hash = `#/s/${sid}/e/${e.id}/story`; };
  const addChar = async () => { const c = await POST(`/api/s/${sid}/characters`, { name: $("#new-char").value || "New character" }); location.hash = `#/s/${sid}/c/${c.id}`; };
  const addLoc = async () => { const l = await POST(`/api/s/${sid}/locations`, { name: $("#new-loc").value || "New location" }); location.hash = `#/s/${sid}/l/${l.id}`; };
  if (!isMovie) $("#add-ep").onclick = addEp;
  $("#add-char").onclick = addChar; $("#add-loc").onclick = addLoc;
  // Characters kept in the library (trained ones come with their own models) can join this project.
  GET("/api/character_library").then((lib) => {
    const box = $("#lib-add"); if (!box) return;
    const here = new Set(chars.map((c) => c.library?.id).filter(Boolean));
    const avail = lib.filter((e) => !here.has(e.id));
    if (!avail.length) { box.innerHTML = lib.length ? `<span class="muted">Every library character is in this project.</span>` : ""; return; }
    box.innerHTML = `<span class="muted">From the character library:</span> ` + avail.map((e) =>
      `<button data-libadd="${esc(e.id)}" title="${esc(e.appearance || "")}">${e.refs?.[0] ? `<img src="${media(e.refs[0])}" alt="" style="height:22px;width:22px;border-radius:50%;object-fit:cover;vertical-align:middle;margin-right:4px">` : ""}Add ${esc(e.name)}${e.library?.trained ? " · trained" : ""}</button>`).join(" ");
    box.onclick = async (ev) => {
      const b = ev.target.closest("[data-libadd]"); if (!b) return;
      const actor = avail.find((e) => e.id === b.dataset.libadd);
      const role = prompt(`Which role does ${actor?.name || "this actor"} play in this project? (their face and models stay; the name is the role's)`, actor?.name || "");
      if (role === null) return;
      b.disabled = true;
      try { const c = await POST(`/api/s/${sid}/characters/from_library`, { library_id: b.dataset.libadd, role }); delete App.sd[sid]; toast(`${actor?.name} cast as ${c.name}.`); location.hash = `#/s/${sid}/c/${c.id}`; }
      catch (err) { b.disabled = false; toast(String(err.message || err), true); }
    };
  }).catch(() => {});
  if (!isMovie) $("#shotparser-import").onclick = async () => {
    const file = $("#shotparser-video").files?.[0];
    if (!file) return toast("Choose a video first.", true);
    const button = $("#shotparser-import"), status = $("#shotparser-status");
    button.disabled = true;
    const apiRoot = `${location.protocol}//${location.hostname}:8765`;
    try {
      status.textContent = "Uploading video to local ShotParser…";
      const uploaded = await fetch(`${apiRoot}/api/analyze`, { method: "POST",
        headers: { "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(file.name) }, body: file });
      const created = await uploaded.json();
      if (!uploaded.ok) throw new Error(created.error || "ShotParser could not accept this video.");
      openJobs(true);
      pollJobs();
      let job;
      do {
        await new Promise(resolve => setTimeout(resolve, 2500));
        const response = await fetch(`${apiRoot}/api/jobs/${encodeURIComponent(created.id)}`);
        job = await response.json();
        if (!response.ok || job.status === "failed") throw new Error(job.error || "Local video analysis failed.");
        const percent = job.progress?.[1] ? Math.round(100 * job.progress[0] / job.progress[1]) : 0;
        status.textContent = job.status === "complete" ? "Creating episode and saving the source video…" : `Analyzing video locally… ${percent}%`;
      } while (job.status !== "complete");
      const result = await fetch(`${apiRoot}/api/jobs/${encodeURIComponent(created.id)}/analysis`);
      const analysis = await result.json();
      if (!result.ok) throw new Error(analysis.error || "Could not retrieve the completed analysis.");
      const imported = await POST(`/api/s/${sid}/shotparser_import`, { job_id: created.id, filename: file.name, analysis });
      status.textContent = `Created “${imported.title}” with ${imported.shots} shots, ${imported.characters} characters and ${imported.locations} locations. `;
      const openEpisode = document.createElement("a");
      openEpisode.href = `#/s/${encodeURIComponent(sid)}/e/${encodeURIComponent(imported.id)}/film`;
      openEpisode.textContent = "Open episode";
      status.append(openEpisode);
      toast("Episode created from the analyzed video.");
    } catch (error) {
      status.textContent = error instanceof Error ? error.message : "Could not import the analyzed video.";
      toast(status.textContent, true);
    } finally {
      button.disabled = false;
    }
  };
  if (!isMovie) onEnter("#new-ep", addEp);
  onEnter("#new-char", addChar); onEnter("#new-loc", addLoc);
  view.onclick = (ev) => {
    const b = ev.target.closest("[data-clone]");
    if (!b) return;
    ev.preventDefault();
    ev.stopPropagation();
    cloneEpisode(sid, b.dataset.clone, b.dataset.title);
  };
}

// ── helpers for key: value textareas ────────────────────────────────────
const kvToText = (o) => Object.entries(o || {}).map(([k, v]) => `${k}: ${v}`).join("\n");
function textToKv(t) {
  const o = {};
  for (const line of (t || "").split("\n")) {
    const i = line.indexOf(":");
    if (i < 0) { if (line.trim()) o[line.trim()] = ""; continue; }
    const k = line.slice(0, i).trim(); if (k) o[k] = line.slice(i + 1).trim();
  }
  return o;
}
function loraSelect(id, value) {
  const presets = Object.keys(App.status?.image_lora_presets || {});
  const opts = [""].concat([...new Set([...(App.loras || []), ...presets])]);
  if (value && !opts.includes(value)) opts.push(value);
  return `<select id="${id}">${opts.map((o) => `<option value="${esc(o)}" ${o === value ? "selected" : ""}>${o ? esc(o) : "- none -"}</option>`).join("")}</select>`;
}
const sourceSelect = (id, value, allowInherit = true) => {
  const opts = (allowInherit ? [""] : []).concat(imageModelChoices().map(c => c.value), ["auto", "upload"]);
  if (value && !opts.includes(value)) opts.push(value);
  return `<select id="${id}">${opts.map((o) => `<option value="${esc(o)}" ${o === (value || "") ? "selected" : ""}>${o ? esc(sourceLabel(o)) : "inherit"}</option>`).join("")}</select>`;
};

// ── character ───────────────────────────────────────────────────────────
// Lock toggle for an element's identity (see studio/elements.py); clicking re-renders the page.
function lockChip(kind, item) {
  return `<button class="small" data-element-lock="${kind}:${esc(item.id)}" data-locked="${item.locked ? 1 : 0}">${item.locked ? "🔒 Locked" : "🔓 Lock identity"}</button>`;
}
document.addEventListener("click", async (event) => {
  const b = event.target.closest?.("[data-element-lock]");
  if (!b) return;
  const [kind, id] = b.dataset.elementLock.split(":");
  const sid = (location.hash.match(/^#\/s\/([^/]+)/) || [])[1];
  try { await POST(`/api/s/${sid}/elements/lock`, { kind, id, locked: b.dataset.locked !== "1" }); }
  catch (error) { toast(String(error.message || error), true); return; }
  if (typeof route === "function") route(); else location.reload();
});

// The angle a reference shows (studio/elements.py REF_VIEWS); shots pick the angle that suits their framing.
const REF_VIEWS = [["photo", "Angle: not set"], ["front", "Front"], ["three_quarter", "Three-quarter"], ["profile", "Profile"], ["full_body", "Full body"]];
function refView(c, rel) {
  return (c.ref_views || {})[rel] || ((c.sheet || []).find((x) => x.file === rel) || {}).view || "photo";
}

async function viewLibrary(view) {
  crumbs([["Character library", null]]);
  const [lib, series] = await Promise.all([GET("/api/character_library"), GET("/api/series")]);
  const projects = (Array.isArray(series) ? series : series.series || []).map((s) => ({ id: s.id, name: s.name }));
  const card = (e) => {
    const trained = !!e.library?.trained;
    const models = [e.image_lora?.name && `image: ${esc(e.image_lora.name.split("/").pop())} (${esc(e.image_lora.model_family || "")}, “${esc(e.trigger || "")}”)`,
                    e.video_lora?.name && `video: ${esc(e.video_lora.name)} (“${esc(e.video_lora.trigger || "")}”)`].filter(Boolean);
    return `<article class="card lib-card" data-lib="${esc(e.id)}">
      <div class="row" style="align-items:flex-start;gap:12px">
        <div class="row" style="gap:4px;flex-wrap:wrap;max-width:260px">${(e.refs || []).slice(0, 4).map((r) => `<img src="${media(r)}" data-zoom="${media(r)}" alt="${esc(e.name)} reference" style="height:84px;border-radius:6px">`).join("")}</div>
        <div class="grow">
          <h3 style="margin:0">${esc(e.name)} <span class="chip ${trained ? "accent" : ""}">${trained ? "trained · read-only" : "your character"}</span> <span class="chip">v${e.library?.version || 1}</span></h3>
          ${(e.missing || []).length ? `<p class="chip warn">missing: ${esc(e.missing.join(", "))}</p>` : ""}
          ${trained ? `<p class="small">${esc(e.appearance || "")}</p>
            <p class="muted small">${models.join("<br>") || "no models"}</p>
            <p class="muted small">Outfits: ${esc(Object.entries(e.outfits || {}).map(([k, v]) => `${k}: ${v}`).join(" · ") || "none")}</p>`
          : `<label class="small">Name</label><input data-f="name" value="${esc(e.name)}">
            <label class="small">Appearance</label><textarea data-f="appearance" rows="2">${esc(e.appearance || "")}</textarea>
            <label class="small">Outfits — one per line, “name: description”</label><textarea data-f="outfits" rows="2">${esc(kvToText(e.outfits || {}))}</textarea>
            <label class="small">Acting notes</label><input data-f="acting_notes" value="${esc(e.acting_notes || "")}">
            <p class="muted small">${models.join("<br>")}</p>`}
          <p class="muted small">Used in: ${(e.projects || []).map((p) => esc(p.split("/")[0])).join(", ") || "no project yet"}</p>
          <div class="row small">
            <select data-libproject aria-label="Project to add ${esc(e.name)} to"><option value="">Add to project…</option>${projects.map((p) => `<option value="${esc(p.id)}">${esc(p.name)}</option>`).join("")}</select>
            ${(e.missing || []).includes("appearance") ? `<button data-libfill="${esc(e.id)}">Fill appearance from photo</button>` : ""}
            ${trained ? "" : `<button class="primary" data-libsave="${esc(e.id)}">Save</button><button class="danger" data-libdel="${esc(e.id)}">Delete</button>`}
          </div>
        </div>
      </div></article>`;
  };
  view.innerHTML = `<div class="page-head"><div><h1>Character library</h1>
      <p class="sub">Characters kept across projects. Trained characters bring their own image and video models; their identity is read-only and the Director keeps outfits and notes current. Save any project character here from its page.</p></div></div>
    ${lib.length ? lib.map(card).join("") : `<div class="empty"><b>No library characters yet</b>Open a character in a project and choose “Save to character library”.</div>`}`;
  view.onchange = async (ev) => {
    const sel = ev.target.closest("[data-libproject]"); if (!sel || !sel.value) return;
    const lid = sel.closest("[data-lib]").dataset.lib, actor = lib.find((e) => e.id === lid);
    const role = prompt(`Which role does ${actor?.name} play in that project?`, actor?.name || "");
    if (role === null) { sel.value = ""; return; }
    try { const c = await POST(`/api/s/${sel.value}/characters/from_library`, { library_id: lid, role }); delete App.sd[sel.value]; toast(`${actor?.name} cast as ${c.name}.`); location.hash = `#/s/${sel.value}/c/${c.id}`; }
    catch (err) { sel.value = ""; toast(String(err.message || err), true); }
  };
  view.onclick = async (ev) => {
    const b = ev.target.closest("[data-libsave],[data-libdel],[data-libfill]"); if (!b) return;
    const box = b.closest("[data-lib]"), lid = box.dataset.lib;
    try {
      if (b.dataset.libfill) { b.disabled = true; await POST(`/api/character_library/${lid}/fill`); toast("Appearance filled from the photo."); }
      else if (b.dataset.libdel) { if (!(await ask("Delete this library character? Projects keep their copies.", "Delete", true))) return; await api("DELETE", `/api/character_library/${lid}`); toast("Deleted."); }
      else {
        const v = (f) => box.querySelector(`[data-f="${f}"]`).value;
        await PUT(`/api/character_library/${lid}`, { name: v("name"), appearance: v("appearance"), outfits: textToKv(v("outfits")), acting_notes: v("acting_notes") });
        toast("Saved; projects using it are updated.");
      }
      route();
    } catch (err) { b.disabled = false; toast(String(err.message || err), true); }
  };
}

async function viewCharacter(view, sid, cid) {
  const d = await getSeries(sid);
  const c = d.bible.characters[cid];
  if (!c) { view.innerHTML = "Character not found"; return; }
  crumbs([[d.series.name, `#/s/${sid}`], [c.name, null]]);
  view.innerHTML = `
    <div class="page-head">${charThumb(c) ? `<img class="thumb square" src="${charThumb(c)}" data-zoom="${charThumb(c)}" style="width:72px;height:72px;border-radius:50%">` : ""}
      <div><h1>${esc(c.name)}</h1><div class="row sub"><span class="chip">v${c.version}</span><span class="chip ${c.image_lora?.name ? "accent" : ""}">${c.image_lora?.name ? "LoRA set" : "no LoRA"}</span><span class="chip">${(c.refs || []).length} reference photos</span>${lockChip("character", c)}</div></div></div>
    ${c.library?.trained ? `<div class="notice">Played by <b>${esc(c.library.actor || c.library.id)}</b> from the <a href="#/library">character library</a>. The face (photos, trigger words, models, appearance) comes from the actor's training and is locked; this role's name, outfits, acting notes and voice are yours to edit.</div>`
      : c.locked ? `<div class="notice">Locked: its photos, appearance and outfits are this character's approved identity. Unlock to change them.</div>` : ""}
    ${c.library ? "" : `<div class="row small" style="margin:6px 0"><button id="to-library" title="Keep this character for other projects">Save to character library</button></div>`}
    ${c.draft ? `<div class="notice">Drafted from the story - review the description, pick a LoRA, then save.</div>` : ""}
    <div class="card form-grid">
      <h3 class="form-sec full">Identity</h3>
      <div><label>Name</label><input id="f-name" value="${esc(c.name)}"></div>
      <div><label>Trigger token (auto-filled for registered LoRAs)</label><input id="f-trigger" value="${esc(c.trigger)}" ${App.status?.image_lora_presets?.[c.image_lora?.name] ? "readonly" : ""}></div>
      <div class="full"><label>Locked appearance (50-80 words, copied verbatim into every prompt)</label><textarea id="f-app">${esc(c.appearance)}</textarea></div>
      <h3 class="form-sec full">Wardrobe &amp; acting</h3>
      <div class="full"><label>Outfits - one per line, "name: description"</label><textarea id="f-outfits">${esc(kvToText(c.outfits))}</textarea></div>
      <div><label>Default outfit</label><input id="f-defout" value="${esc(c.default_outfit)}"></div>
      <div><label>Never change (comma separated)</label><input id="f-never" value="${esc((c.never_change || []).join(", "))}"></div>
      <div class="full"><label>Acting notes</label><textarea id="f-acting" style="min-height:44px">${esc(c.acting_notes)}</textarea></div>
      <h3 class="form-sec full">Models</h3>
      <div><label>Image LoRA</label>${loraSelect("f-ilora", c.image_lora?.name)}</div>
      <div><label>Image LoRA strength</label><input id="f-ilora-s" type="number" step="0.05" value="${c.image_lora?.strength ?? 0.9}"></div>
      <div><label>Image LoRA base (must match training)</label><select id="f-ilora-family">
        <option value="flux1" ${(c.image_lora?.model_family || "flux1") === "flux1" ? "selected" : ""}>FLUX.1</option>
        <option value="flux2_klein" ${c.image_lora?.model_family === "flux2_klein" ? "selected" : ""}>FLUX.2 Klein Base 4B</option>
        <option value="zimage" ${c.image_lora?.model_family === "zimage" ? "selected" : ""}>Z-Image (runs on Z-Image Turbo)</option>
      </select></div>
      <div><label>Video LoRA (Wan 2.2, optional)</label>${loraSelect("f-vlora", c.video_lora?.name)}</div>
      <div><label>Video LoRA strength</label><input id="f-vlora-s" type="number" step="0.05" value="${c.video_lora?.strength ?? 0.8}"></div>
      <div><label>First-frame source</label>${sourceSelect("f-src", c.frame_source)}</div>
      <h3 class="form-sec full">Voice</h3>
      <div><label>Speaking rate (words per minute)</label><input id="f-wpm" type="number" value="${c.voice?.wpm ?? 140}"></div>
      <div class="full"><label>Voice description (how the character sounds, e.g. "a cheerful four-year-old boy, high-pitched child voice"; also goes into the video prompt)</label><input id="f-voice" value="${esc(c.voice?.description)}"></div>
      <div class="full row save-bar"><button class="primary" id="save">Save character</button><span class="grow"></span><button class="danger" id="del">Delete character…</button></div>
    </div>
    <h2>VoiceStudio reference <span class="muted small">(local voice used when generating dialogue with VoiceStudio)</span></h2>
    <div class="card row">${c.voice?.file ? `<audio controls src="${media(c.voice.file)}"></audio><span class="chip">${c.voice.profile ? `VoiceStudio: ${esc(c.voice.profile.name)}` : c.voice.designed ? "designed" : "recorded"}</span>` : `<span class="muted">none yet</span>`}
      <input type="file" id="voice-file" accept="audio/*"><button id="voice-up">Upload a recording (5-20 s)</button>
      <button id="voice-design" title="Uses the voice description above">Design voice from description</button></div>
    <div class="card row" style="margin-top:8px"><label for="voice-profile" class="small">VoiceStudio voice library</label>
      <select id="voice-profile" aria-label="VoiceStudio voice"><option value="">Loading voices…</option></select>
      <button id="voice-profile-use">Use this voice</button>
      <span class="muted small">Clone or design voices in VoiceStudio; they appear here.</span></div>
    <div class="card form-grid" style="margin-top:8px"><h3 class="form-sec full">ElevenLabs voice</h3>
      <p class="muted small full" style="margin:0">Select a voice from your ElevenLabs account. Speech generation is billed by ElevenLabs.</p>
      <div class="full row"><input id="elevenlabs-search" type="search" placeholder="Search your ElevenLabs voices" aria-label="Search ElevenLabs voices">
        <button id="elevenlabs-search-go" type="button">Search</button><select id="elevenlabs-voice" class="grow" aria-label="ElevenLabs voice"><option value="">Loading ElevenLabs voices…</option></select>
        <button id="elevenlabs-preview" type="button">Preview</button><button id="elevenlabs-assign" type="button">Assign voice</button>
        ${c.voice?.elevenlabs_voice_id ? `<button id="elevenlabs-clear" type="button" class="link danger">Clear</button>` : ""}</div>
      ${c.voice?.elevenlabs_voice_name ? `<span class="chip good full">Assigned: ${esc(c.voice.elevenlabs_voice_name)}</span>` : `<span class="muted small full">No ElevenLabs voice assigned.</span>`}
      <audio id="elevenlabs-preview-audio" controls class="full hidden"></audio><span id="elevenlabs-voice-status" class="muted small full" role="status"></span></div>
    <section id="refs-sec"><h2>References <span class="muted small">(approved identity images)</span></h2>
    <p class="muted small" style="margin:.2em 0 .5em">Faces stay consistent when the models get this person from several angles: a front photo plus a three-quarter and a profile view. Upload real photos, or render the sheet below from your photo and use its best views. The angle tells shots which reference fits their framing.</p>
    <div class="cards">${(c.refs || []).map((r) => `<div class="card"><img class="thumb square" src="${media(r)}" data-zoom="${media(r)}">
      <div class="row small" style="margin-top:4px"><select class="small grow" data-ref-view="${esc(r)}" aria-label="Angle of this reference">${REF_VIEWS.map(([v, l]) => `<option value="${v}" ${refView(c, r) === v ? "selected" : ""}>${l}</option>`).join("")}</select>
      <button class="link danger" data-unref="${esc(r)}">remove</button></div></div>`).join("") || `<p class="muted">None yet. Upload photos of this person, or render a character sheet below and use its best views.</p>`}</div>
    ${(c.refs || []).length === 1 ? `<div class="notice small">Only one reference: faces turned away from the camera will not match. Render the sheet from this photo and use its three-quarter and profile views, or upload more photos.</div>` : ""}
    <div class="row" style="margin-top:8px"><input type="file" id="ref-file" accept="image/*" multiple><select id="ref-view" aria-label="Angle of the photos to upload">${REF_VIEWS.map(([v, l]) => `<option value="${v}">${l}</option>`).join("")}</select><button id="ref-up">Upload references</button><button id="ref-fill">Fill fields from picture</button><span class="muted small">Several files at once; choose their angle first.</span></div></section>
    <section id="sheet-sec"><h2>Character sheet</h2>
    <div class="row"><label>Image model <select id="sheet-model" data-ui-only>${modelOptions(imageModelChoices(), "qwen_2511")}</select></label><button class="primary" id="sheet-generate">Generate sheet</button>
      <span class="muted small">Front, three-quarter, full body, profile. Save first if you changed the description.</span></div>
    <div class="cards" style="margin-top:12px">${(c.sheet || []).slice().reverse().map((s) => `<div class="card"><img class="thumb square" src="${media(s.file)}" data-zoom="${media(s.file)}" data-sheet="${esc(s.file)}">
      <div class="row small muted" style="margin-top:6px"><span class="grow">${esc(s.view)} · ${sourceLabel(s.source)}${s.likeness != null ? ` · <span title="Face match with the photo (detector). Below 0.3 may not read as this person; 0.8+ looks copied.">likeness ${s.likeness}</span>` : ""}</span>
      ${(c.refs || []).includes(s.file) ? `<span class="chip good">reference</span>` : `<button data-ref="${esc(s.file)}">Use as reference</button>`}</div></div>`).join("")}</div></section>`;
  const collect = () => ({
    name: $("#f-name").value, trigger: $("#f-trigger").value.trim(), appearance: $("#f-app").value.trim(),
    outfits: textToKv($("#f-outfits").value), default_outfit: $("#f-defout").value.trim() || "default",
    never_change: $("#f-never").value.split(",").map((x) => x.trim()).filter(Boolean),
    acting_notes: $("#f-acting").value,
    image_lora: { name: $("#f-ilora").value, strength: parseFloat($("#f-ilora-s").value) || 0.9,
      model_family: $("#f-ilora-family").value || "flux1" },
    video_lora: { name: $("#f-vlora").value, strength: parseFloat($("#f-vlora-s").value) || 0.8 },
    frame_source: $("#f-src").value,
    voice: { ...(c.voice || {}), wpm: parseInt($("#f-wpm").value) || 140, description: $("#f-voice").value },
  });
  const imageLoraPresets = App.status?.image_lora_presets || {};
  let activeImageLoraPreset = imageLoraPresets[c.image_lora?.name];
  $("#f-ilora").addEventListener("change", () => {
    const preset = imageLoraPresets[$("#f-ilora").value];
    if (preset) {
      $("#f-trigger").value = preset.trigger;
      $("#f-trigger").readOnly = true;
      $("#f-ilora-family").value = preset.model_family;
    } else {
      if (activeImageLoraPreset && $("#f-trigger").value.trim() === activeImageLoraPreset.trigger) {
        $("#f-trigger").value = "";
      }
      $("#f-trigger").readOnly = false;
      $("#f-ilora-family").value = "flux1";
    }
    activeImageLoraPreset = preset;
  });
  $("#save").onclick = async () => { await PUT(`/api/s/${sid}/characters/${cid}`, collect()); toast("Saved. Shots using this character are now marked stale."); route(); };
  if (c.library?.trained) {
    // Read-only identity: only the voice settings stay editable (they are per project); the rest is the library's.
    $$(".card.form-grid input, .card.form-grid textarea, .card.form-grid select", view)
      .forEach((el) => { if (!["f-name", "f-outfits", "f-defout", "f-never", "f-acting", "f-wpm", "f-voice"].includes(el.id)) el.disabled = true; });
    $("#save").textContent = "Save role";
    $("#save").onclick = async () => {
      const all = collect();
      const role = Object.fromEntries(["name", "outfits", "default_outfit", "never_change", "acting_notes", "voice"].filter((k) => k in all).map((k) => [k, all[k]]));
      try { await PUT(`/api/s/${sid}/characters/${cid}`, role); delete App.sd[sid]; toast("Role saved."); route(); }
      catch (err) { toast(String(err.message || err), true); }
    };
  }
  const toLib = $("#to-library");
  if (toLib) toLib.onclick = async () => {
    try { const e = await POST("/api/character_library", { from: { sid, cid } }); delete App.sd[sid]; toast(`${e.name} saved to the character library.`); route(); }
    catch (err) { toast(String(err.message || err), true); }
  };
  $("#del").onclick = async () => { if (await ask(`Delete ${c.name}? Files are kept in a .deleted folder.`, "Delete", true)) { await api("DELETE", `/api/s/${sid}/characters/${cid}`); location.hash = `#/s/${sid}`; } };
  $("#sheet-generate").onclick = () => {
    const body = { source: $("#sheet-model").value }, url = `/api/s/${sid}/characters/${cid}/sheet`;
    startImageJobWithApproval(`${url}/quote`, url, body);
  };
  const upload = async (kind, input, view = "") => {
    const files = [...($(input).files || [])]; if (!files.length) return toast("Choose a file first", true);
    for (const f of kind === "ref" ? files : files.slice(0, 1)) {
      const fd = new FormData(); fd.append("kind", kind); fd.append("file", f);
      if (view) fd.append("view", view);
      try { await FORM(`/api/s/${sid}/characters/${cid}/upload`, fd); }
      catch (error) { toast(`${f.name}: ${error.message || error}`, true); }
    }
    route();
  };
  $("#voice-up").onclick = () => upload("voice", "#voice-file");
  GET("/api/voices/profiles").then((list) => {
    const sel = $("#voice-profile"); if (!sel) return;
    sel.innerHTML = list.length ? list.map((p) => `<option value="${esc(p.id)}" ${c.voice?.profile?.id === p.id ? "selected" : ""}>${esc(p.name)}${p.own_voice ? " (own voice)" : ""}${p.kind === "design" ? " (designed)" : ""}${p.demo ? " (demo)" : ""}</option>`).join("")
      : `<option value="">No voices in VoiceStudio yet</option>`;
  }).catch(() => { const sel = $("#voice-profile"); if (sel) sel.innerHTML = `<option value="">VoiceStudio offline</option>`; });
  let elevenVoices = [];
  const loadElevenVoices = async (search = "") => {
    const sel = $("#elevenlabs-voice"); if (sel) sel.innerHTML = `<option value="">Loading voices…</option>`;
    try {
    const data = await GET(`/api/elevenlabs/voices${search ? `?search=${encodeURIComponent(search)}` : ""}`);
    elevenVoices = data.voices || [];
    if (!sel) return;
    sel.innerHTML = elevenVoices.length
      ? `<option value="">Choose an ElevenLabs voice…</option>` + elevenVoices.map((v) =>
        `<option value="${esc(v.voice_id)}" data-preview="${esc(v.preview_url || "")}" ${v.voice_id === c.voice?.elevenlabs_voice_id ? "selected" : ""}>${esc(v.name)}${v.category ? ` · ${esc(v.category)}` : ""}</option>`).join("")
      : `<option value="">No voices returned by ElevenLabs</option>`;
    } catch (error) { if (sel) sel.innerHTML = `<option value="">${esc(error.message || "Connect ElevenLabs on AI models")}</option>`; }
  };
  loadElevenVoices();
  $("#elevenlabs-search-go").onclick = () => loadElevenVoices($("#elevenlabs-search").value.trim());
  $("#elevenlabs-preview").onclick = () => {
    const option = $("#elevenlabs-voice").selectedOptions[0], audio = $("#elevenlabs-preview-audio");
    if (!option?.dataset.preview) return toast("Choose a voice with a preview first.", true);
    audio.src = option.dataset.preview; audio.classList.remove("hidden"); audio.play().catch(() => {});
  };
  $("#elevenlabs-assign").onclick = async () => {
    const voice_id = $("#elevenlabs-voice").value;
    if (!voice_id) return toast("Choose an ElevenLabs voice first.", true);
    const button = $("#elevenlabs-assign"), status = $("#elevenlabs-voice-status");
    button.disabled = true; status.textContent = "Saving voice assignment…";
    try { await PUT(`/api/s/${sid}/characters/${cid}/elevenlabs-voice`, { voice_id }); toast("ElevenLabs voice assigned."); route(); }
    catch (error) { status.textContent = String(error.message || error); button.disabled = false; }
  };
  if ($("#elevenlabs-clear")) $("#elevenlabs-clear").onclick = async () => {
    await api("DELETE", `/api/s/${sid}/characters/${cid}/elevenlabs-voice`); toast("ElevenLabs voice cleared."); route();
  };
  $("#voice-profile-use").onclick = async () => {
    const profile_id = $("#voice-profile").value;
    if (!profile_id) return toast("Choose a VoiceStudio voice first.", true);
    await POST(`/api/s/${sid}/characters/${cid}/voice/profile`, { profile_id });
    toast("Voice assigned. Re-voice the dialogue to hear it in the film."); route();
  };
  $("#voice-design").onclick = async () => {
    const description = $("#f-voice").value.trim();
    if (!description) return toast("Write a voice description first.", true);
    await PUT(`/api/s/${sid}/characters/${cid}`, collect()); App.dirty = false;
    startJob(`/api/s/${sid}/characters/${cid}/voice`, { description });
  };
  $("#ref-up").onclick = () => upload("ref", "#ref-file", $("#ref-view").value);
  view.querySelectorAll("[data-ref-view]").forEach((s) => s.onchange = async () => {
    try { await POST(`/api/s/${sid}/characters/${cid}/refs`, { view: { file: s.dataset.refView, view: s.value } }); toast("Angle saved."); }
    catch (error) { toast(String(error.message || error), true); }
  });
  $("#ref-fill").onclick = async () => {
    try {
      // Only what the picture shows: appearance and the outfit worn in it. The name and trigger are the user's
      // (a vision model names people by their looks, e.g. "Blonde Topknot"), and other outfits are kept.
      const fields = await POST(`/api/s/${sid}/characters/${cid}/describe-reference`, {});
      $("#f-app").value = fields.appearance || $("#f-app").value;
      if (fields.outfit) {
        const outfits = textToKv($("#f-outfits").value), key = $("#f-defout").value || "default";
        outfits[key] = fields.outfit; $("#f-outfits").value = kvToText(outfits);
      }
      toast("Appearance and current outfit filled from the reference. Review and save when ready.");
    } catch (err) { toast(err.message, true); }
  };
  view.onclick = async (e) => {
    const t = e.target;
    if (bulkPick(t)) return;
    if (t.dataset.zoom) zoom(t.dataset.zoom);
    if (t.dataset.ref) { await POST(`/api/s/${sid}/characters/${cid}/refs`, { add: t.dataset.ref }); route(); }
    if (t.dataset.unref) { await POST(`/api/s/${sid}/characters/${cid}/refs`, { remove: t.dataset.unref }); route(); }
  };
  bulkSelect($("#refs-sec"), "[data-unref]", async targets => {
    for (const t of targets) await POST(`/api/s/${sid}/characters/${cid}/refs`, { remove: t.dataset.unref });
  }, route, "references", $("#refs-sec > h2"));
  bulkSelect($("#sheet-sec"), "[data-sheet]", (targets) => removeGenerated(sid,
    `/api/s/${sid}/characters/${cid}/sheet/remove`, targets.map((t) => t.dataset.sheet), "in use as references"),
  route, "sheet images", $("#sheet-sec > h2"));
  App.refreshers.push(route);
}

// ── location ────────────────────────────────────────────────────────────
async function viewLocation(view, sid, lid) {
  const d = await getSeries(sid);
  const l = d.bible.locations[lid];
  if (!l) { view.innerHTML = "Location not found"; return; }
  crumbs([[d.series.name, `#/s/${sid}`], [l.name, null]]);
  const variants = Object.keys(l.variants || { day: "" });
  view.innerHTML = `
    <div class="page-head"><div><h1>${esc(l.name)}</h1><div class="row sub"><span class="chip">v${l.version}</span><span class="chip">${Object.keys(l.plates || {}).length} approved plates</span>${lockChip("location", l)}</div></div></div>
    ${l.locked ? `<div class="notice">Locked: its description and approved plates are fixed. Unlock to change them.</div>` : ""}
    <div class="card form-grid">
      <div><label>Name</label><input id="f-name" value="${esc(l.name)}"></div>
      <div><label>Colour palette</label><input id="f-pal" value="${esc(l.palette)}"></div>
      <div class="full"><label class="row"><span class="grow">Description (layout, materials, key objects)</span>
        <button class="small" id="p-fill" title="The local vision model looks at the approved plate for the time of day chosen under Establishing plates and writes the description, palette and that time's lighting. Review, then save.">✨ Describe from approved plate</button></label>
        <textarea id="f-desc">${esc(l.description)}</textarea></div>
      <div class="full"><label>Time-of-day variants - one per line, "name: lighting description"</label><textarea id="f-var">${esc(kvToText(l.variants))}</textarea></div>
      <div class="full"><label>Ambient sound</label><input id="f-amb" value="${esc(l.ambience)}"></div>
      <div class="full row save-bar"><button class="primary" id="save">Save location</button><span class="grow"></span><button class="danger" id="del">Delete location…</button></div>
    </div>
    <h2>Establishing plates</h2>
    <div class="row"><select id="p-var">${variants.map((v) => `<option>${esc(v)}</option>`).join("")}</select>
      <label>Image model <select id="plate-model" data-ui-only>${modelOptions(imageModelChoices(), "zimage")}</select></label><button class="primary" id="plate-generate">Generate set pictures</button>
      <input type="file" id="p-file" accept="image/*"><button id="p-up">Upload</button></div>
    <h3>Approved</h3>
    <div class="cards">${Object.entries(l.plates || {}).map(([v, f]) => `<div class="card"><img class="thumb" src="${media(f)}" data-zoom="${media(f)}"><div class="small muted">${esc(v)}</div></div>`).join("") || `<p class="muted">none</p>`}</div>
    <section id="cand-sec"><h3>Candidates</h3>
    <div class="cards">${(l.candidates || []).slice().reverse().map((c) => `<div class="card"><img class="thumb" src="${media(c.file)}" data-zoom="${media(c.file)}" data-cand="${esc(c.file)}">
      <div class="row small muted" style="margin-top:6px"><span class="grow">${esc(c.variant)} · ${sourceLabel(c.source)}</span><button data-approve="${esc(c.file)}" data-var="${esc(c.variant)}" ${c.issues?.length ? 'data-issues="1"' : ""}>Approve</button></div>
      ${c.issues?.length ? `<div class="small" style="color:var(--bad,#b91c1c)">⚠ ${c.issues.map(esc).join("; ")}: a plate must be an empty place, or these people are copied into every shot.</div>` : ""}</div>`).join("")}</div></section>`;
  $("#save").onclick = async () => {
    await PUT(`/api/s/${sid}/locations/${lid}`, { name: $("#f-name").value, palette: $("#f-pal").value, description: $("#f-desc").value.trim(), variants: textToKv($("#f-var").value), ambience: $("#f-amb").value });
    toast("Saved."); route();
  };
  $("#del").onclick = async () => { if (await ask(`Delete ${l.name}?`, "Delete", true)) { await api("DELETE", `/api/s/${sid}/locations/${lid}`); location.hash = `#/s/${sid}`; } };
  $("#plate-generate").onclick = () => {
    const body = { variant: $("#p-var").value, source: $("#plate-model").value }, url = `/api/s/${sid}/locations/${lid}/plates`;
    startImageJobWithApproval(`${url}/quote`, url, body);
  };
  $("#p-up").onclick = async () => {
    const f = $("#p-file").files[0]; if (!f) return toast("Choose a file first", true);
    const fd = new FormData(); fd.append("variant", $("#p-var").value); fd.append("file", f);
    await FORM(`/api/s/${sid}/locations/${lid}/upload`, fd); route();
  };
  $("#p-fill").onclick = async (event) => {
    const button = event.currentTarget;
    button.disabled = true; button.textContent = "Describing…";
    try {
      const fields = await POST(`/api/s/${sid}/locations/${lid}/describe-reference`, { variant: $("#p-var").value });
      $("#f-desc").value = fields.description || $("#f-desc").value;
      $("#f-pal").value = fields.palette || $("#f-pal").value;
      if (fields.lighting) { const vars = textToKv($("#f-var").value); vars[fields.variant] = fields.lighting; $("#f-var").value = kvToText(vars); }
      toast(`Description, palette and ${fields.variant} lighting written from ${fields.picture.split("/").pop()}. Review, then Save location.`);
    } catch (err) { toast(err.message, true); }
    button.disabled = false; button.textContent = "✨ Describe from approved plate";
  };
  view.onclick = async (e) => {
    const t = e.target;
    if (bulkPick(t)) return;
    if (t.dataset.zoom) zoom(t.dataset.zoom);
    if (t.dataset.approve) {
      if (t.dataset.issues && !(await ask("The detector found people in this plate. Every shot set here would copy them. Approve it anyway?", "Approve anyway", true))) return;
      try { await POST(`/api/s/${sid}/locations/${lid}/approve`, { file: t.dataset.approve, variant: t.dataset.var }); }
      catch (error) { toast(String(error.message || error), true); return; }
      route();
    }
  };
  bulkSelect($("#cand-sec"), "[data-cand]", (targets) => removeGenerated(sid,
    `/api/s/${sid}/locations/${lid}/candidates/remove`, targets.map((t) => t.dataset.cand), "approved plates"),
  route, "candidates", $("#cand-sec > h3"));
  App.refreshers.push(route);
}

// ── style & props ───────────────────────────────────────────────────────
// Picture models for the Film tab (studio/beatfilm.py FILM_IMAGE_CHOICES).
const FILM_IMAGE_CHOICES = [
  ["agnes:agnes-image-2.5-flash", "Agnes Image 2.5 Flash · cloud, free on the trial"],
  ["agnes:agnes-image-2.1-flash", "Agnes Image 2.1 Flash · cloud, free on the trial"],
  ["agnes:agnes-image-2.0-flash", "Agnes Image 2.0 Flash · cloud, free on the trial"],
  ["local", "This PC · Z-Image for sets, Qwen Image Edit 2511 for beats"]];
async function viewStyle(view, sid) {
  const [d] = await Promise.all([getSeries(sid), loadVideoModels()]);
  const st = d.bible.style;
  crumbs([[d.series.name, `#/s/${sid}`], ["Style", null]]);
  view.innerHTML = `
    <h1>Style &amp; props <span class="muted small">v${st.version}</span></h1>
    <div class="card form-grid">
      <div class="full"><label>Look (start of every prompt)</label><textarea id="f-look">${esc(st.look)}</textarea></div>
      <div class="full"><label>Colour grade (end of every image prompt)</label><input id="f-grade" value="${esc(st.grade)}"></div>
      <div class="full"><label>Negative prompt (images)</label><input id="f-neg" value="${esc(st.negative)}"></div>
      <div><label>Default first-frame source</label>${sourceSelect("f-src", st.default_frame_source, false)}</div>
      <div><label>Default shot video model <select id="f-eng">${modelOptions(videoModelChoices().filter(item => item.value !== "vivix"), st.default_engine + (st.default_video_model ? ":" + st.default_video_model : ""))}</select></label></div>
      <div class="full"><label for="f-film-img">Film image model</label><select id="f-film-img">${modelOptions([...FILM_IMAGE_CHOICES.map(([value,label]) => ({value,label})), ...imageModelChoices()], st.film_images || FILM_IMAGE_CHOICES[0][0])}</select></div>
      <div class="full"><label for="f-film-vid">Film video model</label><select id="f-film-vid">${modelOptions(videoModelChoices(), st.film_video || "ltx")}</select></div>
      <div class="full"><label for="f-film-3d-device">3D background rendering</label><select id="f-film-3d-device"><option value="gpu" ${st.film_3d_device !== 'cpu' ? 'selected' : ''}>GPU · faster</option><option value="cpu" ${st.film_3d_device === 'cpu' ? 'selected' : ''}>CPU · works while GPU is busy</option></select><p class="muted small">CPU renders room backgrounds. Characters and video still use the GPU.</p></div>
      <div class="full"><label for="f-film-3d-size">3D room detail</label><select id="f-film-3d-size"><option value="standard" ${st.film_3d_resolution !== "detail" ? "selected" : ""}>Standard · faster rendering</option><option value="detail" ${st.film_3d_resolution === "detail" ? "selected" : ""}>Detailed · clearer faces in wide shots, slower rendering</option></select></div>
      <div class="full"><label>Music policy (notes)</label><input id="f-music" value="${esc(st.music_policy)}"></div>
      <div class="full"><label>Props - one per line, "id: description"</label><textarea id="f-props">${esc((d.bible.props || []).map((p) => `${p.id}: ${p.description}`).join("\n"))}</textarea></div>
      <div class="full row save-bar"><button class="primary" id="save">Save style</button></div>
    </div>
    <p class="muted small">Shots without any LoRA character use Z-Image automatically when the default is Flux + LoRA.</p>`;
  $("#save").onclick = async () => {
    const video = splitVideoModel($("#f-eng").value);
    try {
      await PUT(`/api/s/${sid}/style`, { look: $("#f-look").value, grade: $("#f-grade").value, negative: $("#f-neg").value, default_frame_source: $("#f-src").value, default_engine: video.engine, default_video_model: video.model, music_policy: $("#f-music").value, film_images: $("#f-film-img").value, film_video: $("#f-film-vid").value, film_3d_resolution: $("#f-film-3d-size").value, film_3d_device: $("#f-film-3d-device").value });
      await PUT(`/api/s/${sid}/props`, Object.entries(textToKv($("#f-props").value)).map(([id, description]) => ({ id, description })));
      toast("Saved."); route();
    } catch (error) {
      toast(String(error.message || error), true);
    }
  };
}

// ── settings ────────────────────────────────────────────────────────────
// Common options as a form; everything else stays editable as JSON under "Advanced".
const SETTING_FIELDS = [
  ["Connections", "Where Studio finds its helpers.", [
    ["comfy_host", "ComfyUI address", "text", "127.0.0.1:8188"],
    ["ollama_host", "Ollama address", "text", "http://localhost:11434"],
    ["ffmpeg", "ffmpeg path", "text", "Leave blank to auto-detect"],
    ["ffprobe", "ffprobe path", "text", "Leave blank to auto-detect"]]],
  ["Ollama models (this PC)", "Local models used when Ollama is chosen. Choose ChatGPT, Gemini and other cloud models, API keys and the defaults on the AI models page.", [
    ["planner_model", "Ollama planner model", "model"],
    ["vision_model", "Ollama vision model", "model"],
    ["vision_check", "Check frames with the vision model after rendering", "bool"]]],
  ["Rendering", "How many candidates to make, and at what size.", [
    ["candidates_per_shot", "First-frame candidates per render", "int", "", 1, 12],
    ["takes_per_shot", "Takes per shot", "int", "", 1, 8],
    ["image.width", "Image width (px)", "int", "", 64, 4096],
    ["image.height", "Image height (px)", "int", "", 64, 4096],
    ["video.width", "Video width (px)", "int", "", 64, 4096],
    ["video.height", "Video height (px)", "int", "", 64, 4096],
    ["video.fps", "Video frame rate", "int", "", 1, 120],
    ["loudness_lufs", "Target loudness (LUFS)", "num", "", -40, 0]]],
  ["Lip-sync", "LatentSync 1.6. Higher guidance articulates the mouth more clearly; more steps are slower for little gain.", [
    ["lipsync.steps", "Steps", "int", "", 1, 100],
    ["lipsync.guidance", "Guidance (1 to 3)", "num", "", 1, 3]]],
];
const getPath = (o, p) => p.split(".").reduce((x, k) => (x == null ? undefined : x[k]), o);
function setPath(o, p, v) {
  const ks = p.split("."), last = ks.pop();
  const parent = ks.reduce((x, k) => (x[k] && typeof x[k] === "object" ? x[k] : (x[k] = {})), o);
  parent[last] = v;
}
async function viewSettings(view) {
  crumbs([["Settings", null]]);
  const d = await GET("/api/settings");
  const models = (App.status && App.status.ollama_models) || [];
  const field = ([path, label, type, hint, min, max]) => {
    const id = "set-" + path.replace(/\./g, "-"), v = getPath(d.effective, path);
    if (type === "select") return `<div><label for="${id}">${esc(label)}</label><select id="${id}">${hint.map(([o, t]) => `<option value="${esc(o)}" ${o === (v ?? "") ? "selected" : ""}>${esc(t)}</option>`).join("")}</select></div>`;
    if (type === "bool") return `<label class="row check full"><input type="checkbox" id="${id}" ${v ? "checked" : ""}> ${esc(label)}</label>`;
    const attrs = type === "model" ? `list="set-models" autocomplete="off"` : type === "text" ? "" : `type="number" ${type === "int" ? 'step="1"' : 'step="any"'} min="${min}" max="${max}"`;
    return `<div><label for="${id}">${esc(label)}</label><input id="${id}" ${attrs} value="${esc(v ?? "")}" placeholder="${esc(hint || "")}"></div>`;
  };
  view.innerHTML = `
    <div class="page-head"><div><h1>Settings</h1><p class="sub">Saved to <code>studio_data/settings.json</code>. Changes apply to the next job.</p></div></div>
    <datalist id="set-models">${models.map((m) => `<option value="${esc(m)}">`).join("")}</datalist>
    ${SETTING_FIELDS.map(([title, sub, fields]) => `<div class="card form-grid"><h3 class="form-sec full">${esc(title)}</h3><p class="muted small full" style="margin:-4px 0 0">${esc(sub)}</p>${fields.map(field).join("")}</div>`).join("")}
    <details class="card adv"><summary>Advanced: all overrides as JSON</summary>
      <p class="muted small">Model file names, workflow options and anything not shown above. Model names must match ComfyUI's lists exactly. Fields above win over the same keys here only if you changed them.</p>
      <div class="form-grid"><div><label for="user">Your overrides</label><textarea id="user" class="mono" spellcheck="false" style="min-height:360px">${esc(JSON.stringify(d.user, null, 2))}</textarea></div>
      <div><label>Effective settings (read only)</label><pre class="prompt" style="max-height:392px;overflow:auto">${esc(JSON.stringify(d.effective, null, 2))}</pre></div></div></details>
    <div class="row save-bar page-save"><button class="primary" id="save">Save settings</button><span class="muted small" id="save-note"></span></div>`;
  $("#save").onclick = async () => {
    let obj; try { obj = JSON.parse($("#user").value || "{}"); } catch (e) { return toast("Advanced JSON is invalid: " + e.message, true); }
    const bad = [];
    for (const [, , fields] of SETTING_FIELDS) for (const [path, label, type, hint, min, max] of fields) {
      const el = $("#set-" + path.replace(/\./g, "-")); let v;
      if (type === "bool") v = el.checked;
      else if (type === "int" || type === "num") {
        v = el.value.trim() === "" ? NaN : Number(el.value);
        if (!Number.isFinite(v) || (type === "int" && !Number.isInteger(v)) || v < min || v > max) { bad.push(`${label}: enter ${type === "int" ? "a whole number" : "a number"} from ${min} to ${max}`); el.setAttribute("aria-invalid", "true"); continue; }
      } else v = el.value.trim();
      el.removeAttribute("aria-invalid");
      if (v !== getPath(d.effective, path) && !(v === "" && getPath(d.effective, path) == null)) setPath(obj, path, v);
    }
    if (bad.length) { const invalid = view.querySelector('[aria-invalid="true"]'); invalid?.scrollIntoView({block:"center"}); invalid?.focus({preventScroll:true}); return toast(bad.join("\n"), true); }
    await PUT("/api/settings", obj); App.dirty = false; toast("Settings saved."); refreshStatus(); route();
  };
}

// ── AI models page: connections (keys, models) and default choices ─────────
async function viewAI(view) {
  crumbs([["AI models", null]]);
  const ai = await loadAI();
  if (!ai) { view.innerHTML = `<p class="muted">Could not load the AI settings.</p>`; return; }
  let planStatus = ai.chatgpt_plan || {};
  try { planStatus = await GET("/api/chatgpt/status"); } catch { /* plan controls are host-local */ }
  let elevenStatus = await GET("/api/elevenlabs/status").catch(() => ({ ready: false, source: "" }));
  let conns = ai.connections.map((c) => ({ ...c }));
  const keys = {};                 // typed, not yet saved keys (never echoed back by the server)
  let elevenKey = "";
  const listed = {};               // model lists from "List models"
  const opt = (v, t, cur) => `<option value="${esc(v)}" ${v === cur ? "selected" : ""}>${esc(t)}</option>`;
  const textChoices = (role) => {
    const opts = ai.choices.text.slice(), def = ai.defaults[role];
    if (def && !opts.some((o) => o.ref === def)) opts.unshift({ ref: def, label: ai.labels[role] });
    return opts.map((o) => opt(o.ref, o.label + (o.ready === false ? " · no key yet" : ""), def)).join("");
  };
  const keyChip = (c) => c.key === "ChatGPT plan" ? `<span class="chip good">ChatGPT plan enabled</span>`
    : c.key === "env" ? `<span class="chip good">key from ${esc(c.api_key_env)}</span>`
      : c.key === "saved" ? `<span class="chip good">key saved</span>` : `<span class="chip warn">no key</span>`;
  const card = (c, i) => {
    const plan = c.type === "chatgpt_plan";
    const connected = planStatus.status === "connected";
    const identity = planStatus.identity || {};
    const profiles = planStatus.profiles || [];
    const activeProfileId = planStatus.profile_id || "";
    const freshConsent = connected && !planStatus.sharing;
    const keyringError = planStatus.status === "storage_unavailable";
    const f = (k, label, extra = "") => `<div><label for="c${i}-${k}">${label}</label><input id="c${i}-${k}" data-i="${i}" data-k="${k}" value="${esc(c[k] ?? "")}" ${extra}></div>`;
    const profilePicker = profiles.length ? `<div class="row" style="margin:0 0 8px">
      <label for="chatgpt-profile" style="margin:0">ChatGPT account</label>
      <select id="chatgpt-profile" class="grow">${profiles.map(p => `<option value="${esc(p.id)}" ${p.id === activeProfileId ? "selected" : ""}>${esc(p.label)}${p.sharing ? " · plan usage enabled" : p.status === "connected" ? " · identity only" : " · sign in required"}</option>`).join("")}</select>
    </div>` : "";
    const planPanel = `${profilePicker}<div class="card row" style="margin:0;gap:10px">
      <span class="grow"><b>${connected ? `Connected${identity.email ? ` · ${esc(identity.email)}` : ""}` : activeProfileId ? "Selected ChatGPT account" : "Not connected"}</b>
        <span class="muted small" style="display:block">${keyringError ? esc(planStatus.error || "Unlock or enable the OS keyring.") : planStatus.sharing ? "Your ChatGPT plan is authorized for Assistant requests." : planStatus.status === "reauth_required" ? "This account needs to be reconnected." : connected ? "Sign-in completed, but plan usage was not approved." : "Sign in with ChatGPT and explicitly allow plan usage. Tokens stay in the OS keyring."}</span>
      </span>
      <button type="button" class="primary" data-chatgpt-connect data-new-profile="${freshConsent ? "1" : "0"}" ${keyringError ? "disabled" : ""}>${freshConsent ? "Authorize plan usage" : profiles.length ? "Reconnect selected account" : "Continue with ChatGPT"}</button>
      ${profiles.length ? `<button type="button" data-chatgpt-add>Add another account</button>` : ""}
      ${activeProfileId ? `<button type="button" class="danger" data-chatgpt-disconnect>Disconnect</button>` : ""}
    </div><p class="muted small full" style="margin:0">ChatGPT plan usage is optional. Reelwright sends the assistant's written brief to OpenAI when you select this model; music and reference uploads stay local. <a href="https://chatgpt.com/settings/usage" target="_blank" rel="noopener">Manage usage</a>.</p>`;
    const apiFields = `<div><label for="c${i}-type">Type</label><select id="c${i}-type" data-i="${i}" data-k="type" ${c._new ? "" : "disabled"}>${Object.entries(ai.types).filter(([v]) => v !== "chatgpt_plan").map(([v, t]) => opt(v, t, c.type)).join("")}</select></div>
      ${f("base_url", "Address (API base URL)")}
      <div class="full"><label for="c${i}-key">API key</label><div class="row"><input id="c${i}-key" class="grow" type="password" autocomplete="off" data-key="${i}"
        placeholder="${c.key === "env" ? "Set by " + esc(c.api_key_env) + " on the server (that wins)" : c.key === "saved" ? "Saved. Paste a new key to replace it" : "Paste your API key"}" value="${esc(keys[i] || "")}">
        ${c.key === "saved" && !c._new ? `<button type="button" class="danger" data-delkey="${i}">Remove key</button>` : ""}</div>
        <p class="muted small" style="margin:4px 0 0">Stored in studio_data/secrets.json (owner-only), never shown again. Or set the environment variable below on the server.</p></div>
      ${f("api_key_env", "Environment variable (optional)", 'placeholder="e.g. OPENROUTER_API_KEY"')}
      ${f("max_refs", "Max reference photos sent", 'type="number" min="0" max="16"')}
      ${f("text_model", "Default text model (writing, checks)", `list="ml-${i}" autocomplete="off"`)}
      ${f("image_model", "Default image model (blank: none)", `list="ml-${i}" autocomplete="off"`)}
      <div class="full"><label for="c${i}-extra_models">More models to offer in the pickers <span class="muted small">(comma separated; names containing "image" go to image pickers)</span></label>
        <input id="c${i}-extra_models" data-i="${i}" data-k="extra_models" value="${esc(c.extra_models || "")}"></div>
      ${c.type === "openai" ? `<div><label for="c${i}-q">Image quality</label><select id="c${i}-q" data-i="${i}" data-k="image_quality">${[["", "Default"], ["low", "Low"], ["medium", "Medium"], ["high", "High"]].map(([v, t]) => opt(v, t, c.image_quality || "")).join("")}</select></div>` : ""}`;
    return `<div class="card form-grid" data-conn="${i}">
      <h3 class="form-sec full row" style="gap:8px">${esc(c.name || c.id)} <span class="chip">${esc(ai.types[c.type] || c.type)}</span> ${c._new ? `<span class="chip warn">not saved yet</span>` : keyChip(c)}
        <span class="grow"></span>${plan ? `<span class="chip">Assistant only</span>` : `<label class="row check" style="margin:0"><input type="checkbox" data-i="${i}" data-k="enabled" ${c.enabled !== false ? "checked" : ""}> Show in pickers</label>`}</h3>
      ${plan ? `<div class="full">
        ${planPanel}
        ${f("text_model", "Default Assistant model", `list="ml-${i}" autocomplete="off"`) }
        <datalist id="ml-${i}">${(listed[i] || []).map((m) => `<option value="${esc(m)}">`).join("")}</datalist></div>`
        : apiFields}
      ${f("name", "Name")}
      <div><label for="c${i}-id">ID <span class="muted small">(used in model choices)</span></label><input id="c${i}-id" data-i="${i}" data-k="id" value="${esc(c.id)}" ${c._new ? "" : "readonly"}></div>
      <div class="full row">
        <button type="button" data-list="${i}" ${c._new ? "disabled title=\"Save first\"" : ""}>List models</button>
        <button type="button" data-test="${i}" ${c._new ? "disabled title=\"Save first\"" : ""}>Test connection</button>
        <span class="muted small grow" id="c${i}-msg" role="status">${listed[i] ? listed[i].length + " models found: pick one in the model fields" : ""}</span>
        ${plan ? `<span class="muted small">Managed sign-in</span>` : `<button type="button" class="link danger" data-remove="${i}">Remove connection</button>`}</div>
    </div>`;
  };
  const render = () => {
    view.innerHTML = `
      <div class="page-head"><div><h1>AI models</h1><p class="sub">Connect API-key providers here, or sign in with ChatGPT to use your plan in the Assistant. API-key usage is billed separately from ChatGPT subscriptions.</p></div></div>
      <div class="card form-grid"><h3 class="form-sec full">Defaults</h3>
        <div><label for="def-planner">Write the bible draft, scenes and shots with</label><select id="def-planner">${textChoices("planner")}</select></div>
        <div><label for="def-vision">Check rendered frames with</label><select id="def-vision">${textChoices("vision")}</select></div>
        <p class="muted small full" style="margin:0">Cloud image providers receive the selected prompts and reference photos and bill their own API account. The ChatGPT plan connection below is text-only and is available in the Assistant; it does not expose ChatGPT conversations.</p></div>
      <h2>Speech</h2>
      <div class="card form-grid"><h3 class="form-sec full">ElevenLabs</h3>
        <p class="muted small full" style="margin:0">Connect your ElevenLabs account to browse and assign voices to characters, then generate their dialogue into Cut.</p>
        <div class="full"><label for="elevenlabs-api-key">API key</label><div class="row"><input id="elevenlabs-api-key" class="grow" type="password" autocomplete="off" data-eleven-key
          placeholder="${elevenStatus.source === "env" ? "Set by ELEVENLABS_API_KEY on this server" : elevenStatus.ready ? "Key saved. Paste a new key to replace it" : "Paste your ElevenLabs API key"}" value="">
          ${elevenStatus.source === "saved" ? `<button type="button" class="danger" data-eleven-delete>Remove key</button>` : ""}</div>
          <span class="chip ${elevenStatus.ready ? "good" : "warn"}">${elevenStatus.source === "env" ? "Connected · server environment" : elevenStatus.source === "saved" ? "Connected · key saved" : "Not connected"}</span>
          <span class="muted small">Stored locally in studio_data/secrets.json. Voice generation uses your ElevenLabs account and may consume credits.</span></div>
        <div class="full row"><button type="button" data-eleven-test ${elevenStatus.ready ? "" : "disabled"}>Test connection and list voices</button><span id="elevenlabs-test-result" class="muted small" role="status"></span></div></div>
      <h2>Connections</h2>
      ${conns.map(card).join("")}
      <div class="card row"><label for="preset" style="margin:0">Add a connection</label><select id="preset">${ai.presets.map((p, k) => `<option value="${k}">${esc(p.label)}</option>`).join("")}</select><button id="add">Add</button></div>
      <div class="row save-bar page-save"><button class="primary" id="save-ai">Save</button><span class="muted small" id="ai-note"></span></div>`;
    bind();
  };
  const collect = () => {
    view.querySelectorAll("[data-k]").forEach((el) => {
      const c = conns[+el.dataset.i]; if (!c) return;
      c[el.dataset.k] = el.type === "checkbox" ? el.checked : el.dataset.k === "max_refs" ? Number(el.value) : el.value.trim();
    });
    view.querySelectorAll("[data-key]").forEach((el) => { keys[+el.dataset.key] = el.value.trim(); });
  };
  const save = async () => {
    collect();
    const body = { connections: conns.map(({ key, _new, ...c }) => c), defaults: { planner: $("#def-planner").value, vision: $("#def-vision").value } };
    let next = await PUT("/api/ai", body);
    for (const [i, k] of Object.entries(keys)) if (k && conns[i]) next = await PUT(`/api/ai/${encodeURIComponent(conns[i].id)}/key`, { key: k });
    if (elevenKey) { elevenStatus = await PUT("/api/elevenlabs/key", { key: elevenKey }); elevenKey = ""; }
    for (const k of Object.keys(keys)) delete keys[k];
    App.ai = next; App.dirty = false; toast("AI models saved."); refreshStatus(); return viewAI(view);
  };
  function bind() {
    view.querySelectorAll("input,select").forEach((el) => el.addEventListener("input", () => { App.dirty = true; }));
    view.querySelectorAll("[data-eleven-key]").forEach((el) => el.addEventListener("input", () => { elevenKey = el.value.trim(); App.dirty = true; }));
    const testEleven = view.querySelector("[data-eleven-test]");
    if (testEleven) testEleven.onclick = async () => {
      const result = $("#elevenlabs-test-result"); testEleven.disabled = true; result.textContent = "Checking account and loading voices…";
      try { const data = await GET("/api/elevenlabs/voices"); result.textContent = `Connected. ${data.voices.length} voices loaded.`; }
      catch (error) { result.textContent = String(error.message || error); }
      testEleven.disabled = false;
    };
    const deleteEleven = view.querySelector("[data-eleven-delete]");
    if (deleteEleven) deleteEleven.onclick = async () => {
      await PUT("/api/elevenlabs/key", { key: "" }); elevenStatus = await GET("/api/elevenlabs/status"); toast("ElevenLabs key removed."); viewAI(view);
    };
    $("#add").onclick = () => {
      collect();
      const p = { ...ai.presets[+$("#preset").value] }, ids = new Set(conns.map((c) => c.id));
      let id = p.id, n = 2; while (ids.has(id)) id = `${p.id}${n++}`;
      conns.push({ id, name: p.name, type: p.type, base_url: p.base_url, api_key_env: p.api_key_env || "", text_model: "", image_model: "",
        image_quality: "", max_refs: 6, extra_models: "", enabled: true, key: "", _new: true });
      App.dirty = true; render(); view.querySelector(`[data-conn="${conns.length - 1}"]`)?.scrollIntoView({ behavior: "smooth" });
    };
    view.querySelectorAll("[data-remove]").forEach((b) => b.onclick = async () => {
      const c = conns[+b.dataset.remove];
      if (!(await ask(`Remove ${c.name}? Its saved key is deleted when you save.`, "Remove", true))) return;
      collect(); conns.splice(+b.dataset.remove, 1); App.dirty = true; render();
    });
    view.querySelectorAll("[data-delkey]").forEach((b) => b.onclick = async () => {
      const c = conns[+b.dataset.delkey];
      if (!(await ask(`Delete the saved API key for ${c.name}?`, "Delete key", true))) return;
      App.ai = await PUT(`/api/ai/${encodeURIComponent(c.id)}/key`, { key: "" }); toast("Key deleted."); viewAI(view);
    });
    view.querySelectorAll("[data-list]").forEach((b) => b.onclick = async () => {
      const i = +b.dataset.list; collect();
      if (keys[i]) return toast("Save first to use the new key.", true);
      try { listed[i] = (await GET(`/api/ai/${encodeURIComponent(conns[i].id)}/models`)).models; render(); }
      catch (e) { $(`#c${i}-msg`).textContent = String(e.message || e); }
    });
    view.querySelectorAll("[data-test]").forEach((b) => b.onclick = async () => {
      const i = +b.dataset.test; collect();
      if (keys[i]) return toast("Save first to use the new key.", true);
      const msg = $(`#c${i}-msg`); msg.textContent = "Testing…"; b.disabled = true;
      try { const r = await POST(`/api/ai/${encodeURIComponent(conns[i].id)}/test`, { model: conns[i].text_model }); msg.textContent = (r.ok ? "✓ " : "✗ ") + r.message; }
      catch (e) { msg.textContent = "✗ " + String(e.message || e); }
      b.disabled = false;
    });
    $("#save-ai").onclick = () => save().catch((e) => toast(String(e.message || e), true));
    const startChatGPTSignIn = async (button, newProfile) => {
      button.disabled = true;
      const authWindow = window.open("about:blank", "_blank");
      try {
        const profileId = $("#chatgpt-profile", view)?.value || "";
        const { attempt_id, authorization_url } = await POST("/api/chatgpt/connect", {
          profile_id: newProfile ? "" : profileId, new_profile: Boolean(newProfile),
        });
        if (authorization_url && new URL(authorization_url).origin === "https://auth.openai.com") {
          if (authWindow) authWindow.location.assign(authorization_url);
          else window.location.assign(authorization_url);
        } else {
          authWindow?.close();
          throw new Error("The ChatGPT sign-in link was invalid.");
        }
        const message = $(`#c${conns.findIndex(c => c.type === "chatgpt_plan")}-msg`);
        if (message) message.textContent = "Finish sign-in in the browser opened on this computer…";
        let pollCount = 0;
        const poll = async () => {
          try {
            const result = await GET(`/api/chatgpt/connect/${encodeURIComponent(attempt_id)}`);
            if (result.status === "pending") {
              if (++pollCount < 300) { setTimeout(poll, 2000); return; }
              if (message) message.textContent = "Sign-in is still pending. Finish it in the browser, then reload AI models.";
              button.disabled = false; return;
            }
            if (result.status === "connected") toast("ChatGPT is connected.");
            else toast(result.error || "ChatGPT sign-in did not complete.", true);
            App.ai = await GET("/api/ai"); return viewAI(view);
          } catch (error) {
            toast(String(error.message || error), true);
            button.disabled = false;
          }
        };
        setTimeout(poll, 1200);
      } catch (error) {
        authWindow?.close();
        toast(String(error.message || error), true); button.disabled = false;
      }
    };
    view.querySelectorAll("[data-chatgpt-connect]").forEach((button) => button.onclick = () => startChatGPTSignIn(button, button.dataset.newProfile === "1"));
    view.querySelectorAll("[data-chatgpt-add]").forEach((button) => button.onclick = () => startChatGPTSignIn(button, true));
    view.querySelectorAll("#chatgpt-profile").forEach((select) => select.onchange = async () => {
      try {
        App.ai = await POST("/api/chatgpt/select", {profile_id: select.value});
        App.ai = await GET("/api/ai");
        await viewAI(view);
      } catch (error) { toast(String(error.message || error), true); }
    });
    view.querySelectorAll("[data-chatgpt-disconnect]").forEach((button) => button.onclick = async () => {
      if (!(await ask("Disconnect Reelwright from ChatGPT and revoke its saved connection?", "Disconnect", true))) return;
      try { await POST("/api/chatgpt/disconnect", {}); toast("ChatGPT disconnected."); App.ai = await GET("/api/ai"); await viewAI(view); }
      catch (error) { toast(String(error.message || error), true); }
    });
  }
  render();
}

async function viewAssistant(view) {
  crumbs([["AI assistant", null]]);
  const ai = await loadAI().catch(() => null);
  if (!ai) { view.innerHTML = `<div class="notice">AI settings could not be loaded.</div>`; return; }

  let planStatus = {status: "disconnected", sharing: false};
  let planModels = [];
  try {
    planStatus = await GET("/api/chatgpt/status");
    if (planStatus.sharing) planModels = (await GET("/api/chatgpt/models")).models || [];
  } catch { /* ChatGPT sign-in is intentionally available only on the host computer. */ }

  const messages = [{role: "assistant", content: "Tell me the film idea, or upload a source video to break down. You can also attach character or location photos and a soundtrack. I’ll build the Film story, cast, style and beat plan; then use the Film sections and Director to continue."}];
  let projectName = "", episodeTitle = "", storyDraft = "", productionType = "movie";
  let modelRef = planStatus.sharing && planModels.length
    ? `chatgpt_plan:${planModels[0].slug}` : ai.defaults.planner || "";
  // Film creation produces a plan only. Image and video models are chosen in their Film sections.
  let attachments = [], pending = [], attachmentRoles = [], characterNames = [];
  // Videos the Assistant has watched: keyframes + transcript read by the chosen model (see /api/assistant/watch).
  let videoPlan = "", videoPlanMine = false, busyLabel = "Thinking…";
  const watched = () => attachments.filter(f => f.watch?.text);
  const fileKind = file => {
    const type = file.type || "", ext = (file.name.split(".").pop() || "").toLowerCase();
    if (type.startsWith("image/") || ["jpg", "jpeg", "png", "webp", "heic", "heif"].includes(ext)) return "image";
    if (type.startsWith("audio/") || ["mp3", "wav", "m4a", "aac", "flac", "ogg"].includes(ext)) return "audio";
    if (type.startsWith("video/") || ["mp4", "mov", "webm"].includes(ext)) return "video";
    return "";
  };
  const roleOf = name => attachmentRoles.find(item => item.name === name)?.role || "";
  const setRole = (name, role) => {
    attachmentRoles = attachmentRoles.filter(item => item.name !== name);
    if (role) attachmentRoles.push({name, role, confirmed: true});
  };
  const knownCharacters = () => {
    const names = [...characterNames];
    for (const item of attachmentRoles) {
      const n = item.role.startsWith("character:") ? item.role.slice(10) : "";
      if (n && !names.some(x => x.toLowerCase() === n.toLowerCase())) names.push(n);
    }
    return names;
  };
  // A photo has to be seen to be named: show it, and open it full size on tap.
  const previewOf = f => f.kind === "image" && f.file ? (f.url ||= URL.createObjectURL(f.file)) : "";
  const fileThumb = f => {
    const url = previewOf(f);
    if (url) return `<button type="button" class="assistant-file-thumb" data-preview="${esc(url)}" aria-label="View ${esc(f.name)} full size"><img src="${esc(url)}" alt=""></button>`;
    return `<span class="assistant-file-thumb" aria-hidden="true">${ic(f.kind === "audio" ? "activity" : "clapper")}</span>`;
  };
  const unmatchedPhotos = () => attachments.filter(f => f.kind === "image" && ["", "other"].includes(roleOf(f.name)));
  const roleSelect = (f, i) => {
    const role = roleOf(f.name);
    const opts = f.kind === "image"
      ? [["", "Not matched yet"], ...knownCharacters().map(n => [`character:${n}`, `Photo of ${n}`]),
         ["__new", "Photo of someone else…"], ["location", "Location"], ["style", "Style reference"], ["other", "Other"]]
      : [["", "Assistant decides"], ["music", "Soundtrack"], ["source_video", "Source video (reuse its audio)"], ["other", "Other"]];
    return `<select class="small" data-role="${i}" aria-label="What ${esc(f.name)} is">${opts.map(([v, l]) =>
      `<option value="${esc(v)}" ${v === role ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  };
  const uniqueAttachmentName = original => {
    const used = new Set([...attachments, ...pending].map(item => item.name));
    if (!used.has(original)) return original;
    const dot = original.lastIndexOf("."), stem = dot > 0 ? original.slice(0, dot) : original;
    const ext = dot > 0 ? original.slice(dot) : "";
    let n = 2, candidate;
    do { candidate = `${stem} (${n++})${ext}`; } while (used.has(candidate));
    return candidate;
  };
  const watchStrip = f => `<details class="assistant-watch"><summary>${f.watch.text ? `Watched ${esc(f.name)}: ${f.watch.frames.length} keyframes${f.watch.transcript?.length ? `, ${f.watch.transcript.length} transcript lines` : ""} · ${esc(f.watch.model || "")}` : `Could not watch ${esc(f.name)}: ${esc(f.watch.error || "")}`}</summary>
    ${f.watch.text ? `<div class="assistant-watch-frames">${f.watch.frames.map(x => `<figure><img src="${esc(x.thumb)}" alt=""><figcaption>${Math.floor(x.time / 60)}:${(x.time % 60).toFixed(1).padStart(4, "0")}</figcaption></figure>`).join("")}</div>
    ${f.watch.notes?.length ? `<p class="muted small">${esc(f.watch.notes.join(" "))}</p>` : ""}<pre class="assistant-watch-text">${esc(f.watch.text)}</pre>` : ""}</details>`;
  const chips = (files, removable) => files.map((f, i) => `<span class="assistant-chip">${previewOf(f) ? `<img class="assistant-chip-thumb" src="${esc(previewOf(f))}" alt="">` : f.kind === "audio" ? "🎵" : f.kind === "image" ? "🖼" : "🎬"} ${esc(f.name)}${removable ? ` <button class="link" data-unpend="${i}" aria-label="Remove ${esc(f.name)}">✕</button>` : ""}</span>`).join("");
  let busy = false, build = null;
  const modelOptions = () => {
    const options = ai.choices.text.filter(item => !item.ref.startsWith("chatgpt_plan:"));
    for (const item of planModels) options.push({ref: `chatgpt_plan:${item.slug}`, label: `${item.display_name} · ChatGPT plan`, ready: true});
    if (modelRef && !options.some(item => item.ref === modelRef)) {
      options.unshift({ref: modelRef, label: ai.labels.planner || modelRef, ready: false});
    }
    return options.map(item => `<option value="${esc(item.ref)}" ${item.ref === modelRef ? "selected" : ""}>${esc(item.label)}${item.ready === false ? " · not connected" : ""}</option>`).join("");
  };
  const transcript = () => messages.map(m => `<div class="assistant-message ${m.role === "user" ? "user" : "bot"}"><b>${m.role === "user" ? "You" : "Reelwright assistant"}</b><div>${esc(m.content).replace(/\n/g, "<br>")}</div>${m.files?.length ? `<div class="assistant-chips">${chips(m.files, false)}</div>` : ""}${(m.files || []).filter(f => f.watch).map(watchStrip).join("")}</div>`).join("");
  const render = () => {
    view.innerHTML = `
      <div class="page-head"><div><h1>Create with Assistant</h1>
      <p class="sub">Start with a film idea or a source video. The Assistant creates the Film story, cast, style and beat plan; continue in the Film sections with Director control.</p></div></div>
      <div class="assistant-layout">
        <section class="card assistant-chat">
          <div id="assistant-thread" class="assistant-thread">${transcript()}</div>
          <label for="assistant-message">Your message <span id="assistant-char-count" class="muted small">0 / 20,000</span></label>
          <textarea id="assistant-message" rows="3" maxlength="20000" placeholder="A short film about… / A 90-second music video using this song…"></textarea>
          ${pending.length ? `<div class="assistant-chips" id="assistant-pending">${chips(pending, true)}</div>` : ""}
          <input id="assistant-attach-input" type="file" multiple hidden accept="image/*,audio/*,video/*,.jpg,.jpeg,.png,.webp,.heic,.heif,.mp3,.wav,.m4a,.aac,.flac,.ogg,.mp4,.mov,.webm">
          <div class="row"><span class="muted small grow">${modelRef.startsWith("chatgpt_plan:") ? "Uses your ChatGPT plan for this assistant reply." : "The brief is sent to the selected planner."}</span><button id="assistant-attach" ${busy ? "disabled" : ""} aria-label="Attach photos, music or video">📎 Attach</button><button id="assistant-send" class="primary" ${busy ? "disabled" : ""}>${busy ? esc(busyLabel) : "Send"}</button></div>
        </section>
        <aside class="assistant-build">
          <div class="card form-grid">
            <h3 class="form-sec full">New project</h3>
            <div class="full"><label for="assistant-production-type">Production type</label><select id="assistant-production-type"><option value="movie" ${productionType === "movie" ? "selected" : ""}>Feature film</option><option value="series" ${productionType === "series" ? "selected" : ""}>Series episode</option></select></div>
            <div><label for="assistant-project">Project name</label><input id="assistant-project" maxlength="100" value="${esc(projectName)}" placeholder="Suggested from your story"></div>
            <div><label for="assistant-episode">${productionType === "movie" ? "Film title" : "Episode title"}</label><input id="assistant-episode" maxlength="120" value="${esc(episodeTitle)}" placeholder="${productionType === "movie" ? "Feature film" : "Episode 1"}"></div>
            <div class="full"><label for="assistant-story">Story / creative brief</label><textarea id="assistant-story" rows="8" maxlength="40000" placeholder="Describe the story, scenes, style, timing, character and ending.">${esc(storyDraft)}</textarea></div>
            <div class="full"><label>Files from the chat — confirm who or what each one is</label><div id="assistant-files">${attachments.length ? attachments.map((f, i) => `<div class="assistant-file">${fileThumb(f)}<div class="assistant-file-body"><span class="assistant-file-name" title="${esc(f.name)}">${esc(f.name)}</span>${roleSelect(f, i)}</div><button class="link" data-unattach="${i}" aria-label="Remove ${esc(f.name)}">Remove</button></div>`).join("") : `<span class="muted small">Attach photos, songs or videos in the chat with 📎.</span>`}${unmatchedPhotos().length && knownCharacters().length ? `<p class="small" style="margin:.3em 0 0;color:var(--warn,#b45309)">⚠ ${unmatchedPhotos().length} photo(s) not matched to a character. Unmatched photos are given out in upload order, which can put a face on the wrong person.</p>` : ""}</div></div>
            ${watched().length ? `<div class="full"><label for="assistant-video-plan">Watched video${watched().length > 1 ? "s" : ""}</label><select id="assistant-video-plan">${[["recreate", "Recreate it shot by shot (same shots, timing and lines)"], ["inspire", "Use it as inspiration (look, mood, structure)"]].map(([v, l]) => `<option value="${v}" ${v === (videoPlan || "inspire") ? "selected" : ""}>${l}</option>`).join("")}</select></div>` : ""}
            <div><label for="assistant-model">Planning model</label><select id="assistant-model">${modelOptions()}</select></div>
            <div class="full muted small">Planning only: no images or video are generated here. Source video breakdowns, photos and soundtrack are saved with the project.</div>
            <div class="full row"><button id="assistant-build" class="primary" ${busy || !storyDraft.trim() ? "disabled" : ""}>Create Film project</button><a href="#/ai" class="link">Manage AI connections</a></div>
            ${build ? `<div class="notice full" id="assistant-build-status">${esc(build.message)} ${build.url ? `<a href="${esc(build.url)}">Open project</a>` : ""}</div>` : ""}
          </div>
          ${planStatus.sharing ? `<div class="card assistant-account"><b>ChatGPT plan connected</b><span class="muted small">${esc(planStatus.identity?.email || "")}</span><a href="#/ai">Manage sign-in and usage</a></div>`
            : `<div class="card assistant-account"><b>Want to use your ChatGPT plan?</b><span class="muted small">${planStatus.status === "reauth_required" ? "Reconnect the selected account." : planStatus.status === "connected" ? "This account hasn't enabled plan usage." : "Connect from the host computer and approve plan usage."}</span><a href="#/ai">Open AI models</a></div>`}
        </aside>
      </div>`;

    const thread = $("#assistant-thread", view);
    thread.scrollTop = thread.scrollHeight;
    $("#assistant-project", view).oninput = e => { projectName = e.target.value; };
    $("#assistant-episode", view).oninput = e => { episodeTitle = e.target.value; };
    $("#assistant-production-type", view).onchange = e => {
      productionType = e.target.value;
      render();
    };
    $("#assistant-story", view).oninput = e => { storyDraft = e.target.value; $("#assistant-build", view).disabled = busy || !storyDraft.trim(); };
    $("#assistant-model", view).onchange = e => { modelRef = e.target.value; };
    const planSelect = $("#assistant-video-plan", view);
    if (planSelect) planSelect.onchange = e => { videoPlan = e.target.value; videoPlanMine = true; };
    $("#assistant-attach", view).onclick = () => $("#assistant-attach-input", view).click();
    $("#assistant-attach-input", view).onchange = e => {
      const draft = $("#assistant-message", view).value;
      for (const file of e.target.files || []) {
        const kind = fileKind(file);
        if (!kind) { toast(`${file.name}: attach photos, audio or video only.`, true); continue; }
        if (attachments.length + pending.length >= 24) { toast("Attach at most 24 files.", true); break; }
        pending.push({file, name: uniqueAttachmentName(file.name), kind, size: file.size});
      }
      render(); $("#assistant-message", view).value = draft;
    };
    view.querySelectorAll("[data-role]").forEach(select => select.onchange = () => {
      const file = attachments[Number(select.dataset.role)];
      let role = select.value;
      if (role === "__new") {
        const name = (window.prompt(`Who is in ${file.name}?`) || "").trim().slice(0, 80);
        role = name ? `character:${name}` : roleOf(file.name);
      }
      setRole(file.name, role); render();
    });
    view.querySelectorAll("[data-unpend]").forEach(b => b.onclick = () => { pending.splice(Number(b.dataset.unpend), 1); render(); });
    view.querySelectorAll("[data-preview]").forEach(b => b.onclick = () => {
      const photos = attachments.map(previewOf).filter(Boolean);
      LB.items = photos; LB.i = Math.max(0, photos.indexOf(b.dataset.preview)); lbShow(); $("#lightbox").classList.add("on");
    });
    view.querySelectorAll("[data-unattach]").forEach(b => b.onclick = () => {
      const [gone] = attachments.splice(Number(b.dataset.unattach), 1);
      if (gone?.url) URL.revokeObjectURL(gone.url);
      attachmentRoles = attachmentRoles.filter(item => item.name !== gone?.name); render();
    });
    $("#assistant-send", view).onclick = sendMessage;
    $("#assistant-message", view).onkeydown = e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); } };
    $("#assistant-build", view).onclick = buildProject;
  };
  const sendMessage = async () => {
    const input = $("#assistant-message", view);
    input.oninput = () => { $("#assistant-char-count", view).textContent = `${input.value.length.toLocaleString()} / 20,000`; };
    const text = input.value.trim() || (pending.length ? `I attached: ${pending.map(f => f.name).join(", ")}` : "");
    if (!text || busy) return;
    messages.push({role: "user", content: text, files: pending});
    const toWatch = pending.filter(f => f.kind === "video");
    attachments.push(...pending); pending = [];
    busy = true; render();
    for (const f of toWatch) {
      if (watched().length >= 3) { toast("The Assistant watches at most 3 videos per chat.", true); break; }
      busyLabel = `Watching ${f.name}…`; render();
      try {
        const form = new FormData();
        form.append("video", f.file, f.name);
        form.append("model_ref", modelRef);
        form.append("note", text);
        f.watch = await FORM("/api/assistant/watch", form);
      } catch (error) {
        f.watch = {error: error.message || String(error), frames: []};
        toast(`Could not watch ${f.name}: ${f.watch.error}`, true);
      }
    }
    busyLabel = "Thinking…"; render();
    try {
      const result = await POST("/api/assistant/chat", {
        messages: messages.slice(-24).map(m => ({role: m.role, content: m.content})),
        attachments: attachments.map(f => ({name: f.name, kind: f.kind, size: f.size})),
        model_ref: modelRef,
        videos: watched().map(f => ({name: f.name, text: f.watch.text})),
      });
      if (result.video_plan && !videoPlanMine) videoPlan = result.video_plan;
      if (Array.isArray(result.attachment_roles) && result.attachment_roles.length) {
        // The user's own choices win; the assistant's suggestion fills only files the user has not set.
        const mine = new Map(attachmentRoles.filter(item => item.confirmed).map(item => [item.name, item]));
        attachmentRoles = result.attachment_roles.map(item => mine.get(item.name) || item);
        for (const item of mine.values()) if (!attachmentRoles.some(x => x.name === item.name)) attachmentRoles.push(item);
      }
      if (Array.isArray(result.characters)) characterNames = result.characters;
      messages.push({role: "assistant", content: result.reply || "I’m ready to help with the next step."});
      if (result.story_draft) storyDraft = result.story_draft;
      if (!projectName && result.project_name) projectName = result.project_name;
      if (!episodeTitle && result.episode_title) episodeTitle = result.episode_title;
      busy = false; render();
    } catch (error) {
      messages.push({role: "assistant", content: `I couldn’t complete that reply: ${error.message || error}`});
      busy = false; render();
    }
  };
  const buildProject = async () => {
    if (!storyDraft.trim() || busy) return;
    const unmatched = unmatchedPhotos();
    if (unmatched.length && knownCharacters().length && !(await ask(
      `${unmatched.length} photo(s) are not matched to a character (${unmatched.map(f => f.name).join(", ")}). ` +
      "They will be given to characters in upload order, which can put a face on the wrong person. Create anyway?",
      "Create anyway"))) return;
    busy = true; build = {message: "Uploading media and creating the project…"}; render();
    try {
      const form = new FormData();
      form.append("production_type", productionType);
      form.append("project_name", projectName);
      form.append("episode_title", episodeTitle);
      form.append("story", storyDraft);
      form.append("model_ref", modelRef);
      attachments.forEach(f => form.append("attachments", f.file, f.name));
      form.append("attachment_roles", JSON.stringify(attachmentRoles.map(({name, role}) => ({name, role}))));
      form.append("videos", JSON.stringify(watched().map(f => ({name: f.name, text: f.watch.text}))));
      form.append("video_plan", watched().length ? (videoPlan || "inspire") : "");
      const result = await FORM("/api/assistant/create", form);
      const seriesId = result.series.id, episodeId = result.episode.id, jobId = result.job.id;
      build = {message: "Creating the Film story, visual bible and beat plan…",
        url: `#/s/${seriesId}/e/${episodeId}/story`, jobId, seriesId, episodeId};
      busy = false; render();
      const poll = async () => {
        try {
          const rows = await GET("/api/jobs");
          const job = rows.find(item => item.id === jobId);
          if (!job) return;
          if (job.status === "done") {
            build = {...build, message: "Film plan ready. Opening Film Story…"};
            render();
            setTimeout(() => { location.hash = `#/s/${seriesId}/e/${episodeId}/film/story`; }, 500);
            return;
          }
          if (job.status === "error" || job.status === "cancelled") {
            build = {...build, message: job.error || `Project planning ${job.status}.`};
            render(); return;
          }
          build = {...build, message: job.log?.at(-1) || "Planning your project…"};
          render();
          setTimeout(poll, 1800);
        } catch { setTimeout(poll, 3000); }
      };
      setTimeout(poll, 800);
    } catch (error) {
      build = {message: `Project creation failed: ${error.message || error}`};
      busy = false; render();
    }
  };
  render();
}

async function viewModels(view, refreshHiggsfield = false) {
  crumbs([["Models", null]]);
  const modelUrl = refreshHiggsfield ? "/api/models?refresh=true" : "/api/models";
  const [settings, models, hf, oa, oaMcp, ai] = await Promise.all([GET("/api/settings"), GET(modelUrl), GET("/api/higgsfield/status"), GET("/api/openart/status"), GET("/api/openart/mcp/status"), GET(`/api/ai${refreshHiggsfield ? "?refresh=true" : ""}`)]);
  App.ai = ai;
  App.videoModels = models;
  const cfg = settings.effective, face = cfg.face_correction;
  const oaBudget = settings.user.openart_budget || cfg.openart_budget || {monthly_limit:12000, episode_limit:2400, reserve:1800};
  view.innerHTML = `<h1>Models</h1><h2>Video generation</h2>
    <p>Choose a model when rendering in Takes, or set a project's default engine in its Style &amp; props.</p>
    <div class="card row">
      <span class="grow"><b>Higgsfield MCP · ${hf.connected ? "connected" : "not connected"}</b>
        <span class="muted small" style="display:block">${hf.connected ? `Authorized${hf.account ? ` as ${esc(hf.account)}` : ""}. Higgsfield receives the selected shot frame and motion prompt; generations use your Higgsfield credits.` : "Connect your Higgsfield account to load its video models into the Takes engine list."}</span>
      </span>
      ${hf.connected ? "" : `<button type="button" class="primary" id="hf-connect">Connect Higgsfield</button>`}
      <button type="button" id="hf-refresh">Refresh status and models</button>
      ${hf.connected ? `<button type="button" class="danger" id="hf-disconnect">Disconnect</button>` : ""}
    </div>
    <div class="card row">
      <span class="grow"><b>OpenArt CLI · ${oa.connected ? "connected" : oa.installed ? "sign-in needed" : "not installed"}</b>
        <span class="muted small" style="display:block">${oa.connected ? `${oa.plan ? esc(oa.plan) + " · " : ""}${oa.credits == null ? "Balance unavailable" : `${oa.credits.toLocaleString()} credits available`}. OpenArt receives approved first frames and prompts.` : esc(oa.note || "Connect your OpenArt account to load image-to-video models.")}</span>
      </span>
      ${oa.installed && !oa.connected ? `<button type="button" class="primary" id="oa-connect">Connect OpenArt</button>` : ""}
      ${!oa.installed ? `<a class="btn" href="https://openart.ai/mcp/" target="_blank" rel="noopener">Install official CLI</a>` : ""}
      ${oa.connected ? `<button type="button" class="danger" id="oa-disconnect">Disconnect CLI</button>` : ""}
      <button type="button" id="oa-refresh">Refresh OpenArt status &amp; models</button>
      <p class="muted small full" style="margin:0">OpenArt is never selected automatically. Every OpenArt batch shows a credit quote and waits for your approval. Local engines remain available; approved reference frames are required and no paid retries run automatically.</p>
    </div>
    <div class="card row">
      <span class="grow"><b>OpenArt MCP · ${oaMcp.connected && !oaMcp.note ? "connected" : oaMcp.connected ? "needs attention" : "not connected"}</b>
        <span class="muted small" style="display:block">${oaMcp.connected && !oaMcp.note ? `Remote OpenArt MCP is authorized${oaMcp.model_count == null ? "" : ` · ${oaMcp.model_count} models available`}${oaMcp.credits == null ? "" : ` · ${Number(oaMcp.credits).toLocaleString()} credits`}. This OAuth connection is separate from the CLI connection above.` : esc(oaMcp.note || "Connect OpenArt's remote MCP server to this Reelwright installation.")}</span>
      </span>
      ${oaMcp.connected && !oaMcp.note ? "" : `<button type="button" class="primary" id="oa-mcp-connect">${oaMcp.connected ? "Reconnect OpenArt MCP" : "Connect OpenArt MCP"}</button>`}
      <button type="button" id="oa-mcp-refresh">Refresh MCP status</button>
      ${oaMcp.connected ? `<button type="button" class="danger" id="oa-mcp-disconnect">Disconnect MCP</button>` : ""}
      <p class="muted small full" style="margin:0">MCP is a selectable Takes renderer with model-specific quotes. Only one OpenArt connection can be active at a time: connecting MCP signs out the CLI, and connecting the CLI revokes MCP access. MCP sends the approved first frame inline after you approve the quote.</p>
    </div>
    <div class="card"><b>OpenArt image models for Frames</b>
      <p class="muted small">Choose one in a shot’s Frame source menu. Reelwright gets models from the active OpenArt connection, includes references, and asks for credit approval before rendering.</p>
      <div class="model-list">${(ai.choices?.image || []).filter(item => item.conn === "openart_cli" || item.conn === "openart_mcp").map(item => `<div class="model-row"><b>${esc(item.label)}</b><span class="grow"></span><span class="chip warn">paid · approval required</span></div>`).join("") || `<span class="muted small">No OpenArt image models loaded. Connect CLI or MCP above, then refresh.</span>`}</div>
    </div>
    <div class="card form-grid"><b class="full">OpenArt credit safeguards</b>
      <div><label for="oa-monthly">Monthly estimate limit (credits)</label><input id="oa-monthly" type="number" min="0" max="120000" step="100" value="${oaBudget.monthly_limit}"></div>
      <div><label for="oa-episode">Per-episode estimate limit (credits)</label><input id="oa-episode" type="number" min="0" max="50000" step="100" value="${oaBudget.episode_limit}"></div>
      <div><label for="oa-reserve">Protected balance reserve (credits)</label><input id="oa-reserve" type="number" min="0" max="120000" step="100" value="${oaBudget.reserve}"></div>
      <p class="muted small full">Defaults are 12,000 monthly, 2,400 per episode, and 1,800 held in reserve. Approved estimates count against these local limits. Failed or cancelled OpenArt jobs may still consume credits until the provider confirms a refund.</p>
    </div>
    <div class="card form-grid"><div><label for="new-engine">Default video engine for new projects</label><select id="new-engine">${modelOptions(videoModelChoices().filter(item => item.value !== "vivix"), (cfg.style_defaults?.default_engine || "infinitetalk") + (cfg.style_defaults?.default_video_model ? ":" + cfg.style_defaults.default_video_model : ""))}</select></div></div>
    <div class="card model-list">${models.map(m => { const [nm, ...rest] = String(m.name).split(" · "); return `<div class="model-row"><b>${esc(nm)}</b><span class="grow"></span>${rest.join(" · ").split(", ").filter(Boolean).map(t => `<span class="chip ${/cloud|openart/i.test(t) ? "warn" : /silent/.test(t) ? "" : "good"}">${esc(t)}</span>`).join("")}</div>`; }).join("")}</div>
    <h2>Lip-sync · local</h2><p>LatentSync 1.6 synchronizes existing shots to an uploaded music or voice recording. Optional Demucs vocal isolation separates the singing voice for guidance while keeping the full music mix in the export. Upload audio in Cut, choose the character and shots, then review the new version. Runs in ComfyUI on this PC with no paid API.</p>
    <h2>MiniMax H3 · local</h2><p>Generates video and sound on this PC through ComfyUI, with no API key or per-generation API fee. Uses quantized open weights and 4-step Turbo sampling. Local clips are at least 4 seconds; trim shorter shots in Takes. Model weight license: <a href="https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE" target="_blank" rel="noopener">MiniMax H3 Community License</a>.</p>
    <h2>MiniMax cloud (optional, paid)</h2><p>Cloud generation sends your first frame and prompt to MiniMax and uses your paid API account. Set <code>${esc(cfg.minimax.api_key_env)}</code> in the server environment, then restart Studio.</p>
    <div class="card form-grid"><div><label>Default MiniMax model</label><select id="mm-model">${models.filter(m => m.engine === "minimax").map(m => `<option value="${esc(m.id)}" ${m.id === cfg.minimax.model ? "selected" : ""}>${esc(m.name)}</option>`).join("")}</select></div>
    <div><label>Resolution</label><select id="mm-resolution">${["768P", "1080P"].map(x => `<option ${x === cfg.minimax.resolution ? "selected" : ""}>${x}</option>`).join("")}</select></div></div>
    <h2>Agnes AI cloud (API key)</h2><p>Sends the shot’s first frame (and its planned end frame, when it has one) with the motion prompt to Agnes AI. Paste your key into the <a href="#/ai">Agnes AI connection on AI models</a> (or set <code>AGNES_API_KEY</code> on the server). Video 2.5 Flash is 720P and free while your account is on the Agnes trial; Video 2.5 is billed per second (720P $0.025, 1080P/1K $0.04, 2K $0.055). Clips are 4–12 seconds; trim shorter shots in Takes. The same key gives free image models in each shot’s Frame source menu.</p>
    <div class="card form-grid"><div><label for="ag-model">Default Agnes video model</label><select id="ag-model">${models.filter(m => m.engine === "agnes").map(m => `<option value="${esc(m.id)}" ${m.id === (cfg.agnes || {}).model ? "selected" : ""}>${esc(m.name)}</option>`).join("")}</select></div>
    <div><label for="ag-size">Resolution (Video 2.5 only)</label><select id="ag-size">${["720P", "1080P", "1K", "2K"].map(x => `<option ${x === ((cfg.agnes || {}).size || "720P") ? "selected" : ""}>${x}</option>`).join("")}</select></div>
    ${models.some(m => m.engine === "agnes" && !m.available) ? `<p class="muted small full">${esc(models.find(m => m.engine === "agnes" && !m.available).note)}</p>` : ""}</div>
    <h2>Face correction</h2><p>Qwen Image Edit corrects each original frame using the uploaded character portrait and retains the source soundtrack. It is also available on First frames. MiniMax H3 edits single-character videos up to 15 seconds. KEEP restores a single main face over time; CodeFormer restores multiple faces. Each correction adds a version for review and retains your original. See STUDIO.md for model installation.</p>
    <div class="card form-grid"><div><label>Default correction model</label><select id="face-model"><option value="qwen_identity" ${face.model === "qwen_identity" ? "selected" : ""}>Qwen Image Edit · every frame</option><option value="minimax_identity" ${face.model === "minimax_identity" ? "selected" : ""}>MiniMax H3 · match character references</option><option value="keep" ${face.model === "keep" ? "selected" : ""}>KEEP · temporal video restoration</option><option value="codeformer" ${face.model === "codeformer" ? "selected" : ""}>CodeFormer · multiple faces</option></select></div>
    <div><label>Restorer Python executable (blank: Studio Python)</label><input id="face-python" value="${esc(face.python)}"></div>
    <div><label>KEEP installation folder</label><input id="keep-dir" value="${esc(face.keep_dir)}"></div>
    <div><label>CodeFormer installation folder</label><input id="codeformer-dir" value="${esc(face.codeformer_dir)}"></div>
    <div><label>CodeFormer identity fidelity (0–1)</label><input type="number" id="face-fidelity" min="0" max="1" step="0.05" value="${face.fidelity}"></div></div>
    <details><summary>Local character reference files</summary><div class="form-grid">
    <div><label>MiniMax Ref2VA checkpoint</label><input id="identity-unet" value="${esc(face.identity_unet)}"></div>
    <div><label>Character Swap adapter</label><input id="identity-lora" value="${esc(face.identity_lora)}"></div>
    <div><label>Eight-step Turbo adapter</label><input id="identity-turbo" value="${esc(face.identity_turbo_lora)}"></div></div></details>
    <button class="primary" id="save-models">Save model settings</button>`;
  if ($("#hf-connect")) $("#hf-connect").onclick = async () => {
    const popup = window.open("about:blank", "_blank");
    try {
      const result = await POST("/api/higgsfield/connect", {});
      if (popup) popup.location = result.authorization_url;
      else window.location.href = result.authorization_url;
      toast("Complete Higgsfield sign-in in the opened tab, then return here and refresh the connection.");
    } catch { popup?.close(); }
  };
  if ($("#oa-connect")) $("#oa-connect").onclick = async () => {
    try { await POST("/api/openart/connect", {}); toast("OpenArt CLI sign-in opened in your browser. MCP has been disconnected; finish sign-in, then refresh this page."); }
    catch (error) { toast(error.message || "Could not start OpenArt sign-in.", true); }
  };
  if ($("#oa-disconnect")) $("#oa-disconnect").onclick = async () => {
    if (!(await ask("Sign out of OpenArt CLI on this Reelwright installation?", "Disconnect", true))) return;
    await api("DELETE", "/api/openart/connection");
    toast("OpenArt CLI disconnected."); await viewModels(view);
  };
  if ($("#oa-mcp-connect")) $("#oa-mcp-connect").onclick = async () => {
    const popup = window.open("about:blank", "_blank");
    try {
      const result = await POST("/api/openart/mcp/connect", {});
      if (popup) popup.location = result.authorization_url;
      else window.location.href = result.authorization_url;
      toast("Complete OpenArt MCP sign-in in the opened tab. This signs out the CLI connection; refresh when done.");
    } catch (error) { popup?.close(); toast(error.message || "Could not start OpenArt MCP sign-in.", true); }
  };
  if ($("#oa-mcp-refresh")) $("#oa-mcp-refresh").onclick = () => viewModels(view, true);
  if ($("#oa-mcp-disconnect")) $("#oa-mcp-disconnect").onclick = async () => {
    if (!(await ask("Disconnect OpenArt MCP from this Reelwright installation?", "Disconnect", true))) return;
    await api("DELETE", "/api/openart/mcp/connection");
    toast("OpenArt MCP disconnected."); await viewModels(view);
  };
  $("#oa-refresh").onclick = () => viewModels(view, true);
  $("#hf-refresh").onclick = () => viewModels(view, true);
  if ($("#hf-disconnect")) $("#hf-disconnect").onclick = async () => {
    if (!(await ask("Disconnect Higgsfield from this Reelwright installation?", "Disconnect", true))) return;
    await api("DELETE", "/api/higgsfield/connection");
    toast("Higgsfield disconnected."); await viewModels(view);
  };
  $("#save-models").onclick = async () => {
    const video = splitVideoModel($("#new-engine").value);
    const user = {...settings.user,
      style_defaults: {...(settings.user.style_defaults || {}), default_engine: video.engine, default_video_model: video.model},
      openart_budget: {monthly_limit:Number($("#oa-monthly").value), episode_limit:Number($("#oa-episode").value), reserve:Number($("#oa-reserve").value)},
      minimax: {...(settings.user.minimax || {}), model: $("#mm-model").value, resolution: $("#mm-resolution").value},
      agnes: {...(settings.user.agnes || {}), model: $("#ag-model").value, size: $("#ag-size").value},
      face_correction: {...(settings.user.face_correction || {}), model: $("#face-model").value,
        python: $("#face-python").value.trim(), keep_dir: $("#keep-dir").value.trim(),
        codeformer_dir: $("#codeformer-dir").value.trim(), fidelity: Number($("#face-fidelity").value),
        identity_unet: $("#identity-unet").value.trim(), identity_lora: $("#identity-lora").value.trim(),
        identity_turbo_lora: $("#identity-turbo").value.trim()}};
    await PUT("/api/settings", user); toast("Model settings saved.");
  };
}

setInterval(refreshStatus, 15000);
pollJobs();
setInterval(pollJobs, 2000);
// The character model pickers need both the AI choices and ComfyUI LoRAs before first render.
window.addEventListener("load", () => Promise.race([
  Promise.all([loadAI(), refreshStatus()]),
  new Promise((r) => setTimeout(r, 2500)),
]).finally(route));

// Visible "unsaved changes" state (App.dirty is set by edits and cleared on save).
(() => {
  const chip = document.createElement("span");
  chip.className = "chip warn dirty-chip"; chip.textContent = "Unsaved changes"; chip.hidden = true; chip.setAttribute("role", "status");
  $("#crumbs").after(chip);
  setInterval(() => { chip.hidden = !App.dirty; }, 400);
})();


async function viewLocationRenders(view) {
  const data = await GET('/api/locations3d/reviews');
  if (App.route[0] !== 'location-renders') return;
  view.innerHTML = `<div class="page-head"><h1>3D room renders</h1><button id="room-refresh">Refresh</button></div>
    <p class="muted">Watch finished previews and follow current room renders. Drafts stay separate from approved Film locations.</p>
    <section class="card"><h2>Render activity</h2><div id="room-review-jobs"></div></section>
    ${data.featured.map(item => `<section class="card"><h2>${esc(item.title)}</h2><video class="film-video" controls playsinline preload="metadata" src="${media(item.file)}"></video><p><a href="${esc(item.href)}">Open Film takes</a></p></section>`).join('')}
    ${data.rooms.map(room => `<section class="card" data-room-review="${esc(room.location_id)}@${esc(room.version)}">
      <div class="row"><h2 class="grow">${esc(room.name)} · ${esc(room.version)}</h2><span class="chip ${room.approved ? 'good' : ''}">${room.approved ? 'Approved' : 'Draft'}</span></div>
      ${room.review ? `<p>${esc(room.review)}</p>` : ''}
      ${room.previews.length ? `<div class="room-review-grid">${room.previews.map(asset => `<figure>${asset.kind === 'video' ? `<video controls playsinline preload="metadata" src="${media(asset.file)}"></video>` : `<a href="${media(asset.file)}" target="_blank" rel="noopener"><img loading="lazy" src="${media(asset.file)}" alt="${esc(asset.label)}"></a>`}<figcaption>${esc(asset.label)}</figcaption></figure>`).join('')}</div>` : '<p class="muted">No finished previews yet. Render progress and logs appear above.</p>'}
      ${room.can_render ? `<div class="row"><label>Render on <select data-room-review-device="${esc(room.location_id)}@${esc(room.version)}"><option value="gpu">GPU · waits for free space</option><option value="cpu">CPU · works while GPU is busy</option></select></label><button data-room-review-render="${esc(room.location_id)}@${esc(room.version)}">Render walkthrough previews</button></div>` : ''}
      ${room.can_verify ? `<button data-room-review-verify="${esc(room.location_id)}@${esc(room.version)}">Verify saved set (CPU)</button>` : ''}
    </section>`).join('') || '<p>No saved 3D rooms yet.</p>'}`;
  const paintJobs = rows => {
    const target = $('#room-review-jobs', view); if (!target) return;
    target.innerHTML = rows.map(job => `<article class="room-review-job"><div class="row"><strong class="grow">${esc(job.title)}</strong><span class="chip">${esc(job.status)}</span></div><p role="status">${esc(job.phase || job.error || job.status)}</p>
      <details><summary>Render log</summary><pre>${esc(job.log.join('\n'))}</pre><a href="/api/locations3d/reviews/jobs/${encodeURIComponent(job.id)}/log" target="_blank" rel="noopener">Open full log</a></details></article>`).join('') || '<p class="muted">No room renders running.</p>';
    $$('[data-room-review-render], [data-room-review-verify]', view).forEach(button => {
      const [locationId, version] = (button.dataset.roomReviewRender || button.dataset.roomReviewVerify).split('@');
      button.disabled = rows.some(job => ['running','queued'].includes(job.status) && job.params.location_id === locationId && job.params.version === version);
    });
  };
  paintJobs(data.jobs);
  $('#room-refresh', view).onclick = () => route();
  $$('[data-room-review-render]', view).forEach(button => button.onclick = async () => {
    const [locationId, version] = button.dataset.roomReviewRender.split('@');
    button.disabled = true;
    try {
      const device = $$('[data-room-review-device]', view).find(select => select.dataset.roomReviewDevice === button.dataset.roomReviewRender)?.value || 'gpu';
      await startJob(`/api/locations3d/reviews/${encodeURIComponent(locationId)}/${encodeURIComponent(version)}/render`, {device}); await route();
    }
    catch { button.disabled = false; }
  });
  $$('[data-room-review-verify]', view).forEach(button => button.onclick = async () => {
    const [locationId, version] = button.dataset.roomReviewVerify.split('@');
    button.disabled = true;
    try { await startJob(`/api/locations3d/reviews/${encodeURIComponent(locationId)}/${encodeURIComponent(version)}/verify`); await route(); }
    catch { button.disabled = false; }
  });
  // Refresh log text in place, preserving playback, open logs and the reader's scroll position.
  App.refreshers.push(async () => {
    const next = await GET('/api/locations3d/reviews');
    if (App.route[0] !== 'location-renders') return;
    const open = $$('#room-review-jobs details', view).map(item => item.open);
    const scroll = $$('#room-review-jobs pre', view).map(item => item.scrollTop);
    paintJobs(next.jobs);
    $$('#room-review-jobs details', view).forEach((item,i) => { item.open = open[i] || false; });
    $$('#room-review-jobs pre', view).forEach((item,i) => { item.scrollTop = scroll[i] || 0; });
    const before = data.rooms.flatMap(room => room.previews.map(asset => asset.file)).join('|');
    const after = next.rooms.flatMap(room => room.previews.map(asset => asset.file)).join('|');
    if (before !== after && !$$('video', view).some(video => !video.paused)) await route();
  });
}
