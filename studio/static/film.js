// Reelwright - Film tab: the beat film. Write what happens -> beats -> checked keyframes -> video -> cut.
"use strict";

const FILM_FRAMINGS = ["wide", "full", "medium", "medium close-up", "close-up"];
let FILM_RENDER_SEQ = 0;
const FILM_WORKSPACE = new Map();
const FILM_ADVANCED = [["shots", "Shots"], ["takes", "Takes"], ["timeline", "Timeline"]];
const FILM_POSES = [["", "Use beat text"], ["standing", "Standing"], ["sitting_chair", "Sitting on chair / sofa"],
  ["sitting_bed", "Sitting on a bed"], ["sitting_floor", "Sitting on floor"], ["reclining", "Reclining"], ["lying_back", "Lying on back"],
  ["lying_side", "Lying on side"], ["lying_front", "Lying face down"], ["kneeling", "Kneeling"],
  ["crouching", "Crouching"], ["squatting", "Squatting"], ["bending", "Bending forward"],
  ["leaning", "Leaning"], ["walking", "Walking"], ["running", "Running"], ["reaching", "Reaching"],
  ["arms_raised", "Arms raised"], ["arms_crossed", "Arms crossed"]];

// Beat save buttons need to remain actionable even if a background route refresh
// replaces the Film view while its async per-view bindings are being installed.
// Capture these two actions once at document level and use the current Film context.
document.addEventListener("click", async (event) => {
  const button = event.target.closest?.("[data-save], [data-redraw]");
  const tab = document.querySelector("#tab");
  if (!button || !tab?.contains(button) || !button.closest("[data-beat]") || !tab._filmContext) return;
  event.preventDefault();
  event.stopImmediatePropagation();
  button.disabled = true;
  const card = button.closest("[data-beat]"), bid = card.dataset.beat;
  const ctx = tab._filmContext, base = ctx.base;
  FILM_WORKSPACE.get(base).beat = bid;
  const value = key => (card.querySelector(`[data-f="${key}"]:checked`) ||
    card.querySelector(`[data-f="${key}"]`))?.value || "";
  const generate = button.hasAttribute("data-redraw");
  try {
    if (!generate || App.dirty) {
      await saveBeatEdits(ctx, card, !generate);
    }
    if (generate) {
      const source = value("image_model") || filmProjectImage(ctx);
      const body = {beat_ids: [bid], force: true, source};
      const started = await startImageJobWithApproval(`${base}/film/keyframes/quote`, `${base}/film/keyframes`, body);
      if (started) return route();
      return;
    }
    toast("Saved");
    route();
  } catch (error) { toast(String(error.message || error), true); }
  finally { button.disabled = false; }
}, true);

async function saveBeatEdits(ctx, card, saveModel = false) {
  const bid = card.dataset.beat, base = ctx.base;
  const value = key => (card.querySelector(`[data-f="${key}"]:checked`) ||
    card.querySelector(`[data-f="${key}"]`))?.value || "";
  const existingBeat = (ctx.e.film?.scenes || []).flatMap((scene) => scene.beats || []).find((beat) => beat.id === bid);
  const oldFacts = new Map((existingBeat?.facts || []).map((fact) => [fact.who, fact]));
  const facts = textToFacts(value("facts")).map((fact) => ({ ...fact, facing: oldFacts.get(fact.who)?.facing || "" }));
  for (const select of card.querySelectorAll("[data-f-pose]:checked")) {
    const who = select.dataset.fPose;
    let fact = facts.find((item) => item.who === who);
    if (!fact) { fact = { ...(oldFacts.get(who) || {}), who, looks_at: "", feeling: "", where: "" }; facts.push(fact); }
    if (select.value) fact.pose = select.value; else delete fact.pose;
  }
  const dialogue = [...card.querySelectorAll("[data-beat-line]")].map(row => ({
    speaker: row.querySelector("select").value, line: row.querySelector("textarea").value,
    start: row.querySelector("input").value || null,
  }));
  const set = { text: value("text"), frame_prompt: value("frame_prompt"), motion: value("motion"),
    duration: Math.max(0, Math.min(5, +value("duration") || 0)), framing: value("framing"), start_from: value("start_from"),
    image_model: saveModel ? value("image_model") : (existingBeat?.image_model || ""),
    checks: textToChecks(value("checks")), facts, dialogue };
  if (card.querySelector("[data-visible-cast]")) {
    set.present = [...card.querySelectorAll("[data-visible-cast]:checked")].map(input => input.value);
  }
  if (card.querySelector('[data-f="cut"]')) set.cut = value("cut") === "new";
  if (card.querySelector('[data-f="end_reference"]')) set.end_reference = value("end_reference");
  await POST(`${base}/film_edit`, { beat: bid, set });
  App.dirty = false;
}

function filmProjectImage(ctx) { return ctx.d.bible?.style?.film_images || "agnes:agnes-image-2.5-flash"; }
function filmImageLabel(value) {
  return [...imageModelChoices(), ...FILM_IMAGE_CHOICES.map(([v, label]) => ({value: v, label}))]
    .find(model => model.value === value)?.label || value;
}

function filmImageOptions(ctx, selection) {
  const choices = [...imageModelChoices(), {value: "local", label: "Automatic · local (Z-Image and Qwen)"}];
  return modelOptions(choices, selection || "", `Project default · ${filmImageLabel(filmProjectImage(ctx))}`);
}

function openBeatGeneration(ctx, id) {
  ctx.workspace.beat = id;
  ctx.workspace.editor = "beats";
  location.hash = `#/s/${encodeURIComponent(ctx.sid)}/e/${encodeURIComponent(ctx.eid)}/film/beats`;
}

function filmVideoControls(ctx, beat, busy, showMotion = false) {
  const inherited = ctx.d.bible?.style?.film_video || "ltx";
  const choices = videoModelChoices();
  const picture = beat.keyframe || {};
  const selection = ctx.workspace.manualModels.get(beat.id) || {};
  const lipSync = ["infinitetalk", "ltx_lipsync"].includes(selection.video || (selection.video === "" ? inherited : beat.engine || inherited));
  const unavailable = busy ? "A Film job is running."
    : beat.clip?.locked ? "Unlock the take to generate another one."
    : !picture.selected ? "Generate or upload a picture first."
    : !(picture.approved || picture.status === "passed") ? "Approve the picture to generate video." : "";
  return `<div class="film-generate-model">
    <label>Video model <select data-manual-video-model data-ui-only>${modelOptions(choices, selection.video ?? (beat.engine || ""), `Project default · ${choices.find(model => model.value === inherited)?.label || inherited}`)}</select></label>
    <button type="button" data-remake data-director-action="remake_beat_video" ${unavailable ? 'disabled aria-describedby="film-video-requirement"' : ""}>Generate video</button>
    <button type="button" data-save-video-model data-director-action="set_beat_engine">Save as shot default</button>
    <div class="film-sync-audio" data-sync-audio ${lipSync ? "" : "hidden"}>
      <label>Lip-sync audio <select data-lip-audio data-ui-only>
        ${modelOptions([{value: "dialogue", label: "Beat dialogue"}, {value: "soundtrack", label: "Cut soundtrack"}], selection.audio || "", "Auto · dialogue or soundtrack")}
      </select></label>
      <label data-lip-offset ${selection.audio === "soundtrack" ? "" : "hidden"}>Soundtrack start (s)
        <input type="number" min="0" step="0.01" data-lip-start data-ui-only value="${esc(selection.start || "")}" placeholder="Use cut timing">
      </label>
      <small class="muted">Lip-sync uses the first picture. Soundtrack mode needs one visible performer.</small>
      ${showMotion ? '<button type="button" class="small" data-edit-beat-dialogue data-ui-only>Edit dialogue and visible cast</button>' : ""}
    </div>
    ${unavailable ? `<small class="film-generation-note muted" id="film-video-requirement">${unavailable}</small>` : ""}
    ${showMotion ? `<label class="film-upload-button">Upload motion reference<input type="file" accept="video/*" data-motion-upload data-ui-only hidden></label>${beat.motion_ref ? '<small>Motion reference attached</small>' : ""}` : ""}
  </div>`;
}

async function filmGenerateVideo(base, body) {
  const url = `${base}/film/manual-video`;
  try {
    const quote = await POST(`${url}/quote`, body);
    if (quote.required) {
      const credits = Number(quote.total_credits).toLocaleString();
      if (!(await ask(`Generate one take with ${quote.lines[0].model} for ${credits} OpenArt credits?`, `Approve ${credits} credits`))) {
        POST(`/api/openart/quotes/${quote.quote_id}/cancel`, {}).catch(() => {});
        return;
      }
      body.quote_id = quote.quote_id;
    }
    return await startJob(url, body);
  } catch (error) { toast(String(error.message || error), true); }
}

