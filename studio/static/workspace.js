/* Shared navigation and form affordances. Data writes remain with each existing screen. */
"use strict";
const workspaceQueries = new Map();
let workspaceFieldId = 0;
function labelWorkspaceFields(root) {
  for (const [id,label] of [['voice-file','Upload voice reference'],['ref-file','Upload reference photos']]) root.querySelector(`#${id}`)?.setAttribute('aria-label',label);
  root.querySelectorAll('label:not([for])').forEach(label => {
    if (label.querySelector('input,textarea,select')) return;
    const field = label.nextElementSibling;
    if (!field?.matches('input:not([type=hidden]),textarea,select')) return;
    field.id ||= `workspace-field-${++workspaceFieldId}`;
    label.htmlFor = field.id;
  });
}
function workspaceCollection(view, cards, name, key) {
  if (!cards.length || view.querySelector('.collection-toolbar')) return;
  const toolbar = document.createElement('div'); toolbar.className = 'collection-toolbar';
  toolbar.innerHTML = `<label class="collection-search">${ic('search')}<input type="search" data-ui-only aria-label="Search ${name}" placeholder="Search ${name}…" autocomplete="off"><button type="button" class="link" data-clear-search hidden>Clear</button></label><span class="collection-count" role="status" aria-live="polite"></span>`;
  const head = view.querySelector(':scope > .page-head'); head?.after(toolbar);
  const empty = document.createElement('div'); empty.className = 'collection-no-match'; empty.hidden = true;
  empty.innerHTML = `<b>No matching ${name}</b><p>Try a different name or clear the search.</p>`;
  if (cards.at(-1).parentElement === view) cards.at(-1).after(empty);
  else cards.at(-1).parentElement.after(empty);
  const input = toolbar.querySelector('input'), clear = toolbar.querySelector('[data-clear-search]');
  input.value = workspaceQueries.get(key) || '';
  function filter() {
    const query = input.value.trim().toLocaleLowerCase(); workspaceQueries.set(key,input.value);
    let count = 0;
    cards.forEach(card => {
      const shown = (card.dataset.searchText || card.textContent).toLocaleLowerCase().includes(query);
      card.hidden = !shown; count += Number(shown);
      if (!shown) card.querySelectorAll('.bulk-check:checked').forEach(box => {box.checked = false;box.dispatchEvent(new Event('change',{bubbles:true}));});
    });
    clear.hidden = !query; empty.hidden = count > 0;
    toolbar.querySelector('.collection-count').textContent = query ? `${count} of ${cards.length} ${name}` : `${cards.length} ${name}`;
  }
  input.addEventListener('input',filter); clear.onclick = () => {input.value='';filter();input.focus();};filter();
}
function workspaceSections(view) {
  if (view.querySelector('.workspace-sections')) return;
  const headings = [...view.querySelectorAll(':scope > .card > :is(h2,h3), :scope > .card > .form-grid > :is(h2,h3), :scope > .card .form-sec')]
    .filter(h => !h.closest('details') && h.getClientRects().length);
  const sectionName = heading => [...heading.childNodes].filter(n=>n.nodeType===Node.TEXT_NODE).map(n=>n.textContent).join(' ').trim() || heading.textContent.trim();
  const unique = [...new Map(headings.map(h=>[sectionName(h),h])).values()];
  if (unique.length < 3) return;
  const nav = document.createElement('nav');nav.className='workspace-sections';nav.setAttribute('aria-label','Page sections');
  const label = document.createElement('span');label.textContent='Jump to';nav.append(label);
  unique.forEach((heading,index) => {
    heading.id ||= `workspace-section-${index}`;
    const button = document.createElement('button');button.type='button';button.textContent=sectionName(heading);
    button.onclick=()=>{
      heading.scrollIntoView({block:'start',behavior:matchMedia('(prefers-reduced-motion: reduce)').matches?'instant':'smooth'});
      heading.tabIndex=-1;heading.focus({preventScroll:true});
      nav.querySelectorAll('button').forEach(b=>b.removeAttribute('aria-current'));button.setAttribute('aria-current','location');
    };
    nav.append(button);
  });
  view.querySelector(':scope > .page-head')?.after(nav);
}
function enhanceWorkspace(view, parts) {
  labelWorkspaceFields(view);
  view.dataset.workspace = parts[0] || 'projects';
  if (!parts.length) {
    const heading = view.querySelector('.page-head'), row = view.querySelector('#new-series')?.closest('.addrow');
    if (row && !view.querySelector('.workspace-create')) {
      const create = document.createElement('details');create.className='workspace-create card';
      const summary=document.createElement('summary');summary.textContent='Create a project';create.append(summary,row);
      row.removeAttribute('style');row.querySelector('input').setAttribute('aria-label','New project name');
      heading.after(create);
      const actions=document.createElement('div');actions.className='workspace-head-actions';
      actions.innerHTML='<a class="button" href="#/assistant">Create with Assistant</a><button type="button" class="primary" data-new-project>New project</button>';
      heading.append(actions);
      actions.querySelector('button').onclick=()=>{create.open=!create.open;if(create.open)row.querySelector('input').focus();};
    }
    const cards=[...view.querySelectorAll('.project-card')];
    cards.forEach(card=>{card.dataset.searchText=card.querySelector('h3')?.textContent || '';});
    workspaceCollection(view,cards,'projects','projects');
  }
  if (parts[0]==='library') {
    const cards=[...view.querySelectorAll('[data-lib]')];
    cards.forEach(card=>{
      card.dataset.searchText=card.querySelector('h3')?.textContent || '';
      if (card.querySelector('.library-technical')) return;
      const paragraphs=[...card.querySelectorAll('p.muted')].filter(p=>/^(image:|video:|Used in:)/.test(p.textContent.trim()));
      if (!paragraphs.length) return;
      const details=document.createElement('details');details.className='library-technical';
      const summary=document.createElement('summary');summary.textContent='Models & project usage';details.append(summary);
      paragraphs[0].before(details);paragraphs.forEach(p=>details.append(p));
    });
    workspaceCollection(view,cards,'characters','library');
  }
  const bulk = view.querySelector(':scope > .bulk-actions'), toolbar = view.querySelector('.collection-toolbar');
  if (bulk && toolbar) toolbar.append(bulk);
  if (['settings','ai','models'].includes(parts[0]) || parts[0]==='s' && ['c','l','style'].includes(parts[2])) workspaceSections(view);
  const save=view.querySelector('.save-bar button.primary, #save, #save-models');
  if (save) saveShortcut(()=>{if(!save.disabled)save.click();});
}
function enhanceBeatNavigation(editor) {
  const body=editor.querySelector('[data-film-editor-body]'), panel=editor.querySelector('.film-editor-panel');
  if (!body || !panel) return;
  panel.querySelector('.editor-sections')?.remove();
  labelWorkspaceFields(body);
  const edit=body.querySelector('.beat-edit'),generation=body.querySelector('.beat-generation');
  if (!edit) return;
  // Put authored action first; generation stays one tap away in the section bar.
  if (generation) edit.after(generation);
  const grid=edit.querySelector('.form-grid');
  const action=grid?.querySelector('[data-f="text"]')?.closest('.full');
  if(action)grid.prepend(action);
  const targets=[['Beat',edit],['Camera',body.querySelector('.film-camera3d')],['Dialogue',body.querySelector('[data-beat-dialogue]')],['Generate',generation],['Checks',body.querySelector('.beat-checks')]]
    .filter(([,el])=>el);
  const nav=document.createElement('nav');nav.className='editor-sections';nav.setAttribute('aria-label','Shot editor sections');
  targets.forEach(([label,target])=>{
    const button=document.createElement('button');button.type='button';button.dataset.uiOnly='';button.textContent=label;
    button.onclick=()=>{
      for(let parent=target;parent&&parent!==body;parent=parent.parentElement)if(parent.tagName==='DETAILS')parent.open=true;
      nav.querySelectorAll('button').forEach(b=>b.setAttribute('aria-pressed',String(b===button)));
      target.scrollIntoView({block:'start',behavior:'instant'});
      const control=target.querySelector('input:not([type=hidden]),textarea,select,summary,button');
      control?.focus({preventScroll:true});
    };
    button.setAttribute('aria-pressed',String(label==='Beat'));nav.append(button);
  });
  const header=panel.querySelector('.film-editor-head');header.after(nav);
  panel.style.setProperty('--editor-head-height',`${header.getBoundingClientRect().height}px`);
  if(panel._workspaceResize)panel._workspaceResize.disconnect();
  panel._workspaceResize=new ResizeObserver(()=>panel.style.setProperty('--editor-head-height',`${header.getBoundingClientRect().height}px`));panel._workspaceResize.observe(header);
}
// Contain keyboard focus in a shared dialog; restore the trigger when it closes.
document.querySelector('#modal').addEventListener('keydown',event=>{
  if(event.key!=='Tab' || document.body.classList.contains('activity-open'))return;
  const items=[...event.currentTarget.querySelectorAll('button:not([disabled]),input:not([disabled]),textarea:not([disabled]),select:not([disabled]),a[href],[tabindex="0"]')]
    .filter(el=>el.getClientRects().length && !(el.closest('details:not([open])')&&!el.matches('summary')));
  if(!items.length){event.preventDefault();return;}
  if(event.shiftKey&&document.activeElement===items[0]){event.preventDefault();items.at(-1).focus();}
  else if(!event.shiftKey&&document.activeElement===items.at(-1)){event.preventDefault();items[0].focus();}
});

// Closed overlays must not stay in the keyboard tab order.
for (const overlay of document.querySelectorAll('#palette,#lightbox')) {
  const sync=()=>{overlay.inert=!overlay.classList.contains('on');};sync();
  new MutationObserver(sync).observe(overlay,{attributes:true,attributeFilter:['class']});
}
document.querySelector('.skip-link')?.addEventListener('click',()=>{const view=document.querySelector('#view');view.tabIndex=-1;view.focus({preventScroll:true});});
