// The Film Cut editor persists the beat-based cut model.
class FilmCutEditor {
  constructor(root, ctx, data) { this.root = root; this.ctx = ctx; this.data = data; this.cut = data.cut; this.draw(); }
  async save() {
    try {
      const data = await PUT(`${this.ctx.base}/film/cut`, this.cut);
      this.data = data; this.cut = data.cut; this.draw(); toast("Film cut saved.");
    } catch (error) { toast(String(error.message || error), true); }
  }
  draw() {
    const {segments, dialogue, music, titles, made} = this.cut;
    const stale = made && Number(made.revision) !== Number(this.cut.revision);
    const film = this.ctx.e.film || {scenes: []};
    const choices = bid => {
      const beat = (film.scenes || []).flatMap(sc => sc.beats || []).find(b => b.id === bid) || {};
      const clip = beat.clip || {}, history = clip.history || (clip.file ? [{...clip, history: undefined}] : []);
      return history.map(c => `<option value="${esc(c.file)}" ${c.file === segments.find(s => s.beat === bid)?.file ? "selected" : ""}>${esc(c.engine || "video")} · ${esc(c.file.split("/").pop())}</option>`).join("");
    };
    const beatLabel = bid => this.data.beats?.[bid]?.text || bid;
    this.root.innerHTML = `<div class="film-cut-toolbar row"><span class="chip">${segments.length} segments · ${Number(segments.reduce((n,s)=>n+(+s.out||0)-(+s.in||0)+(+s.gap||0),0)).toFixed(1)}s</span>
      <span class="grow"></span><button data-cut-save data-director-action="edit_cut">Save edits</button><button class="primary" data-cut-export data-director-action="cut_film">Render MP4, SRT &amp; EDL</button></div>
      <h3>Timeline</h3><div class="film-cut-track">${segments.map((s,i)=>`<article class="film-cut-segment card" data-segment="${esc(s.id)}">
        <div class="row"><b>${i+1}. ${esc(beatLabel(s.beat))}</b><span class="grow"></span><button data-move="-1" ${i===0?"disabled":""} data-director-action="edit_cut" aria-label="Move segment earlier">↑</button><button data-move="1" ${i===segments.length-1?"disabled":""} data-director-action="edit_cut" aria-label="Move segment later">↓</button></div>
        <label>Clip <select data-seg-file data-director-action="edit_cut">${choices(s.beat)}</select></label>
        <div class="film-cut-times"><label>In (s)<input type="number" min="0" step="0.05" data-seg-field="in" value="${s.in}"></label><label>Out (s)<input type="number" min="0.05" step="0.05" data-seg-field="out" value="${s.out}"></label><label>Gap before (s)<input type="number" min="0" max="30" step="0.1" data-seg-field="gap" value="${s.gap||0}"></label></div>
        </article>`).join("") || `<p class="muted">Make approved beat videos to start the cut.</p>`}</div>
      <h3>Dialogue placement</h3>${dialogue.length ? `<div class="film-cut-dialogue">${dialogue.map((d,i)=>`<div class="row film-cut-line" data-line="${esc(d.id)}"><span class="small"><b>${esc(d.speaker||"Voice")}</b> · ${esc(d.text)}</span><label>Start (s)<input type="number" min="0" step="0.05" data-line-field="start" data-beat="${esc(d.beat)}" data-line-index="${d.index}" value="${d.start}" data-director-action="place_line"></label><label>Length (s)<input type="number" min="0.05" step="0.05" data-line-field="duration" value="${d.duration}" data-director-action="place_line"></label></div>`).join("")}</div>` : `<p class="muted small">Add dialogue to beats to place its voice and subtitle timing here.</p>`}
      <h3>Music</h3><div class="card film-cut-music"><div class="film-cut-times"><label>Track <select data-music-file data-director-action="set_music"><option value="">No music</option>${this.data.music_files.map(f=>`<option value="${esc(f)}" ${music.file===f?"selected":""}>${esc(f.split("/").pop())}</option>`).join("")}</select></label>
        <label>Volume <input type="number" min="0" max="2" step="0.05" data-music-field="volume" value="${music.volume??0.35}" data-director-action="set_music_volume"></label>
        <label>Mood <input type="text" maxlength="300" data-music-field="tags" value="${esc(music.tags||"")}" data-director-action="edit_film"></label></div>
        <label class="row small"><input type="checkbox" data-music-field="duck" ${music.duck?"checked":""} data-director-action="set_music_volume"> Lower music under dialogue</label>
        <div class="row"><label class="btn file-pick">Upload music<input type="file" accept="audio/*,.mp3,.wav,.m4a,.flac,.ogg,.aac" data-music-upload data-director-action="set_music"></label>
        <button data-music-make data-director-action="make_music">Generate score</button></div></div>
      <h3>Titles</h3><div class="film-cut-titles">${titles.map(t=>`<article class="row film-cut-title" data-title="${esc(t.id)}"><label>Text<input value="${esc(t.text)}" data-title-field="text" data-director-action="edit_cut"></label><label>Start (s)<input type="number" min="0" step="0.1" value="${t.start}" data-title-field="start" data-director-action="edit_cut"></label><label>Length (s)<input type="number" min="0.1" step="0.1" value="${t.duration}" data-title-field="duration" data-director-action="edit_cut"></label><button data-title-remove data-director-action="edit_cut">Remove</button></article>`).join("")}</div>
      <button data-title-add data-director-action="add_title">Add title</button>
      ${made?.file ? `<div class="card film-cut-exports"><h3>${stale ? "Previous export (edits since export)" : "Latest export"} · ${Number(made.seconds||0).toFixed(2)}s</h3><video class="film-video" controls playsinline preload="metadata" src="${media(made.file)}"></video><div class="row"><a href="${media(made.file)}" download>MP4</a><a href="${media(made.srt)}" download>SRT</a><a href="${media(made.edl)}" download>EDL</a></div></div>` : ""}`;
    this.root.onclick = async e => {
      const t = e.target.closest("button"); if (!t) return;
      if (t.matches("[data-cut-save]")) return this.save();
      if (t.matches("[data-cut-export]")) { try { await POST(`${this.ctx.base}/film/cut`, {}); toast("Cut render started. Progress is in Activity."); pollJobs(); } catch (error) { toast(String(error.message||error),true); } return; }
      if (t.matches("[data-move]")) { const row=t.closest("[data-segment]"),i=this.cut.segments.findIndex(s=>s.id===row.dataset.segment),j=i+Number(t.dataset.move); if(j>=0&&j<this.cut.segments.length){[this.cut.segments[i],this.cut.segments[j]]=[this.cut.segments[j],this.cut.segments[i]];this.draw();await this.save();} return; }
      if (t.matches("[data-title-add]")) { const total=this.cut.segments.reduce((n,s)=>n+Number(s.out)-Number(s.in)+Number(s.gap||0),0);this.cut.titles.push({id:`film_title_${Date.now()}`,text:"New title",start:0,duration:Math.min(2,total||2),x:.5,y:.85,size:.06,color:"#ffffff",box:true});this.draw();await this.save();return; }
      if (t.matches("[data-title-remove]")) { const id=t.closest("[data-title]").dataset.title;this.cut.titles=this.cut.titles.filter(x=>x.id!==id);this.draw();await this.save(); }
      if (t.matches("[data-music-make]")) { try { await POST(`${this.ctx.base}/film/music`,{tags:this.cut.music.tags||""});toast("Score generation started. Progress is in Activity.");pollJobs(); } catch(error){toast(String(error.message||error),true);} }
    };
    this.root.onchange = async e => {
      const t=e.target;
      if(t.matches("[data-music-upload]")&&t.files?.[0]){const fd=new FormData();fd.append("file",t.files[0]);try{const d=await FORM(`${this.ctx.base}/film/music/upload`,fd);this.data.music_files=[...new Set([...(this.data.music_files||[]),d.file])];this.cut=d.cut;this.draw();toast("Music uploaded and selected.");}catch(error){toast(String(error.message||error),true);}return;}
      const segment=t.closest("[data-segment]");
      if(segment){const s=this.cut.segments.find(x=>x.id===segment.dataset.segment);if(t.matches("[data-seg-file]"))s.file=t.value;else if(t.matches("[data-seg-field]"))s[t.dataset.segField]=Number(t.value);else return;return this.save();}
      const line=t.closest("[data-line]");if(line&&t.matches("[data-line-field]")){const d=this.cut.dialogue.find(x=>x.id===line.dataset.line);d[t.dataset.lineField]=Number(t.value);return this.save();}
      const title=t.closest("[data-title]");if(title&&t.matches("[data-title-field]")){const d=this.cut.titles.find(x=>x.id===title.dataset.title);d[t.dataset.titleField]=t.dataset.titleField==="text"?t.value:Number(t.value);return this.save();}
      if(t.matches("[data-music-file]")){this.cut.music.file=t.value||null;return this.save();}
      if(t.matches("[data-music-field]")){const k=t.dataset.musicField;this.cut.music[k]=k==="duck"?t.checked:k==="tags"?t.value:Number(t.value);return this.save();}
    };
  }
}

async function mountFilmCutEditor(root, ctx) {
  const data = await GET(`${ctx.base}/film/cut`);
  const editor = new FilmCutEditor(root, ctx, data);
  App.filmCutEditor = editor;
  return editor;
}