function updateFilmEditorProgress(jobs) {
  const tab = $("#tab"), ctx = tab?._filmContext;
  const output = tab?.querySelector("[data-film-job-status]");
  if (!ctx || !output) return;
  const job = jobs.find(item => item.kind === "film" && ["queued", "running"].includes(item.status)
    && item.params?.sid === ctx.sid && item.params?.eid === ctx.eid);
  const progress = job?.progress;
  const percent = progress?.[0] > 0 && progress?.[1] && job.status === "running" ? ` · ${Math.round(progress[0] / progress[1] * 100)}%` : "";
  const value = job ? `${(job.phase || job.title).replace(/_/g, " ")}${job.status === "queued" ? " · Queued" : percent || " · Working"}` : "";
  if (output.textContent !== value) output.textContent = value;
  output.hidden = !value;
}

function filmCounts(f) {
  let beats = 0, passed = 0, failing = 0, clips = 0, clipsDone = 0;
  for (const sc of f.scenes || []) {
    sc.beats.forEach((b, i) => {
      beats++;
      if (b.keyframe?.status === "passed" || b.keyframe?.approved) passed++;
      else if (b.keyframe?.selected) failing++;
      const next = sc.beats[i + 1];
      if ((next && !next.cut) || (b.duration || 0) >= 0.4) { clips++; if (b.clip?.file) clipsDone++; }
    });
  }
  return { beats, passed, failing, clips, clipsDone };
}

function checksToText(checks) {
  return (checks || []).map((c) => `${c.expect === false ? "no" : "yes"}: ${c.q}`).join("\n");
}

function factsToText(facts) {
  return (facts || []).map((f) => `${f.who} -> ${f.looks_at || "-"}${f.feeling || f.pose ? ": " + (f.feeling || "") : ""}${f.pose ? `; pose=${f.pose}` : ""}${f.where ? " @ " + f.where : ""}`).join("\n");
}

function textToFacts(text) {
  return text.split("\n").map((l) => {
    const [head, ...rest] = l.split("@");
    const m = head.match(/^\s*([\w-]+)\s*->\s*([\w-]*)\s*(?::\s*(.*))?$/);
    if (!m) return null;
    let feeling = (m[3] || "").trim(), pose = "";
    const poseMatch = feeling.match(/\s*;\s*pose=([a-z_]+)\s*$/i);
    if (poseMatch) { pose = poseMatch[1].toLowerCase(); feeling = feeling.slice(0, poseMatch.index).trim(); }
    return { who: m[1], looks_at: m[2] === "-" ? "" : m[2], feeling, where: rest.join("@").trim(), ...(pose ? { pose } : {}) };
  }).filter(Boolean);
}

function textToChecks(text) {
  return text.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const m = l.match(/^(yes|no)\s*[:\-]\s*(.+)$/i);
    return m ? { q: m[2].trim(), expect: m[1].toLowerCase() === "yes" } : { q: l, expect: true };
  });
}

function poseChoice(value, label) {
  const preview = value ? `<img src="/api/film/pose-preview/${value}" alt="" loading="lazy" width="36" height="36">`
    : '<span class="pose-auto-icon" aria-hidden="true">A</span>';
  return `${preview}<span>${esc(label)}</span>`;
}

function posePicker(beat, id, name) {
  const saved = (beat.facts || []).find(f => f.who === id)?.pose;
  const selected = FILM_POSES.find(([value]) => value === saved) || FILM_POSES[0];
  return `<details class="pose-picker">
    <summary><span>${esc(name)}</span><span class="pose-choice" data-current-pose>${poseChoice(...selected)}</span></summary>
    <div class="pose-options" role="group" aria-label="Pose for ${esc(name)}">
      ${FILM_POSES.map(([value, label]) => `<label class="pose-option">
        <input type="radio" name="${esc(JSON.stringify([beat.id, id]))}" data-f-pose="${esc(id)}" data-director-action="edit_beat" value="${value}" ${selected[0] === value ? "checked" : ""}>
        <span class="pose-choice">${poseChoice(value, label)}</span>
      </label>`).join("")}
    </div>
  </details>`;
}

function customPosePreview(file) {
  return file ? `<img class="custom-pose-preview" src="${media(file)}" data-zoom="${media(file)}" alt="Uploaded pose reference">
    <span role="status">Uploaded pose active for this beat</span>
    <button type="button" class="small" data-pose-remove data-ui-only>Remove upload</button>` : "";
}

function beatDialogueRow(characters, line = {}, visible = []) {
  return `<div class="film-cut-music card" data-beat-line>
    <label>Speaker <select data-director-action="edit_beat"><option value="">Choose speaker</option>
      ${Object.entries(characters).map(([id, c]) => `<option value="${esc(id)}" ${id === line.speaker ? "selected" : ""}>${esc(c.name || id)}${visible.includes(id) ? " · visible" : " · off-screen"}</option>`).join("")}</select></label>
    <label>Line <textarea rows="2" data-director-action="edit_beat">${esc(line.line || "")}</textarea></label>
    <label>Start within beat (s) <input type="number" min="0" max="5" step="0.01" placeholder="Automatic" value="${esc(line.start ?? "")}" data-director-action="edit_beat"></label>
    <button type="button" data-line-remove data-director-action="edit_beat">Remove line</button>
  </div>`;
}

async function updateCustomPose(card, base, file) {
  const area = card.querySelector("[data-custom-pose]");
  const upload = area.querySelector("[data-pose-upload]");
  const controls = [...card.querySelectorAll("[data-pose-upload], [data-pose-remove], [data-save], [data-redraw]")];
  controls.forEach(control => { control.disabled = true; });
  try {
    const url = `${base}/film/${encodeURIComponent(card.dataset.beat)}/pose`;
    const form = new FormData();
    if (file) form.append("file", file);
    const result = file ? await FORM(url, form) : await api("DELETE", url);
    area.querySelector("[data-custom-pose-preview]").innerHTML = customPosePreview(result.file);
    // The old staging preview describes the previous render.
    const oldPreview = card.querySelector(".beat-pose");
    if (oldPreview) oldPreview.hidden = true;
    toast(file ? "Pose uploaded. Redraw to use it." : "Pose upload removed. Redraw to use the presets.");
  } catch (error) { toast(String(error.message || error), true); }
  finally {
    upload.value = "";
    controls.forEach(control => { control.disabled = false; });
  }
}

function filmCamera3dControls(ctx, sc, b, busy) {
  if (!sc.set3d) return "";
  const location = (ctx.locations3d || []).find(x => x.id === sc.set3d.location_id);
  const version = location?.versions.find(x => x.version === sc.set3d.version);
  const who = Object.fromEntries(Object.entries(sc.set3d.marks || {}).map(([id, mark]) => [mark, ctx.chars[id]?.name || id]));
  const labels = {master: "Two-shot", single: "Single", ots: "Over shoulder", insert: "Detail"};
  const cameras = (version?.cameras || []).filter(c => (c.grammar.subject || []).every(mark => !version.marks[mark] || who[mark]));
  return `<fieldset class="full film-camera3d"><legend>Room camera</legend>
    <div class="row"><label>View <select data-camera3d-name data-ui-only ${busy ? "disabled" : ""}>
      <option value="">From beat framing</option>${cameras.map(c => `<option value="${esc(c.name)}" ${b.camera?.name === c.name ? "selected" : ""}>${esc(labels[c.role] || c.role)}${c.role !== "master" ? " · " + esc((c.grammar.subject || []).map(mark => who[mark] || mark.split(".").slice(1).join(" ")).join(", ")) : ""}</option>`).join("")}
    </select></label><label>Move <select data-camera3d-move data-ui-only ${busy ? "disabled" : ""}>${(ctx.cameraMoves || ["locked"]).map(move => `<option value="${move}" ${(b.camera?.preset || "locked") === move ? "selected" : ""}>${esc(move.replaceAll("_", " "))}</option>`).join("")}</select></label>
    <label>Room look <select data-camera3d-look data-ui-only ${busy ? "disabled" : ""}><option value="">Original materials</option>${(version?.looks || []).map(look => `<option value="${esc(look.key)}" ${b.camera?.look_key === look.key ? "selected" : ""}>${esc(look.label)}</option>`).join("")}</select></label>
    <button type="button" data-camera3d-save data-director-action="set_beat_camera" ${busy ? "disabled" : ""}>Re-solve and render</button></div>
    ${b.plate3d?.first ? `<div class="film-camera3d-preview"><img src="${media(b.plate3d.first)}" alt="This beat’s empty camera view" data-zoom="${media(b.plate3d.first)}">${b.plate3d.map ? `<img src="${media(b.plate3d.map)}" alt="Room map with actor marks and camera">` : ""}<span class="small muted">${b.plate3d.range.fps} fps · ${b.plate3d.range.last} frames</span></div>` : '<p class="muted small">Render this camera before drawing its people.</p>'}
  </fieldset>`;
}

