// The Film Cut editor persists the beat-based cut model.
class FilmCutEditor {
  constructor(root, ctx, data, advanced) {
    this.root = root; this.ctx = ctx; this.data = data; this.cut = data.cut; this.advanced = advanced;
    this.beats = (ctx.e.film?.scenes || []).flatMap(scene => scene.beats || []);
    this.draw();
  }
  async save() {
    this.stopRail?.();
    try {
      const data = await PUT(`${this.ctx.base}/film/cut`, this.cut);
      this.data = data; this.cut = data.cut; App.dirty = false; this.draw(); toast("Film cut saved.");
    } catch (error) { toast(String(error.message || error), true); }
  }
  draw() {
    this.stopRail?.();
    const {segments, dialogue, music, titles, made} = this.cut;
    const stale = made && Number(made.revision) !== Number(this.cut.revision);
    const film = this.ctx.e.film || {scenes: []};
    const beatLabel = bid => this.data.beats?.[bid]?.text || bid;
    this.root.innerHTML = `<div class="film-cut-toolbar row"><span class="chip">${segments.length} segments · ${Number(segments.reduce((n,s)=>n+(+s.out||0)-(+s.in||0)+(+s.gap||0),0)).toFixed(1)}s</span>
      <span class="grow"></span><button data-cut-save data-director-action="edit_cut">Save edits</button><button class="primary" data-cut-export data-director-action="cut_film">Render MP4, SRT &amp; EDL</button></div>
      ${this.advanced ? '<div class="film-rail" data-film-rail></div>' : ""}
      ${this.advanced && this.data.available_segments?.length ? `<div class="row film-advanced-actions">
        <button data-cut-open-library data-ui-only>Add shot to cut</button></div>` : ""}
      <h3>Timeline segments</h3><div class="film-card-grid">${segments.map((segment, index) =>
        this.segmentCard(segment, `${index+1}. ${beatLabel(segment.beat)}`, "data-cut-open-segment")
      ).join("") || '<p class="muted">Make approved beat videos to start the cut.</p>'}</div>
      <h3>Dialogue placement</h3>${dialogue.length ? `<div class="film-cut-dialogue">${dialogue.map((d,i)=>`<div class="row film-cut-line" data-line="${esc(d.id)}"><span class="small"><b>${esc(d.speaker||"Voice")}</b> · ${esc(d.text)}</span><label>Start (s)<input type="number" min="0" step="0.05" data-line-field="start" data-beat="${esc(d.beat)}" data-line-index="${d.index}" value="${d.start}" data-director-action="place_line"></label><label>Length (s)<input type="number" min="0.05" step="0.05" data-line-field="duration" value="${d.duration}" data-director-action="place_line"></label></div>`).join("")}</div>` : `<p class="muted small">Add dialogue to beats to place its voice and subtitle timing here.</p>`}
      <h3>Music</h3><div class="card film-cut-music">
        <div class="film-cut-times"><label>Source in (s)<input type="number" min="0" step="${1/this.data.fps}" data-music-field="source_in" value="${Number(music.source_in || 0).toFixed(4)}" data-director-action="edit_cut"></label>
          <label>Start in cut (frame)<input type="number" min="0" step="1" data-music-field="start_frame" value="${music.start_frame || 0}" data-director-action="edit_cut"></label></div>
        <div class="film-cut-times"><label>Track <select data-music-file data-director-action="set_music"><option value="">No music</option>${this.data.music_files.map(f=>`<option value="${esc(f)}" ${music.file===f?"selected":""}>${esc(f.split("/").pop())}</option>`).join("")}</select></label>
        <label>Volume <input type="number" min="0" max="2" step="0.05" data-music-field="volume" value="${music.volume??0.35}" data-director-action="set_music_volume"></label>
        <label>Mood <input type="text" maxlength="300" data-music-field="tags" value="${esc(music.tags||"")}" data-director-action="edit_film"></label></div>
        <label class="row small"><input type="checkbox" data-music-field="duck" ${music.duck?"checked":""} data-director-action="set_music_volume"> Lower music under dialogue</label>
        <div class="row"><label class="btn file-pick">Upload music<input type="file" accept="audio/*,.mp3,.wav,.m4a,.flac,.ogg,.aac" data-music-upload data-director-action="set_music"></label>
        <button data-music-make data-director-action="make_music">Generate score</button></div></div>
      ${made?.file ? `<h3>Word-range lip-sync</h3><div class="card film-cut-music">
        <label>Performer <select data-word-speaker data-director-action="sync_words">${Object.entries(this.ctx.chars).map(([id,c])=>`<option value="${esc(id)}">${esc(c.name || id)}</option>`).join("")}</select></label>
        <label>Soundtrack ranges in seconds (one start–end pair per line)
          <textarea data-word-ranges rows="3" placeholder="6.42–7.24" data-director-action="sync_words"></textarea></label>
        <button data-word-sync data-director-action="sync_words" ${stale ? "disabled" : ""}>Correct lip-sync on existing footage · local</button>
        ${stale ? '<p class="muted small">Render the updated cut before correcting it.</p>' : ""}
      </div>` : ""}
      ${(film.word_sync_versions || []).slice(-3).reverse().map((item, i)=>`<div class="card film-cut-exports" data-word-preview="${esc(item.file)}">
        <h3>${i === 0 ? "Latest lip-sync preview" : "Earlier lip-sync preview"} · ${item.guide === "isolated_vocals" ? "Isolated vocal guide" : "Full mix guide"}</h3>
        <p data-word-status class="small muted">${item.review === "approved" ? "Mouth movement approved" : item.review === "rejected" ? "Needs another pass" : "Play the corrected ranges to review mouth movement"}</p>
        <video class="film-video" controls playsinline preload="metadata" src="${media(item.file)}"></video>
        <div class="row" style="flex-wrap:wrap">
          ${(item.cut_ranges || item.ranges || []).map(([start, end]) => `<button data-word-play="${Number(start)}" data-word-end="${Number(end)}" data-ui-only>Play ${Number(start).toFixed(2)}–${Number(end).toFixed(2)} s</button>`).join("")}
          <a href="${media(item.file)}" download>Download preview</a>
          <button data-word-review="approved" data-director-action="review_word_sync">Approve mouth movement</button>
          <button data-word-review="rejected" data-director-action="review_word_sync">Needs another pass</button>
        </div></div>`).join("")}
      <h3>Titles</h3><div class="film-cut-titles">${titles.map(t=>`<article class="row film-cut-title" data-title="${esc(t.id)}"><label>Text<input value="${esc(t.text)}" data-title-field="text" data-director-action="edit_cut"></label><label>Start (s)<input type="number" min="0" step="0.1" data-title-field="start" value="${t.start}" data-director-action="edit_cut"></label><label>Length (s)<input type="number" min="0.1" step="0.1" value="${t.duration}" data-title-field="duration" data-director-action="edit_cut"></label><button data-title-remove data-director-action="edit_cut">Remove</button></article>`).join("")}</div>
      <button data-title-add data-director-action="add_title">Add title</button>
      ${made?.file ? `<div class="card film-cut-exports"><h3>${stale ? "Previous export (edits since export)" : "Latest export"} · ${Number(made.seconds||0).toFixed(2)}s</h3><video class="film-video" controls playsinline preload="metadata" src="${media(made.file)}"></video><div class="row"><a href="${media(made.file)}" download>MP4</a><a href="${media(made.srt)}" download>SRT</a><a href="${media(made.edl)}" download>EDL</a></div></div>` : ""}`;
    this.root.onclick = async e => {
      const t = e.target.closest("button"); if (!t || t.closest("[data-film-rail]")) return;
      if (t.matches("[data-word-review]")) {
        const card = t.closest("[data-word-preview]");
        try {
          await POST(`${this.ctx.base}/film/word-sync/review`, {file: card.dataset.wordPreview, review: t.dataset.wordReview});
          card.querySelector("[data-word-status]").textContent = t.dataset.wordReview === "approved" ? "Mouth movement approved" : "Needs another pass";
        } catch (error) { toast(String(error.message || error), true); }
        return;
      }
      if (t.matches("[data-word-play]")) {
        const video = t.closest("[data-word-preview]").querySelector("video");
        video.currentTime = Math.max(0, Number(t.dataset.wordPlay) - 0.3);
        const end = Number(t.dataset.wordEnd) + 0.3;
        video.ontimeupdate = () => {
          if (video.currentTime >= end) {
            video.ontimeupdate = null;
            video.pause();
          }
        };
        video.onpause = () => { video.ontimeupdate = null; };
        try { await video.play(); }
        catch (error) { toast(String(error.message || error), true); }
        return;
      }
      if (t.matches("[data-cut-save]")) return this.save();
      if (t.matches("[data-cut-open-library]")) return this.openSegmentLibrary(t);
      if (t.matches("[data-cut-open-segment]")) return this.openSegment(t.dataset.cutOpenSegment, t);
      if (t.matches("[data-word-sync]")) {
        const speaker = this.root.querySelector("[data-word-speaker]").value;
        const ranges = this.root.querySelector("[data-word-ranges]").value.trim().split(/\n/).filter(line => line.trim())
          .map(line => line.trim().split(/\s*[-–—,]\s*/));
        if (!ranges.length || ranges.some(pair => pair.length !== 2 || pair.some(value => !value || !Number.isFinite(Number(value)))))
          return toast("Enter a start and end in seconds on each line.", true);
        t.disabled = true;
        try { await startJob(`${this.ctx.base}/film/word-sync`, {speaker, ranges: ranges.map(pair => pair.map(Number))}); App.dirty = false; }
        catch (error) { toast(String(error.message || error), true); }
        finally { t.disabled = false; }
        return;
      }
      if (t.matches("[data-cut-export]")) { try { await POST(`${this.ctx.base}/film/cut`, {}); toast("Cut render started. Progress is in Activity."); pollJobs(); } catch (error) { toast(String(error.message||error),true); } return; }

      if (t.matches("[data-title-add]")) { const total=this.cut.segments.reduce((n,s)=>n+Number(s.out)-Number(s.in)+Number(s.gap||0),0);this.cut.titles.push({id:`film_title_${Date.now()}`,text:"New title",start:0,duration:Math.min(2,total||2),x:.5,y:.85,size:.06,color:"#ffffff",box:true});this.draw();await this.save();return; }
      if (t.matches("[data-title-remove]")) { const id=t.closest("[data-title]").dataset.title;this.cut.titles=this.cut.titles.filter(x=>x.id!==id);this.draw();await this.save(); }
      if (t.matches("[data-music-make]")) { try { await POST(`${this.ctx.base}/film/music`,{tags:this.cut.music.tags||""});toast("Score generation started. Progress is in Activity.");pollJobs(); } catch(error){toast(String(error.message||error),true);} }
    };
    if (this.advanced) mountFilmTimelineRail(this.root.querySelector("[data-film-rail]"), this);
    this.root.onchange = async e => {
      const t=e.target;
      if(t.matches("[data-music-upload]")&&t.files?.[0]){const fd=new FormData();fd.append("file",t.files[0]);try{const d=await FORM(`${this.ctx.base}/film/music/upload`,fd);this.data.music_files=[...new Set([...(this.data.music_files||[]),d.file])];this.cut=d.cut;this.draw();toast("Music uploaded and selected.");}catch(error){toast(String(error.message||error),true);}return;}
      const line=t.closest("[data-line]");if(line&&t.matches("[data-line-field]")){const d=this.cut.dialogue.find(x=>x.id===line.dataset.line);d[t.dataset.lineField]=Number(t.value);return this.save();}
      const title=t.closest("[data-title]");if(title&&t.matches("[data-title-field]")){const d=this.cut.titles.find(x=>x.id===title.dataset.title);d[t.dataset.titleField]=t.dataset.titleField==="text"?t.value:Number(t.value);return this.save();}
      if(t.matches("[data-music-file]")){this.cut.music.file=t.value||null;this.cut.music.source_in=0;return this.save();}
      if(t.matches("[data-music-field]")){const k=t.dataset.musicField;this.cut.music[k]=k==="duck"?t.checked:k==="tags"?t.value:Number(t.value);return this.save();}
    };
  }

