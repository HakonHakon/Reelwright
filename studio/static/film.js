// Reelwright - Film tab: the beat film. Write what happens -> beats -> checked keyframes -> video -> cut.
"use strict";

const FILM_FRAMINGS = ["wide", "full", "medium", "medium close-up", "close-up"];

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
  return (facts || []).map((f) => `${f.who} -> ${f.looks_at || "-"}${f.feeling ? ": " + f.feeling : ""}${f.where ? " @ " + f.where : ""}`).join("\n");
}

function textToFacts(text) {
  return text.split("\n").map((l) => {
    const [head, ...rest] = l.split("@");
    const m = head.match(/^\s*([\w-]+)\s*->\s*([\w-]*)\s*(?::\s*(.*))?$/);
    return m && { who: m[1], looks_at: m[2] === "-" ? "" : m[2], feeling: (m[3] || "").trim(), where: rest.join("@").trim() };
  }).filter(Boolean);
}

function textToChecks(text) {
  return text.split("\n").map((l) => l.trim()).filter(Boolean).map((l) => {
    const m = l.match(/^(yes|no)\s*[:\-]\s*(.+)$/i);
    return m ? { q: m[2].trim(), expect: m[1].toLowerCase() === "yes" } : { q: l, expect: true };
  });
}

function beatCard(ctx, sc, b, i, pictureSources) {
  const kf = b.keyframe || {}, sel = (kf.candidates || []).find((c) => c.file === kf.selected);
  const pictures = [...(kf.earlier || []), ...(kf.candidates || [])].filter((c, n, all) => c.file && all.findIndex((x) => x.file === c.file) === n);
  const defaultEngine = ctx.d.bible?.style?.film_video || "ltx";
  const engineLabel = defaultEngine === "vivix" ? "Vivix W1 · 25 credits/clip" : defaultEngine === "wan" ? "Wan 2.2 · local" : "LTX-2.3 · local";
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
    <div class="beat-body">
      <div class="beat-pic">${kf.selected ? `<img src="${media(kf.selected)}" data-zoom="${media(kf.selected)}" alt="Keyframe ${i + 1}">` : `<div class="beat-empty">no picture yet</div>`}</div>
      <div class="beat-info">
        <ul class="beat-checks">${checks}${Object.entries(sel?.likeness || {}).map(([id, v]) => `<li class="${v >= 0.3 ? "ok" : "no"}">${v >= 0.3 ? "✓" : "✗"} Face: ${esc(ctx.chars[id]?.name || id)} (${v.toFixed(2)})</li>`).join("")}</ul>
        <div class="small muted">Video: ${esc(move)}${b.motion ? ` · ${esc(b.motion)}` : ""}</div>
        ${(b.director_notes || []).slice(-2).map((n) => `<div class="small director-note"><b>Director:</b> ${esc(n.diagnosis)}${n.give_up && n.question ? ` <b>${esc(n.question)}</b>` : ""}${n.changed ? ` <span class="muted">Restaged ${n.changed.start_from === "set" ? "from the empty set" : "from the previous picture"}.</span>` : ""}</div>`).join("")}
        ${(b.dialogue || []).map((d) => `<div class="small">🗨 <b>${esc(ctx.chars[d.speaker]?.name || d.speaker)}</b>: ${esc(d.line)}</div>`).join("")}
      </div>
    </div>
    ${pictures.length ? `<details class="beat-cands"><summary>${pictures.length} pictures in history · choose one</summary>
      <div class="film-cand-row">${pictures.map((c) => `<button class="film-cand ${c.file === kf.selected ? "on" : ""} ${c.passed ? "pass" : "fail"}" data-pick="${esc(c.file)}" data-director-action="pick_picture" title="${esc(c.manual ? "manual picture" : c.passed ? "passed checks" : "checks did not pass")}"><img src="${media(c.file)}" alt=""><span>${c.file === kf.selected ? "✓" : c.manual ? "M" : c.passed ? "✓" : "✗"}</span></button>`).join("")}</div></details>` : ""}
    <div class="row small beat-picture-actions"><label class="film-upload-button">Upload picture<input type="file" accept="image/*" data-picture-upload data-director-action="use_picture" hidden></label>
      <select data-picture-source data-director-action="use_picture" aria-label="Use picture from another beat or cast photo"><option value="">Use another picture…</option>${pictureSources.map((x) => `<option value="${esc(x.file)}">${esc(x.label)}</option>`).join("")}</select>
      <button class="small" data-use-picture data-director-action="use_picture" ${pictureSources.length ? "" : "disabled"}>Use picture</button>
      ${kf.selected && !kf.approved ? `<button class="small" data-approve-picture data-director-action="approve_picture">Approve as is</button>` : ""}</div>
    <details class="beat-edit"><summary>Edit beat</summary>
      <div class="form-grid">
        <div class="full"><label>What happens</label><input data-f="text" data-director-action="edit_beat" value="${esc(b.text || "")}"></div>
        <div class="full"><label>Picture (an edit of the previous picture${b.cut ? "; this beat starts a new shot" : ""})</label><textarea data-f="frame_prompt" data-director-action="edit_beat" rows="3">${esc(b.frame_prompt || "")}</textarea></div>
        <div class="full"><label>Each person, one per line: <code>maryam -&gt; hakon: shocked @ by the counter on the RIGHT</code> (eyes on whom: feeling @ where; <code>-</code> for nobody)</label><textarea data-f="facts" data-director-action="edit_beat" rows="2">${esc(factsToText(b.facts))}</textarea></div>
        <div class="full"><label>Other checks, one per line: <code>yes: question</code> or <code>no: question</code></label><textarea data-f="checks" data-director-action="edit_beat" rows="3">${esc(checksToText(b.checks))}</textarea></div>
        <div class="full"><label>Movement in the video that starts here</label><textarea data-f="motion" data-director-action="edit_beat" rows="2">${esc(b.motion || "")}</textarea></div>
        <div><label>Seconds</label><input data-f="duration" data-director-action="edit_beat" type="number" min="0" max="5" step="0.5" value="${b.duration || 0}"></div>
        <div><label>Start from</label><select data-f="start_from" data-director-action="edit_beat"><option value="previous" ${b.start_from !== "set" ? "selected" : ""}>the previous picture</option><option value="set" ${b.start_from === "set" ? "selected" : ""}>the empty set (a full restaging)</option></select></div>
        <div><label>Framing</label><select data-f="framing" data-director-action="edit_beat">${FILM_FRAMINGS.map((x) => `<option ${x === b.framing ? "selected" : ""}>${x}</option>`).join("")}</select></div>
        <div><label>Video engine</label><select data-engine data-director-action="set_beat_engine"><option value="" ${!b.engine ? "selected" : ""}>Project default · ${engineLabel}</option>${["ltx", "wan", "vivix"].map((x) => `<option value="${x}" ${b.engine === x ? "selected" : ""}>${x === "ltx" ? "LTX-2.3 · local" : x === "wan" ? "Wan 2.2 · local" : "Vivix W1 · 25 credits/clip"}</option>`).join("")}</select></div>
        <div class="full row"><button data-save data-director-action="edit_beat">Save</button><button data-redraw data-director-action="redraw_beat">Save and redraw from here</button><button data-remake data-director-action="remake_beat_video" ${kf.selected ? "" : "disabled"}>Remake this video</button></div>
        <details class="full beat-pose"><summary>Pose map</summary>${b.pose_map ? `<img src="${media(b.pose_map)}" alt="Pose map for ${esc(b.id)}">` : `<p class="muted small">A pose map appears after this beat is staged.</p>`}</details>
      </div></details>
  </article>`;
}

async function tabFilm(el, ctx) {
  const f = ctx.e.film || { scenes: [] }, n = filmCounts(f), base = ctx.base;
  const sections = [["story", "Story"], ["cast", "Cast & sets"], ["beats", "Beats"], ["storyboard", "Storyboard"], ["video", "Video"], ["cut", "Cut"]];
  const section = sections.some(([key]) => key === ctx.filmSection) ? ctx.filmSection : "story";
  const busy = (await GET("/api/jobs")).some((j) => j.kind === "film" && ["queued", "running"].includes(j.status) && j.params?.eid === ctx.eid && j.params?.sid === ctx.sid);
  const out = f.output || {};
  const pictureSources = [];
  const libraryActors = section === "cast" ? await GET("/api/character_library") : [];
  for (const sc of f.scenes || []) for (const beat of sc.beats || []) {
    if (beat.keyframe?.selected) pictureSources.push({ file: beat.keyframe.selected, label: `${beat.id} · selected picture` });
  }
  for (const char of Object.values(ctx.chars || {})) for (const file of char.refs || []) {
    pictureSources.push({ file, label: `${char.name} · ${file.split("/").pop()}` });
  }
  const defaultVideoEngine = ctx.d.bible?.style?.film_video || "ltx";
  el.innerHTML = `
    <nav class="film-sections" aria-label="Film sections">${sections.map(([key, label]) => `<a href="#/s/${encodeURIComponent(ctx.sid)}/e/${encodeURIComponent(ctx.eid)}/film/${key}" class="${key === section ? "on" : ""}" ${key === section ? 'aria-current="page"' : ""}>${label}</a>`).join("")}</nav>
    ${section === "story" ? `<section class="card film-brief">
      <h2>What happens</h2>
      <p class="muted small">Write the film in a few sentences: who, where, what they do, how they react. The planner splits it into beats: moments
        you could photograph. Every beat gets a picture that must pass yes/no checks ("is she looking at him?") before any video is made,
        and the video only moves from one approved picture to the next. Everything runs on this PC.</p>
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
    ${section === "cut" ? `<section class="card film-cut-panel"><h2>Cut</h2><p class="muted small">Arrange beat clips, set in/out points and gaps, place dialogue, music and titles, then export.</p><div id="film-cut-editor">Loading Film cut…</div></section>` : ""}
    ${section === "cast" ? `<section class="film-scene-list"><h2>Cast & sets</h2>${f.scenes?.length ? f.scenes.map((sc) => {
      const plates = [...(sc.plate?.earlier || []), ...(sc.plate?.candidates || [])].filter((x, i, all) => x.file && all.findIndex(y => y.file === x.file) === i);
      return `<article class="card film-cast-scene" data-scene="${esc(sc.id)}"><h3>${esc(sc.title)}</h3><div class="scene-set">${sc.plate?.selected ? `<img src="${media(sc.plate.selected)}" data-zoom="${media(sc.plate.selected)}" alt="Empty set">` : `<div class="film-set-empty">No set picture yet</div>`}<div><p class="small"><b>Set:</b> ${esc(sc.location)}</p><p class="small"><b>Blocking:</b> ${esc(sc.blocking || "")}</p>
      <label>Set picture <select data-set-picture data-director-action="pick_set_picture"><option value="">Choose set picture…</option>${plates.map(p => `<option value="${esc(p.file)}" ${p.file === sc.plate?.selected ? "selected" : ""}>${esc(p.file.split("/").pop())}</option>`).join("")}</select></label>
      <div class="row small"><label class="film-upload-button">Upload set picture<input type="file" accept="image/*" data-scene-upload="set" data-director-action="pick_set_picture" hidden></label><button data-redraw-set data-director-action="redraw_set" ${busy ? "disabled" : ""}>Redraw set</button></div></div></div>
      <div class="film-cast-members">${(sc.cast || []).map(c => {
        const costumes = [...(c.costume_earlier || []), ...(c.costume_candidates || [])].filter((x, i, all) => x.file && all.findIndex(y => y.file === x.file) === i);
        const pos = (sc.positions || []).find(p => p.id === c.id)?.side || "center";
        const locked = !!ctx.chars[c.id]?.locked;
        return `<div class="film-cast-person" data-character="${esc(c.id)}"><h4>${esc(ctx.chars[c.id]?.name || c.id)}</h4><label>Wardrobe <input data-wardrobe value="${esc(c.wardrobe || "")}" data-director-action="edit_scene"></label>
          <label>Position <select data-position data-director-action="edit_scene">${["left", "center", "right"].map(x => `<option ${pos === x ? "selected" : ""}>${x}</option>`).join("")}</select></label>
          ${c.costume ? `<img class="film-costume-thumb" src="${media(c.costume)}" data-zoom="${media(c.costume)}" alt="${esc(ctx.chars[c.id]?.name || c.id)} costume">` : `<p class="muted small">No costume picture</p>`}
          <label>Costume picture <select data-costume-picture data-director-action="pick_costume_picture"><option value="">Choose costume…</option>${costumes.map(p => `<option value="${esc(p.file)}" ${p.file === c.costume ? "selected" : ""}>${esc(p.file.split("/").pop())}</option>`).join("")}</select></label>
          <div class="row small"><label class="film-upload-button">Upload costume<input type="file" accept="image/*" data-scene-upload="costume" data-director-action="pick_costume_picture" data-character-id="${esc(c.id)}" hidden></label><button data-redress data-director-action="redress" ${busy ? "disabled" : ""}>Redress</button><button data-identity-lock data-locked="${locked}" data-director-action="${locked ? "unlock_character" : "lock_character"}">${locked ? "Unlock identity" : "Lock identity"}</button></div>
          <p class="muted small">${esc(c.wardrobe || "Wardrobe not set")}</p></div>`;
      }).join("")}</div>
      <div class="row small"><select data-library-actor data-director-action="cast_library_character"><option value="">Add library actor…</option>${libraryActors.map(a => `<option value="${esc(a.id)}">${esc(a.name)}</option>`).join("")}</select><input data-library-role data-director-action="cast_library_character" placeholder="Role name (optional)"><button data-cast-library data-director-action="cast_library_character" ${libraryActors.length ? "" : "disabled"}>Add to scene</button></div>
      </article>`;
    }).join("") : `<p class="muted">Plan the story to see its cast and sets.</p>`}</section>` : ""}
    ${section === "video" ? `<section class="film-video-list"><h2>Video</h2>${f.scenes?.flatMap((sc) => sc.beats.map((b, i) => {
      const clip = b.clip || {}, history = clip.history || (clip.file ? [{ ...clip, history: undefined }] : []);
      const effectiveTrim = clip.trim_manual ?? clip.trim ?? "";
      return `<article class="card film-video-beat" data-beat="${esc(b.id)}"><h3>${esc(sc.title)} · Beat ${i + 1}: ${esc(b.text || "")}</h3>${clip.file ? `<video class="beat-clip" src="${media(clip.file)}" controls playsinline preload="metadata"></video><p class="small muted">${clip.trim_manual ? `Manual trim ${clip.trim_manual}s · ` : clip.trim ? `Auto-trimmed at ${clip.trim}s · ` : ""}${esc(clip.engine || "")}${clip.status ? ` · ${esc(clip.status)}` : ""}</p>
        <div class="row small"><label>Use clip <select data-clip-pick data-director-action="pick_clip">${history.map((c, n) => `<option value="${esc(c.file)}" ${c.file === clip.file ? "selected" : ""}>${n + 1}. ${esc(c.engine || "video")} · ${esc(c.file.split("/").pop())}${c.status ? ` · ${esc(c.status)}` : ""}</option>`).join("")}</select></label>
        <label>Trim out (seconds) <input type="number" min="0.1" max="${Number(clip.seconds || 5).toFixed(2)}" step="0.1" data-clip-trim value="${effectiveTrim}" data-director-action="trim_clip"></label><button data-trim-save data-director-action="trim_clip">Save trim</button><button data-remake data-director-action="remake_beat_video" ${busy ? "disabled" : ""}>Remake</button></div>` : `<p class="muted">No clip yet.</p><button data-remake data-director-action="remake_beat_video" ${busy || !b.keyframe?.selected ? "disabled" : ""}>Make this beat's video</button>`}
        ${history.length > 1 ? `<details><summary>${history.length} clips in history</summary><ol class="small">${history.map((c) => `<li>${esc(c.engine || "unknown engine")} · ${esc(c.file.split("/").pop())}${c.status ? ` · ${esc(c.status)}` : ""}</li>`).join("")}</ol></details>` : ""}</article>`;
    })).join("") || `<p class="muted">Plan the story to see its beats.</p>`}<button id="film-clips" data-director-action="make_videos" ${busy || !n.beats ? "disabled" : ""}>Make video</button></section>` : ""}
    ${(f.scenes || []).some((sc) => sc.beats.some((b) => b.keyframe?.status === "stuck")) && !busy ? `<div class="notice row" role="status"><span class="grow">The film stopped at a beat that could not pass its checks. The Director has explained why and suggests how to go on.</span><button id="film-ask" data-ui-only>Open the Director</button></div>` : ""}
    ${section === "beats" && f.scenes?.length ? `<div class="card row film-steps">
      <span class="chip ${n.passed === n.beats ? "good" : "accent"}">pictures ${n.passed}/${n.beats} passed</span>
      ${n.failing ? `<span class="chip bad">${n.failing} failing</span>` : ""}
      <span class="chip ${n.clipsDone === n.clips ? "good" : ""}">video ${n.clipsDone}/${n.clips}</span>
      <span class="grow"></span>
      <button id="film-kf" data-director-action="draw_pictures" ${busy ? "disabled" : ""}>Draw pictures</button>
      </div>` : ""}
    ${section === "beats" ? (f.scenes || []).map((sc) => `<section class="film-scene" data-scene="${esc(sc.id)}">
      <h2>${esc(sc.title)}</h2>
      <div class="scene-set">${sc.plate?.selected ? `<img src="${media(sc.plate.selected)}" data-zoom="${media(sc.plate.selected)}" alt="Empty set">` : ""}
        <div><p class="small"><b>Set:</b> ${esc(sc.location)}</p><p class="small"><b>Blocking:</b> ${esc(sc.blocking || "")}</p>
        </div></div>
      <div class="beats">${sc.beats.map((b, i) => beatCard(ctx, sc, b, i, pictureSources.filter((x) => x.file !== b.keyframe?.selected))).join("")}</div></section>`).join("") : ""}`;

  const job = async (step, body = {}) => {
    if (step === "clips" || step === "make") {
      const ids = body.beat_ids ? new Set(body.beat_ids) : null;
      let paid = 0;
      for (const sc of f.scenes || []) for (let i = 0; i < sc.beats.length; i++) {
        const b = sc.beats[i], next = sc.beats[i + 1];
        const needsClip = (next && !next.cut) || (b.duration || 0) >= 0.4;
        const engine = b.engine || defaultVideoEngine;
        const last = next && !next.cut ? next.keyframe?.selected : null;
        const from = b.clip?.from || [];
        const alreadyCurrent = b.clip?.file && b.clip.engine === engine && from[0] === b.keyframe?.selected && from[1] === last;
        const willRender = body.force || (step === "make" && body.brief && body.brief.trim() !== (f.brief || "").trim()) || !alreadyCurrent;
        if (needsClip && willRender && (!ids || ids.has(b.id)) && engine === "vivix") paid++;
      }
      const unknownPlan = step === "make" && !f.scenes?.length && defaultVideoEngine === "vivix";
      if (unknownPlan) paid = 1;
      const estimate = unknownPlan ? "Vivix uses about 25 credits per clip; the clip count depends on the new plan." :
        `Vivix may use about ${paid * 25} OpenArt credits for up to ${paid} clips.`;
      if (paid && !(await ask(`${estimate} Continue?`, "Use credits", true))) return;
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
  if (section === "cut") mountFilmCutEditor($("#film-cut-editor"), ctx).catch(error => toast(String(error.message || error), true));
  el.onchange = async (e) => {
    const t = e.target;
    const sceneCard = t.closest("[data-scene]");
    if (sceneCard && t.matches("[data-set-picture]") && t.value) {
      try { await POST(`${base}/film_edit`, { scene: sceneCard.dataset.scene, plate: t.value }); toast("Set picture selected."); route(); }
      catch (err) { toast(String(err.message || err), true); route(); }
    }
    if (sceneCard && t.matches("[data-costume-picture]") && t.value) {
      const person = t.closest("[data-character]");
      try { await POST(`${base}/film_edit`, { scene: sceneCard.dataset.scene, costume_picture: { id: person.dataset.character, file: t.value } }); toast("Costume picture selected."); route(); }
      catch (err) { toast(String(err.message || err), true); route(); }
    }
    if (sceneCard && t.matches("[data-position]")) {
      const person = t.closest("[data-character]"), positions = [...sceneCard.querySelectorAll("[data-character]")].map(x => ({ id: x.dataset.character, side: x.querySelector("[data-position]").value }));
      try { await POST(`${base}/film_edit`, { scene: sceneCard.dataset.scene, set: { positions } }); toast("Blocking position saved."); }
      catch (err) { toast(String(err.message || err), true); route(); }
    }
    if (sceneCard && t.matches("[data-scene-upload]") && t.files?.[0]) {
      const fd = new FormData(); fd.append("file", t.files[0]); fd.append("kind", t.dataset.sceneUpload);
      if (t.dataset.characterId) fd.append("character_id", t.dataset.characterId);
      try { await FORM(`${base}/film/scene/${encodeURIComponent(sceneCard.dataset.scene)}/picture`, fd); toast("Picture uploaded and selected."); route(); }
      catch (err) { toast(String(err.message || err), true); }
    }
    if (t.matches("[data-engine]")) {
      const card = t.closest("[data-beat]");
      try { await POST(`${base}/film_edit`, { beat: card.dataset.beat, set: { engine: t.value } }); toast("Beat video engine saved."); }
      catch (err) { toast(String(err.message || err), true); route(); }
    }
    if (t.matches("[data-clip-pick]")) {
      const card = t.closest("[data-beat]");
      try { await POST(`${base}/film_edit`, { beat: card.dataset.beat, pick_clip: t.value }); toast("Selected clip updated. Rebuild the cut to use it."); route(); }
      catch (err) { toast(String(err.message || err), true); route(); }
    }
    if (t.matches("[data-picture-upload]") && t.files?.[0]) {
      const card = t.closest("[data-beat]"), fd = new FormData(); fd.append("file", t.files[0]);
      try { await FORM(`${base}/film/${encodeURIComponent(card.dataset.beat)}/picture`, fd); toast("Picture uploaded. Approve it before making video."); route(); }
      catch (err) { toast(String(err.message || err), true); }
    }
  };
  el.onclick = async (e) => {
    const t = e.target;
    if (t.dataset.zoom) return zoom(t.dataset.zoom);
    const sceneCard = t.closest("[data-scene]");
    if (sceneCard && t.closest("[data-cast-library]")) {
      const library_id = sceneCard.querySelector("[data-library-actor]").value;
      if (!library_id) return toast("Choose an actor from the library", true);
      try { await POST(`${base}/film/${encodeURIComponent(sceneCard.dataset.scene)}/cast`, { library_id, role: sceneCard.querySelector("[data-library-role]").value }); toast("Actor added to the scene."); return route(); }
      catch (err) { return toast(String(err.message || err), true); }
    }
    if (sceneCard && t.closest("[data-redraw-set]")) return job("plates", { scene_id: sceneCard.dataset.scene, force: true });
    if (sceneCard && t.closest("[data-redress]")) {
      const person = t.closest("[data-character]"), cid = person.dataset.character;
      try {
        await POST(`${base}/film_edit`, { scene: sceneCard.dataset.scene, costume: { id: cid, wardrobe: person.querySelector("[data-wardrobe]").value } });
        const ids = (f.scenes || []).flatMap(sc => sc.beats.filter(b => (b.present || []).includes(cid)).map(b => b.id));
        return job("keyframes", { beat_ids: ids, force: true });
      } catch (err) { return toast(String(err.message || err), true); }
    }
    if (sceneCard && t.closest("[data-identity-lock]")) {
      const person = t.closest("[data-character]"), lock = t.dataset.locked !== "true";
      try { await POST(`/api/s/${encodeURIComponent(ctx.sid)}/elements/lock`, { kind: "character", id: person.dataset.character, locked: lock }); toast(lock ? "Identity locked." : "Identity unlocked."); return route(); }
      catch (err) { return toast(String(err.message || err), true); }
    }
    const card = t.closest("[data-beat]");
    if (!card) return;
    const bid = card.dataset.beat;
    if (t.closest("[data-use-picture]")) {
      const file = card.querySelector("[data-picture-source]").value;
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
    if (t.dataset.save !== undefined || t.dataset.redraw !== undefined) {
      const v = (k) => card.querySelector(`[data-f="${k}"]`).value;
      try {
        await POST(`${base}/film_edit`, { beat: bid, set: { text: v("text"), frame_prompt: v("frame_prompt"), motion: v("motion"),
          duration: Math.max(0, Math.min(5, +v("duration") || 0)), framing: v("framing"), start_from: v("start_from"), checks: textToChecks(v("checks")), facts: textToFacts(v("facts")) } });
      } catch (err) { return toast(String(err.message || err), true); }
      if (t.dataset.redraw !== undefined) return job("keyframes", { beat_ids: [bid], force: true });
      toast("Saved"); return route();
    }
    if (t.dataset.remake !== undefined) return job("clips", { beat_ids: [bid], force: true });
    if (t.dataset.trimSave !== undefined || t.closest("[data-trim-save]")) {
      const trim = card.querySelector("[data-clip-trim]").value;
      try { await POST(`${base}/film_edit`, { beat: bid, trim_clip: trim || null }); toast("Trim saved. Rebuild the cut to apply it."); return route(); }
      catch (err) { toast(String(err.message || err), true); }
    }
  };
  App.refreshers.push(route);
}