function beatCard(ctx, sc, b, i, pictureSources, advanced = false, busy = false) {
  const kf = b.keyframe || {}, sel = (kf.candidates || []).find((c) => c.file === kf.selected);
  const pictures = [...(kf.earlier || []), ...(kf.candidates || [])].filter((c, n, all) => c.file && all.findIndex((x) => x.file === c.file) === n);
  const names = (ids) => (ids || []).map((id) => ctx.chars[id]?.name || id).join(", ") || "nobody";
  const status = kf.status === "stuck" ? `<span class="chip bad">stopped here: needs you</span>`
    : kf.status === "drawing" ? `<span class="chip accent">drawing…</span>`
    : kf.approved ? `<span class="chip good">approved</span>`
    : kf.status === "manual" ? `<span class="chip accent">manual picture · approval needed</span>`
    : kf.status === "passed" ? `<span class="chip good">checks passed</span>`
    : kf.selected ? `<span class="chip bad">checks failing</span>` : `<span class="chip">not drawn</span>`;
  const answers = sel?.answers || {};
  const checks = Object.keys(answers).length ? Object.entries(answers).map(([q, a]) => {
    // The automatic checks expect "no"; show them as the fact that was checked.
    const auto = { "Is there any written text, caption, logo or watermark in the image?": "No text, logo or watermark",
      "Is any person's gaze directed straight into the camera lens (eye contact with the viewer)?": "Nobody looks into the camera",
      "Does the whole picture, including every face, look like a real photograph of real people (not a painting, illustration, cartoon, 3D render or airbrushed CGI)?": "Looks like a real photograph" };
    const exp = (b.checks || []).find((c) => c.q === q)?.expect ?? !auto[q];
    const ok = a === exp;
    const wear = q.match(/^Is (.+?) wearing /);
    const label = auto[q] || (wear ? `Clothes: ${wear[1]}` : q.replace(/\s*Count every person.*$/, ""));
    return `<li class="${ok ? "ok" : "no"}">${ok ? "✓" : "✗"} ${esc(label)}</li>`;
  }).join("") : (b.checks || []).map((c) => `<li>· ${esc(c.q)} <span class="muted">(${c.expect ? "yes" : "no"})</span></li>`).join("");
  const nextSame = sc.beats[i + 1] && !sc.beats[i + 1].cut;
  const move = nextSame ? `moves to beat ${i + 2} in ${(b.duration || 2).toFixed(1)}s` : (b.duration >= 0.4 ? `holds ${b.duration.toFixed(1)}s` : "no clip (the next beat cuts)");
  return `<article class="beat card" data-beat="${esc(b.id)}">
    <div class="beat-head"><b>${i + 1}. ${esc(b.text || "")}</b>
      <div class="row small"><span class="chip">${b.cut ? "new shot" : "same shot"}</span><span class="chip">${esc(b.framing)}</span>
      <span class="chip">${esc(names(b.present))}</span>${status}</div></div>
    <section class="beat-generation" aria-label="Manual generation">
      <h3>Manual generation</h3>
      <div class="film-generate-model">
        <label>Image model <select data-f="image_model" data-ui-only>${filmImageOptions(ctx, ctx.workspace.manualModels.get(b.id)?.image ?? b.image_model)}</select></label>
        <button type="button" class="primary" data-redraw data-director-action="redraw_beat" ${busy ? "disabled" : ""}>Generate image</button>
        <label class="film-upload-button">Upload picture<input type="file" accept="image/*" data-picture-upload data-director-action="use_picture" hidden></label>
        ${kf.selected && !kf.approved && kf.status !== "passed" ? '<button type="button" data-approve-picture data-director-action="approve_picture">Approve picture</button>' : ""}
      </div>
      ${filmVideoControls(ctx, b, busy, true)}
    </section>
    <details class="beat-edit" open><summary>${advanced ? "Shot controls" : "Edit beat"}</summary>
      <div class="form-grid">
        ${filmCamera3dControls(ctx, sc, b, busy)}
        <div class="full"><label>What happens</label><input data-f="text" data-director-action="edit_beat" value="${esc(b.text || "")}"></div>
        <div class="full"><label>Picture prompt</label><textarea data-f="frame_prompt" data-director-action="edit_beat" rows="3">${esc(b.frame_prompt || "")}</textarea></div>
        <fieldset class="full beat-pose-controls">
          <legend>Body pose map</legend>
          ${(b.present || []).map(id => posePicker(b, id, ctx.chars[id]?.name || id)).join("")}
          <div class="custom-pose-control" data-custom-pose>
            <label class="film-upload-button">Upload pose reference
              <input type="file" accept="image/png,image/jpeg,image/webp" data-pose-upload data-ui-only>
            </label>
            <p class="muted small">Use an OpenPose map or a pose photo. The upload overrides this beat’s presets on the next redraw.</p>
            <div class="row" data-custom-pose-preview>${customPosePreview(b.custom_pose_map)}</div>
          </div>
        </fieldset>
        ${advanced ? `<div><label>Shot boundary<select data-f="cut" data-director-action="edit_beat">
          <option value="new" ${b.cut ? "selected" : ""}>New shot</option><option value="continue" ${!b.cut ? "selected" : ""}>Continue previous shot</option>
        </select></label></div>` : ""}
        <details class="full beat-extra"><summary>End picture</summary>
          <div class="film-card-grid" aria-label="End picture">
            ${[{value: "", label: "Follow shot continuity"}, {value: "hold", label: "Use first picture only"},
               ...sc.beats.filter(other => other.id !== b.id).map((other, index) =>
                 ({value: other.id, label: other.text || other.id, picture: other.keyframe?.selected}))].map(item => `
              <label class="film-browse-card film-choice-card">
                ${item.picture ? `<img loading="lazy" src="${media(item.picture)}" alt="">` : ""}
                <span><input type="radio" name="end-reference" value="${esc(item.value)}" data-f="end_reference"
                  data-director-action="edit_beat" ${item.value === (b.end_reference || "") ? "checked" : ""}> ${esc(item.label)}</span>
              </label>`).join("")}
          </div>
        </details>
        <details class="full beat-extra" data-beat-dialogue><summary>Dialogue${b.dialogue?.length ? ` · ${b.dialogue.length}` : ""}</summary>
          <fieldset><legend>Visible characters in this picture</legend><div class="row film-visible-cast">
            ${Object.entries(ctx.chars).map(([id, actor]) => `<label><input type="checkbox" data-visible-cast value="${esc(id)}" data-director-action="edit_beat" ${b.present?.includes(id) ? "checked" : ""}> ${esc(actor.name || id)}</label>`).join("")}
          </div></fieldset>
          <div data-beat-lines>${(b.dialogue || []).map(line => beatDialogueRow(ctx.chars, line, b.present)).join("")}</div>
          <button type="button" data-line-add data-director-action="edit_beat">Add dialogue line</button>
        </details>
        <details class="full beat-extra"><summary>Timing, blocking &amp; checks</summary><div class="form-grid">
        <div class="full"><label>Movement in the video that starts here</label><textarea data-f="motion" data-director-action="edit_beat" rows="2">${esc(b.motion || "")}</textarea></div>
        <div><label>Seconds</label><input data-f="duration" data-director-action="edit_beat" type="number" min="0" max="5" step="0.5" value="${b.duration || 0}"></div>
        <div><label>Start from</label><select data-f="start_from" data-director-action="edit_beat"><option value="previous" ${b.start_from !== "set" ? "selected" : ""}>the previous picture</option><option value="set" ${b.start_from === "set" ? "selected" : ""}>the empty set (a full restaging)</option></select></div>
        <div><label>Framing</label><select data-f="framing" data-director-action="edit_beat">${FILM_FRAMINGS.map((x) => `<option ${x === b.framing ? "selected" : ""}>${x}</option>`).join("")}</select></div>

        <div class="full"><label>Each person, one per line: <code>maryam -&gt; hakon: shocked @ by the counter on the RIGHT</code> (eyes on whom: feeling @ where; <code>-</code> for nobody)</label><textarea data-f="facts" data-director-action="edit_beat" rows="2">${esc(factsToText(b.facts))}</textarea></div>
        <div class="full"><label>Other checks, one per line: <code>yes: question</code> or <code>no: question</code></label><textarea data-f="checks" data-director-action="edit_beat" rows="3">${esc(checksToText(b.checks))}</textarea></div>
        </div></details>
        <details class="full beat-pose"><summary>Pose map</summary>${b.pose_map ? `<img src="${media(b.pose_map)}" data-zoom="${media(b.pose_map)}" alt="Pose map for ${esc(b.id)}">` : `<p class="muted small">A pose map appears after this beat is staged.</p>`}</details>
        <div class="full beat-edit-actions"><button data-save data-director-action="edit_beat" ${busy ? "disabled" : ""}>Save beat</button></div>
      </div></details>
    <div class="beat-body">
      <div class="beat-pic">${kf.selected ? `<img loading="lazy" src="${media(kf.selected)}" data-zoom="${media(kf.selected)}" alt="Keyframe ${i + 1}">` : `<div class="beat-empty">no picture yet</div>`}</div>
      <details class="beat-info"><summary>Checks &amp; notes</summary>
        <ul class="beat-checks">${checks}${Object.entries(sel?.likeness || {}).map(([id, v]) => `<li class="${v >= 0.3 ? "ok" : "no"}">${v >= 0.3 ? "✓" : "✗"} Face: ${esc(ctx.chars[id]?.name || id)} (${v.toFixed(2)})</li>`).join("")}</ul>
        <div class="small muted">Video: ${esc(move)}${b.motion ? ` · ${esc(b.motion)}` : ""}</div>
        ${(b.director_notes || []).slice(-2).map((n) => `<div class="small director-note"><b>Director:</b> ${esc(n.diagnosis)}${n.give_up && n.question ? ` <b>${esc(n.question)}</b>` : ""}${n.changed ? ` <span class="muted">Restaged ${n.changed.start_from === "set" ? "from the empty set" : "from the previous picture"}.</span>` : ""}</div>`).join("")}
        ${(b.dialogue || []).map((d) => `<div class="small">🗨 <b>${esc(ctx.chars[d.speaker]?.name || d.speaker)}</b>: ${esc(d.line)}</div>`).join("")}
      </details>
    </div>
    ${pictures.length ? `<details class="beat-cands"><summary>${pictures.length} pictures in history · choose one</summary>
      <div class="film-cand-row">${pictures.map((c) => `<button class="film-cand ${c.file === kf.selected ? "on" : ""} ${c.passed ? "pass" : "fail"}" data-pick="${esc(c.file)}" data-director-action="pick_picture" title="${esc(c.manual ? "manual picture" : c.passed ? "passed checks" : "checks did not pass")}"><img loading="lazy" src="${media(c.file)}" alt=""><span>${c.file === kf.selected ? "✓" : c.manual ? "M" : c.passed ? "✓" : "✗"}</span></button>`).join("")}</div></details>` : ""}
    ${pictureSources.length ? `<details class="beat-picture-tools"><summary>Use another picture</summary><div class="film-card-grid">${pictureSources.map(item => `<button type="button" class="film-browse-card" data-use-picture="${esc(item.file)}" data-director-action="use_picture"><img loading="lazy" src="${media(item.file)}" alt=""><span>${esc(item.label)}</span></button>`).join("")}</div></details>` : ""}
  </article>`;
}

