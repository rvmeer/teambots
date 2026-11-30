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
    ${nOpen ? `<button class="tag dctag" title="Toon de opmerkingen in de bron">${nOpen} ${nOpen === 1 ? 'opmerking' : 'opmerkingen'}</button>` : ''}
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
  const ct = body.querySelector('.dctag'); if (ct) ct.onclick = () => { f.mode = 'source'; renderDocs(); };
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
    return `<div class="dl" data-line="${i + 1}"><span class="dn"><button class="dplus" title="Opmerking bij deze regel (Shift-klik: tot hier)">+</button>${i + 1}</span><span class="dt ${cls}">${html || ' '}</span></div>`;
  });
  const el = h(`<div class="dsrc">${rows.join('')}</div>`);
  if (f.flash && Date.now() < f.flashUntil) for (const l of f.flash) { const r = el.querySelector(`.dl[data-line="${l}"]`); if (r) r.classList.add('flash'); }
  docDecorate(el, f, lines);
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
// Click + next to a line (Shift-click another + for a range) and write a remark. "Vraag aan @bot" lets the bot work
// it into the file right away, in the document's own chat; its answer, approval requests and an undo show under the
// remark. A remark follows its quoted text when lines move; when that text is gone it is listed as outdated.
const C = {};  // path -> { threads, chat_id }
const CD = { sel: null, drafts: {}, showResolved: false, timers: {} };
const BOT_KEY = 'tb-doc-bot';
const TURN_STATE = { queued: 'wacht', running: 'bezig', done: 'klaar', stopped: 'gestopt', error: 'fout' };

async function docLoadComments(path) {
  const pid = S.project.id;
  const data = await api(`/api/projects/${pid}/doc-comments?path=${encodeURIComponent(path)}`);
  if (!S.project || S.project.id !== pid) return;
  C[path] = data;
  if (path === D.cur && S.view === 'docs' && D.files[path] && D.files[path].mode === 'source') docRerender();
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

function docDecorate(el, f, lines) {
  const path = D.cur;
  const data = C[path];
  const threads = (data && data.threads) || [];
  const row = (l) => el.querySelector(`.dl[data-line="${l}"]`);
  const outdated = []; const resolved = [];
  for (const t of threads) {
    if (t.status === 'resolved') { resolved.push(t); continue; }
    const a = docAnchor(t, lines);
    if (!a) { outdated.push(t); continue; }
    for (let l = a.start; l <= a.end; l++) { const r = row(l); if (r) r.classList.add('cm'); }
    const r = row(a.end);
    if (r) afterThreads(r).after(docThreadEl(t, f, a));
  }
  const sel = CD.sel && CD.sel.path === path ? CD.sel : null;
  if (sel && sel.end <= lines.length) {
    for (let l = sel.start; l <= sel.end; l++) { const r = row(l); if (r) r.classList.add('sel'); }
    afterThreads(row(sel.end)).after(h(`<div class="dthr new"></div>`));
    const box = el.querySelector('.dthr.new');
    box.append(h(`<div class="dthead">${sel.start === sel.end ? `Regel ${sel.start}` : `Regels ${sel.start}–${sel.end}`}</div>`),
      docComposer(f, { key: 'new', cancel: () => { CD.sel = null; docRerender(); },
        send: (body, botId) => api(`/api/projects/${S.project.id}/doc-comments`, { method: 'POST', body: {
          path, line_start: sel.start, line_end: sel.end, quote: lines.slice(sel.start - 1, sel.end).join('\n'), body, bot_id: botId } })
          .then(() => { CD.sel = null; }) }));
  }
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
  el.addEventListener('click', (ev) => {
    const plus = ev.target.closest('.dplus');
    if (!plus) return;
    ev.stopPropagation();
    const l = +plus.closest('.dl').dataset.line;
    if (ev.shiftKey && CD.sel && CD.sel.path === path) CD.sel = { path, start: Math.min(CD.sel.start, l), end: Math.max(CD.sel.end, l) };
    else CD.sel = { path, start: l, end: l };
    docRerender();
    const t = document.querySelector('textarea[data-cbox="new"]'); if (t) t.focus({ preventScroll: true });
  });
}

function docComposer(f, { key, send, cancel = null, resolve = null }) {
  const bots = (S.bots || []).filter((b) => !b.deleted_at);
  let last = null; try { last = Number(localStorage.getItem(BOT_KEY)) || null; } catch (e) { /* private mode */ }
  const canAsk = bots.length && !f.readonly;
  const pick = bots.find((b) => b.id === last) || bots[0];
  const el = h(`<div class="dcbox"><textarea data-cbox="${key}" rows="2" placeholder="${canAsk ? 'Opmerking… Ctrl+Enter vraagt het aan de bot' : 'Opmerking…'}"></textarea>
    <div class="dcrow">${canAsk ? `<select class="dcbot" title="Welke bot">${bots.map((b) => `<option value="${b.id}" ${b === pick ? 'selected' : ''}>@${esc(b.handle)}</option>`).join('')}</select>
      <button class="btn sm primary" data-ask>Vraag aan bot</button>` : ''}
      <button class="btn sm" data-plain>${key === 'new' ? 'Opmerking' : 'Reageren'}</button>
      <span class="grow"></span>${resolve ? '<button class="btn sm" data-resolve>Afronden</button>' : ''}${cancel ? '<button class="btn sm" data-cancel>Annuleren</button>' : ''}</div></div>`);
  const ta = el.querySelector('textarea');
  ta.value = CD.drafts[key] || '';
  ta.oninput = () => { CD.drafts[key] = ta.value; };
  const go = (ask) => guard(async () => {
    const body = ta.value.trim();
    if (!body) { ta.focus(); return; }
    let botId = null;
    if (ask) { botId = Number(el.querySelector('.dcbot').value); try { localStorage.setItem(BOT_KEY, botId); } catch (e) { /* private mode */ } }
    el.querySelectorAll('button').forEach((b) => { b.disabled = true; });
    try { await send(body, botId); } finally { el.querySelectorAll('button').forEach((b) => { b.disabled = false; }); }
    delete CD.drafts[key]; ta.blur();
    await docLoadComments(D.cur);
  })();
  const ask = el.querySelector('[data-ask]');
  if (ask) ask.onclick = () => go(true);
  el.querySelector('[data-plain]').onclick = () => go(false);
  ta.onkeydown = (ev) => {
    if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) { ev.preventDefault(); go(!!canAsk); }
    if (ev.key === 'Escape' && cancel) cancel();
  };
  if (cancel) el.querySelector('[data-cancel]').onclick = cancel;
  if (resolve) el.querySelector('[data-resolve]').onclick = resolve;
  return el;
}