  segmentCard(segment, title, action) {
    const beat = this.beats.find(item => item.id === segment.beat);
    return `<button type="button" class="film-browse-card" ${action}="${esc(segment.id)}" data-ui-only aria-haspopup="dialog">
      ${beat?.keyframe?.selected ? `<img loading="lazy" src="${media(beat.keyframe.selected)}" alt="">`
        : `<video muted playsinline preload="metadata" src="${media(segment.file)}#t=0.1" aria-hidden="true"></video>`}
      <span><strong class="film-card-text">${esc(title)}</strong><small>${fmtDur(segment.out - segment.in)}</small></span></button>`;
  }

  openSegmentLibrary(launcher) {
    this.stopRail?.();
    const choices = this.data.available_segments.filter(segment => !this.cut.segments.some(item => item.beat === segment.beat));
    modal(`<div class="film-cut-popup"><div class="row"><h2 class="grow">Add shot to cut</h2><button type="button" data-cut-close>Close</button></div><div class="film-card-grid">${choices.map(segment =>
      this.segmentCard(segment, this.data.beats?.[segment.beat]?.text || segment.beat, "data-add-segment")
    ).join("")}</div></div>`);
    modalCleanup = () => launcher.focus();
    for (const button of $("#modal-body").querySelectorAll("[data-add-segment]")) button.onclick = async () => {
      const segment = choices.find(item => item.id === button.dataset.addSegment);
      if (!segment) return;
      this.cut.segments.push({...segment});
      closeModal();
      await this.save();
    };
    $("#modal-body [data-cut-close]").onclick = closeModal;
    $("#modal-body [data-cut-close]").focus();
  }