function filmBrowseCard(beat, index, section) {
  const video = section === "video" || section === "takes";
  const clip = beat.clip || {};
  const takeCount = new Set([...(clip.history || []).map(take => take.file), clip.file].filter(Boolean)).size;
  const image = beat.keyframe?.selected;
  const title = `${video || section === "shots" ? "Shot" : "Beat"} ${index + 1}`;
  const status = video ? (takeCount ? `${takeCount} take${takeCount === 1 ? "" : "s"}${clip.locked ? " · Locked" : ""}` : "No takes yet")
    : beat.keyframe?.approved || beat.keyframe?.status === "passed" ? "Picture approved" : image ? "Picture needs review" : "No picture yet";
  return `<button type="button" class="film-browse-card" data-film-open="${esc(beat.id)}" data-ui-only aria-haspopup="dialog">
    ${image ? `<img loading="lazy" src="${media(image)}" alt="">`
      : video && clip.file ? `<video muted playsinline preload="metadata" src="${media(clip.file)}#t=0.1" aria-hidden="true"></video>`
      : `<span class="film-card-placeholder" aria-hidden="true">${ic("image")}</span>`}
    <span><strong>${title}</strong><span class="film-card-text">${esc(beat.text || beat.id)}</span><small>${status}</small>${!video ? "<small>Edit &amp; generate</small>" : ""}</span>
  </button>`;
}

function filmTakePanel(ctx, beat, cut, busy) {
  const clip = beat.clip || {};
  const history = [...new Map([...(clip.history || []), clip].filter(item => item.file).map(item => [item.file, item])).values()];
  const segment = cut?.segments.find(item => item.beat === beat.id);
  const locked = Boolean(clip.locked);
  return `<article class="card film-advanced-take" data-beat="${esc(beat.id)}">
    <h2>${esc(beat.text || beat.id)}</h2>
    <div class="row film-advanced-actions">
      ${filmVideoControls(ctx, beat, busy, true)}
      <button type="button" data-open-beat-editor data-ui-only>Edit beat &amp; generate image</button>
      <button data-song-take data-director-action="sing_take" ${busy || locked || !segment || !cut?.music?.file ? "disabled" : ""}>Generate singing take · local</button>
    </div>
    ${history.length ? `
      <div class="film-take-compare">
        ${clip.file ? `<div><b>Selected take</b><video class="film-video" controls playsinline preload="metadata" src="${media(clip.file)}"></video></div>` : ""}
        <video class="film-video" controls playsinline preload="none" data-take-other data-selected="${esc(clip.file || "")}" aria-label="Take preview" hidden></video>
      </div>
      <div class="film-card-grid film-take-cards" aria-label="Take history">
        ${history.map((item, i) => `<button type="button" class="film-browse-card" data-take-preview="${esc(item.file)}" data-ui-only aria-pressed="${item.file === clip.file}">
          <video muted playsinline preload="metadata" aria-hidden="true" src="${media(item.file)}#t=0.1"></video>
          <span><strong>Take ${i + 1}${clip.file === item.file ? " · Selected" : ""}</strong><small>${esc(item.model || item.engine || "Video")}${item.seconds ? ` · ${fmtDur(item.seconds)}` : ""}</small></span>
        </button>`).join("")}
      </div>
      <button type="button" hidden data-clip-pick data-director-action="pick_clip" ${locked || busy ? "disabled" : ""}>Use this take</button>
      <div class="film-cut-times"><label>Take in (s)<input type="number" min="0" step=".001" data-take-in value="${clip.trim_in_manual ?? (clip.to ? .031 : 0)}" data-director-action="trim_take"></label>
        <label>Take out (s)<input type="number" min="0" step=".001" data-take-out value="${clip.trim_manual ?? clip.trim ?? clip.seconds ?? ""}" data-director-action="trim_take"></label></div>
      <div class="row film-advanced-actions">
        <button data-take-trim data-director-action="trim_take" ${locked || busy ? "disabled" : ""}>Save take trim</button>
        <button data-take-lock="${locked ? "off" : "on"}" data-director-action="lock_take" ${busy ? "disabled" : ""}>${locked ? "Unlock take" : "Lock take"}</button>
        ${segment && (segment.file !== clip.file || clip.trim_manual != null) ? `<button data-take-replace data-director-action="replace_cut_take" ${busy ? "disabled" : ""}>Replace in cut…</button>` : ""}
      </div>
      ${segment && segment.file !== clip.file ? '<p class="muted small">The saved cut still uses an earlier take.</p>' : ""}
    ` : '<p class="muted">No takes yet.</p>'}
  </article>`;
}

function filmPictureChoices(items, current, kind) {
  if (!items.length) return "";
  return `<details><summary>${kind === "set" ? "Set picture" : "Costume"} options · ${items.length}</summary>
    <div class="film-card-grid">${items.map((item, i) => `<button type="button" class="film-browse-card"
      data-scene-picture="${esc(item.file)}" data-picture-kind="${kind}" aria-pressed="${item.file === current}"
      data-director-action="${kind === "set" ? "pick_set_picture" : "pick_costume_picture"}">
      <img loading="lazy" src="${media(item.file)}" alt=""><span>Picture ${i + 1}${item.file === current ? " · Selected" : ""}</span>
    </button>`).join("")}</div></details>`;
}