function docAskEl(ask) {
  const t = ask.turn;
  const live = t && isLive(t);
  const state = t ? TURN_STATE[t.status] || t.status : 'niet gestart';
  const el = h(`<div class="dask ${live ? 'live' : ''}"><div class="dawho"><span class="av bot">${initials(ask.bot.name)}</span>
    <b>@${esc(ask.bot.handle)}</b> <span class="muted">${live ? '<span class="busy"></span> ' : ''}${esc(state)}</span><span class="grow"></span></div></div>`);
  const who = el.querySelector('.dawho');
  if (t) {
    const chat = h(`<button class="btn sm" title="Open de documentchat met alle stappen">Chat</button>`);
    chat.onclick = guard(() => openChat(t.chat_id));
    who.append(chat);
  }
  if (ask.snapshot_id && t && !live) {
    const undo = h(`<button class="btn sm" title="Zet het bestand terug zoals het was vóór deze vraag">Ongedaan maken</button>`);
    undo.onclick = guard(async () => {
      if (!confirm('Het bestand terugzetten zoals het was vóór deze vraag aan de bot? Latere wijzigingen gaan dan ook weg.')) return;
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
  const where = anchor ? (anchor.start === anchor.end ? `Regel ${anchor.start}` : `Regels ${anchor.start}–${anchor.end}`)
    : `Was regel ${t.line_start}${t.line_end !== t.line_start ? `–${t.line_end}` : ''}`;
  const el = h(`<div class="dthr ${t.status}" data-thread="${t.id}"><div class="dthead">${where}${t.status === 'resolved' ? ' · afgerond' : ''}</div></div>`);
  if (!anchor && t.quote) el.append(h(`<blockquote class="dquote">${esc(t.quote)}</blockquote>`));
  for (const i of t.items) {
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
      send: (body, botId) => api(`/api/doc-comments/${t.id}/replies`, { method: 'POST', body: { body, bot_id: botId } }) }));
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