  openSegment(id, launcher) {
    const index = this.cut.segments.findIndex(item => item.id === id);
    const segment = this.cut.segments[index];
    if (!segment) return;
    this.stopRail?.();
    const beat = this.beats.find(item => item.id === segment.beat);
    const clip = beat?.clip || {};
    const history = [...new Map([...(clip.history || []), clip].filter(item => item.file).map(item => [item.file, item])).values()];
    modal(`<div class="film-cut-popup"><div class="row"><h2 class="grow">${esc(beat?.text || segment.beat)}</h2><button type="button" data-cut-close>Close</button></div>
      <video class="film-video" controls playsinline preload="metadata" src="${media(segment.file)}" data-seg-preview></video>
      ${history.length > 1 ? `<div class="film-card-grid" aria-label="Choose take">${history.map((take, i) =>
        `<button type="button" class="film-browse-card" data-seg-take="${esc(take.file)}" aria-pressed="${take.file === segment.file}" data-director-action="edit_cut">
          <video muted playsinline preload="metadata" src="${media(take.file)}#t=0.1" aria-hidden="true"></video>
          <span><strong>Take ${i + 1}</strong><small>${esc(take.model || take.engine || "Video")}</small></span></button>`).join("")}</div>` : ""}
      <div class="film-cut-times">${[["in","In",0],["out","Out",0.05],["gap","Gap before",0]].map(([field,label,min]) =>
        `<label>${label} (s)<input type="number" min="${min}" step="0.05" data-seg-field="${field}" value="${segment[field] || 0}"></label>`).join("")}</div>
      <div class="row film-advanced-actions">
        <button type="button" data-seg-move="-1" ${index ? "" : "disabled"}>Move earlier</button>
        <button type="button" data-seg-move="1" ${index < this.cut.segments.length - 1 ? "" : "disabled"}>Move later</button>
        ${this.advanced && this.cut.segments.length > 1 ? '<button type="button" data-seg-remove>Remove from cut</button>' : ""}
        <button type="button" data-seg-generate>Open beat generation</button>
        <button type="button" class="primary" data-seg-save>Save segment</button>
      </div></div>`);
    modalCleanup = () => launcher.focus();
    const body = $("#modal-body");
    let file = segment.file;
    body.querySelector(".film-cut-popup").onclick = async event => {
      const button = event.target.closest("button");
      if (!button) return;
      if (button.matches("[data-cut-close]")) return closeModal();
      if (button.matches("[data-seg-generate]")) {
        const edited = file !== segment.file || [...body.querySelectorAll("[data-seg-field]")].some(
          input => !input.value || Number(input.value) !== Number(segment[input.dataset.segField] || 0));
        if (edited) return toast("Save the segment before opening beat generation.", true);
        closeModal();
        return openBeatGeneration(this.ctx, segment.beat);
      }
      if (button.matches("[data-seg-take]")) {
        file = button.dataset.segTake;
        body.querySelector("[data-seg-preview]").src = media(file);
        for (const card of body.querySelectorAll("[data-seg-take]")) card.setAttribute("aria-pressed", String(card === button));
        return;
      }
      if (button.matches("[data-seg-remove]")) {
        this.cut.segments.splice(index, 1);
        this.cut.dialogue = this.cut.dialogue.filter(item => item.beat !== segment.beat);
      } else {
        const fields = [...body.querySelectorAll("[data-seg-field]")];
        if (fields.some(input => !input.checkValidity() || !input.value)) return toast("Enter valid trim and gap times.", true);
        Object.assign(segment, Object.fromEntries(fields.map(input => [input.dataset.segField, Number(input.value)])), {file});
        if (button.dataset.segMove) {
          this.cut.segments.splice(index, 1);
          this.cut.segments.splice(index + Number(button.dataset.segMove), 0, segment);
        }
      }
      closeModal();
      await this.save();
    };
    body.querySelector("[data-cut-close]").focus();
  }

}