function filmCastEditor(ctx, sc, libraryActors, busy) {
  const plates = [...(sc.plate?.earlier || []), ...(sc.plate?.candidates || [])].filter((x, i, all) => x.file && all.findIndex(y => y.file === x.file) === i);
  const selected3d = (ctx.locations3d || []).find(x => x.id === sc.set3d?.location_id)?.versions.find(v => v.version === sc.set3d?.version);
  const location3d = `<fieldset class="film-location3d"><legend>Saved 3D room</legend><label>Location and version <select data-location3d data-director-action="set_scene_location3d" ${busy ? "disabled" : ""}>
    <option value="">Use set pictures</option>${(ctx.locations3d || []).flatMap(loc => loc.versions.map(v => `<option value="${esc(loc.id + "@" + v.version)}" ${sc.set3d?.location_id === loc.id && sc.set3d?.version === v.version ? "selected" : ""}>${esc(loc.name)} · ${esc(v.version)}</option>`)).join("")}</select></label>
    ${sc.set3d ? `<label>Lighting <select data-location3d-light data-director-action="set_scene_location3d" ${busy ? "disabled" : ""}>${(selected3d?.lights || []).map(light => `<option ${light === sc.set3d.light ? "selected" : ""}>${esc(light)}</option>`).join("")}</select></label>
    <label>Prop state <select data-location3d-state data-director-action="set_scene_location3d" ${busy ? "disabled" : ""}>${(selected3d?.states || ["default"]).map(state => `<option value="${esc(state)}" ${state === (sc.set3d.prop_state || "default") ? "selected" : ""}>${esc(state.replaceAll("_", " "))}</option>`).join("")}</select></label>
    <div class="row">${(sc.cast || []).map(c => `<label>${esc(ctx.chars[c.id]?.name || c.id)} position <select data-mark3d="${esc(c.id)}" data-ui-only ${busy ? "disabled" : ""}>${Object.keys(selected3d?.marks || {}).map(mark => `<option value="${esc(mark)}" ${sc.set3d.marks?.[c.id] === mark ? "selected" : ""}>${esc(mark.split(".").slice(1).join(" "))}</option>`).join("")}</select></label>`).join("")}</div>
    <div class="row"><button type="button" data-location3d-marks data-director-action="set_scene_location3d" ${busy ? "disabled" : ""}>Save positions</button><button type="button" data-render3d data-director-action="render_plates" ${busy ? "disabled" : ""}>Render scene cameras</button></div>` : ""}
    <p class="small muted">Changing the room or camera keeps earlier pictures and takes in their history.</p></fieldset>`;
  return `<article class="card film-cast-scene" data-scene="${esc(sc.id)}"><h3>${esc(sc.title)}</h3>${location3d}<div class="scene-set">${sc.plate?.selected ? `<img src="${media(sc.plate.selected)}" data-zoom="${media(sc.plate.selected)}" alt="Empty set">` : `<div class="film-set-empty">No set picture yet</div>`}<div><p class="small"><b>Set:</b> ${esc(sc.location)}</p><p class="small"><b>Blocking:</b> ${esc(sc.blocking || "")}</p>
  ${filmPictureChoices(plates, sc.plate?.selected, "set") }
  <div class="row small"><label class="film-upload-button">Upload set picture<input type="file" accept="image/*" data-scene-upload="set" data-director-action="pick_set_picture" hidden></label><label>Image model <select data-set-image-model data-ui-only>${filmImageOptions(ctx, "")}</select></label><button data-redraw-set data-director-action="redraw_set" ${busy ? "disabled" : ""}>Generate set picture</button></div></div></div>
  <div class="film-cast-members">${(sc.cast || []).map(c => {
    const costumes = [...(c.costume_earlier || []), ...(c.costume_candidates || [])].filter((x, i, all) => x.file && all.findIndex(y => y.file === x.file) === i);
    const pos = (sc.positions || []).find(p => p.id === c.id)?.side || "center";
    const locked = !!ctx.chars[c.id]?.locked;
    return `<div class="film-cast-person" data-character="${esc(c.id)}"><h4>${esc(ctx.chars[c.id]?.name || c.id)}</h4><label>Wardrobe <input data-wardrobe value="${esc(c.wardrobe || "")}" data-director-action="edit_scene"></label>
      <label>Position <select data-position data-director-action="edit_scene">${["left", "center", "right"].map(x => `<option ${pos === x ? "selected" : ""}>${x}</option>`).join("")}</select></label>
      ${c.costume ? `<img class="film-costume-thumb" src="${media(c.costume)}" data-zoom="${media(c.costume)}" alt="${esc(ctx.chars[c.id]?.name || c.id)} costume">` : `<p class="muted small">No costume picture</p>`}
      ${filmPictureChoices(costumes, c.costume, "costume")}
      <div class="row small"><label class="film-upload-button">Upload costume<input type="file" accept="image/*" data-scene-upload="costume" data-director-action="pick_costume_picture" data-character-id="${esc(c.id)}" hidden></label><label>Image model <select data-costume-image-model data-ui-only>${filmImageOptions(ctx, "")}</select></label><button data-redress data-director-action="redress" ${busy ? "disabled" : ""}>Save &amp; generate costume</button><button data-identity-lock data-locked="${locked}" data-director-action="${locked ? "unlock_character" : "lock_character"}">${locked ? "Unlock identity" : "Lock identity"}</button></div>
    </div>`;
  }).join("")}</div>
  <div class="row small"><select data-library-actor data-director-action="cast_library_character"><option value="">Add library actor…</option>${libraryActors.map(a => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join("")}</select><input data-library-role data-director-action="cast_library_character" placeholder="Role name (optional)"><button data-cast-library data-director-action="cast_library_character" ${libraryActors.length ? "" : "disabled"}>Add to scene</button></div>
  </article>`;
}

