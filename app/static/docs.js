/* TeamBots documents: open, read and edit the .md files on the project's computer.
   Tabs per project, a source view with line numbers, a preview, and an editor that saves with
   a version check, so a change by a bot or a colleague in the meantime is never silently lost.
   Uses the helpers and state of app.js (S, $, h, esc, api, guard, md, dialog, toast). */
'use strict';

const D = {
  list: null, filter: '', pid: null,
  tabs: [], cur: null,
  files: {}, // path -> { text, version, readonly, draft (string|null), mode: 'source'|'preview'|'edit', stale, line }
};
const DOC_POLL_MS = 10000;
const docsKey = (pid) => `tb-docs-${pid}`;
const baseName = (p) => p.split('/').pop();
const isDirty = (f) => f && f.draft !== null && f.draft !== f.text;

function docsLoadTabs() {
  if (D.pid === S.project.id) return;
  D.pid = S.project.id; D.files = {}; D.list = null; D.tabs = []; D.cur = null;
  try {
    const saved = JSON.parse(localStorage.getItem(docsKey(D.pid)) || '{}');
    D.tabs = Array.isArray(saved.tabs) ? saved.tabs : []; D.cur = saved.cur || D.tabs[0] || null;
  } catch (e) { /* nothing saved */ }
}
function docsSaveTabs() {
  try { localStorage.setItem(docsKey(D.pid), JSON.stringify({ tabs: D.tabs, cur: D.cur })); } catch (e) { /* private mode */ }
}

async function showDocs() {
  S.view = 'docs'; render();
  docsLoadTabs();
  if (D.cur && !D.files[D.cur]) await docFetch(D.cur).catch(() => docClose(D.cur, true));
  renderDocs();
  if (!D.list) { D.list = await api(`/api/projects/${S.project.id}/docs`); if (S.view === 'docs' && $('#dtree')) renderDocTree(); }
}