async function mountFilmCutEditor(root, ctx, advanced = false) {
  const data = await GET(`${ctx.base}/film/cut`);
  if (!root.isConnected) return;
  const editor = new FilmCutEditor(root, ctx, data, advanced);
  App.filmCutEditor = editor;
  return editor;
}

function mountFilmTimelineRail(host, editor) {
  const cut = editor.cut;
  const fps = editor.data.fps;
  let total = 0;
  const spans = cut.segments.map(segment => {
    total += Math.max(0, Math.round(segment.gap * fps));
    const start = total;
    total += Math.max(1, Math.round((segment.out - segment.in) * fps));
    return {segment, start, end: total};
  });
  if (!total) {
    host.textContent = "Add a rendered take to the cut to use the timeline.";
    return;
  }
  const musicStart = cut.music.start_frame || 0;
  const at = frame => (frame * 100 / total).toFixed(4);
  const active = spans.find(item => item.segment.id === editor.railSelection)?.segment.id ||
    spans.find(item => item.segment.beat === editor.ctx.workspace?.beat)?.segment.id || spans[0].segment.id;
  host.innerHTML = `<div class="film-rail-preview">
    <video playsinline preload="metadata" aria-label="Timeline preview"></video>
    <div data-rail-gap hidden>Gap</div>
    <audio data-rail-music preload="metadata"></audio>
  </div>
  <div class="row film-advanced-actions">
    <button data-rail-play data-ui-only>Play</button>
    <button data-rail-step="-1" data-ui-only aria-label="Previous frame">−1 frame</button>
    <button data-rail-step="1" data-ui-only aria-label="Next frame">+1 frame</button>
    <output data-rail-time></output>
  </div>
  <label>Playhead<input data-rail-scrub type="range" min="0" max="${total - 1}" step="1" data-ui-only></label>
  <div class="film-rail-scroll"><div class="film-rail-lanes" style="--rail-width:${Math.max(440, Math.min(24000, total / fps * 38))}px">
    <div class="film-rail-track"><span class="film-rail-name">Video</span>
      ${spans.map(({segment,start,end}) => `<button draggable="true" data-rail-clip="${esc(segment.id)}" data-director-action="edit_cut" class="film-rail-item" aria-pressed="${active === segment.id}"
        style="left:${at(start)}%;width:${at(end-start)}%" title="${esc(editor.data.beats[segment.beat]?.text || segment.beat)}">${esc(editor.data.beats[segment.beat]?.text || segment.beat)}</button>`).join("")}</div>
    <div class="film-rail-track film-rail-song"><span class="film-rail-name">Music</span>
      ${cut.music.file ? `<div data-rail-wave class="film-rail-item" style="left:${at(musicStart)}%;width:${at(total - musicStart)}%" aria-label="Soundtrack waveform"></div>` : ""}</div>
    <div class="film-rail-track"><span class="film-rail-name">Dialogue</span>
      ${cut.dialogue.map(line => `<button data-rail-line="${Number(line.start)}" data-ui-only class="film-rail-item"
        style="left:${at(Math.round(line.start * fps))}%;width:${at(Math.round(line.duration * fps))}%" title="${esc(line.text)}">${esc(line.speaker)}</button>`).join("")}</div>
    <i data-rail-cursor aria-hidden="true"></i>
  </div></div>
  <div class="row film-advanced-actions">
    <button data-rail-trim="in" data-director-action="edit_cut">Trim start to playhead</button>
    <button data-rail-trim="out" data-director-action="edit_cut">Trim end to playhead</button>
  </div>`;
  const video = host.querySelector("video"), song = host.querySelector("[data-rail-music]");
  const scrub = host.querySelector("[data-rail-scrub]"), play = host.querySelector("[data-rail-play]");
  if (cut.music.file) song.src = media(cut.music.file);
  const dialogue = cut.dialogue.filter(line => line.audio).map(line => {
    const audio = new Audio(media(line.audio)); audio.preload = "none";
    return {audio, line};
  });
  let frame = Math.min(editor.railFrame ?? spans.find(item => item.segment.id === active).start, total - 1);
  let playing = false, origin = 0, source = "";
  const sync = (element, time, allow) => {
    if (!allow) { if (!element.paused) element.pause(); return; }
    if (Math.abs(element.currentTime - time) > (playing ? .18 : .01) || !playing) {
      try { element.currentTime = time; } catch { /* metadata pending */ }
    }
    if (playing && element.paused) element.play().catch(() => {});
    if (!playing && !element.paused) element.pause();
  };
  function show(next) {
    frame = Math.max(0, Math.min(total - 1, next)); editor.railFrame = frame;
    scrub.value = frame;
    host.querySelector("[data-rail-time]").value = `${(frame / fps).toFixed(2)} s · frame ${frame}`;
    host.querySelector("[data-rail-cursor]").style.left = at(frame) + "%";
    const span = spans.find(item => item.start <= frame && frame < item.end);
    if (span && source !== span.segment.file) {
      source = span.segment.file;
      video.src = media(source);
    }
    video.hidden = !span;
    host.querySelector("[data-rail-gap]").hidden = !!span;
    const clip = span?.segment;
    const beat = clip && editor.beats.find(item => item.id === clip.beat);
    const take = [beat?.clip, ...(beat?.clip?.history || [])].find(item => item?.file === clip?.file);
    video.muted = Boolean(take?.song?.preview_audio);
    sync(video, clip ? clip.in + (frame - span.start) / fps : 0, !!clip);
    const songIn = +cut.music.source_in || 0;
    const duration = song.duration - songIn;
    song.volume = Math.min(1, Number(cut.music.volume ?? .35));
    const musicTime = (frame - musicStart) / fps;
    sync(song, songIn + (duration > 0 ? musicTime % duration : musicTime), !!cut.music.file && frame >= musicStart);
    for (const {audio,line} of dialogue) {
      const span = spans.find(item => item.segment.beat === line.beat);
      const beat = editor.beats.find(item => item.id === line.beat);
      const take = [beat?.clip, ...(beat?.clip?.history || [])].find(item => item?.file === span?.segment.file);
      const baked = take?.lipsync && beat.present?.includes(line.speaker);
      const elapsed = frame / fps - line.start;
      sync(audio, elapsed, playing && !baked && elapsed >= 0 && elapsed < line.duration);
    }
  }
  const stop = () => {
    playing = false; play.textContent = "Play";
    video.pause(); song.pause(); dialogue.forEach(({audio}) => audio.pause());
  };
  editor.stopRail = stop;
  const tick = now => {
    if (!playing || !host.isConnected) return stop();
    const next = Math.floor((now - origin) * fps / 1000);
    if (next >= total) { show(total - 1); return stop(); }
    show(next); requestAnimationFrame(tick);
  };
  const select = id => {
    editor.railSelection = id;
    if (editor.ctx.workspace) editor.ctx.workspace.beat = spans.find(item => item.segment.id === id)?.segment.beat;
    host.querySelectorAll("[data-rail-clip]").forEach(button => button.setAttribute("aria-pressed", String(button.dataset.railClip === id)));
  };
  play.onclick = () => {
    if (playing) return stop();
    if (frame >= total - 1) frame = 0;
    playing = true; play.textContent = "Pause"; origin = performance.now() - frame / fps * 1000;
    show(frame); requestAnimationFrame(tick);
  };
  scrub.oninput = () => { stop(); show(+scrub.value); };
  video.onloadedmetadata = () => show(frame);
  song.onloadedmetadata = () => show(frame);
  host.querySelectorAll("[data-rail-step]").forEach(button => button.onclick = () => { stop(); show(frame + +button.dataset.railStep); });
  host.querySelectorAll("[data-rail-line]").forEach(button => button.onclick = () => { stop(); show(Math.round(button.dataset.railLine * fps)); });
  let dragged = "";
  host.querySelectorAll("[data-rail-clip]").forEach(button => {
    const id = button.dataset.railClip;
    button.onclick = () => { stop(); select(id); show(spans.find(item => item.segment.id === id).start); };
    button.ondragstart = event => { dragged = id; event.dataTransfer.setData("text/plain", id); };
    button.ondragover = event => { if (dragged && dragged !== id) event.preventDefault(); };
    button.ondragend = () => { dragged = ""; };
    button.ondrop = event => {
      event.preventDefault();
      const a = cut.segments.findIndex(item => item.id === dragged), b = cut.segments.findIndex(item => item.id === id);
      if (a >= 0 && b >= 0 && a !== b) {
        select(dragged); cut.segments.splice(b, 0, cut.segments.splice(a, 1)[0]); editor.save();
      }
      dragged = "";
    };
  });
  host.querySelectorAll("[data-rail-trim]").forEach(button => button.onclick = () => {
    const span = spans.find(item => item.segment.id === (editor.railSelection || active));
    if (!span || frame <= span.start || frame >= span.end) return toast("Move the playhead inside the selected clip.", true);
    span.segment[button.dataset.railTrim] = span.segment.in + (frame - span.start) / fps;
    editor.save();
  });
  if (cut.music.file) {
    GET(`${editor.ctx.base}/film/cut/waveform?file=${encodeURIComponent(cut.music.file)}`).then(({duration, peaks}) => {
      const wave = host.querySelector("[data-rail-wave]");
      if (!wave || !duration || !peaks.length) return;
      const sourceIn = +cut.music.source_in || 0, span = (total - musicStart) / fps;
      const points = Array.from({length: 240}, (_, i) => {
        const t = sourceIn + (i / 239 * span) % Math.max(.001, duration-sourceIn);
        return Number(peaks[Math.floor(t / duration * peaks.length)] || 0);
      });
      const polygon = points.map((v, i) => `${i},${20-v*18}`).concat(points.slice().reverse().map((v,i)=>`${239-i},${20+v*18}`));
      wave.innerHTML = `<svg viewBox="0 0 239 40" preserveAspectRatio="none" aria-hidden="true"><polygon points="${polygon.join(" ")}"/></svg>`;
    }).catch(() => {});
  }
  show(frame);
}