async function tabFilm(el, ctx) {
  el._filmContext = ctx;
  const renderSeq = ++FILM_RENDER_SEQ;
  const f = ctx.e.film || { scenes: [] }, n = filmCounts(f), base = ctx.base;
  const standard = [["story", "Story"], ["cast", "Cast & sets"], ["beats", "Beats"], ["storyboard", "Storyboard"], ["video", "Video"], ["cut", "Cut"]];
  const workspace = FILM_WORKSPACE.get(base) || {standard: "story", advanced: "shots", beat: "", manualModels: new Map()};
  FILM_WORKSPACE.set(base, workspace);
  ctx.workspace = workspace;
  const advanced = FILM_ADVANCED.some(([key]) => key === ctx.filmSection);
  const sections = advanced ? FILM_ADVANCED : standard;
  const section = sections.some(([key]) => key === ctx.filmSection) ? ctx.filmSection : "story";
  const [running, , sets3d] = await Promise.all([GET("/api/jobs"), loadVideoModels(), GET("/api/locations3d").catch(() => ({locations: [], moves: []}))]);
  ctx.locations3d = sets3d.locations;
  ctx.cameraMoves = sets3d.moves;
  const busy = running.some((j) => j.kind === "film" && ["queued", "running"].includes(j.status) && j.params?.eid === ctx.eid && j.params?.sid === ctx.sid);
  workspace[advanced ? "advanced" : "standard"] = section;
  const shotRows = (f.scenes || []).flatMap(sc => sc.beats.map((beat, index) => ({sc, beat, index})));
  const savedCut = ["takes", "video"].includes(section) ? (await GET(`${base}/film/cut`)).cut : null;
  const filmRoute = key => `#/s/${encodeURIComponent(ctx.sid)}/e/${encodeURIComponent(ctx.eid)}/film/${key}`;
  const out = f.output || {};
  const pictureSources = [];
  const libraryActors = section === "cast" ? await GET("/api/character_library") : [];
  // Episode polling can start a second async render while the first one is waiting on /api/jobs.
  // Never let the stale render replace the current tab or leave it without its click handlers.
  if (renderSeq !== FILM_RENDER_SEQ || !el.isConnected || !document.querySelector("#tab")?.isSameNode(el)) return;
  for (const sc of f.scenes || []) for (const beat of sc.beats || []) {
    if (beat.keyframe?.selected) pictureSources.push({ file: beat.keyframe.selected, label: `${beat.id} · selected picture` });
  }
  for (const char of Object.values(ctx.chars || {})) for (const file of char.refs || []) {
    pictureSources.push({ file, label: `${char.name} · ${file.split("/").pop()}` });
  }
  const defaultVideoEngine = ctx.d.bible?.style?.film_video || "ltx";
  el.innerHTML = `
    <div class="film-mode-switch" role="group" aria-label="Film workspace">
      <a data-film-link href="${filmRoute(workspace.standard)}" ${advanced ? "" : 'aria-current="true"'}>Film</a>
      <a data-film-link href="${filmRoute(workspace.advanced)}" ${advanced ? 'aria-current="true"' : ""}>Advanced</a>
    </div>
    <nav class="film-sections ${advanced ? "film-sections-advanced" : ""}" aria-label="Film sections">${sections.map(([key, label]) => `<a data-film-link href="${filmRoute(key)}" class="${key === section ? "on" : ""}" ${key === section ? 'aria-current="page"' : ""}>${label}</a>`).join("")}</nav>
    ${section === "story" ? `<section class="card film-brief">
      <h2>What happens</h2>
      <p class="muted small">Write the film in a few sentences: who, where, what they do, how they react. The planner splits it into beats: moments
        you could photograph. Every beat gets a picture that must pass yes/no checks ("is she looking at him?") before any video is made,
        and the video only moves from one approved picture to the next. Models are selected in Style & props.</p>
      <textarea id="film-brief" data-director-action="edit_film" rows="5" placeholder="Maryam sips coffee in her kitchen. Hakon walks in behind her in a pink sports bra...">${esc(f.brief || ctx.e.story || "")}</textarea>
      <div class="row" style="margin-top:8px"><button id="film-plan" data-director-action="plan_film" ${busy ? "disabled" : ""}>${f.scenes?.length ? "Re-plan beats" : "Plan beats"}</button>
        <button class="primary" id="film-make" data-director-action="make_film" ${busy ? "disabled" : ""}>Make film</button>
        <span class="muted small grow">${busy ? "Working… progress is in Activity." : "Make film runs everything: plan, pictures, checks, video, music and the cut."}</span></div>
      <label class="row small" style="margin-top:8px"><input type="checkbox" id="film-control" data-director-action="set_director_control" ${f.director_control !== false ? "checked" : ""}>
        The Director has full control: it applies its own changes and starts the jobs itself (ask it in the Director panel, any language).</label>
    </section>` : ""}
    ${section === "storyboard" ? `<section class="film-storyboard"><h2>Storyboard</h2>${f.storyboard ? `
      <img src="${media(f.storyboard)}" data-zoom="${media(f.storyboard)}" alt="Storyboard: every beat's picture in order">
      <div class="row small"><a href="${media(f.storyboard)}" download>storyboard.jpg</a><span class="muted">Made again whenever pictures change.</span></div>` : `<p class="muted">The storyboard appears here when the beats have pictures.</p>`}
      ${f.animatic?.file ? `<h2>Animatic · ${fmtSec(f.animatic.seconds || 0)}</h2><video class="film-video" playsinline preload="metadata" controls src="${media(f.animatic.file)}"></video><a href="${media(f.animatic.file)}" download>animatic.mp4</a>` : `<p class="muted">Build a cheap preview from the approved stills, beat durations, and any existing voice or music.</p>`}
      <div class="row"><button id="film-animatic" data-director-action="make_animatic" ${busy || !n.beats ? "disabled" : ""}>Make stills animatic</button></div></section>` : ""}
    ${(section === "cut" || section === "timeline") ? `<section class="card film-cut-panel"><h2>${section === "timeline" ? "Timeline" : "Cut"}</h2><p class="muted small">Arrange beat clips, set in/out points and gaps, place dialogue, music and titles, then export.</p><div id="film-cut-editor">Loading Film cut…</div></section>` : ""}
    ${section === "cast" ? `<section class="film-scene-list"><h2>Cast &amp; sets</h2><p><a href="#/location-renders">3D room renders and logs</a></p>${f.scenes?.length ? `
      <div class="film-card-grid">${f.scenes.map(sc => `<button type="button" class="film-browse-card" data-film-open="${esc(sc.id)}" data-ui-only aria-haspopup="dialog">
        ${sc.plate?.selected ? `<img loading="lazy" src="${media(sc.plate.selected)}" alt="">` : `<span class="film-card-placeholder" aria-hidden="true">${ic("image")}</span>`}
        <span><strong>${esc(sc.title)}</strong><small>${(sc.cast || []).length} cast</small></span></button>`).join("")}</div>`
      : '<p class="muted">Plan the story to see its cast and sets.</p>'}</section>` : ""}
    ${(f.scenes || []).some((sc) => sc.beats.some((b) => b.keyframe?.status === "stuck")) && !busy ? `<div class="notice row" role="status"><span class="grow">The film stopped at a beat that could not pass its checks. The Director has explained why and suggests how to go on.</span><button id="film-ask" data-ui-only>Open the Director</button></div>` : ""}
    ${section === "beats" && f.scenes?.length ? `<div class="card row film-steps">
      <span class="chip ${n.passed === n.beats ? "good" : "accent"}">pictures ${n.passed}/${n.beats} passed</span>
      ${n.failing ? `<span class="chip bad">${n.failing} failing</span>` : ""}
      <span class="chip ${n.clipsDone === n.clips ? "good" : ""}">video ${n.clipsDone}/${n.clips}</span>
      <span class="grow"></span>
      <button id="film-kf" data-director-action="draw_pictures" ${busy ? "disabled" : ""}>Draw pictures</button>
      </div>` : ""}
    ${["beats", "shots", "video", "takes", "storyboard"].includes(section) ? `
      ${f.scenes?.length ? f.scenes.map(sc => `<section class="film-scene" data-scene="${esc(sc.id)}"><h2>${esc(sc.title)}</h2>
        ${section === "beats" ? `<details class="beat-scene-context"><summary>Set &amp; blocking</summary>
          <p class="small"><b>Set:</b> ${esc(sc.location)} · ${esc(sc.blocking || "")}</p></details>` : ""}
        <div class="film-card-grid">${sc.beats.map((b, i) => filmBrowseCard(b, i, section)).join("")}</div>
      </section>`).join("") : '<p class="muted">Plan the story to add beats.</p>'}
      ${section === "video" ? `<button id="film-clips" data-director-action="make_videos" ${busy || !n.beats ? "disabled" : ""}>Make videos</button>` : ""}` : ""}
    ${["beats", "shots", "video", "takes", "cast", "storyboard"].includes(section) ? `<div class="film-editor-overlay" hidden data-film-editor role="dialog" aria-modal="true" aria-labelledby="film-editor-title">
        <div class="film-editor-panel"><header class="film-editor-head"><div><h2 id="film-editor-title"></h2><small data-film-job-status role="status" hidden></small></div><div class="film-editor-actions"><button type="button" data-film-activity data-ui-only aria-controls="jobs">Activity</button><button type="button" data-film-close data-ui-only>Close</button></div></header><div data-film-editor-body></div></div>
      </div>` : ""}`;

  const editor = el.querySelector("[data-film-editor]");
  let launcher;
  function openEditor(id, focus = true) {
    const row = shotRows.find(({beat}) => beat.id === id);
    const scene = section === "cast" && f.scenes.find(item => item.id === id);
    if (!editor || (!row && !scene)) return;
    if (scene) workspace.scene = id;
    else workspace.beat = id;
    workspace.editor = section;
    const video = section === "takes" || section === "video";
    editor.querySelector("h2").textContent = scene ? scene.title : `${video ? "Takes" : section === "shots" ? "Shot" : "Beat"} ${row.index + 1} · ${row.sc.title}`;
    editor.querySelector("[data-film-editor-body]").innerHTML = scene ? filmCastEditor(ctx, scene, libraryActors, busy)
      : video ? filmTakePanel(ctx, row.beat, savedCut, busy)
      : beatCard(ctx, row.sc, row.beat, row.index, pictureSources.filter(item => item.file !== row.beat.keyframe?.selected), section === "shots", busy);
    for (const child of el.children) if (child !== editor) child.inert = true;
    editor.hidden = false;
    if (typeof enhanceBeatNavigation === "function") enhanceBeatNavigation(editor);
    syncActivityControls();
    updateFilmEditorProgress(running);
    if (focus) editor.querySelector("[data-film-close]").focus();
    if (workspace.openDialogue) {
      workspace.openDialogue = false;
      const details = editor.querySelector("[data-beat-dialogue]");
      if (details) {
        details.open = true;
        details.querySelector("summary").focus();
        details.scrollIntoView({block: "center"});
      }
    }
  }
  async function closeEditor() {
    if (App.dirty && !(await ask("Discard unsaved changes in this editor?", "Discard changes"))) return;
    App.dirty = false;
    workspace.editor = "";
    editor.hidden = true;
    editor.querySelector("[data-film-editor-body]").replaceChildren();
    for (const child of el.children) child.inert = false;
    (launcher || el.querySelector(`[data-film-open="${CSS.escape(section === "cast" ? workspace.scene : workspace.beat)}"]`))?.focus();
  }
  if (editor && workspace.editor === section) openEditor(section === "cast" ? workspace.scene : workspace.beat);
  if (editor) editor.onkeydown = event => {
    if (event.key === "Escape" && !event.defaultPrevented && $("#modal").classList.contains("hidden") && !$("#lightbox").classList.contains("on")) {
      event.stopPropagation();
      closeEditor();
    }
    if (event.key === "Tab" && !document.body.classList.contains("activity-open")) {
      const controls = [...editor.querySelectorAll("button, input, textarea, select, a[href], summary, video[controls]")]
        .filter(node => !node.disabled && node.getClientRects().length && !(node.closest("details:not([open])") && !node.matches("summary")));
      if (event.shiftKey && document.activeElement === controls[0]) { event.preventDefault(); controls.at(-1)?.focus(); }
      else if (!event.shiftKey && document.activeElement === controls.at(-1)) { event.preventDefault(); controls[0]?.focus(); }
    }
  };

  const job = async (step, body = {}) => {
    const changedBrief = step === "make" && body.brief && body.brief.trim() !== (f.brief || "").trim();
    const vivixPlanMayChange = defaultVideoEngine === "vivix" || (f.scenes || []).some(sc => sc.beats.some(b => b.engine === "vivix"));
    if (changedBrief && vivixPlanMayChange)
      return toast("Re-plan the beats first. A changed plan can change the Vivix clip count, so Film must quote the new total before rendering.", true);
    if (step === "clips" || step === "make") {
      if (defaultVideoEngine === "vivix" && step === "make" && !f.scenes?.length)
        return toast("Plan the beats first so Film can quote the credit total.", true);
      if (vivixPlanMayChange) {
        let quote;
        try { quote = await POST(`${base}/film/credit-quote`, { ...body, step }); }
        catch (err) { return toast(String(err.message || err), true); }
        if (quote.required && !(await ask(`This job may use up to ${Number(quote.total_credits).toLocaleString()} OpenArt credits: ${quote.clips} Vivix clip(s), ${Number(quote.credits_per_clip).toLocaleString()} credits each, up to ${quote.max_attempts_per_clip} attempt(s) per clip. No render starts unless you approve.`, `Approve up to ${Number(quote.total_credits).toLocaleString()} credits`, true))) return;
        if (quote.required) { body.credit_approved = true; body.credit_quote_id = quote.quote_id; }
      }
    }
    try { await POST(`${base}/film/${step}`, body); toast("Started. Progress is in Activity."); pollJobs(); route(); }
    catch (err) { toast(String(err.message || err), true); }
  };
  const saveBrief = () => POST(`${base}/film_edit`, { brief: $("#film-brief").value });
  $("#film-ask")?.addEventListener("click", () => { if (!Director.open) $("#director-toggle")?.click(); });
  if ($("#film-control")) $("#film-control").onchange = async (ev) => {
    await POST(`${base}/film_edit`, { director_control: ev.target.checked });
    toast(ev.target.checked ? "The Director now applies its changes itself." : "The Director's changes wait for your Apply.");
  };
  if ($("#film-plan")) $("#film-plan").onclick = async () => {
    if (f.scenes?.length && !(await ask("Re-plan the beats? Pictures and video made so far are replaced.", "Re-plan", true))) return;
    await saveBrief(); job("plan", { brief: $("#film-brief").value });
  };
  if ($("#film-make")) $("#film-make").onclick = async () => {
    const brief = $("#film-brief").value.trim();
    const changed = brief !== (f.brief || "").trim();
    if (!brief) return toast("Write what happens first", true);
    job("make", changed || !f.scenes?.length ? { brief } : {});
  };
  if ($("#film-kf")) $("#film-kf").onclick = () => job("keyframes");
  if ($("#film-clips")) $("#film-clips").onclick = () => job("clips");
  if ($("#film-cut")) $("#film-cut").onclick = () => job("cut");
  if ($("#film-animatic")) $("#film-animatic").onclick = () => job("animatic");
  if (section === "cut" || section === "timeline") mountFilmCutEditor($("#film-cut-editor"), ctx, section === "timeline").catch(error => toast(String(error.message || error), true));
  el.onchange = async (e) => {
    const t = e.target;
    const selectedBeat = t.closest("[data-beat]");
    if (selectedBeat?.dataset.beat) workspace.beat = selectedBeat.dataset.beat;
    if (selectedBeat && t.matches('[data-f="image_model"], [data-manual-video-model], [data-lip-audio], [data-lip-start]')) {
      const id = selectedBeat.dataset.beat;
      const models = workspace.manualModels.get(id) || {};
      const key = t.matches("[data-lip-audio]") ? "audio" : t.matches("[data-lip-start]") ? "start" :
        t.matches("[data-manual-video-model]") ? "video" : "image";
      models[key] = t.value;
      workspace.manualModels.set(id, models);
      if (key === "video") selectedBeat.querySelector("[data-sync-audio]").hidden =
        !["infinitetalk", "ltx_lipsync"].includes(t.value || defaultVideoEngine);
      if (key === "audio") selectedBeat.querySelector("[data-lip-offset]").hidden = t.value !== "soundtrack";
      return;
    }
    if (t.matches("[data-f-pose]")) {
      const picker = t.closest(".pose-picker");
      picker.querySelector("[data-current-pose]").innerHTML = poseChoice(...FILM_POSES.find(([value]) => value === t.value));
      return;
    }
    if (t.matches("[data-pose-upload]") && t.files?.[0])
      return updateCustomPose(t.closest("[data-beat]"), base, t.files[0]);
    const sceneCard = t.closest("[data-scene]");
    if (sceneCard && t.matches("[data-location3d], [data-location3d-light], [data-location3d-state]")) {
      const [location_id, version] = sceneCard.querySelector("[data-location3d]").value.split("@");
      const saved = ctx.locations3d.find(x => x.id === location_id)?.versions.find(x => x.version === version);
      const requestedLight = sceneCard.querySelector("[data-location3d-light]")?.value;
      const state = sceneCard.querySelector("[data-location3d-state]")?.value;
      try {
        await POST(`${base}/film/scene/${encodeURIComponent(sceneCard.dataset.scene)}/location3d`,
          {location_id, version, light: saved?.lights.includes(requestedLight) ? requestedLight : saved?.lights[0],
           prop_state: saved?.states?.includes(state) ? state : "default"});
        App.dirty = false; toast(location_id ? "3D room selected. Render its cameras next." : "Set pictures restored."); route();
      } catch (err) { toast(String(err.message || err), true); route(); }
      return;
    }
    if (sceneCard && t.matches("[data-position]")) {
      const positions = [...sceneCard.querySelectorAll("[data-character]")].map(x => ({ id: x.dataset.character, side: x.querySelector("[data-position]").value }));
      try { await POST(`${base}/film_edit`, { scene: sceneCard.dataset.scene, set: { positions } }); App.dirty = false; toast("Blocking position saved."); }
      catch (err) { toast(String(err.message || err), true); route(); }
    }
    if (sceneCard && t.matches("[data-scene-upload]") && t.files?.[0]) {
      const fd = new FormData(); fd.append("file", t.files[0]); fd.append("kind", t.dataset.sceneUpload);
      if (t.dataset.characterId) fd.append("character_id", t.dataset.characterId);
      try { await FORM(`${base}/film/scene/${encodeURIComponent(sceneCard.dataset.scene)}/picture`, fd); toast("Picture uploaded and selected."); route(); }
      catch (err) { toast(String(err.message || err), true); }
    }
    if (t.matches("[data-motion-upload]") && t.files?.[0]) {
      const card = t.closest("[data-beat]"), fd = new FormData(); fd.append("file", t.files[0]);
      try {
        const result = await FORM(`${base}/film/beat/${encodeURIComponent(card.dataset.beat)}/motion`, fd);
        if (result.file) toast("Motion reference attached.");
      } catch (error) { toast(String(error.message || error), true); }
      t.value = "";
      return;
    }
    if (t.matches("[data-picture-upload]") && t.files?.[0]) {
      const card = t.closest("[data-beat]"), fd = new FormData(); fd.append("file", t.files[0]);
      try { await FORM(`${base}/film/${encodeURIComponent(card.dataset.beat)}/picture`, fd); toast("Picture uploaded. Approve it before making video."); route(); }
      catch (err) { toast(String(err.message || err), true); }
    }
  };
  el.onclick = async (e) => {
    const t = e.target;
    const link = t.closest("[data-film-link]");
    if (link && !e.metaKey && !e.ctrlKey && !e.shiftKey && !e.altKey) {
      e.preventDefault();
      if (!App.dirty || await ask("Discard unsaved changes before switching views?", "Discard changes")) {
        App.dirty = false;
        location.hash = link.hash;
      }
      return;
    }
    const open = t.closest("[data-film-open]");
    if (open) { launcher = open; return openEditor(open.dataset.filmOpen); }
    if (t.closest("[data-film-activity]")) return toggleJobs();
    if (t === editor || t.closest("[data-film-close]")) return closeEditor();
    const activeBeat = t.closest("[data-beat]");
    if (activeBeat) workspace.beat = activeBeat.dataset.beat;
    if (t.dataset.zoom) return zoom(t.dataset.zoom);
    const sceneCard = t.closest("[data-scene]");
    if (sceneCard && t.closest("[data-location3d-marks]")) {
      const [location_id, version] = sceneCard.querySelector("[data-location3d]").value.split("@");
      const marks = Object.fromEntries([...sceneCard.querySelectorAll("[data-mark3d]")].map(x => [x.dataset.mark3d, x.value]));
      try {
        await POST(`${base}/film/scene/${encodeURIComponent(sceneCard.dataset.scene)}/location3d`,
          {location_id, version, light: sceneCard.querySelector("[data-location3d-light]").value,
           prop_state: sceneCard.querySelector("[data-location3d-state]").value, marks});
        App.dirty = false; toast("Actor positions saved."); route();
      } catch (err) { toast(String(err.message || err), true); }
      return;
    }
    if (sceneCard && t.closest("[data-render3d]")) {
      try { await POST(`${base}/film/3d/render`, {scene_id: sceneCard.dataset.scene}); toast("Camera renders queued."); route(); }
      catch (err) { toast(String(err.message || err), true); }
      return;
    }
    if (activeBeat && t.closest("[data-camera3d-save]")) {
      const current = f.scenes.flatMap(sc => sc.beats).find(b => b.id === activeBeat.dataset.beat);
      const name = activeBeat.querySelector("[data-camera3d-name]").value;
      const camera = {...(name === (current?.camera?.name || "") ? current?.camera || {} : {}),
        preset: activeBeat.querySelector("[data-camera3d-move]").value};
      if (name) camera.name = name; else delete camera.name;
      const look = activeBeat.querySelector("[data-camera3d-look]").value;
      if (look) camera.look_key = look; else delete camera.look_key;
      try {
        await POST(`${base}/film/beat/${encodeURIComponent(activeBeat.dataset.beat)}/camera3d`, {camera});
        await POST(`${base}/film/3d/render`, {beat_ids: [activeBeat.dataset.beat]});
        App.dirty = false; toast("Camera solved; rendering its plates."); route();
      } catch (err) { toast(String(err.message || err), true); route(); }
      return;
    }
    const scenePicture = t.closest("[data-scene-picture]");
    if (sceneCard && scenePicture) {
      const file = scenePicture.dataset.scenePicture;
      const edit = scenePicture.dataset.pictureKind === "set" ? {plate: file}
        : {costume_picture: {id: scenePicture.closest("[data-character]").dataset.character, file}};
      try { await POST(`${base}/film_edit`, {scene: sceneCard.dataset.scene, ...edit}); App.dirty = false; return route(); }
      catch (error) { return toast(String(error.message || error), true); }
    }
    if (sceneCard && t.closest("[data-cast-library]")) {
      const library_id = sceneCard.querySelector("[data-library-actor]").value;
      if (!library_id) return toast("Choose an actor from the library", true);
      try { await POST(`${base}/film/${encodeURIComponent(sceneCard.dataset.scene)}/cast`, { library_id, role: sceneCard.querySelector("[data-library-role]").value }); toast("Actor added to the scene."); return route(); }
      catch (err) { return toast(String(err.message || err), true); }
    }
    if (sceneCard && t.closest("[data-redraw-set]")) {
      const button = t.closest("[data-redraw-set]");
      button.disabled = true;
      try {
        const started = await startImageJobWithApproval(`${base}/film/manual-image/quote`, `${base}/film/manual-image`,
          {scene: sceneCard.dataset.scene, source: sceneCard.querySelector("[data-set-image-model]").value || filmProjectImage(ctx)});
        if (started) return route();
      } finally { button.disabled = false; }
      return;
    }
    if (sceneCard && t.closest("[data-redress]")) {
      const person = t.closest("[data-character]"), cid = person.dataset.character;
      const button = t.closest("[data-redress]");
      button.disabled = true;
      try {
        await POST(`${base}/film_edit`, { scene: sceneCard.dataset.scene, costume: { id: cid, wardrobe: person.querySelector("[data-wardrobe]").value } });
        App.dirty = false;
        const started = await startImageJobWithApproval(`${base}/film/manual-image/quote`, `${base}/film/manual-image`,
          {scene: sceneCard.dataset.scene, character: cid, source: person.querySelector("[data-costume-image-model]").value || filmProjectImage(ctx)});
        if (started) return route();
      } catch (err) { return toast(String(err.message || err), true); }
      finally { button.disabled = false; }
      return;
    }
    if (sceneCard && t.closest("[data-identity-lock]")) {
      const person = t.closest("[data-character]"), lock = t.dataset.locked !== "true";
      try { await POST(`/api/s/${encodeURIComponent(ctx.sid)}/elements/lock`, { kind: "character", id: person.dataset.character, locked: lock }); toast(lock ? "Identity locked." : "Identity unlocked."); return route(); }
      catch (err) { return toast(String(err.message || err), true); }
    }
    const card = t.closest("[data-beat]");
    if (!card) return;
    const bid = card.dataset.beat;
    if (t.closest("[data-open-beat-editor]")) return openBeatGeneration(ctx, bid);
    const preview = t.closest("[data-take-preview]");
    if (preview) {
      for (const button of card.querySelectorAll("[data-take-preview]"))
        button.setAttribute("aria-pressed", String(button === preview));
      const player = card.querySelector("[data-take-other]");
      const use = card.querySelector("[data-clip-pick]");
      const selected = preview.dataset.takePreview === player.dataset.selected;
      player.hidden = selected;
      if (selected) { player.removeAttribute("src"); player.load(); }
      else player.src = media(preview.dataset.takePreview);
      use.dataset.clipPick = preview.dataset.takePreview;
      use.hidden = selected;
      return;
    }
    const useTake = t.closest("[data-clip-pick]");
    if (useTake) {
      try { await POST(`${base}/film_edit`, { beat: bid, pick_clip: useTake.dataset.clipPick }); toast("Selected take updated."); return route(); }
      catch (error) { return toast(String(error.message || error), true); }
    }
    if (t.closest("[data-song-take]")) {
      if (await ask("Generate a local singing take from the saved cut’s soundtrack window? The current cut keeps its existing take.", "Generate singing take"))
        return job("sing-take", {beat: bid});
      return;
    }
    if (t.closest("[data-take-replace]")) {
      if (!(await ask("Replace this cut segment with the selected take? The cut keeps its length and uses the selected take's in point.", "Replace in cut"))) return;
      try {
        await POST(`${base}/film/cut/replace-take`, {beat: bid, revision: savedCut.revision});
        toast("Take replaced in cut. Render the cut to export it.");
        return route();
      } catch (error) { return toast(String(error.message || error), true); }
    }
    if (t.closest("[data-take-lock], [data-take-trim]")) {
      try {
        const lock = t.closest("[data-take-lock]");
        const change = lock ? {take_lock: lock.dataset.takeLock === "on"} :
          {take_trim: ["in", "out"].map(key => card.querySelector(`[data-take-${key}]`).value)};
        await POST(`${base}/film_edit`, {beat: bid, ...change});
        toast(lock ? "Take lock saved." : "Take trim saved.");
        return route();
      } catch (error) { return toast(String(error.message || error), true); }
    }
    if (t.closest("[data-edit-beat-dialogue]")) {
      const details = card.querySelector("[data-beat-dialogue]");
      if (!details) {
        workspace.openDialogue = true;
        return openBeatGeneration(ctx, bid);
      }
      card.querySelector(".beat-edit").open = true;
      details.open = true;
      details.querySelector("summary").focus();
      details.scrollIntoView({block: "center"});
      return;
    }
    if (t.closest("[data-line-add]")) {
      const visible = [...card.querySelectorAll("[data-visible-cast]:checked")].map(input => input.value);
      card.querySelector("[data-beat-lines]").insertAdjacentHTML("beforeend", beatDialogueRow(ctx.chars, {}, visible));
      App.dirty = true;
      return;
    }
    if (t.closest("[data-line-remove]")) {
      t.closest("[data-beat-line]").remove();
      App.dirty = true;
      return;
    }
    if (t.closest("[data-pose-remove]")) return updateCustomPose(card, base);
    if (t.closest("[data-use-picture]")) {
      const file = t.closest("[data-use-picture]").dataset.usePicture;
      if (!file) return toast("Choose a picture first", true);
      try { await POST(`${base}/film_edit`, { beat: bid, use: file }); toast("Picture added and approved."); return route(); }
      catch (err) { return toast(String(err.message || err), true); }
    }
    if (t.closest("[data-approve-picture]")) {
      try { await POST(`${base}/film_edit`, { beat: bid, approve: true }); toast("Picture approved as is."); return route(); }
      catch (err) { return toast(String(err.message || err), true); }
    }
    const pickBtn = t.closest("[data-pick]");
    if (pickBtn) {
      await POST(`${base}/film_edit`, { beat: bid, select: pickBtn.dataset.pick });
      toast("Picture chosen. Make the video again for the clips that use it.");
      return route();
    }
    if (t.closest("[data-save-video-model]")) {
      const engine = card.querySelector("[data-manual-video-model]").value;
      try { await POST(`${base}/film_edit`, {beat: bid, set: {engine}}); toast("Shot video default saved."); }
      catch (error) { toast(String(error.message || error), true); }
      return;
    }
    const generate = t.closest("[data-remake]");
    if (generate) {
      generate.disabled = true;
      try {
        const model = card.querySelector("[data-manual-video-model]").value || defaultVideoEngine;
        const body = {beat: bid, model};
        if (["infinitetalk", "ltx_lipsync"].includes(model)) {
          body.audio_source = card.querySelector("[data-lip-audio]").value;
          const start = card.querySelector("[data-lip-start]");
          if (body.audio_source === "soundtrack" && start.value) {
            if (!start.checkValidity()) return toast("Enter a valid soundtrack start time.", true);
            body.audio_start = Number(start.value);
          }
        }
        if (App.dirty && card.querySelector(".beat-edit")) await saveBeatEdits(ctx, card);
        const started = await filmGenerateVideo(base, body);
        if (started) return route();
      } catch (error) { toast(String(error.message || error), true); }
      finally { generate.disabled = false; }
    }
  };
  App.refreshers.push(route);
}
