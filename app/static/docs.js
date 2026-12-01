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
  for (const key of Object.keys(C)) delete C[key];
  for (const timer of Object.values(CD.timers)) clearTimeout(timer);
  CD.timers = {}; CD.drafts = {}; CD.sel = null;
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
  navStart(); S.view = 'docs'; render();
  docsLoadTabs();
  if (D.cur && !D.files[D.cur]) await docFetch(D.cur).catch(() => docClose(D.cur, true));
  renderDocs();
  docLoadWorktrees();
  if (!D.list) { D.list = await api(`/api/projects/${S.project.id}/docs`); if (S.view === 'docs' && $('#dtree')) renderDocTree(); }
}

async function openDoc(path, line = null) {
  path = String(path).replace(/^\/workspace\//, '').replace(/^\.\//, '');
  if (!S.project) return;
  navStart();
  docsLoadTabs();
  if (!D.files[path]) await docFetch(path);
  guard(docLoadComments)(path);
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
  syncUrl();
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
  const nOpen = C[D.cur] ? C[D.cur].threads.filter((t) => t.status === 'open').length : 0;
  body.append(h(`<div class="dhead"><span class="crumb grow">${crumb}</span>
    ${nOpen ? `<button class="tag dctag" title="Naar de eerste opmerking">${nOpen} ${nOpen === 1 ? 'opmerking' : 'opmerkingen'}</button>` : ''}
    ${f.readonly && /^repos\//.test(D.cur) ? '<button class="btn sm" id="dwt" title="Een eigen worktree en branch voor jou in deze repo, met een eigen chat; meerdere bestanden komen in één branch en PR">Bewerken in worktree</button>'
    : f.readonly ? '<span class="tag">Alleen lezen</span>' : ''}
    ${docWorktreeTag(D.cur)}
    ${resultChatTags(D.cur) || '<button class="btn sm" id="dres" title="Maak dit document het resultaat van een chat">🎯 Aan chat hangen</button>'}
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
  const dres = body.querySelector('#dres'); if (dres) dres.onclick = () => attachResultDialog(D.cur, f.text);
  const wtb = body.querySelector('#dwt'); if (wtb) wtb.onclick = guard(() => docEditInWorktree(D.cur));
  const wtc = body.querySelector('.dwtchat'); if (wtc) wtc.onclick = guard(() => openChat(+wtc.dataset.chat));
  const ct = body.querySelector('.dctag');
  if (ct) ct.onclick = () => {
    if (f.mode === 'edit') { f.mode = 'preview'; renderDocs(); }
    const t = document.querySelector('#dbody .dthr'); if (t) t.scrollIntoView({ block: 'center' });
  };
  body.querySelectorAll('.seg button').forEach((b) => { b.onclick = () => { f.mode = b.dataset.m; renderDocs(); }; });
  $('#dmore').onclick = (ev) => {
    ev.stopPropagation();
    popMenu($('#dmore'), [
      ['🎯 Aan chat hangen…', () => attachResultDialog(D.cur, f.text)],
      ['Pad kopiëren', () => navigator.clipboard && navigator.clipboard.writeText(`/workspace/${D.cur}`).then(() => toast('Pad gekopieerd'))],
      ['Herladen', guard(async () => {
        if (isDirty(f) && !confirm('Je niet-opgeslagen wijzigingen gaan verloren. Herladen?')) return;
        await docFetch(D.cur); renderDocs();
      })],
      ['Sluiten', () => docClose(D.cur)],
    ]);
  };
  if (mode === 'preview') body.append(renderDocPreview(f));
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
    return `<div class="dl" data-line="${i + 1}"><span class="dn"><button class="dplus" title="Opmerking bij deze regel (Shift-klik: tot hier)">+</button>${i + 1}</span><span class="dt ${cls}">${html || ' '}</span></div>`;
  });
  const el = h(`<div class="dsrc">${rows.join('')}</div>`);
  if (f.flash && Date.now() < f.flashUntil) for (const l of f.flash) { const r = el.querySelector(`.dl[data-line="${l}"]`); if (r) r.classList.add('flash'); }
  docDecorate(el, f, lines, docSourceSpots(el));
  docSourcePlus(el);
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
  const flash = [];  // the lines that changed light up for a moment
  if (changed) { let line = 0; for (const [t] of changed) { if (t !== '-') line++; if (t === '+') flash.push(line); } }
  Object.assign(f, { text: d.text, version: d.version, readonly: d.readonly, stale: false, flash, flashUntil: Date.now() + 3000 });
  if (path !== D.cur || S.view !== 'docs') return;
  docRerender();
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
  // A bot names files relative to its repo (docs/plan.md) while they sit in the chat's worktree: let the server find it.
  guard(async () => {
    const q = new URLSearchParams({ path: a.dataset.doc });
    if (S.view === 'chat' && S.chatId) q.set('chat_id', S.chatId);
    const r = await api(`/api/projects/${S.project.id}/doc/resolve?${q}`);
    await openDoc(r.path, a.dataset.line ? +a.dataset.line : null);
  })();
});

// ---------------------------------------------------------------- remarks for colleagues and bots
// In the preview: select text and right-click (or the 💬 button by the selection, or Ctrl+Alt+M). In the source:
// click + next to a line (Shift-click another + for a range). Who a remark is for is in its text: every @bot named
// works it into the file, one after another, in the document's own chat; its answer, approval requests and an
// undo show under the remark. Every @person named gets a mention there. A remark follows its quoted lines when they
// move; when that text is gone it is listed as outdated.
const C = {};  // path -> { threads, chat_id }
const CD = { sel: null, drafts: {}, showResolved: false, timers: {} };
const TURN_STATE = { queued: 'wacht', running: 'bezig', done: 'klaar', stopped: 'gestopt', error: 'fout' };

async function docLoadComments(path) {
  const pid = S.project.id;
  const data = await api(`/api/projects/${pid}/doc-comments?path=${encodeURIComponent(path)}`);
  if (!S.project || S.project.id !== pid) return;
  C[path] = data;
  if (path === D.cur && S.view === 'docs' && D.files[path] && D.files[path].mode !== 'edit') docRerender();
}

function docCommentsSoon(path) {
  clearTimeout(CD.timers[path]);
  CD.timers[path] = setTimeout(() => guard(docLoadComments)(path), 250);
}

// Re-render without losing the scroll position or the remark being typed.
function docRerender() {
  const v = $('#view'); const top = v ? v.scrollTop : 0;
  const a = document.activeElement;
  const key = a && a.dataset && a.dataset.cbox; const pos = key ? a.selectionStart : 0;
  renderDocs();
  if (v) v.scrollTop = top;
  if (key) {
    const t = document.querySelector(`textarea[data-cbox="${key}"]`);
    if (t) { t.focus({ preventScroll: true }); try { t.setSelectionRange(pos, pos); } catch (e) { /* fine */ } }
  }
}

function docAnchor(t, lines) {
  const q = (t.quote || '').split('\n');
  if (!t.quote) return t.line_end <= lines.length ? { start: t.line_start, end: t.line_end } : null;
  let best = null;
  for (let i = 0; i + q.length <= lines.length; i++) {
    let same = true;
    for (let k = 0; k < q.length && same; k++) same = lines[i + k] === q[k];
    if (same && (best === null || Math.abs(i + 1 - t.line_start) < Math.abs(best - t.line_start))) best = i + 1;
  }
  return best === null ? null : { start: best, end: best + q.length - 1 };
}

function afterThreads(row) {
  let after = row;
  while (after.nextElementSibling && after.nextElementSibling.classList.contains('dthr')) after = after.nextElementSibling;
  return after;
}

const docLines = (a) => (a.start === a.end ? `Regel ${a.start}` : `Regels ${a.start}–${a.end}`);
const docExcerpt = (x) => (x ? ` · <span class="dexc">“${esc(x.length > 90 ? `${x.slice(0, 90)}…` : x)}”</span>` : '');

// Where remarks go in the source: under the line rows.
function docSourceSpots(el) {
  const row = (l) => el.querySelector(`.dl[data-line="${l}"]`);
  return {
    mark: (a, cls) => { for (let l = a.start; l <= a.end; l++) { const r = row(l); if (r) r.classList.add(cls); } },
    place: (line, node) => { const r = row(line); if (!r) return false; afterThreads(r).after(node); return true; },
    excerpt: () => {},
  };
}

// Where remarks go in the preview: under the block (paragraph, list item, table, ...) their last line belongs to.
function docPreviewSpots(el) {
  const blocks = [...el.querySelectorAll('[data-ls]')];
  const span = (b) => +b.dataset.le - +b.dataset.ls;
  const blockAt = (line) => {
    let best = null;
    for (const b of blocks) if (+b.dataset.ls <= line && line <= +b.dataset.le && (!best || span(b) < span(best))) best = b;
    if (best) return best;
    for (const b of blocks) if (+b.dataset.ls <= line) best = b;  // a blank line: the block above it
    return best || blocks[0] || null;
  };
  const leaves = (a) => blocks.filter((b) => +b.dataset.ls <= a.end && +b.dataset.le >= a.start && !b.matches('blockquote, .tablewrap'));
  const ranges = { dcm: [], dsel: [] };
  return {
    mark: (a, cls) => { const got = leaves(a); (got.length ? got : [blockAt(a.end)].filter(Boolean)).forEach((b) => b.classList.add(cls)); },
    place: (line, node) => {
      const b = blockAt(line); if (!b) return false;
      if (b.tagName === 'LI') { b.append(node); return true; }
      const at = b.closest('.tablewrap') || b;
      afterThreads(at).after(node); return true;
    },
    // The selected words themselves, with the CSS Custom Highlight API (no change to the HTML); where the browser
    // lacks it the marked blocks are enough.
    excerpt: (a, text, name) => { const r = docFindText(leaves(a), text); if (r) ranges[name].push(r); },
    paint: () => {
      if (!window.CSS || !CSS.highlights || typeof Highlight === 'undefined') return;
      for (const name of ['dcm', 'dsel']) CSS.highlights.set(name, new Highlight(...ranges[name]));
    },
  };
}

// A Range over `text` (whitespace-insensitive) in these blocks, or null.
function docFindText(blocks, text) {
  const want = String(text || '').replace(/\s+/g, ' ').trim();
  if (!want) return null;
  let flat = ''; const at = [];  // at[i] = [node, offset] of flat[i]
  for (const b of blocks) {
    if (flat && !flat.endsWith(' ')) { flat += ' '; at.push(null); }
    const w = document.createTreeWalker(b, NodeFilter.SHOW_TEXT);
    for (let n = w.nextNode(); n; n = w.nextNode()) {
      if (n.parentElement.closest('.dthr')) continue;
      for (let k = 0; k < n.data.length; k++) {
        const ch = /\s/.test(n.data[k]) ? ' ' : n.data[k];
        if (ch === ' ' && (flat.endsWith(' ') || !flat)) continue;
        flat += ch; at.push([n, k]);
      }
    }
  }
  const i = flat.indexOf(want);
  if (i < 0) return null;
  let s = i; while (s < at.length && !at[s]) s++;
  let e = i + want.length - 1; while (e > s && !at[e]) e--;
  if (!at[s] || !at[e]) return null;
  const r = document.createRange();
  r.setStart(at[s][0], at[s][1]); r.setEnd(at[e][0], at[e][1] + 1);
  return r;
}

function docDecorate(el, f, lines, spots) {
  const path = D.cur;
  const data = C[path];
  const threads = (data && data.threads) || [];
  const outdated = []; const resolved = [];
  for (const t of threads) {
    if (t.status === 'resolved') { resolved.push(t); continue; }
    const a = docAnchor(t, lines);
    if (!a) { outdated.push(t); continue; }
    spots.mark(a, 'cm');
    if (t.excerpt) spots.excerpt(a, t.excerpt, 'dcm');
    if (!spots.place(a.end, docThreadEl(t, f, a))) outdated.push(t);
  }
  const sel = CD.sel && CD.sel.path === path ? CD.sel : null;
  if (sel && sel.end <= lines.length) {
    spots.mark(sel, 'sel');
    if (sel.excerpt) spots.excerpt(sel, sel.excerpt, 'dsel');
    const box = h(`<div class="dthr new"><div class="dthead">${docLines(sel)}${docExcerpt(sel.excerpt)}</div></div>`);
    box.append(docComposer(f, { key: 'new', cancel: () => { CD.sel = null; docRerender(); },
      send: (body) => api(`/api/projects/${S.project.id}/doc-comments`, { method: 'POST', body: {
        path, line_start: sel.start, line_end: sel.end, quote: lines.slice(sel.start - 1, sel.end).join('\n'),
        excerpt: sel.excerpt || '', body } })
        .then(() => { CD.sel = null; }) }));
    spots.place(sel.end, box);
  }
  if (spots.paint) spots.paint();
  const foot = h(`<div class="dcfoot"></div>`);
  if (outdated.length) {
    foot.append(h(`<div class="dthead">Verouderd: de tekst waar deze opmerkingen bij hoorden staat er niet meer</div>`));
    for (const t of outdated) foot.append(docThreadEl(t, f, null));
  }
  if (resolved.length) {
    const tog = h(`<button class="btn sm">${CD.showResolved ? 'Verberg' : 'Toon'} afgeronde opmerkingen (${resolved.length})</button>`);
    tog.onclick = () => { CD.showResolved = !CD.showResolved; docRerender(); };
    foot.append(tog);
    if (CD.showResolved) for (const t of resolved) foot.append(docThreadEl(t, f, null));
  }
  if (foot.childElementCount) el.append(foot);
}

function docSourcePlus(el) {
  const path = D.cur;
  el.addEventListener('click', (ev) => {
    const plus = ev.target.closest('.dplus');
    if (!plus) return;
    ev.stopPropagation();
    const l = +plus.closest('.dl').dataset.line;
    if (ev.shiftKey && CD.sel && CD.sel.path === path) CD.sel = { path, start: Math.min(CD.sel.start, l), end: Math.max(CD.sel.end, l) };
    else CD.sel = { path, start: l, end: l };
    docFocusNew();
  });
}

function docFocusNew() {
  docRerender();
  const t = document.querySelector('textarea[data-cbox="new"]');
  if (t) { t.focus({ preventScroll: true }); t.scrollIntoView({ block: 'nearest' }); }
}

// ---------------------------------------------------------------- the preview: select text, remark on it
function renderDocPreview(f) {
  const text = f.draft ?? f.text;
  const lines = text.split('\n');
  if (lines.length > 1 && lines[lines.length - 1] === '') lines.pop();
  const el = h(`<div class="body dpreview">${md(text, { lines: true })}</div>`);
  docDecorate(el, f, lines, docPreviewSpots(el));
  el.addEventListener('contextmenu', (ev) => {
    const s = docSelection(el);
    if (!s) return;  // no selection: the browser's own menu
    ev.preventDefault();
    popMenu({ getBoundingClientRect: () => ({ left: ev.clientX, top: ev.clientY, bottom: ev.clientY }) }, [
      ['💬 Opmerking', () => docRemarkOn(s)],
      ['Kopiëren', () => navigator.clipboard && navigator.clipboard.writeText(s.text).then(() => toast('Gekopieerd'))],
    ]);
  });
  return el;
}

// The selection in the preview as source lines and the selected words, or null.
function docSelection(root) {
  const s = window.getSelection();
  if (!root || !s || s.isCollapsed || !s.rangeCount) return null;
  const r = s.getRangeAt(0);
  const common = r.commonAncestorContainer.nodeType === 1 ? r.commonAncestorContainer : r.commonAncestorContainer.parentElement;
  if (!root.contains(common) || common.closest('.dthr, .dcfoot')) return null;
  const blocks = [];
  const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  for (let n = w.nextNode(); n; n = w.nextNode()) {
    if (!r.intersectsNode(n) || !n.data.trim() || n.parentElement.closest('.dthr, .dcfoot')) continue;
    if (n === r.endContainer && r.endOffset === 0) continue;
    if (n === r.startContainer && r.startOffset >= n.data.length) continue;
    const b = n.parentElement.closest('[data-ls]');
    if (b) blocks.push(b);
  }
  if (!blocks.length) return null;
  const text = s.toString();
  const excerpt = text.replace(/\s+/g, ' ').trim().slice(0, 1000);
  if (!excerpt) return null;
  return { start: Math.min(...blocks.map((b) => +b.dataset.ls)), end: Math.max(...blocks.map((b) => +b.dataset.le)), excerpt, text, range: r };
}

function docRemarkOn(s) {
  if (!s) return;
  CD.sel = { path: D.cur, start: s.start, end: s.end, excerpt: s.excerpt };
  const sel = window.getSelection(); if (sel) sel.removeAllRanges();
  docSelButton(null);
  docFocusNew();
}

// A small 💬 button by the selection: on a phone or tablet there is no right mouse button.
function docSelButton(s) {
  const old = document.querySelector('.dselbtn');
  const pv = document.querySelector('.dpreview');
  if (!s || !pv) { if (old) old.remove(); return; }
  const btn = old || h(`<button class="dselbtn" title="Opmerking bij de selectie (Ctrl+Alt+M)">💬 Opmerking</button>`);
  if (!old) {
    btn.onmousedown = (ev) => ev.preventDefault();  // keep the selection
    btn.onclick = () => docRemarkOn(docSelection(document.querySelector('.dpreview')));
    pv.append(btn);
  }
  if (typeof s.range.getClientRects !== 'function') return;  // jsdom
  const rects = s.range.getClientRects(); const last = rects.length ? rects[rects.length - 1] : s.range.getBoundingClientRect();
  const box = pv.getBoundingClientRect();
  btn.style.top = `${last.bottom - box.top + 6}px`;
  btn.style.left = `${Math.max(4, Math.min(last.right - box.left - 40, box.width - 130))}px`;
}

let docSelTimer = null;
document.addEventListener('selectionchange', () => {
  clearTimeout(docSelTimer);
  docSelTimer = setTimeout(() => {
    if (S.view !== 'docs') return;
    const pv = document.querySelector('.dpreview');
    docSelButton(pv ? docSelection(pv) : null);
  }, 120);
});
document.addEventListener('keydown', (ev) => {
  if (S.view !== 'docs' || !(ev.ctrlKey || ev.metaKey) || !ev.altKey || ev.key.toLowerCase() !== 'm') return;
  const s = docSelection(document.querySelector('.dpreview'));
  if (s) { ev.preventDefault(); docRemarkOn(s); }
});

// ---------------------------------------------------------------- writing a remark
function docComposer(f, { key, send, cancel = null, resolve = null }) {
  const hint = f.readonly ? '@persoon krijgt een melding · bots passen dit bestand alleen in een worktree aan'
    : '@bot past het bestand aan · @persoon krijgt een melding · Ctrl+Enter plaatst';
  const el = h(`<div class="dcbox"><textarea data-cbox="${key}" rows="2" placeholder="Opmerking… typ @ voor een collega of bot"></textarea>
    <div class="dcrow"><button class="btn sm primary" data-send>${key === 'new' ? 'Plaatsen' : 'Reageren'}</button>
      <span class="muted dchint grow">${hint}</span>${resolve ? '<button class="btn sm" data-resolve>Afronden</button>' : ''}${cancel ? '<button class="btn sm" data-cancel>Annuleren</button>' : ''}</div></div>`);
  const ta = el.querySelector('textarea');
  ta.value = CD.drafts[key] || '';
  const ac = mentionAuto(ta, el, () => { CD.drafts[key] = ta.value; });
  ta.oninput = () => { CD.drafts[key] = ta.value; ac.input(); };
  const go = guard(async () => {
    const body = ta.value.trim();
    if (!body) { ta.focus(); return; }
    el.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    try { await send(body); } finally { el.querySelectorAll('button').forEach((b) => { b.disabled = false; }); }
    delete CD.drafts[key]; ta.blur();
    await docLoadComments(D.cur);
  });
  el.querySelector('[data-send]').onclick = () => go();
  ta.onkeydown = (ev) => {
    if (ac.key(ev)) return;
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); go(); }
    if (ev.key === 'Escape' && cancel) cancel();
  };
  if (cancel) el.querySelector('[data-cancel]').onclick = cancel;
  if (resolve) el.querySelector('[data-resolve]').onclick = resolve;
  return el;
}

function docAskEl(ask) {
  const t = ask.turn;
  const live = t && isLive(t);
  const state = t ? TURN_STATE[t.status] || t.status : ask.waiting ? 'wacht op de bot ervoor' : 'niet gestart';
  const el = h(`<div class="dask ${live ? 'live' : ''}"><div class="dawho"><span class="av bot">${initials(ask.bot.name)}</span>
    <b>@${esc(ask.bot.handle)}</b> <span class="muted">${live ? '<span class="busy"></span> ' : ''}${esc(state)}</span><span class="grow"></span></div></div>`);
  const who = el.querySelector('.dawho');
  if (t) {
    const chat = h(`<button class="btn sm" title="Open de documentchat met alle stappen">Chat</button>`);
    chat.onclick = guard(() => openChat(t.chat_id));
    who.append(chat);
  }
  if (ask.snapshot_id && t && !live) {
    const undo = h(`<button class="btn sm" title="Zet het bestand terug zoals het was vóór deze bot">Ongedaan maken</button>`);
    undo.onclick = guard(async () => {
      if (!confirm('Het bestand terugzetten zoals het was vóór deze bot eraan werkte? Latere wijzigingen gaan dan ook weg.')) return;
      await api(`/api/doc-snapshots/${ask.snapshot_id}/restore`, { method: 'POST' });
      toast('Teruggezet'); await docRefresh(D.cur);
    });
    who.append(undo);
  }
  for (const a of ask.approvals || []) {
    const what = a.args.path || a.args.command || a.args.file_path || '';
    const mine = t && S.me && t.requested_by === S.me.id;
    const card = h(`<div class="dappr"><span>Wil <b>${esc(a.tool)}</b>${what ? ` <code>${esc(String(what).slice(0, 160))}</code>` : ''}</span>
      ${mine ? '<button class="btn sm primary" data-d="allow_once">Toestaan</button><button class="btn sm" data-d="allow_always" title="Voor deze bot in deze documentchat">Altijd</button><button class="btn sm danger" data-d="deny">Weigeren</button>'
    : '<span class="muted">wacht op goedkeuring van wie het vroeg</span>'}</div>`);
    card.querySelectorAll('[data-d]').forEach((b) => {
      b.onclick = guard(async () => { await api(`/api/approvals/${a.id}`, { method: 'POST', body: { decision: b.dataset.d } }); await docLoadComments(D.cur); });
    });
    el.append(card);
  }
  if (ask.answer) el.append(h(`<div class="body dans ${ask.answer.kind === 'error' ? 'err' : ''}">${md(ask.answer.content)}</div>`));
  return el;
}

function docThreadEl(t, f, anchor) {
  const where = anchor ? docLines(anchor)
    : `Was regel ${t.line_start}${t.line_end !== t.line_start ? `–${t.line_end}` : ''}`;
  const el = h(`<div class="dthr ${t.status}" data-thread="${t.id}"><div class="dthead">${where}${docExcerpt(t.excerpt)}${t.status === 'resolved' ? ' · afgerond' : ''}</div></div>`);
  if (!anchor && t.quote) el.append(h(`<blockquote class="dquote">${esc(t.quote)}</blockquote>`));
  for (const i of t.items) {
    if (!i.body && i.ask) { el.append(docAskEl(i.ask)); continue; }  // a next bot named in the remark above
    const it = h(`<div class="dci"><div class="dcwho"><span class="av">${initials(i.author.name)}</span><b>${esc(i.author.name)}</b>
      <time class="muted">${timeOf(i.created_at)}</time></div><div class="body">${md(i.body)}</div></div>`);
    if (i.ask) it.append(docAskEl(i.ask));
    el.append(it);
  }
  const setStatus = (status) => guard(async () => {
    await api(`/api/doc-comments/${t.id}`, { method: 'PATCH', body: { status } }); await docLoadComments(D.cur);
  });
  if (t.status === 'resolved') {
    const re = h(`<div class="dcrow"><button class="btn sm">Heropenen</button></div>`);
    re.querySelector('button').onclick = setStatus('open');
    el.append(re);
  } else {
    el.append(docComposer(f, { key: `t${t.id}`, resolve: setStatus('resolved'),
      send: (body) => api(`/api/doc-comments/${t.id}/replies`, { method: 'POST', body: { body } }) }));
  }
  return el;
}

// Live: remarks change, or the bot in a document's chat moves on (approvals, answer, done: reload the file).
function docOnEvent(e) {
  if (!S.project || D.pid !== S.project.id) return;
  if (e.type === 'doc_comments') { if (C[e.path]) docCommentsSoon(e.path); return; }
  if (!['turn', 'message', 'message_update'].includes(e.type)) return;
  for (const [path, data] of Object.entries(C)) {
    if (!data) continue;
    const mine = data.chat_id === e.chat_id
      || data.threads.some((t) => t.items.some((i) => i.ask && i.ask.turn && i.ask.turn.chat_id === e.chat_id));
    if (!mine) continue;
    docCommentsSoon(path);
    if (e.type === 'turn' && !isLive(e.turn)) guard(docRefresh)(path);
  }
}

// ---------------------------------------------------------------- repo files through a worktree
// A file in /workspace/repos is edited in your own worktree (work/chat-<id>/<repo>) on your own branch, with its own
// chat; committing, pushing and the PR are asked of a bot there.
const WT_DOC = /^work\/chat-(\d+)\/([^/]+)\//;
D.wts = null;

function docLoadWorktrees() {
  api(`/api/projects/${S.project.id}/worktrees`).then((w) => {
    D.wts = w;
    if (S.view === 'docs' && D.cur && WT_DOC.test(D.cur)) docRerender();
  }).catch(() => {});
}

function docWorktreeTag(path) {
  const m = path && path.match(WT_DOC);
  if (!m) return '';
  const w = (D.wts || []).find((x) => path.startsWith(x.path + '/'));
  const chat = S.project && S.project.chats.find((c) => c.id === +m[1]);
  return `<span class="tag" title="Worktree /workspace/work/chat-${m[1]}/${esc(m[2])}">⎇ ${esc(w ? w.branch || 'losse commit' : m[2])}${w && w.dirty ? ' · gewijzigd' : ''}</span>
    ${chat ? `<button class="btn sm dwtchat" data-chat="${chat.id}" title="Vraag hier een bot om te committen, pushen of een PR te maken"># ${esc(chat.name)}</button>` : ''}`;
}

async function docEditInWorktree(path) {
  const w = await api(`/api/projects/${S.project.id}/doc/worktree`, { method: 'POST', body: { path } });
  await refreshProject();
  if (!w.exists) {
    toast(`Worktree klaar op ${w.branch}, maar daar bestaat ${baseName(path)} (nog) niet: die branch start vanaf de hoofdbranch van origin.`, true);
    return;
  }
  const i = D.tabs.indexOf(path);
  if (i >= 0) { D.tabs.splice(i, 1); delete D.files[path]; }  // the read-only copy makes way for the editable one
  D.list = null;
  D.wts = [...(D.wts || []).filter((x) => x.path !== w.worktree), { path: w.worktree, branch: w.branch, chat_id: w.chat_id }];
  await openDoc(w.path);
  D.files[w.path].mode = 'edit';
  docLoadWorktrees();
  renderDocs();
  toast(`Bewerk je kopie op branch ${w.branch}. Vraag in # ${S.project.chats.find((c) => c.id === w.chat_id)?.name || 'de chat'} een bot om te committen en een PR te maken.`);
  D.list = await api(`/api/projects/${S.project.id}/docs`); renderDocTree();
}