async function openDoc(path, line = null) {
  path = String(path).replace(/^\/workspace\//, '').replace(/^\.\//, '');
  if (!S.project) return;
  docsLoadTabs();
  if (!D.files[path]) await docFetch(path);
  if (!D.tabs.includes(path)) D.tabs.push(path);
  D.cur = path; docsSaveTabs();
  if (line) { Object.assign(D.files[path], { line, scroll: true }); if (D.files[path].mode === 'preview') D.files[path].mode = 'source'; }
  if (S.view !== 'docs') { await showDocs(); return; }
  renderDocs();
}

async function docFetch(path) {
  const d = await api(`/api/projects/${S.project.id}/doc?path=${encodeURIComponent(path)}`);
  const old = D.files[path];
  D.files[path] = { text: d.text, version: d.version, readonly: d.readonly, draft: null,
    mode: old ? (old.mode === 'edit' && d.readonly ? 'source' : old.mode) : 'source', stale: false, line: old && old.line };
  return D.files[path];
}

function docClose(path, quiet = false) {
  const f = D.files[path];
  if (!quiet && isDirty(f) && !confirm(`${baseName(path)} heeft niet-opgeslagen wijzigingen. Toch sluiten?`)) return;
  const i = D.tabs.indexOf(path);
  D.tabs = D.tabs.filter((p) => p !== path); delete D.files[path];
  if (D.cur === path) D.cur = D.tabs[Math.min(i, D.tabs.length - 1)] || null;
  docsSaveTabs();
  if (!quiet) guard(showDocs)();
}

// ---------------------------------------------------------------- render
function renderDocs() {
  if (S.view !== 'docs') return;
  const col = $('#col');
  col.classList.add('wide');
  const f = D.cur && D.files[D.cur];
  col.innerHTML = `<div class="docs">
    <nav class="dtree" id="dtree"></nav>
    <section class="dmain">
      <div class="dtabs" id="dtabs"></div>
      <div id="dbody"></div>
    </section></div>`;
  renderDocTree();
  const tabs = $('#dtabs');
  for (const p of D.tabs) {
    const t = h(`<div class="dtab ${p === D.cur ? 'on' : ''}" title="${esc(p)}"><span class="grow">${esc(baseName(p))}</span>
      ${isDirty(D.files[p]) ? '<span class="ddot" title="Niet opgeslagen">●</span>' : ''}<button class="ib dx" title="Sluiten">×</button></div>`);
    t.onclick = guard(() => openDoc(p));
    t.querySelector('.dx').onclick = (ev) => { ev.stopPropagation(); docClose(p); };
    tabs.append(t);
  }
  const plus = h(`<button class="ib" title="Nieuw document">+</button>`);
  plus.onclick = newDocDialog;
  tabs.append(plus);
  const body = $('#dbody');
  if (!f) {
    body.innerHTML = `<div class="none dempty">Kies links een document, of maak er een met +.<br>
      Een pad naar een .md-bestand in een chatbericht opent ook hier.</div>`;
    return;
  }
  const parts = D.cur.split('/');
  const crumb = parts.map((x, i) => (i === parts.length - 1 ? `<b>${esc(x)}</b>` : esc(x))).join(' <span class="muted">/</span> ');
  const mode = f.mode;
  body.append(h(`<div class="dhead"><span class="crumb grow">${crumb}</span>
    ${f.readonly ? '<span class="tag" title="Bestanden in /workspace/repos bewerk je straks via een worktree">Alleen lezen</span>' : ''}
    <div class="seg">
      <button data-m="source" class="${mode === 'source' ? 'on' : ''}" title="Bron met regelnummers">Bron</button>
      <button data-m="preview" class="${mode === 'preview' ? 'on' : ''}" title="Opgemaakt">Voorbeeld</button>
      ${f.readonly ? '' : `<button data-m="edit" class="${mode === 'edit' ? 'on' : ''}" title="Bewerken">Bewerken</button>`}
    </div>
    ${mode === 'edit' ? `<button class="btn sm primary" id="dsave" ${isDirty(f) ? '' : 'disabled'}>Opslaan</button>` : ''}
    <button class="ib" id="dmore" title="Meer">⋯</button></div>`));
  if (f.stale) {
    const bar = h(`<div class="dstale">Het bestand is intussen gewijzigd (door een bot of collega).
      <button class="btn sm">Herladen</button></div>`);
    bar.querySelector('button').onclick = guard(async () => {
      if (isDirty(f) && !confirm('Je niet-opgeslagen wijzigingen gaan verloren. Herladen?')) return;
      await docFetch(D.cur); renderDocs();
    });
    body.append(bar);
  }
  body.querySelectorAll('.seg button').forEach((b) => { b.onclick = () => { f.mode = b.dataset.m; renderDocs(); }; });
  $('#dmore').onclick = (ev) => {
    ev.stopPropagation();
    popMenu($('#dmore'), [
      ['Pad kopiëren', () => navigator.clipboard && navigator.clipboard.writeText(`/workspace/${D.cur}`).then(() => toast('Pad gekopieerd'))],
      ['Herladen', guard(async () => {
        if (isDirty(f) && !confirm('Je niet-opgeslagen wijzigingen gaan verloren. Herladen?')) return;
        await docFetch(D.cur); renderDocs();
      })],
      ['Sluiten', () => docClose(D.cur)],
    ]);
  };
  if (mode === 'preview') body.append(h(`<div class="body dpreview">${md(f.draft ?? f.text)}</div>`));
  else if (mode === 'edit') body.append(renderDocEditor(f));
  else body.append(renderDocSource(f));
  const save = $('#dsave');
  if (save) save.onclick = guard(() => docSave(D.cur));
  if (f.line) {  // opened from a path:line in a chat; stays marked until another line is asked for
    const el = body.querySelector(`.dl[data-line="${f.line}"]`);
    if (el) { el.classList.add('hl'); if (f.scroll) el.scrollIntoView({ block: 'center' }); }
    f.scroll = false;
  }
}

function renderDocTree() {
  const nav = $('#dtree');
  nav.innerHTML = `<input id="dfilter" placeholder="Zoek document" value="${esc(D.filter)}" autocomplete="off">
    <div class="dlist" id="dlist"></div>`;
  const list = $('#dlist');
  const fill = () => {
    list.replaceChildren();
    if (!D.list) { list.append(h('<div class="none">Laden…</div>')); return; }
    const q = D.filter.trim().toLowerCase();
    const items = D.list.filter((d) => !q || d.path.toLowerCase().includes(q));
    if (!items.length) { list.append(h(`<div class="none">${D.list.length ? 'Niets gevonden.' : 'Nog geen .md-bestanden in /workspace.'}</div>`)); return; }
    let group = null;
    for (const d of items) {
      const dir = d.path.includes('/') ? d.path.slice(0, d.path.lastIndexOf('/')) : '/workspace';
      if (dir !== group) { group = dir; list.append(h(`<div class="dgroup" title="${esc(dir)}">${esc(dir)}</div>`)); }
      const it = h(`<button class="ditem ${d.path === D.cur ? 'on' : ''}" title="${esc(d.path)}${d.readonly ? ' (alleen lezen)' : ''}">
        <span class="grow">${esc(baseName(d.path))}</span>${d.readonly ? '<span class="muted" aria-label="alleen lezen">🔒</span>' : ''}</button>`);
      it.onclick = guard(() => openDoc(d.path));
      list.append(it);
    }
  };
  fill();
  $('#dfilter').oninput = (ev) => { D.filter = ev.target.value; fill(); };
}

// Source with line numbers; wrapped lines keep one number, like the editor in a code review.
function renderDocSource(f) {
  const lines = (f.draft ?? f.text).split('\n');
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  const rows = lines.map((l, i) => {
    let cls = '';
    if (/^#{1,6}\s/.test(l)) cls = 'h';
    else if (/^\s*([-*+]|\d+[.)])\s/.test(l)) cls = 'li';
    else if (/^\s*>/.test(l)) cls = 'q';
    else if (/^\s*```/.test(l)) cls = 'fence';
    const html = esc(l).replace(/\*\*(?=\S)(.*?\S)\*\*/g, '<b>**$1**</b>').replace(/`([^`]+)`/g, '<code>`$1`</code>');
    return `<div class="dl" data-line="${i + 1}"><span class="dn">${i + 1}</span><span class="dt ${cls}">${html || ' '}</span></div>`;
  });
  const el = h(`<div class="dsrc">${rows.join('')}</div>`);
  if (!f.readonly) el.ondblclick = (ev) => {
    const row = ev.target.closest('.dl');
    f.mode = 'edit'; renderDocs();
    const ta = $('#dta');
    if (ta && row) docCaretToLine(ta, +row.dataset.line);
  };
  return el;
}

function docCaretToLine(ta, line) {
  const lines = ta.value.split('\n');
  let pos = 0;
  for (let i = 0; i < Math.min(line - 1, lines.length); i++) pos += lines[i].length + 1;
  ta.focus(); ta.setSelectionRange(pos, pos);
  const lh = parseFloat(getComputedStyle(ta).lineHeight) || 20;
  const v = $('#view'); if (v) v.scrollTop = Math.max(0, ta.offsetTop + (line - 5) * lh);
}

function renderDocEditor(f) {
  const el = h(`<div class="dedit"><div class="dgut" id="dgut"></div><textarea id="dta" spellcheck="false" wrap="off"></textarea></div>`);
  const ta = el.querySelector('textarea'); const gut = el.querySelector('.dgut');
  ta.value = f.draft ?? f.text;
  const sync = () => {
    const n = ta.value.split('\n').length;
    if (gut.childElementCount !== n) gut.textContent = Array.from({ length: n }, (_, i) => i + 1).join('\n');
    ta.style.height = 'auto'; ta.style.height = `${ta.scrollHeight + 2}px`;
  };
  ta.oninput = () => {
    const was = isDirty(f);
    f.draft = ta.value; sync();
    if (was !== isDirty(f)) docMarkDirty(f);
  };
  ta.onkeydown = (ev) => {
    if ((ev.ctrlKey || ev.metaKey) && ev.key === 's') { ev.preventDefault(); guard(() => docSave(D.cur))(); }
    if (ev.key === 'Tab' && !ev.shiftKey) {  // a tab key indents instead of leaving the editor
      ev.preventDefault();
      ta.setRangeText('  ', ta.selectionStart, ta.selectionEnd, 'end'); ta.oninput();
    }
  };
  requestAnimationFrame(sync);
  return el;
}

// Only the save button and the dot on the tab change; the textarea keeps its focus and caret.
function docMarkDirty(f) {
  const save = $('#dsave'); if (save) save.disabled = !isDirty(f);
  const tab = document.querySelector('.dtab.on');
  if (!tab) return;
  const dot = tab.querySelector('.ddot');
  if (isDirty(f) && !dot) tab.querySelector('.grow').after(h('<span class="ddot" title="Niet opgeslagen">●</span>'));
  if (!isDirty(f) && dot) dot.remove();
}

// ---------------------------------------------------------------- save, conflicts
async function docSave(path, force = false) {
  const f = D.files[path];
  if (!f || !isDirty(f)) return;
  try {
    const r = await api(`/api/projects/${S.project.id}/doc?path=${encodeURIComponent(path)}`,
      { method: 'PUT', body: { text: f.draft, base_version: f.version, force } });
    f.text = f.draft; f.version = r.version; f.draft = null; f.stale = false;
    toast(`${baseName(path)} opgeslagen`);
    renderDocs();
  } catch (e) {
    if (e.status !== 409) throw e;
    docConflict(path);
  }
}

function docConflict(path) {
  const f = D.files[path];
  const d = dialog('Bestand is intussen gewijzigd', `<p>Iemand (een bot of collega) heeft <b>${esc(baseName(path))}</b> aangepast
    sinds je het opende. Wat wil je doen?</p><div class="ddiff" id="ddiff"><div class="none">Verschillen laden…</div></div>
    <p class="muted" style="font-size:13px"><b>Overschrijven</b> zet jouw versie terug en gooit hun wijziging weg.
    <b>Herladen</b> haalt hun versie op; jouw wijzigingen gaan dan verloren (kopieer ze eerst als je ze wilt houden).</p>
    <div class="rowbtns"><button type="button" class="btn" id="dreload">Herladen</button></div>`,
  { ok: 'Overschrijven', danger: true, onOk: () => docSave(path, true) });
  d.style.width = 'min(760px, calc(100vw - 28px))';
  d.querySelector('#dreload').onclick = guard(async () => { d.close(); await docFetch(path); renderDocs(); });
  api(`/api/projects/${S.project.id}/doc?path=${encodeURIComponent(path)}`).then((theirs) => {
    const box = d.querySelector('#ddiff'); if (!box) return;
    box.innerHTML = docDiffHtml(theirs.text, f.draft ?? f.text);
  }).catch(() => {});
}

// A plain line diff (longest common subsequence): - their line, + yours. Documents are small.
function docDiff(a, b) {
  const A = a.split('\n'), B = b.split('\n');
  if (A.length * B.length > 4e6) return null;
  const n = A.length, m = B.length;
  const L = Array.from({ length: n + 1 }, () => new Uint32Array(m + 1));
  for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
  const out = []; let i = 0, j = 0;
  while (i < n && j < m) {
    if (A[i] === B[j]) { out.push([' ', A[i]]); i++; j++; } else if (L[i + 1][j] >= L[i][j + 1]) out.push(['-', A[i++]]); else out.push(['+', B[j++]]);
  }
  while (i < n) out.push(['-', A[i++]]);
  while (j < m) out.push(['+', B[j++]]);
  return out;
}
function docDiffHtml(theirs, mine) {
  const diff = docDiff(theirs, mine);
  if (!diff) return '<div class="none">Te groot om de verschillen te tonen.</div>';
  const keep = diff.map((x, k) => x[0] !== ' ' || diff.slice(Math.max(0, k - 2), k + 3).some((y) => y[0] !== ' '));
  let html = '', skipped = false;
  diff.forEach(([t, l], k) => {
    if (!keep[k]) { if (!skipped) html += '<div class="dd gap">⋯</div>'; skipped = true; return; }
    skipped = false;
    html += `<div class="dd ${t === '-' ? 'del' : t === '+' ? 'add' : ''}"><span>${t === '-' ? 'hun' : t === '+' ? 'jij' : ''}</span>${esc(l) || ' '}</div>`;
  });
  return html || '<div class="none">Geen verschillen.</div>';
}

// ---------------------------------------------------------------- new document
function newDocDialog() {
  dialog('Nieuw document', `<label class="field"><span>Pad (in /workspace)</span><input name="path" required value="docs/" placeholder="docs/notities.md">
    <small>Eindigt op .md. Mappen worden aangemaakt. Niet in /workspace/repos.</small></label>`, {
    ok: 'Maken',
    onOk: async (d) => {
      let p = d.querySelector('[name=path]').value.trim().replace(/^\/workspace\//, '');
      if (!/\.md$/i.test(p)) p += '.md';
      const title = baseName(p).replace(/\.md$/i, '').replace(/[-_]+/g, ' ');
      await api(`/api/projects/${S.project.id}/doc?path=${encodeURIComponent(p)}`, { method: 'PUT', body: { text: `# ${title}\n\n`, base_version: null } });
      D.list = null;
      await openDoc(p);
      D.files[p].mode = 'edit'; renderDocs();
      D.list = await api(`/api/projects/${S.project.id}/docs`); renderDocTree();
    },
  });
}

// ---------------------------------------------------------------- live changes
// The app announces its own saves; a bot writes with its own tools, so open documents are also checked now and then.
async function docRefresh(path, version = null) {
  const f = D.files[path];
  if (!f || (version && version === f.version)) return;
  const d = await api(`/api/projects/${S.project.id}/doc?path=${encodeURIComponent(path)}`).catch(() => null);
  if (!d || d.version === f.version) return;
  if (isDirty(f) || f.mode === 'edit') {
    if (!f.stale) { f.stale = true; if (path === D.cur) renderDocs(); }
    return;
  }
  const changed = docDiff(f.text, d.text);
  Object.assign(f, { text: d.text, version: d.version, readonly: d.readonly, stale: false });
  if (path !== D.cur || S.view !== 'docs') return;
  const scroll = $('#view').scrollTop;
  renderDocs();
  $('#view').scrollTop = scroll;
  if (changed && f.mode === 'source') {  // light up the lines that changed for a moment
    let line = 0;
    for (const [t] of changed) { if (t !== '-') line++; if (t === '+') { const el = document.querySelector(`.dl[data-line="${line}"]`); if (el) el.classList.add('flash'); } }
  }
}

function docEvent(e) {
  if (!S.project || D.pid !== S.project.id) return;
  if (D.list && !D.list.some((d) => d.path === e.path)) {
    api(`/api/projects/${S.project.id}/docs`).then((l) => { D.list = l; if (S.view === 'docs') renderDocTree(); }).catch(() => {});
  }
  guard(docRefresh)(e.path, e.version);
}

setInterval(() => {
  if (S.view === 'docs' && D.cur && document.visibilityState === 'visible') guard(docRefresh)(D.cur);
}, DOC_POLL_MS);

window.addEventListener('beforeunload', (ev) => {
  if (Object.values(D.files).some(isDirty)) { ev.preventDefault(); ev.returnValue = ''; }
});

// A .md path in a chat message opens the document (see inline() in app.js).
document.addEventListener('click', (ev) => {
  const a = ev.target.closest && ev.target.closest('a.doclink');
  if (!a) return;
  ev.preventDefault();
  guard(() => openDoc(a.dataset.doc, a.dataset.line ? +a.dataset.line : null))();
});
