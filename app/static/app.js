/* TeamBots web UI: projects with shared chats, bots addressed with @handle, approvals, files,
   project settings with the DevOps link, and admin. No build step. */
'use strict';

const S = {
  me: null, config: {}, projects: [], project: null, bots: [], chatId: null, messages: [], turns: [],
  view: 'empty', models: null, es: null,
  workOpen: {}, // turn id -> whether its "Stappen" are open, once someone clicked them
  stepOpen: {}, // step message id -> scroll positions of its Invoer/Uitvoer, while it is unfolded
};

// ---------------------------------------------------------------- keyboard on phones
// The on-screen keyboard shrinks the visible area; the browser then slides the whole page up to keep the
// text field in view, which pushes the top bar off screen. Instead, make the app exactly as tall as the
// visible area and keep the page at the top. Not while pinch-zoomed: then the user is panning on purpose.
if (window.visualViewport) {
  const vv = window.visualViewport;
  const fit = () => {
    if (vv.scale > 1.01) return;
    document.documentElement.style.setProperty('--app-h', `${Math.round(vv.height)}px`);
    if (window.scrollY || vv.offsetTop) window.scrollTo(0, 0);
  };
  vv.addEventListener('resize', fit);
  vv.addEventListener('scroll', fit);
  fit();
}

// ---------------------------------------------------------------- helpers
const $ = (sel, el = document) => el.querySelector(sel);
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const h = (html) => { const t = document.createElement('template'); t.innerHTML = html.trim(); return t.content.firstElementChild; };
const initials = (name) => esc((name || '?').trim().slice(0, 1));
const timeOf = (iso) => { try { return new Date(iso.endsWith('Z') || iso.includes('+') ? iso : iso + 'Z').toLocaleTimeString('nl-NL', { hour: '2-digit', minute: '2-digit' }); } catch (e) { return ''; } };

function gatewayPath(path) {
  if (!S.config.gateway || !path.startsWith('/api/')) return path;
  if (path.startsWith('/api/federation/')) return path;
  const project = /^\/api\/(v1\/)?projects\/([a-z][a-z0-9-]*):(\d+)(\/|$|\?)/.exec(path);
  if (project) return path.replace(project[0], `/f/${project[2]}/api/${project[1] || ''}projects/${project[3]}${project[4]}`);
  if (S.config.home && (/^\/api\/(?:v1\/)?projects\/\d+(?:\/|$|\?)/.test(path) || path.startsWith('/api/private-instance'))) return path;
  if (/^\/api\/(?:projects(?:\?|$)|config$|me$|fleet(?:\/|$)|v1\/me\/)/.test(path)) return path;
  const org = S.project && S.project.org;
  return org ? `/f/${org}${path}` : path;
}

const remoteProject = (value) => /^[a-z][a-z0-9-]*:[1-9]\d*$/.test(String(value || ''));
const projectId = (value) => S.config.gateway && remoteProject(value) ? value
  : (!S.config.gateway || S.config.home) ? Number(value) || null : null;

async function api(path, opts = {}) {
  const init = { method: opts.method || 'GET', headers: { ...(opts.headers || {}) }, credentials: 'same-origin' };
  if (opts.body instanceof FormData) init.body = opts.body;
  else if (opts.body !== undefined) { init.body = JSON.stringify(opts.body); init.headers['Content-Type'] = 'application/json'; }
  let r;
  try { r = await fetch(gatewayPath(path), init); } catch (e) {
    if (navigator.onLine !== false) { appDown(); throw new Unavailable(); }
    throw new Error('Geen internetverbinding');
  }
  if (isDownResponse(r)) { appDown(); throw new Unavailable(); }
  if (r.status === 401 && !opts.allow401) {
    if (S.config.gateway && gatewayPath(path).startsWith('/f/')) throw new Error('Log rechtstreeks in bij de organisatie en koppel je account opnieuw');
    S.me = null; render(); throw new Error('Niet ingelogd');
  }
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  if (!r.ok) {
    const msg = data && data.detail ? (typeof data.detail === 'string' ? data.detail : JSON.stringify(data.detail)) : `HTTP ${r.status}`;
    const err = new Error(msg); err.status = r.status; err.detail = data && data.detail; throw err;
  }
  return data;
}

// ---------------------------------------------------------------- unavailable during a deployment
// While the app restarts (a deployment), Caddy answers with 503 and X-TeamBots-Down, or the request fails outright.
// Then a modal covers TeamBots instead of error toasts; once /healthz answers again the page reloads in the same
// chat, so the browser also gets the new version. Unsent messages stay: drafts are kept in localStorage.
class Unavailable extends Error { constructor() { super('TeamBots is even niet bereikbaar'); } }
let downSince = null;

function isDownResponse(r) {
  if (r.headers.get('X-TeamBots-Down')) return true;
  // Without the header: the proxy's own 502/504 (no JSON); the app's 502s carry a JSON detail.
  return (r.status === 502 || r.status === 504) && !(r.headers.get('Content-Type') || '').includes('json');
}

function appDown() {
  if (downSince) return;
  downSince = Date.now();
  if (S.es) { S.es.close(); S.es = null; }
  for (const t of document.querySelectorAll('#toasts .toast.bad')) t.remove();
  const d = h(`<dialog class="dlg down" aria-live="polite"><div class="pad"><div class="downhead"><span class="spin"></span>
    <h2>TeamBots wordt bijgewerkt</h2></div>
    <p>Er wordt een nieuwe versie uitgerold. Zodra TeamBots weer bereikbaar is, laadt deze pagina vanzelf opnieuw.</p>
    <p class="muted">Berichten die je nog niet verstuurd hebt, blijven bewaard. Bots die bezig waren, worden gestopt.</p></div></dialog>`);
  d.addEventListener('cancel', (ev) => ev.preventDefault()); // Esc does not close it
  document.body.append(d);
  d.showModal();
  setTimeout(waitUntilUp, 2000);
}

async function waitUntilUp() {
  try {
    const r = await fetch('/healthz', { cache: 'no-store' });
    if (r.ok && !r.headers.get('X-TeamBots-Down')) { reloadHere(); return; }
  } catch (e) { /* still down */ }
  setTimeout(waitUntilUp, 2000);
}

function reloadHere() { location.replace(S.me ? urlOf() : here()); }

// The event stream breaks first when the app stops; check whether the app is gone or this was a blip.
async function checkUp() {
  if (downSince) return;
  try {
    const r = await fetch('/healthz', { cache: 'no-store' });
    if (r.ok || !isDownResponse(r)) return;
  } catch (e) { if (navigator.onLine === false) return; }
  appDown();
}

function toast(text, bad = false) {
  if (bad && downSince) return; // the modal already says what is going on
  const el = h(`<div class="toast ${bad ? 'bad' : ''}">${esc(text)}</div>`);
  $('#toasts').append(el);
  setTimeout(() => el.remove(), bad ? 6000 : 3000);
}

const guard = (fn) => async (...args) => { try { await fn(...args); } catch (e) { if (e.message !== 'Niet ingelogd' && !(e instanceof Unavailable)) toast(e.message, true); } };

function dialog(title, bodyHtml, { ok = 'Opslaan', onOk, danger = false } = {}) {
  const d = h(`<dialog class="dlg"><form method="dialog" class="pad"><h2>${esc(title)}</h2>${bodyHtml}
    <div class="dfoot"><button type="button" class="btn" data-x>Annuleren</button>
    ${onOk ? `<button class="btn primary ${danger ? 'danger' : ''}" data-ok>${esc(ok)}</button>` : ''}</div></form></dialog>`);
  document.body.append(d);
  d.querySelector('[data-x]').onclick = () => d.close();
  d.addEventListener('close', () => d.remove());
  d.querySelector('form').onsubmit = async (ev) => {
    ev.preventDefault();
    try { if (onOk) await onOk(d); d.close(); } catch (e) { toast(e.message, true); }
  };
  d.showModal();
  return d;
}

function popMenu(anchor, items) {
  document.querySelectorAll('.pop').forEach((p) => p.remove());
  const r = anchor.getBoundingClientRect();
  const el = h(`<div class="pop"></div>`);
  for (const [label, fn] of items) {
    const b = h(`<button class="popitem"><span>${esc(label)}</span></button>`);
    b.onclick = () => { el.remove(); fn(); };
    el.append(b);
  }
  document.body.append(el);
  el.style.left = `${Math.max(8, Math.min(r.left, innerWidth - el.offsetWidth - 8))}px`;
  el.style.top = `${r.top - el.offsetHeight - 6 > 0 ? r.top - el.offsetHeight - 6 : r.bottom + 6}px`;
  setTimeout(() => document.addEventListener('click', () => el.remove(), { once: true }), 0);
}

// @-autocomplete in a textarea: typing @ lists the bots and the other people of the project; arrows, Enter or Tab
// pick one. The menu opens above the textarea inside host (position:relative). key(ev) returns true when it took
// the key, so the caller's own Enter/Escape handling is skipped while the menu is open.
function mentionAuto(ta, host, after = () => {}) {
  let menu = null; let sel = 0; let matches = [];
  const close = () => { if (menu) menu.remove(); menu = null; };
  const at = () => { const m = /(^|\s)@([a-z0-9-]*)$/i.exec(ta.value.slice(0, ta.selectionStart)); return m ? m[2].toLowerCase() : null; };
  const pick = (b) => {
    const pos = ta.selectionStart; const before = ta.value.slice(0, pos).replace(/@([a-z0-9-]*)$/i, `@${b.handle} `);
    ta.value = before + ta.value.slice(pos); ta.selectionStart = ta.selectionEnd = before.length; close();
    after(); ta.focus();
  };
  const show = () => {
    const q = at(); close();
    if (q === null) return;
    const people = (S.members || []).filter((m) => m.handle && (!S.me || m.user_id !== S.me.id)).map((m) => ({ handle: m.handle, name: m.name || m.email, person: true }));
    const bots = (S.bots || []).filter((b) => !b.deleted_at && !b.disabled);
    matches = [...bots, ...people].filter((b) => b.handle.startsWith(q) || b.name.toLowerCase().includes(q));
    if (!matches.length) return;
    sel = Math.min(sel, matches.length - 1);
    menu = h(`<div class="mmenu"></div>`);
    matches.forEach((b, i) => {
      const r = h(`<button type="button" class="mrow ${i === sel ? 'sel' : ''}"><span class="av ${b.person ? '' : 'bot'}" style="width:22px;height:22px;font-size:10px">${initials(b.name)}</span><b>@${esc(b.handle)}</b><span class="md">${esc(b.name)} · ${b.person ? 'persoon' : esc(b.model || 'bot')}</span></button>`);
      r.onmousedown = (ev) => { ev.preventDefault(); pick(b); };
      menu.append(r);
    });
    host.append(menu);
  };
  ta.addEventListener('blur', () => setTimeout(close, 100));
  return {
    input: () => { sel = 0; show(); },
    key: (ev) => {
      if (!menu) return false;
      if (['ArrowDown', 'ArrowUp'].includes(ev.key)) { ev.preventDefault(); sel = (sel + (ev.key === 'ArrowDown' ? 1 : -1) + matches.length) % matches.length; show(); return true; }
      if (ev.key === 'Enter' || ev.key === 'Tab') { ev.preventDefault(); pick(matches[sel]); return true; }
      if (ev.key === 'Escape') { ev.preventDefault(); close(); return true; }
      return false;
    },
  };
}

function setTheme(t) {
  if (t) document.documentElement.dataset.theme = t; else delete document.documentElement.dataset.theme;
  try { t ? localStorage.setItem('tb_theme', t) : localStorage.removeItem('tb_theme'); } catch (e) {}
}

// Markdown for chat messages: fenced code, headings, lists, tables, quotes, rules, paragraphs;
// inline code, bold, italics, strikethrough, links, images and draw.io diagrams from /workspace and @mentions.
// With { lines: true } every block carries the source lines it came from (data-ls/data-le), so a selection in the
// preview of a document can be turned back into lines.
function md(text, opts = {}) {
  const src = String(text || '').replace(/\r\n?/g, '\n');
  const FENCE = /```([^\n`]*)\n?([\s\S]*?)(?:```|$)/g;
  const lineAt = (pos) => (opts.lines ? src.slice(0, pos).split('\n').length : null);
  let out = '', last = 0, m;
  while ((m = FENCE.exec(src)) !== null) {
    if (m[0] === '') { FENCE.lastIndex++; continue; }
    out += mdBlocks(src.slice(last, m.index), lineAt(last));
    out += `<pre${mdLn(lineAt(m.index), lineAt(m.index + m[0].length - 1))}><code>${esc(m[2].replace(/\n$/, ''))}</code></pre>`;
    last = m.index + m[0].length;
  }
  return out + mdBlocks(src.slice(last), lineAt(last));
}
const mdLn = (a, b) => (a === null || a === undefined ? '' : ` data-ls="${a}" data-le="${b}"`);
const MD_LIST = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const MD_TSEP = /^\s*\|?\s*:?-+:?\s*(\|\s*:?-+:?\s*)*\|?\s*$/;
function mdRow(line) {
  let s = line.trim();
  if (s.startsWith('|')) s = s.slice(1);
  if (s.endsWith('|') && !s.endsWith('\\|')) s = s.slice(0, -1);
  const cells = [''];
  let tick = false;  // a | inside `code` or escaped as \| stays in the cell
  for (let k = 0; k < s.length; k++) {
    if (s[k] === '\\' && s[k + 1] === '|') { cells[cells.length - 1] += '|'; k++; continue; }
    if (s[k] === '`') tick = !tick;
    if (s[k] === '|' && !tick) cells.push(''); else cells[cells.length - 1] += s[k];
  }
  return cells.map((c) => c.trim());
}
function mdBlocks(src, base = null) {
  const L = src.split('\n');
  const ln = (a, b) => (base === null ? '' : mdLn(base + a, base + b));
  let out = '', i = 0;
  const isStart = (k) => {
    const l = L[k];
    return /^\s*$/.test(l) || /^#{1,6}\s/.test(l) || /^\s*>/.test(l) || /^\s*([-*_])(\s*\1){2,}\s*$/.test(l)
      || MD_LIST.test(l) || (l.includes('|') && k + 1 < L.length && MD_TSEP.test(L[k + 1]) && L[k + 1].includes('-'));
  };
  while (i < L.length) {
    const l = L[i];
    let m;
    if (/^\s*$/.test(l)) { i++; continue; }
    if ((m = l.match(/^(#{1,6})\s+(.*?)\s*#*\s*$/))) {
      const n = Math.min(m[1].length + 2, 6);  // # -> h3: headings stay modest inside a chat
      out += `<h${n}${ln(i, i)}>${inline(m[2])}</h${n}>`; i++; continue;
    }
    if (/^\s*([-*_])(\s*\1){2,}\s*$/.test(l)) { out += `<hr${ln(i, i)}>`; i++; continue; }
    if (l.includes('|') && i + 1 < L.length && MD_TSEP.test(L[i + 1]) && L[i + 1].includes('-')) {
      const head = mdRow(l);
      const align = mdRow(L[i + 1]).map((c) => (/^:-+:$/.test(c) ? 'center' : /-:$/.test(c) ? 'right' : ''));
      const td = (tag, c, k) => `<${tag}${align[k] ? ` style="text-align:${align[k]}"` : ''}>${inline(c)}</${tag}>`;
      const t0 = i;
      let t = `<thead><tr${ln(i, i + 1)}>${head.map((c, k) => td('th', c, k)).join('')}</tr></thead><tbody>`;
      i += 2;
      while (i < L.length && L[i].includes('|') && !/^\s*$/.test(L[i])) {
        const r = mdRow(L[i]);
        t += `<tr${ln(i, i)}>${head.map((_, k) => td('td', r[k] || '', k)).join('')}</tr>`;
        i++;
      }
      out += `<div class="tablewrap"${ln(t0, i - 1)}><table>${t}</tbody></table></div>`; continue;
    }
    if (/^\s*>/.test(l)) {
      const q = []; const q0 = i;
      while (i < L.length && /^\s*>/.test(L[i])) q.push(L[i++].replace(/^\s*>\s?/, ''));
      out += `<blockquote${ln(q0, i - 1)}>${mdBlocks(q.join('\n'), base === null ? null : base + q0)}</blockquote>`; continue;
    }
    if (MD_LIST.test(l)) {
      const items = [];
      while (i < L.length) {
        const lm = L[i].match(MD_LIST);
        if (lm) { items.push({ ind: lm[1].replace(/\t/g, '    ').length, ord: /\d/.test(lm[2]), start: parseInt(lm[2], 10), text: lm[3], ls: i, le: i }); i++; continue; }
        if (/^\s*$/.test(L[i])) {  // a blank line ends the list unless the next line continues it
          if (i + 1 < L.length && (MD_LIST.test(L[i + 1]) || /^\s{2,}\S/.test(L[i + 1]))) { i++; continue; }
          break;
        }
        if (/^\s+\S/.test(L[i]) || !isStart(i)) { const it = items[items.length - 1]; it.text += '\n' + L[i].trim(); it.le = i; i++; continue; }
        break;
      }
      for (let k = 0; k < items.length;) { const r = mdList(items, k, ln); out += r.html; k = r.k; }
      continue;
    }
    const p = []; const p0 = i;
    while (i < L.length && (p.length === 0 || !isStart(i))) p.push(L[i++]);
    out += `<p${ln(p0, i - 1)}>${inline(p.join('\n'))}</p>`;
  }
  return out;
}
function mdList(items, k, ln = () => '') {
  const first = items[k], base = first.ind, ord = first.ord;
  let html = '';
  while (k < items.length && items[k].ind >= base) {
    if (items[k].ind > base) { const sub = mdList(items, k, ln); html = html.replace(/<\/li>$/, sub.html + '</li>'); k = sub.k; continue; }
    if (items[k].ord !== ord) break;
    html += `<li${ln(items[k].ls, items[k].le)}>${inline(items[k].text)}</li>`; k++;
  }
  const start = ord ? first.start : 1;
  const tag = ord ? `ol${start !== 1 ? ` start="${start}"` : ''}` : 'ul';
  return { html: `<${tag}>${html}</${ord ? 'ol' : 'ul'}>`, k };
}
// ![alt](/workspace/...) shows an image from the project's computer; other image URLs stay text.
function wsImage(_, alt, path) {
  let p = path.replace(/&amp;/g, '&');
  try { p = decodeURI(p); } catch (e) { /* keep as typed */ }
  const url = `/api/projects/${S.project ? S.project.id : 0}/workspace?path=${encodeURIComponent(p)}`;
  return `<a href="${url}" target="_blank" rel="noopener" class="chatimg"><img src="${url}" alt="${alt}" title="${alt || esc(p)}" loading="lazy"></a>`;
}
// [name](/workspace/....drawio) opens the diagram in the draw.io editor (openDiagram).
function wsDiagram(_, label, path) {
  let p = path.replace(/&amp;/g, '&');
  try { p = decodeURI(p); } catch (e) { /* keep as typed */ }
  return `<button type="button" class="drawlink" data-drawio="${esc(p)}" title="Bewerken in draw.io: ${esc(p)}">✏️ ${label}</button>`;
}
// [name](/workspace/...) for any other file opens it in the Bestanden page (showFileIn), read-only.
function wsFile(_, label, path) {
  let p = path.replace(/&amp;/g, '&');
  try { p = decodeURI(p); } catch (e) { /* keep as typed */ }
  return `<a href="#" class="wslink" data-wsfile="${esc(p)}" title="Openen: ${esc(p)}">📄 ${label}</a>`;
}
// Text emoticons like :-) become emoji, only as a separate word (not inside URLs or code).
const EMOTICONS = { ':-)': '🙂', ':)': '🙂', ';-)': '😉', ';)': '😉', ':-D': '😄', ':D': '😄', 'xD': '😆', 'XD': '😆',
  ':-(': '🙁', ':(': '🙁', ":'(": '😢', ':-P': '😛', ':P': '😛', ':-p': '😛', ':p': '😛', ':-O': '😮', ':O': '😮', ':-o': '😮', ':o': '😮',
  ':-/': '😕', ':-|': '😐', ':|': '😐', '8-)': '😎', 'B-)': '😎', ':-*': '😘', '&lt;3': '❤️', '&lt;/3': '💔', '^^': '😊', '^_^': '😊' };
const EMO_RE = new RegExp(`(^|\\s)(${Object.keys(EMOTICONS).sort((x, y) => y.length - x.length).map((k) => k.replace(/[.*+?^${}()|[\]\\\/]/g, '\\$&')).join('|')})(?=$|\\s|[.,!?])`, 'g');
function inline(s) {
  const codes = [];
  const keep = (html) => { codes.push(html); return `\u0000${codes.length - 1}\u0000`; };  // later rules leave it alone
  const kept = (fn) => (...a) => keep(fn(...a));
  return esc(s)
    .replace(/`([^`]+)`/g, (_, c) => keep(docLink(c, `<code>${c}</code>`)))
    .replace(/!\[([^\]]*)\]\((\/workspace\/[^)\s]+)\)/g, kept(wsImage))
    .replace(/\[([^\]]+)\]\((\/workspace\/[^)\s]+\.drawio)\)/gi, kept(wsDiagram))
    .replace(/\[([^\]]+)\]\((\/workspace\/[^)\s]+)\)/g, kept(wsFile))
    .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/(^|[^\w"=\/>])(https?:\/\/[^\s<)]+[^\s<).,;:!?'"])/g, '$1<a href="$2" target="_blank" rel="noopener">$2</a>')
    .replace(/\*\*(?=\S)([\s\S]*?\S)\*\*/g, '<strong>$1</strong>')
    .replace(/(^|[^\w])__(?=\S)([\s\S]*?\S)__(?!\w)/g, '$1<strong>$2</strong>')
    .replace(/(^|[^\w*])\*(?=[^\s*])([^*\n]*?[^\s*])\*(?![\w*])/g, '$1<em>$2</em>')
    .replace(/(^|[^\w])_(?=\S)([^_\n]*?\S)_(?!\w)/g, '$1<em>$2</em>')
    .replace(/~~(?=\S)([^~\n]*?\S)~~/g, '<del>$1</del>')
    .replace(/(^|[\s(])((?:\/workspace\/)?[\w.-]+(?:\/[\w.-]+)*\.md)(?::(\d+))?(?![\w/])/g, (all, pre, p, n) => pre + docLink(p + (n ? `:${n}` : ''), p + (n ? `:${n}` : '')))
    .replace(/(^|[\s(])(@[a-z0-9][a-z0-9-]*)/gi, (_, pre, m) => `${pre}<span class="mention${m.slice(1).toLowerCase() === myHandle() ? ' mention-me' : ''}">${m}</span>`)
    .replace(EMO_RE, (_, pre, e) => pre + EMOTICONS[e])
    .replace(/\u0000(\d+)\u0000/g, (_, n) => codes[+n]);
}
// `docs/plan.md` or docs/plan.md:12 in a message opens that document in the app (docs.js).
const DOC_REF = /^((?:\/workspace\/)?[\w.-]+(?:\/[\w.-]+)*\.md)(?::(\d+))?$/;
function docLink(ref, html) {
  const m = ref.match(DOC_REF);
  if (!m || m[1].split('/').includes('..')) return html;
  return `<a href="#" class="doclink" data-doc="${m[1]}"${m[2] ? ` data-line="${m[2]}"` : ''} title="Openen in Documenten">${html}</a>`;
}
function myHandle() {
  const me = S.me && (S.members || []).find((m) => m.user_id === S.me.id);
  return me ? me.handle : null;
}
function mentionsMe(text) {
  const hd = myHandle();
  return !!hd && new RegExp(`(^|[\\s(])@${hd}(?![a-z0-9-])`, 'i').test(text || '');
}

// ---------------------------------------------------------------- data
async function loadProjects() {
  S.projects = await api(S.config.home ? '/api/fleet/projects' : '/api/projects');
  if (S.config.gateway) S.fleet = await api('/api/fleet');
}

async function openProject(id, chatId = null, { chat = true } = {}) {
  navStart();
  const navigation = S.navigation = (S.navigation || 0) + 1;
  const previous = S.project && S.project.id;
  const project = await api(`/api/projects/${id}`);
  if (S.navigation !== navigation) return;
  S.project = project;
  if (S.config.gateway && remoteProject(id)) {
    S.project.org = id.split(':')[0];
    S.me = S.project.instance_user;
    if (previous !== id) { S.models = null; S.workOpen = {}; S.stepOpen = {}; S.secretDraft = {}; S.chatId = null; }
  } else if (S.config.home) {
    S.project.org = '';
    S.me = S.homeMe;
    if (previous !== id) { S.models = null; S.workOpen = {}; S.stepOpen = {}; S.secretDraft = {}; S.chatId = null; }
  }
  const [bots, members] = await Promise.all([api(`/api/projects/${id}/bots`), api(`/api/projects/${id}/members`)]);
  if (S.navigation !== navigation) return;
  S.bots = bots; S.members = members;
  try { localStorage.setItem('tb_project', id); } catch (e) {}
  connectEvents(id);
  if (!chat) { S.chatId = null; return; }
  if (chatId || S.view === 'chat' || S.view === 'empty' || S.view === 'admin' || !S.chatId) {
    await openChat(chatId || firstChatId());
  } else render();
}

async function refreshProject() {
  if (!S.project) return;
  const pid = S.project.id;
  const project = await api(`/api/projects/${pid}`);
  if (!S.project || S.project.id !== pid) return;
  S.project = project;
  if (S.config.gateway) {
    S.project.org = remoteProject(pid) ? pid.split(':')[0] : '';
    S.me = remoteProject(pid) ? S.project.instance_user : S.homeMe;
  }
  const [bots, members] = await Promise.all([api(`/api/projects/${pid}/bots`), api(`/api/projects/${pid}/members`)]);
  if (!S.project || S.project.id !== pid) return;
  S.bots = bots; S.members = members;
  if (S.view === 'chat' && !S.project.chats.some((c) => c.id === S.chatId)) {
    S.chatId = null;
    await openChat(firstChatId());
    return;
  }
  render();
}

function firstChatId() {
  const c = S.project.chats.find((x) => !x.archived) || S.project.chats[0];
  return c && c.id;
}

// Whether the "Gearchiveerd" list in the sidebar is open: only the person's own click decides, kept per project.
// Closed by default.
function archiveOpen(pid) {
  try { return localStorage.getItem(`tb-archopen-${pid}`) === '1'; } catch (x) { return false; }
}
function setArchiveOpen(pid, open) {
  try { if (open) localStorage.setItem(`tb-archopen-${pid}`, '1'); else localStorage.removeItem(`tb-archopen-${pid}`); } catch (x) { /* private mode */ }
}
const CHEVRON_RIGHT = '<svg class="chev" width="16" height="16" viewBox="0 0 16 16" aria-hidden="true"><path d="M6 4l4 4-4 4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
const ARCHIVE_ICON = '<svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true"><path d="M2.5 3.5h11v3h-11zM3.5 6.5v6h9v-6M6.5 9h3" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/></svg>';

async function openChat(chatId) {
  navStart();
  if (!chatId) { S.view = 'empty'; render(); return; }
  S.chatId = chatId; S.view = 'chat';
  const project = S.project.id;
  // Opening an archived chat (link, notification) while the archive is closed opens it once; a click closes it again.
  const opened = S.project && S.project.chats.find((c) => c.id === chatId);
  if (opened && opened.archived) setArchiveOpen(S.project.id, true);
  const [messages, turns] = await Promise.all([api(`/api/chats/${chatId}/messages?limit=200`), api(`/api/chats/${chatId}/turns`)]);
  if (!S.project || S.project.id !== project || S.chatId !== chatId) return;
  S.messages = messages; S.turns = turns;
  if (seeing(chatId)) markRead(chatId);
  render();
  scrollDown();
}

function connectEvents(projectId) {
  if (S.es) S.es.close();
  S.screenOn = false;
  S.terminalOk = false;
  api(`/api/projects/${projectId}/terminal`).then((t) => { if (S.project?.id === projectId && S.terminalOk !== !!t.available) { S.terminalOk = !!t.available; renderSide(); } }).catch(() => {});
  const es = new EventSource(gatewayPath(`/api/projects/${projectId}/events`));
  S.es = es;
  let opened = false;
  es.onmessage = (ev) => {
    if (!S.project || S.project.id !== projectId) return;
    let e; try { e = JSON.parse(ev.data); } catch (x) { return; }
    onEvent(e);
  };
  // EventSource reconnects by itself, but events sent while it was away are lost: fetch the state again.
  es.onopen = () => { if (opened) guard(resync)(); opened = true; };
  es.onerror = () => { if (S.es === es) checkUp(); };
}

async function resync() {
  if (!S.project) return;
  const project = S.project.id;
  await refreshProject();
  if (!S.project || S.project.id !== project) return;
  if (S.view !== 'chat' || !S.chatId) return;
  const chatId = S.chatId;
  const [messages, turns] = await Promise.all([api(`/api/chats/${chatId}/messages?limit=200`), api(`/api/chats/${chatId}/turns`)]);
  if (!S.project || S.project.id !== project || S.chatId !== chatId) return;
  const near = nearBottom();
  S.messages = messages; S.turns = turns;
  renderMessages(); renderRunning();
  if (near) scrollDown();
}

// A phone or laptop waking up may hold a dead connection without knowing it: reconnect and catch up.
document.addEventListener('visibilitychange', () => {
  if (document.visibilityState === 'visible' && S.project && S.es && S.es.readyState !== EventSource.OPEN) {
    connectEvents(S.project.id); guard(resync)();
  }
});

// ---------------------------------------------------------------- unsent messages, kept per chat
const drafts = {};
const draftKey = (chatId) => `tb-draft-${S.config.gateway && S.project && S.project.org ? S.project.org + '-' : ''}${chatId}`;
function getDraft(chatId) {
  if (draftKey(chatId) in drafts) return drafts[draftKey(chatId)];
  try { return localStorage.getItem(draftKey(chatId)) || ''; } catch (x) { return ''; }
}
function setDraft(chatId, text) {
  drafts[draftKey(chatId)] = text;
  try { if (text) localStorage.setItem(draftKey(chatId), text); else localStorage.removeItem(draftKey(chatId)); } catch (x) { /* private mode */ }
}

function onEvent(e) {
  if (e.type === 'turn') trackBusy(e.turn);
  docOnEvent(e); // documents and their remarks (docs.js)
  if (S.view === 'results' && ['doc', 'doc_comments', 'files'].includes(e.type)) resultsRefreshSoon();
  if (e.type === 'message' && e.chat_id === S.chatId) {
    if (!S.messages.some((m) => m.id === e.message.id)) {
      const near = nearBottom();
      S.messages.push(e.message);
      if (S.view === 'chat') { renderMessages(); if (near) scrollDown(); }
    }
  } else if (e.type === 'message_update' && e.chat_id === S.chatId) {
    S.messages = S.messages.map((m) => (m.id === e.message.id ? e.message : m));
    if (S.view === 'chat') renderMessages();
  } else if (e.type === 'turn' && e.chat_id === S.chatId) {
    const i = S.turns.findIndex((t) => t.id === e.turn.id);
    const was = i >= 0 ? S.turns[i].status : null;
    if (i >= 0) S.turns[i] = e.turn; else S.turns.unshift(e.turn);
    if (S.view !== 'chat') return;
    if (was !== e.turn.status && !isLive(e.turn)) { const near = nearBottom(); renderMessages(); if (near) scrollDown(); } // fold its steps
    else renderRunning();
  } else if (e.type === 'mention' && S.me && e.user_id === S.me.id) {
    const c = chatById(e.chat_id);
    if (!c) return;
    c.unread = (c.unread || 0) + 1;
    if (seeing(c.id)) markRead(c.id); else { renderSide(); syncUnread(); }
  } else if (e.type === 'mention_read' && S.me && e.user_id === S.me.id) {
    const c = chatById(e.chat_id);
    if (c && c.unread) { c.unread = 0; renderSide(); syncUnread(); }
  } else if (['bots', 'chats', 'project', 'members'].includes(e.type)) {
    guard(refreshProject)();
  } else if (e.type === 'skills' && S.view === 'context' && S.ctx === 'skills' && !document.querySelector('dialog.skilldlg')) {
    guard(renderSkills)();
  } else if (e.type === 'schedules' && S.view === 'planned') {
    guard(renderPlanned)();
  } else if (e.type === 'secrets' && S.view === 'settings' && !document.querySelector('#secrets form')) {
    guard(renderSecrets)();
  } else if (e.type === 'mcp_servers' && S.view === 'context' && S.ctx === 'connectors' && !document.querySelector('#mcpservers form')) {
    guard(renderMcpServers)(S.project?.role === 'owner');
  } else if (e.type === 'ssh_keys' && S.view === 'settings' && !document.querySelector('#sshkeys form')) {
    guard(renderSshKeys)(S.project?.role === 'owner');
  } else if (e.type === 'terminal') {
    if (e.open && e.user) toast(`${e.user} heeft een terminal open`);
  } else if (e.type === 'screen') {
    if (S.screenOn !== !!e.on) { S.screenOn = !!e.on; renderSide(); }
    if (S.screenView) S.screenView(!!e.on);
  } else if (e.type === 'files' && S.view === 'files') {
    guard(showFiles)();
  } else if (e.type === 'doc') {
    docEvent(e);
  }
}

// ---------------------------------------------------------------- busy bots (pulsing dot per chat)
// A chat with a queued or running bot turn gets a slowly pulsing dot in the sidebar.
const busyDot = (c) => ((c.live_turns || []).length ? '<span class="busy" title="Een bot is bezig in deze chat" aria-label="Bot bezig"></span>' : '');

function trackBusy(t) {
  const c = chatById(t.chat_id);
  if (!c) return;
  const ids = c.live_turns || [];
  const was = ids.length > 0;
  c.live_turns = isLive(t) ? (ids.includes(t.id) ? ids : [...ids, t.id]) : ids.filter((id) => id !== t.id);
  if (was !== c.live_turns.length > 0 && $('#side')) renderSide();
}

// ---------------------------------------------------------------- unread mentions (red badges)
// A person named with @handle, or asked to approve a bot's action, gets a badge on that chat until they look at it.
const seeing = (chatId) => S.view === 'chat' && S.chatId === chatId && document.visibilityState === 'visible';
const chatById = (id) => S.project && S.project.chats.find((c) => c.id === id);
const badge = (n) => (n > 0 ? `<span class="badge" title="${n} ${n === 1 ? 'melding' : 'meldingen'}: genoemd of goedkeuring gevraagd">${n > 99 ? '99+' : n}</span>` : '');

function syncUnread() {
  const cur = S.project && S.projects.find((x) => x.id === S.project.id);
  if (cur) cur.unread = S.project.chats.reduce((n, c) => n + (c.unread || 0), 0);
  const total = S.projects.reduce((n, x) => n + (x.unread || 0), 0);
  document.title = total ? `(${total}) TeamBots` : 'TeamBots';
  const mb = $('#menuBtn'); if (mb) mb.classList.toggle('dot', total > 0);
}

function markRead(chatId) {
  const c = chatById(chatId);
  if (!c || !c.unread) return;
  c.unread = 0;
  if ($('#side')) { renderSide(); syncUnread(); }
  api(`/api/chats/${chatId}/read`, { method: 'POST' }).catch(() => {});
}

document.addEventListener('visibilitychange', () => { if (S.chatId && seeing(S.chatId)) markRead(S.chatId); });

// Projects other than the open one have no live stream here; look at their badges now and then.
setInterval(guard(async () => {
  if (!S.me || !$('#side')) return;
  const before = JSON.stringify(S.projects.map((x) => [x.id, x.unread]));
  await loadProjects();
  syncUnread();
  if (JSON.stringify(S.projects.map((x) => [x.id, x.unread])) !== before) renderSide();
}), 60000);

// ---------------------------------------------------------------- render: shell
function render() {
  const root = $('#root');
  if (!S.me) { root.replaceChildren(renderAuth()); return; }
  if (!$('#app')) {
    root.replaceChildren(h(`<div id="app">
      <aside id="side"></aside><div id="sideGrip" title="Sleep om de zijbalk breder of smaller te maken; dubbelklik zet hem terug"></div>
      <main id="main"><div id="top"></div><div id="view"><div id="col"></div></div><div id="dock"></div></main>
    </div>`));
  }
  renderSide(); renderTop(); renderView(); syncUnread(); syncUrl();
}

// ---------------------------------------------------------------- URL and browser back
// The URL always says what is on screen (/?project=&chat=, view=files|docs|settings|admin), so back/forward,
// reload and sharing a link work. A navigation by the person (navStart()) adds one history entry; refinements and
// corrections after it replace that entry. Overlays (the sidebar on a phone, the screen, the diagram editor)
// get their own entry on the same URL, so back closes them first. Spec: docs/specs/app-en-ui.md, "URL en terug-knop".
const NAV = {
  push: false,      // the next URL change is a navigation: pushState instead of replaceState
  restoring: false, // applyUrl is showing a URL from history: don't touch history meanwhile
  skip: 0,          // popstate events caused by our own history.back(), to ignore
  stale: false,     // the current entry belongs to an overlay that a navigation just closed: replace it
  overlays: [],     // open overlays, innermost last: { close() -> false when it refuses (unsaved work) }
  side: null,       // the sidebar's overlay while it is open on a phone
};
const navStart = () => { if (!NAV.restoring) NAV.push = true; };
const here = () => location.pathname + location.search;

function urlOf() {
  const q = new URLSearchParams();
  if (S.view === 'admin') q.set('view', 'admin');
  else if (S.view === 'overview') { q.set('project', S.overviewId); q.set('view', 'overview'); }
  else if (S.project) {
    q.set('project', S.project.id);
    if (S.view === 'chat' && S.chatId) q.set('chat', S.chatId);
    else if (S.view === 'files') {
      q.set('view', 'files');
      if (FILES.path && FILES.path !== '.') q.set('path', FILES.path);
      if (FILES.open) q.set('open', FILES.open);
    } else if (S.view === 'docs') { q.set('view', 'docs'); if (D.cur) q.set('doc', D.cur); }
    else if (S.view === 'settings') q.set('view', 'settings');
    else if (S.view === 'context') { q.set('view', 'context'); q.set('tab', S.ctx); }
    else if (S.view === 'planned') q.set('view', 'planned');
    else if (S.view === 'results' && S.resultsChat) { q.set('chat', S.resultsChat); q.set('view', 'results'); }
  }
  const s = q.toString();
  return '/' + (s ? `?${s}` : '');
}

function pageTitle() {
  const chat = S.view === 'chat' && S.project && chatById(S.chatId);
  const rchat = S.view === 'results' && S.project && chatById(S.resultsChat);
  const what = rchat ? `Resultaten · # ${rchat.name}` : chat ? `# ${chat.name}` : { files: 'Bestanden', docs: D.cur ? D.cur.split('/').pop() : 'Documenten', settings: 'Instellingen', context: `Context · ${CTX_TABS[S.ctx] ? CTX_TABS[S.ctx][1] : ''}`, planned: 'Gepland', admin: 'Beheer', overview: 'Overzicht' }[S.view];
  return [what, S.view === 'overview' ? S.overviewName : S.view !== 'admin' && S.project && S.project.name, 'TeamBots'].filter(Boolean).join(' · ');
}

function syncUrl() {
  if (NAV.restoring || !S.me) return;
  document.title = pageTitle();
  const url = urlOf();
  if (NAV.stale) {
    NAV.stale = false;
    if (url === here()) { NAV.skip++; history.back(); return; } // nothing changed: drop the overlay's entry
    NAV.push = false; history.replaceState(null, '', url); return;
  }
  if (url === here()) return;
  if (NAV.push) { NAV.push = false; history.pushState(null, '', url); } else history.replaceState(history.state, '', url);
}

// An overlay opened: give it a history entry, so back closes it. Returns its handle for overlayClosed.
function overlayOpened(close) {
  const o = { close };
  NAV.overlays.push(o);
  if (NAV.stale) { NAV.stale = false; history.replaceState({ overlay: true }, '', here()); }
  else history.pushState({ overlay: true }, '', here());
  return o;
}
// The overlay was closed in the page (✕, Esc, a click). navigating: a navigation follows and takes over its entry.
function overlayClosed(o, navigating = false) {
  const i = NAV.overlays.indexOf(o);
  if (i < 0) return; // closed by back: its entry is already gone
  NAV.overlays.splice(i, 1);
  if (navigating) NAV.stale = true;
  else if (history.state && history.state.overlay) { NAV.skip++; history.back(); }
}

window.addEventListener('popstate', () => {
  if (NAV.skip) { NAV.skip--; return; }
  const o = NAV.overlays.pop();
  if (o) {
    if (o.close() === false) { NAV.overlays.push(o); history.pushState({ overlay: true }, '', here()); }
    return;
  }
  if (S.me) guard(applyUrl)(new URLSearchParams(location.search));
});

// Show what a URL describes (start, back/forward). Unknown projects or chats fall back; the URL is then corrected.
async function applyUrl(qs) {
  NAV.restoring = true;
  try {
    const view = qs.get('view');
    if (view === 'admin' && (S.homeMe || S.me).is_admin && (!S.config.gateway || S.config.home)) { await showAdmin(); return; }
    if (view === 'overview' && projectId(qs.get('project'))) { await showOverview(projectId(qs.get('project'))); return; }
    const known = (id) => id && S.projects.some((p) => p.id === id);
    let pid = projectId(qs.get('project'));
    if (pid && !known(pid)) { toast('Dit project bestaat niet (meer) of je bent er geen lid van', true); pid = null; }
    if (!pid) pid = S.project ? S.project.id : null;
    if (!pid) { try { pid = projectId(localStorage.getItem('tb_project')); } catch (e) {} }
    if (!known(pid)) { if (S.project) { S.project = null; S.view = 'empty'; if (S.es) { S.es.close(); S.es = null; } } render(); return; }
    const chat = Number(qs.get('chat')) || null;
    const toChat = !['files', 'docs', 'settings', 'context', 'planned', 'results'].includes(view);
    if (!S.project || S.project.id !== pid) await openProject(pid, toChat ? chat : null, { chat: toChat });
    if (view === 'files') {
      const open = qs.get('open');
      FILES.path = qs.get('path') || (open && open.includes('/') ? open.slice(0, open.lastIndexOf('/')) : '.');
      FILES.open = open || null;
      await showFiles();
    } else if (view === 'docs') {
      const doc = qs.get('doc');
      try {
        if (doc) {
          await openDoc(doc, Number(qs.get('line')) || null);
          if (qs.get('thread')) {
            await docLoadComments(doc);
            const thread = document.querySelector(`.dthr[data-thread="${Number(qs.get('thread'))}"]`);
            if (thread) thread.scrollIntoView({ block: 'center' });
          }
        } else await showDocs();
      } catch (e) { toast(`${doc}: ${e.message}`, true); await showDocs(); }
    } else if (view === 'settings') { S.view = 'settings'; render(); }
    else if (view === 'context') { S.view = 'context'; S.ctx = CTX_TABS[qs.get('tab')] ? qs.get('tab') : 'instructies'; render(); }
    else if (view === 'planned') { S.view = 'planned'; render(); }
    else if (view === 'results' && chat && chatById(chat)) { S.view = 'results'; S.resultsChat = chat; render(); }
    else {
      const target = chat && chatById(chat) ? chat : (S.view === 'chat' && S.chatId) || firstChatId();
      if (S.view !== 'chat' || S.chatId !== target) await openChat(target);
      const mid = Number(qs.get('message'));
      if (mid && target === chat) showMessage(mid);
    }
  } finally {
    NAV.restoring = false;
    if (S.me) { document.title = pageTitle(); history.replaceState(history.state, '', urlOf()); }
  }
}

// A link to one message (/?project=&chat=&message=): scroll to it and light it up briefly.
function showMessage(id) {
  const el = document.querySelector(`#col [data-mid="${id}"]`);
  if (!el) { toast('Dat bericht staat niet (meer) in de laatste 200 berichten van deze chat'); return; }
  el.scrollIntoView({ block: 'center' });
  el.classList.add('flash');
  setTimeout(() => el.classList.remove('flash'), 2500);
}

// The sidebar width can be dragged with the grip on its right edge and is remembered per browser.
const SIDE_W = { min: 200, def: 264, max: 560 };
function setSideWidth(w, save) {
  const v = Math.round(Math.max(SIDE_W.min, Math.min(SIDE_W.max, w)));
  document.documentElement.style.setProperty('--sidew', `${v}px`);
  if (save) { try { if (v === SIDE_W.def) localStorage.removeItem('tb-sidew'); else localStorage.setItem('tb-sidew', String(v)); } catch (x) { /* private mode */ } }
}
try { const w = +localStorage.getItem('tb-sidew'); if (w) setSideWidth(w); } catch (x) { /* private mode */ }
document.addEventListener('pointerdown', (ev) => {
  const grip = ev.target.closest && ev.target.closest('#sideGrip');
  if (!grip || ev.button !== 0) return;
  ev.preventDefault();
  const side = $('#side'); const startX = ev.clientX; const startW = side.getBoundingClientRect().width;
  document.body.classList.add('resizing');
  const move = (e) => setSideWidth(startW + e.clientX - startX);
  const up = (e) => {
    document.removeEventListener('pointermove', move); document.removeEventListener('pointerup', up);
    document.body.classList.remove('resizing');
    setSideWidth(startW + e.clientX - startX, true);
  };
  document.addEventListener('pointermove', move); document.addEventListener('pointerup', up);
});
document.addEventListener('dblclick', (ev) => { if (ev.target.id === 'sideGrip') setSideWidth(SIDE_W.def, true); });

const LOGIN_PROVIDERS = { microsoft: ['Microsoft', '/auth/login'], google: ['Google', '/auth/login/google'],
  github: ['GitHub', '/auth/login/github'] };

// One button per sign-in the server offers (/api/config login_providers); the first is the primary one.
function loginButtons(next, retry) {
  const providers = { ...LOGIN_PROVIDERS };
  for (const [key, label] of Object.entries(S.config.oidc_providers || {})) providers[`oidc:${key}`] = [label, `/auth/oidc/${encodeURIComponent(key)}`];
  const list = [...(S.config.login_providers || ['microsoft']), ...Object.keys(providers).filter((p) => p.startsWith('oidc:'))].filter((p) => providers[p]);
  return list.map((p, i) => {
    const [label, url] = providers[p];
    const text = retry && list.length === 1 ? 'Opnieuw inloggen' : `Inloggen met ${label}`;
    return `<a class="btn${i ? '' : ' primary'} authbtn" href="${url}?next=${encodeURIComponent(next)}">${esc(text)}</a>`;
  }).join('');
}

function renderAuth() {
  const qs = new URLSearchParams(location.search);
  const invite = qs.get('invite');
  const loginError = qs.get('login_error');
  const keep = new URLSearchParams(location.search); keep.delete('login_error');
  const next = '/' + (keep.toString() ? `?${keep}` : ''); // back where the link pointed after logging in
  const el = h(`<div id="auth"><div class="authbox">
    <img class="logo" src="/static/icon.svg" alt="">
    <h1>TeamBots</h1>
    <p>${invite ? 'Je bent uitgenodigd voor een project. Log in om mee te doen.' : 'Werk samen met AI-bots in gedeelde projecten.'}</p>
    ${loginError ? `<p class="autherr">${esc(loginError)}</p>` : ''}
    ${loginButtons(next, !!loginError)}
    ${S.config.dev_login ? `<div class="authsep">ontwikkeling</div>
      <form id="devlogin"><label class="field"><span>E-mail</span><input name="email" type="email" required></label>
      <button class="btn">Inloggen zonder wachtwoord</button></form>` : ''}
  </div></div>`);
  const f = el.querySelector('#devlogin');
  if (f) f.onsubmit = guard(async (ev) => {
    ev.preventDefault();
    await api('/auth/dev-login', { method: 'POST', body: { email: f.email.value, name: f.email.value.split('@')[0] } });
    await start();
  });
  return el;
}

// Rebuilding the sidebar replaces #sideScroll; keep its scroll position so the list doesn't jump
// (new badges, busy bots, or opening/closing the archive while scrolled down).
function renderSide() {
  // Rebuilding while a chat is being dragged would drop the dragged item; dragend renders once more.
  if (dragChat) { dragChat.stale = true; return; }
  const prev = $('#sideScroll');
  const top = prev ? prev.scrollTop : 0;
  buildSide();
  const sc = $('#sideScroll');
  if (sc && top) sc.scrollTop = top;
}

// Open chats can be dragged into another order; the order is the same for every member (PUT .../chats/order).
let dragChat = null;
const CHAT_MIME = 'application/x-teambots-chat';
function dragToOrder(it, c, sc, p) {
  it.draggable = true;
  it.dataset.chat = c.id;
  const order = () => [...sc.querySelectorAll('.item[data-chat]')].map((e) => Number(e.dataset.chat));
  it.ondragstart = (ev) => {
    dragChat = { el: it, before: order().join(','), stale: false };
    ev.dataTransfer.effectAllowed = 'move';
    ev.dataTransfer.setData(CHAT_MIME, String(c.id));
    requestAnimationFrame(() => it.classList.add('dragging'));
  };
  it.ondragover = (ev) => {
    if (!dragChat) return;
    ev.preventDefault();
    ev.dataTransfer.dropEffect = 'move';
    if (dragChat.el === it) return;
    const r = it.getBoundingClientRect();
    if (ev.clientY > r.top + r.height / 2) { if (it.nextElementSibling !== dragChat.el) it.after(dragChat.el); }
    else if (it.previousElementSibling !== dragChat.el) it.before(dragChat.el);
  };
  it.ondrop = (ev) => { if (dragChat) ev.preventDefault(); };
  it.ondragend = guard(async () => {
    const d = dragChat;
    dragChat = null;
    if (!d) return;
    d.el.classList.remove('dragging');
    const ids = order();
    if (ids.join(',') === d.before) { if (d.stale) renderSide(); return; }
    const pos = new Map(ids.map((id, n) => [id, n]));
    const at = (x) => (pos.has(x.id) ? pos.get(x.id) : ids.length);
    p.chats.sort((a, b) => at(a) - at(b));
    renderSide();
    try {
      await api(`/api/projects/${p.id}/chats/order`, { method: 'PUT', body: { ids } });
    } catch (e) {
      await refreshProject();
      throw e;
    }
  });
}

function buildSide() {
  const side = $('#side');
  const p = S.project;
  syncUnread();
  side.innerHTML = `
    <div class="brand"><img class="logo" src="/static/icon.svg" alt=""><strong>TeamBots</strong>
      <button class="ib" id="newProject" title="Nieuw project">+</button></div>
    <div class="scroll" id="sideScroll"></div>
    <button class="me" id="meBtn"><span class="av">${initials(S.me.name || S.me.email)}</span>
      <span class="grow">${esc(S.me.name || S.me.email)}</span></button>`;
  const sc = $('#sideScroll');
  if (!S.projects.length) sc.append(h(`<div class="emptyhint">Nog geen projecten. Maak er een met +, of open een uitnodigingslink.</div>`));
  const sub = (pr) => `${pr.org_label ? esc(pr.org_label) + ' · ' : ''}${pr.reachable === false ? 'Niet bereikbaar' : pr.role === 'owner' ? 'eigenaar' : 'lid'}${pr.scm ? ` · ${esc(pr.scm.label || 'repo')}` : ''}`;
  const cur = p && S.projects.find((x) => x.id === p.id);
  if (S.projects.length) {
    // The current project as a card; it opens a list of the other projects.
    const chev = '<svg class="chev" width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 6l4 4 4-4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    const pick = h(`<div class="pswitch"><button class="project on" aria-haspopup="listbox" aria-expanded="false">
      <span class="pname"><b title="${esc(cur ? cur.name : '')}">${esc(cur ? cur.name : 'Kies een project')}</b><small>${cur ? sub(cur) : `${S.projects.length} projecten`}</small></span>
      ${badge(S.projects.reduce((n, x) => n + (cur && x.id === cur.id ? 0 : x.unread || 0), 0))}${chev}</button><div class="plist" role="listbox" hidden></div></div>`);
    const btn = pick.querySelector('button'); const list = pick.querySelector('.plist');
    for (const pr of S.projects) {
      const on = !!cur && pr.id === cur.id;
      const o = h(`<button class="popt ${on ? 'on' : ''}" role="option" aria-selected="${on}"><span class="pname"><b>${esc(pr.name)}</b><small>${sub(pr)}</small></span>${on ? '<span class="check">✓</span>' : badge(pr.unread)}</button>`);
      o.disabled = pr.reachable === false;
      o.onclick = guard(() => { close(); if (on) return; closeSide(true); return openProject(pr.id); });
      list.append(o);
    }
    const add = h(`<button class="popt add"><span class="plus">+</span><span>Nieuw project</span></button>`);
    add.onclick = () => { close(); newProjectDialog(); };
    list.append(h('<div class="psep"></div>'), add);
    const outside = (ev) => { if (!pick.contains(ev.target)) close(); };
    const esc_ = (ev) => { if (ev.key === 'Escape') { close(); btn.focus(); } };
    function close() {
      list.hidden = true; pick.classList.remove('open'); btn.setAttribute('aria-expanded', 'false');
      document.removeEventListener('mousedown', outside); document.removeEventListener('keydown', esc_);
    }
    btn.onclick = () => {
      if (!list.hidden) { close(); return; }
      list.hidden = false; pick.classList.add('open'); btn.setAttribute('aria-expanded', 'true');
      document.addEventListener('mousedown', outside); document.addEventListener('keydown', esc_);
    };
    sc.append(pick);
  }
  if (p) {
    sc.append(h(`<div class="sec">Chats <span class="secbtns"><button class="ib" id="searchChats" title="Zoeken in alle chats (Ctrl+K)" aria-label="Zoeken in alle chats">${SEARCH_ICON}</button><button class="ib" id="newChat" title="Nieuwe chat">+</button></span></div>`));
    const chatItem = (c) => {
      const lead = c.archived ? ARCHIVE_ICON : '#';
      const it = h(`<div class="item ${c.archived ? 'archived' : ''} ${S.view === 'chat' && S.chatId === c.id ? 'on' : ''}"><span class="lead">${lead}</span><span class="grow" title="${esc(c.name)}">${esc(c.name)}</span>
        ${busyDot(c)}${badge(c.unread)}<button class="ib more" title="Chat-opties">⋯</button></div>`);
      it.onclick = guard(() => { closeSide(true); return openChat(c.id); });
      it.querySelector('.more').onclick = (ev) => { ev.stopPropagation(); chatMenu(ev.currentTarget, c); };
      return it;
    };
    const archived = p.chats.filter((c) => c.archived);
    const active = p.chats.filter((x) => !x.archived);
    for (const c of active) {
      const it = chatItem(c);
      if (active.length > 1) dragToOrder(it, c, sc, p);
      sc.append(it);
    }
    if (archived.length) {
      const open = archiveOpen(p.id);
      const tog = h(`<button class="sec archtoggle ${open ? 'open' : ''}" aria-expanded="${open}" title="${open ? 'Archief inklappen' : 'Archief uitklappen'}">
        <span class="archhead">${CHEVRON_RIGHT}Gearchiveerd <span class="count">${archived.length}</span></span></button>`);
      const box = h(`<div class="archlist" ${open ? '' : 'hidden'}></div>`);
      for (const c of archived) box.append(chatItem(c));
      // Toggle in place (no rebuild) and keep the header under the mouse: closing near the bottom makes
      // the browser clamp scrollTop, so correct by how far the header moved.
      tog.onclick = () => {
        const now = box.hidden;
        const before = tog.getBoundingClientRect().top;
        box.hidden = !now;
        tog.classList.toggle('open', now);
        tog.setAttribute('aria-expanded', String(now));
        tog.title = now ? 'Archief inklappen' : 'Archief uitklappen';
        setArchiveOpen(p.id, now);
        sc.scrollTop += tog.getBoundingClientRect().top - before;
      };
      sc.append(tog, box);
    }
    sc.append(h(`<div class="sec">Bots <button class="ib" id="newBot" title="Nieuwe bot">+</button></div>`));
    if (!S.bots.length) sc.append(h(`<div class="emptyhint">Nog geen bots.</div>`));
    for (const bot of S.bots) {
      const it = h(`<div class="item ${bot.disabled ? 'off' : ''}"><span class="av bot" style="width:20px;height:20px;font-size:10px">${initials(bot.name)}</span>
        <span class="grow">${esc(bot.name)} <span class="muted">@${esc(bot.handle)}${bot.personal ? ' · van jou' : ''}${bot.disabled ? ' · uit' : ''}</span></span></div>`);
      if (bot.personal) it.title = 'Persoonlijke bot: alleen jij ziet en spreekt hem aan, op je eigen GitHub-account';
      it.onclick = () => botDialog(bot);
      sc.append(it);
    }
    sc.append(h(`<div class="sec">Mensen</div>`));
    for (const m of S.members || []) {
      const it = h(`<div class="item"><span class="av" style="width:20px;height:20px;font-size:10px">${initials(m.name || m.email)}</span>
        <span class="grow">${esc(m.name || m.email)} <span class="muted">@${esc(m.handle)}</span></span></div>`);
      it.title = m.description || 'Nog geen rol beschreven';
      it.onclick = () => personDialog(m);
      sc.append(it);
    }
    sc.append(h(`<div class="sec">Project</div>`));
    const files = h(`<div class="item ${S.view === 'files' ? 'on' : ''}"><span class="lead">▤</span><span class="grow">Bestanden</span></div>`);
    files.onclick = guard(() => { closeSide(true); return showFiles(null); });
    const docs = h(`<div class="item ${S.view === 'docs' ? 'on' : ''}"><span class="lead">¶</span><span class="grow">Documenten</span></div>`);
    docs.onclick = guard(() => { closeSide(true); return showDocs(); });
    const settings = h(`<div class="item ${S.view === 'settings' ? 'on' : ''}"><span class="lead">⚙</span><span class="grow">Instellingen</span></div>`);
    settings.onclick = () => { closeSide(true); navStart(); S.view = 'settings'; render(); };
    const screen = h(`<div class="item"><span class="lead">▣</span><span class="grow">Scherm</span>${S.screenOn ? '<span class="screendot" title="Het scherm staat aan"></span>' : ''}</div>`);
    screen.onclick = () => { closeSide(true); openScreen(); };
    const term = h(`<div class="item"><span class="lead">&gt;_</span><span class="grow">Terminal</span></div>`);
    term.onclick = () => { closeSide(true); openTerminal(); };
    sc.append(docs, files, screen, ...(S.terminalOk ? [term] : []), settings);
    sc.append(h(`<div class="sec">Context</div>`));
    for (const [tab, [icon, label]] of Object.entries(CTX_TABS)) {
      const it = h(`<div class="item ${S.view === 'context' && S.ctx === tab ? 'on' : ''}"><span class="lead">${icon}</span><span class="grow">${label}</span></div>`);
      it.onclick = () => { closeSide(true); navStart(); S.view = 'context'; S.ctx = tab; render(); };
      sc.append(it);
    }
    const planned = h(`<div class="item ${S.view === 'planned' ? 'on' : ''}"><span class="lead">🕒</span><span class="grow">Gepland</span></div>`);
    planned.onclick = () => { closeSide(true); navStart(); S.view = 'planned'; render(); };
    sc.append(planned);
    if (S.project.role === 'owner') {
      const ov = h(`<div class="item ${S.view === 'overview' && S.overviewId === S.project.id ? 'on' : ''}"><span class="lead">∑</span><span class="grow">Overzicht</span></div>`);
      ov.onclick = guard(() => { closeSide(true); return showOverview(S.project.id); });
      sc.append(ov);
    }
  }
  if (S.config.gateway) {
    const accounts = h('<button class="item"><span class="grow">Organisaties koppelen</span></button>');
    accounts.onclick = guard(fleetDialog);
    sc.append(accounts);
    const status = h('<button class="item"><span class="grow">Alle organisaties: open acties</span></button>');
    status.onclick = guard(fleetStatus);
    sc.append(status);
  }
  if (S.config.federation_access) {
    const incoming = h('<button class="item"><span class="grow">Toegang van andere instances</span></button>');
    incoming.onclick = guard(federationAccess);
    sc.append(incoming);
  }
  if ((S.homeMe || S.me).is_admin && (!S.config.gateway || S.config.home)) {
    const adm = h(`<div class="item ${S.view === 'admin' ? 'on' : ''}" style="margin-top:14px"><span class="lead">★</span><span class="grow">Beheer</span></div>`);
    adm.onclick = guard(() => { closeSide(true); return showAdmin(); });
    sc.append(adm);
  }
  $('#newProject').onclick = newProjectDialog;
  const nc = $('#newChat'); if (nc) nc.onclick = newChatDialog;
  const sch = $('#searchChats'); if (sch) sch.onclick = searchDialog;
  const nb = $('#newBot'); if (nb) nb.onclick = () => botDialog(null);
  $('#meBtn').onclick = (ev) => {
    ev.stopPropagation();
    const cur = document.documentElement.dataset.theme || (matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
    const items = [
      [cur === 'light' ? 'Donker thema' : 'Licht thema', () => setTheme(cur === 'light' ? 'dark' : 'light')],
      ['Thema van systeem', () => setTheme(null)],
      ['Uitloggen', guard(async () => { await api('/auth/logout', { method: 'POST' }); location.href = '/'; })],
    ];
    if (S.config.profile === 'private' && (S.homeMe || S.me).is_instance_owner) items.splice(2, 0, ['Privé-instance beheren', privateInstanceDialog]);
    popMenu($('#meBtn'), items);
  };
}

function privateInstanceDialog() {
  const d = dialog('Privé-instance beheren', `<p>Exporteer de applicatiegegevens en projectbestanden. Versleutelde velden blijven versleuteld; bewaar je encryptiesleutel zelf. Credentialmappen en configuratie worden niet geëxporteerd.</p>
    <p><a class="btn" href="/api/private-instance/export">Download export (zip)</a></p>
    <p class="warnnote">Verwijderen wist de applicatiegegevens en projectbestanden definitief. Hosting, back-ups en credentialvolumes moet je daarna zelf verwijderen. Stop eerst alle bots.</p>
    <label class="field"><span>Typ DELETE PRIVATE INSTANCE</span><input name="confirmation" autocomplete="off"></label>`, {
    ok: 'Definitief verwijderen', danger: true,
    onOk: async () => {
      await api('/api/private-instance', { method: 'DELETE', body: { confirmation: d.querySelector('[name=confirmation]').value } });
      location.href = '/?instance_deleted=1';
    },
  });
}

// Search over all chats of the project (the read-only API's search): type, pick a hit, land on that message.
const SEARCH_ICON = '<svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true"><circle cx="7" cy="7" r="4.6" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M10.5 10.5L14 14" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>';
function markHit(snippet, q) {
  const i = snippet.toLowerCase().indexOf(q.toLowerCase());
  if (!q || i < 0) return esc(snippet);
  return esc(snippet.slice(0, i)) + '<mark>' + esc(snippet.slice(i, i + q.length)) + '</mark>' + esc(snippet.slice(i + q.length));
}
function searchDialog() {
  if (!S.project || document.querySelector('dialog.search')) return;
  const pid = S.project.id;
  const d = dialog('Zoeken in alle chats', `
    <input type="search" class="sq" placeholder="Zoek in chattitels en berichten" autocomplete="off" maxlength="200" aria-label="Zoekterm">
    <label class="check" style="margin:10px 0 0"><input type="checkbox" class="sarch"> <span>Ook gearchiveerde chats</span></label>
    <div class="shits" role="list"></div>`);
  d.classList.add('search');
  d.querySelector('[data-x]').textContent = 'Sluiten';
  const input = d.querySelector('.sq'), arch = d.querySelector('.sarch'), box = d.querySelector('.shits');
  let timer = null, seq = 0;
  const run = async () => {
    const q = input.value.trim(), n = ++seq;
    if (!q) { box.innerHTML = ''; return; }
    box.innerHTML = '<div class="muted shint">Zoeken…</div>';
    let r;
    try {
      r = await api(`/api/v1/projects/${pid}/search?${new URLSearchParams({ q, include_archived: arch.checked, limit: 50 })}`);
    } catch (e) { if (n === seq) box.innerHTML = `<div class="muted shint">${esc(e.message)}</div>`; return; }
    if (n !== seq) return;
    if (!r.hits.length) { box.innerHTML = '<div class="muted shint">Niets gevonden.</div>'; return; }
    box.innerHTML = '';
    for (const hit of r.hits) {
      const b = h(`<button type="button" class="shit" role="listitem"><span class="shead"><b># ${markHit(hit.chat, q)}</b>
        <span class="muted">${hit.message_id == null ? 'Chattitel' : `${esc(hit.author)} · ${esc(dateTimeOf(hit.time))}`}</span></span>
        <span class="ssnip">${markHit(hit.snippet, q)}</span></button>`);
      b.onclick = guard(async () => {
        d.close(); closeSide(true);
        if (!S.project || S.project.id !== pid) return;
        if (!chatById(hit.chat_id)) await refreshProject();
        await openChat(hit.chat_id);
        if (hit.message_id != null) showMessage(hit.message_id);
      });
      box.append(b);
    }
  };
  input.oninput = () => { clearTimeout(timer); timer = setTimeout(run, 250); };
  input.onkeydown = (ev) => {
    if (ev.key === 'Enter') { ev.preventDefault(); clearTimeout(timer); run(); }
    if (ev.key === 'ArrowDown') { const f = box.querySelector('.shit'); if (f) { ev.preventDefault(); f.focus(); } }
  };
  box.onkeydown = (ev) => {
    const el = document.activeElement;
    if (ev.key === 'ArrowDown' && el.nextElementSibling) { ev.preventDefault(); el.nextElementSibling.focus(); }
    if (ev.key === 'ArrowUp') { ev.preventDefault(); (el.previousElementSibling || input).focus(); }
  };
  arch.onchange = run;
  input.focus();
}
document.addEventListener('keydown', (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && !ev.altKey && !ev.shiftKey && ev.key.toLowerCase() === 'k' && S.me && S.project) {
    ev.preventDefault(); searchDialog();
  }
});

// On a phone the sidebar slides over the page; back closes it. navigating: a navigation follows right away.
function openSide() {
  $('#app').classList.add('sideopen');
  if (!NAV.side) NAV.side = overlayOpened(() => { NAV.side = null; const a = $('#app'); if (a) a.classList.remove('sideopen'); });
}
function closeSide(navigating = false) {
  const a = $('#app'); if (a) a.classList.remove('sideopen');
  const o = NAV.side; NAV.side = null;
  if (o) overlayClosed(o, navigating);
}

function renderTop() {
  const top = $('#top');
  const chat = S.project && S.project.chats.find((c) => c.id === S.chatId);
  const titles = { chat: chat ? `# ${chat.name}${chat.archived ? ' (gearchiveerd)' : ''}` : '', files: 'Bestanden', docs: 'Documenten', settings: 'Instellingen', context: `Context · ${CTX_TABS[S.ctx] ? CTX_TABS[S.ctx][1] : ''}`, planned: 'Gepland', admin: 'Beheer', overview: 'Overzicht', empty: '' };
  top.innerHTML = `<button class="ib" id="menuBtn" title="Menu">☰</button>
    <span class="title">${esc(titles[S.view] || '')}</span>
    ${S.view === 'chat' && chat ? deliverableChip(chat) + workItemChips(chat) : ''}
    <span class="sub grow">${S.view === 'overview' ? esc(S.overviewName || '') : S.project && S.view !== 'admin' ? esc(S.project.name) : ''}</span>
    ${S.view === 'chat' && chat ? '<button class="ib" id="chatMenu" title="Chat-opties">⋯</button>' : ''}`;
  $('#menuBtn').onclick = () => ($('#app').classList.contains('sideopen') ? closeSide() : openSide());
  const cm = $('#chatMenu');
  if (cm) cm.onclick = (ev) => { ev.stopPropagation(); chatMenu(cm, chat); };
}

// A chat's linked work items or issues: state at a glance, a click opens the item.
const PR_STATUS = { active: 'open', completed: 'gemerged', abandoned: 'afgebroken' };
const prText = (x) => `PR ${x.id} ${PR_STATUS[x.status] || x.status}`;
function workItemChips(chat) {
  return (chat.work_items || []).map((w) => `<a class="tag wi ${w.done ? 'ok' : ''} ${w.error ? 'warn' : ''}" href="${esc(w.url)}" target="_blank" rel="noopener"
    title="${esc(`${w.label} ${w.title}\nStatus: ${w.state}${w.prs.length ? `\n${w.prs.map(prText).join(', ')}` : ''}${w.error ? `\nBijwerken mislukt: ${w.error}` : ''}`)}">${esc(w.label)} · ${esc(w.state)}</a>`).join('');
}

// The chat's result (app/deliverables.py): one file the chat delivers and keeps up to date. The pin opens it like a
// link in the chat would: .drawio in the editor, .md in Documenten, anything else in Bestanden.
function deliverableChip(chat) {
  const d = chat.deliverable;
  if (!d) return '';
  const more = (chat.deliverables || []).length - 1;
  const moreTag = more > 0 ? ` <a href="${esc(resultsUrl(chat))}" target="_blank" rel="noopener" class="tag res" title="Alle resultaten van deze chat">+${more}</a>` : '';
  if (d.kind === 'url') return `<a href="${esc(d.url)}" target="_blank" rel="noopener" class="tag res" title="${esc(`${d.title}\n${d.url}${d.brief ? `\n\n${d.brief}` : ''}`)}">🎯 ${esc(d.title)} ↗</a>${moreTag}`;
  const p = `/workspace/${d.path}`;
  const open = /\.drawio$/i.test(d.path) ? `data-drawio="${esc(p)}"` : `data-wsfile="${esc(p)}"`;
  const c = d.changed;
  const who = c ? (c.bot ? `${c.bot}${c.user ? ` namens ${c.user}` : ''}` : c.user || '') : '';
  const when = c ? new Date(c.at).toLocaleString('nl-NL', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }) : '';
  const state = c ? `Bijgewerkt door ${who} op ${when}` : d.missing ? 'Het bestand bestaat nog niet' : d.repo ? '' : 'Nog niet bijgewerkt sinds het instellen';
  const tip = `${d.title}\n${p}${d.repo ? ` (repo ${d.repo}, bijwerken via PR)` : ''}${state ? `\n${state}` : ''}${d.brief ? `\n\n${d.brief}` : ''}`;
  const short = c ? ` · ${esc(c.bot || c.user || '')} · ${esc(agoText(c.at))}` : d.missing ? ' · nog leeg' : '';
  return `<a href="#" class="tag res ${d.missing ? 'missing' : ''}" ${open} title="${esc(tip)}">🎯 ${esc(d.title)}<span class="muted">${short}</span></a>${moreTag}`;
}

// "zojuist", "5 min geleden", "3 uur geleden", "gisteren", "4 dagen geleden", else the date.
function agoText(iso) {
  const t = new Date(iso).getTime(); if (!iso || isNaN(t)) return '';
  const m = Math.floor(Math.max(0, Date.now() - t) / 60000);
  if (m < 1) return 'zojuist';
  if (m < 60) return `${m} min geleden`;
  if (m < 24 * 60) return `${Math.floor(m / 60)} uur geleden`;
  const days = Math.floor(m / 1440);
  if (days === 1) return 'gisteren';
  if (days < 7) return `${days} dagen geleden`;
  return new Date(t).toLocaleDateString('nl-NL', { day: 'numeric', month: 'short' });
}

// Add a result to the chat (d null) or change one: a file in /workspace or a link to an app.
function deliverableDialog(chat, d = null) {
  const cur = d || { title: '', kind: 'file', path: '', url: '', brief: '' };
  const dis = chat.archived ? 'disabled' : '';
  const dl = dialog(d ? `Resultaat ${d.title}` : `Resultaat toevoegen aan # ${chat.name}`, `
    <p class="muted">Wat deze chat oplevert en bijhoudt: een kostenoverzicht, documentatie, een diagram, een HTML-pagina met grafieken of een link naar een app. Alle resultaten staan op de resultatenpagina van de chat en elke bot hier krijgt de opdracht mee.</p>
    <label class="field"><span>Titel</span><input name="title" maxlength="120" value="${esc(cur.title)}" placeholder="Kostenoverzicht Azure" ${dis}></label>
    <label class="field"><span>Soort</span><select name="kind" ${dis}><option value="file" ${cur.kind !== 'url' ? 'selected' : ''}>Bestand in /workspace</option><option value="url" ${cur.kind === 'url' ? 'selected' : ''}>Link naar een app of pagina</option></select></label>
    <label class="field" data-k="file"><span>Bestand in /workspace</span><input name="path" list="dlvfiles" autocomplete="off" value="${esc(cur.path)}" placeholder="typ om te zoeken, bv. kosten of reports/kosten.html" ${dis}><datalist id="dlvfiles"></datalist>
      <small>Een bestand onder <code>repos/&lt;repo&gt;/</code> werken de bots bij via een pull request.</small></label>
    <label class="field" data-k="url"><span>Link</span><input name="url" value="${esc(cur.url)}" placeholder="https://..." ${dis}></label>
    <label class="field"><span>Opdracht</span><textarea name="brief" rows="4" maxlength="2000" placeholder="Wat moet erin en waar komen de gegevens vandaan" ${dis}>${esc(cur.brief)}</textarea></label>
    ${d && !chat.archived ? '<button type="button" class="btn sm danger" data-clear>Resultaat weghalen</button>' : ''}`, {
    ok: d ? 'Opslaan' : 'Toevoegen',
    onOk: chat.archived ? null : async (el) => {
      const v = (n) => el.querySelector(`[name=${n}]`).value.trim();
      const body = { title: v('title'), kind: v('kind'), path: v('path'), url: v('url'), brief: v('brief') };
      await api(d ? `/api/chats/${chat.id}/deliverables/${d.id}` : `/api/chats/${chat.id}/deliverables`, { method: d ? 'PUT' : 'POST', body });
      await refreshProject();
    },
  });
  if (!dl) return;
  const kind = dl.querySelector('[name=kind]');
  const show = () => { for (const f of dl.querySelectorAll('[data-k]')) f.hidden = f.dataset.k !== kind.value; };
  kind.onchange = show; show();
  const pathIn = dl.querySelector('[name=path]'); const titleIn = dl.querySelector('[name=title]');
  // Suggestions: every .md in /workspace (Documenten's list) and the results of other chats (also .drawio).
  guard(async () => {
    const docs = D.list && D.pid === S.project.id ? D.list : await api(`/api/projects/${S.project.id}/docs`);
    const paths = new Set([...allResults().map((r) => r.path).filter(Boolean), ...docs.map((x) => x.path)]);
    dl.querySelector('#dlvfiles').innerHTML = [...paths].map((x) => `<option value="${esc(x)}">`).join('');
  })();
  let auto = !titleIn.value;
  titleIn.oninput = () => { auto = !titleIn.value; };
  pathIn.oninput = () => {  // the title another chat gave this file, else one from its name
    if (!auto) return;
    const v = pathIn.value.trim().replace(/^\/workspace\//, '');
    const other = allResults().find((r) => r.path === v);
    titleIn.value = other ? other.title : titleFromPath(v);
  };
  const clear = dl.querySelector('[data-clear]');
  if (clear) clear.onclick = guard(async () => {
    if (!confirm(`Resultaat ${d.title} weghalen? Het bestand zelf blijft bestaan.`)) return;
    await api(`/api/chats/${chat.id}/deliverables/${d.id}`, { method: 'DELETE' });
    dl.close(); await refreshProject();
  });
}

// "kosten-overzicht.md" -> "Kosten overzicht"; with the file's text, its first heading wins.
function titleFromPath(path, text = '') {
  const head = /^#\s+(.+)$/m.exec(text || '');
  if (head) return head[1].trim().slice(0, 120);
  const base = (path.split('/').pop() || '').replace(/\.[^.]+$/, '').replace(/[-_]+/g, ' ').trim();
  return base ? base[0].toUpperCase() + base.slice(1) : '';
}

// The other way round: the chats that have this file as their result, as tags that open the chat.
const allResults = () => (S.project ? S.project.chats.flatMap((c) => c.deliverables || []) : []);
const resultChats = (path) => (S.project ? S.project.chats.filter((c) => (c.deliverables || []).some((r) => r.path === path)) : []);
function resultChatTags(path) {
  return resultChats(path).map((c) => `<button type="button" class="tag res" data-reschat="${c.id}" title="Resultaat van deze chat; openen">🎯 # ${esc(c.name)}</button>`).join('');
}
document.addEventListener('click', (ev) => {
  const b = ev.target.closest && ev.target.closest('[data-reschat]');
  if (b) { ev.preventDefault(); guard(openChat)(+b.dataset.reschat); }
});

// Attach a file (Documenten, Bestanden) to a chat as its result: pick the chat, the title comes from the file.
function attachResultDialog(path, text = '') {
  path = String(path).replace(/^\/workspace\//, '');
  const chats = S.project.chats.filter((c) => !c.archived);
  if (!chats.length) { toast('Dit project heeft geen open chats', true); return; }
  const cur = chats.find((c) => c.id === S.chatId) || chats[0];
  const opts = chats.map((c) => `<option value="${c.id}" ${c.id === cur.id ? 'selected' : ''}>#\u00a0${esc(c.name)}${(c.deliverables || []).length ? ` (${c.deliverables.length} ${c.deliverables.length === 1 ? 'resultaat' : 'resultaten'})` : ''}</option>`).join('');
  const d = dialog('Aan een chat hangen', `
    <p class="muted"><code>${esc(path)}</code> wordt een resultaat (🎯) van de chat: het staat op de resultatenpagina en de bots daar houden het bij.</p>
    <label class="field"><span>Chat</span><select name="chat">${opts}</select></label>
    <p class="muted" data-replace hidden></p>
    <label class="field"><span>Titel</span><input name="title" maxlength="120" value="${esc(titleFromPath(path, text))}"></label>
    <label class="field"><span>Opdracht (optioneel)</span><textarea name="brief" rows="3" maxlength="2000" placeholder="Wat moet erin en waar komen de gegevens vandaan"></textarea></label>`, {
    ok: 'Aan chat hangen',
    onOk: async (el) => {
      const v = (n) => el.querySelector(`[name=${n}]`).value.trim();
      await api(`/api/chats/${v('chat')}/deliverables`, { method: 'POST', body: { title: v('title'), path, brief: v('brief') } });
      await refreshProject();
      if (S.view === 'docs') renderDocs(); else if (S.view === 'files') guard(showFiles)();
      toast('Aan de chat gehangen');
    },
  });
  const sel = d && d.querySelector('[name=chat]'); const note = d && d.querySelector('[data-replace]');
  const warn = () => {  // already a result there: saving changes its title and brief
    const c = chats.find((x) => x.id === +sel.value);
    const same = c && (c.deliverables || []).find((r) => r.path === path);
    note.hidden = !same;
    if (same) note.textContent = `Dit bestand is al een resultaat van die chat (${same.title}); opslaan wijzigt de titel en opdracht.`;
  };
  if (sel) { sel.onchange = warn; warn(); }
}

function workItemsDialog(chat) {
  const scm = S.project.scm;
  const hint = scm.provider === 'github' ? 'repo#12 of de link naar het issue' : 'AB#123, 123 of de link naar het werkitem';
  const list = (chat.work_items || []).map((w) => `<div class="li"><div class="tx"><a href="${esc(w.url)}" target="_blank" rel="noopener">${esc(w.label)}</a> ${esc(w.title)}<small>${esc(w.state)}${w.prs.length ? ' · ' + esc(w.prs.map(prText).join(', ')) : ''}${w.error ? ` · <span class="warn">${esc(w.error)}</span>` : ''}</small></div><button type="button" class="btn sm" data-unlink="${w.id}">Ontkoppelen</button></div>`).join('');
  const d = dialog(`Werkitems van # ${chat.name}`, `${list ? `<div class="list">${list}</div>` : ''}
    <label class="field"><span>Koppel ${scm.provider === 'github' ? 'een issue' : 'een werkitem'}</span><input name="ref" placeholder="${esc(hint)}" ${chat.archived ? 'disabled' : ''}></label>
    <p class="muted">De status volgt de pull requests: in behandeling zodra een PR ernaar verwijst${scm.provider === 'github' ? ' (<code>Closes #12</code>)' : ' (<code>AB#123</code>)'}, klaar na de merge. Niet elke chat heeft een item nodig.</p>`, {
    ok: 'Koppelen',
    onOk: chat.archived ? null : async (dl) => {
      const ref = dl.querySelector('[name=ref]').value.trim();
      if (!ref) return;
      await api(`/api/chats/${chat.id}/work-items`, { method: 'POST', body: { ref } });
      await refreshProject();
    },
  });
  if (d) d.querySelectorAll('[data-unlink]').forEach((b) => { b.onclick = guard(async () => {
    await api(`/api/chats/${chat.id}/work-items/${b.dataset.unlink}`, { method: 'DELETE' });
    b.closest('.li').remove(); await refreshProject();
  }); });
}

function chatMenu(anchor, chat) {
  popMenu(anchor, [
    ['Resultaten ↗', () => window.open(resultsUrl(chat), '_blank', 'noopener')],
    ['Instellingen…', () => guard(chatSettingsDialog)(chat)],
    chat.archived ? ['Terughalen', () => unarchiveChat(chat)] : ['Archiveren', () => archiveChatDialog(chat)],
  ]);
}

// The results page of a chat (view "results", renderResults); /p/<project>/c/<chat>/resultaten redirects there.
const resultsUrl = (chat) => `/p/${chat.project_id || S.project.id}/c/${chat.id}/resultaten`;

const dateTimeOf = (iso) => { if (!iso) return '–'; try { return new Date(iso.endsWith('Z') || iso.includes('+') ? iso : iso + 'Z').toLocaleString('nl-NL', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit' }); } catch (e) { return iso; } };

// Chat settings (app/chat_notes.py): name and intent (people only), notes (people and bots), info, and the
// result, work items, planned tasks and delete that used to be separate menu items.
async function chatSettingsDialog(chat) {
  const st = await api(`/api/chats/${chat.id}/settings`);
  const dis = chat.archived ? 'disabled' : '';
  const scm = S.project.scm;
  const res = chat.deliverables || [];
  const items = chat.work_items || [];
  const sched = await api(`/api/projects/${S.project.id}/schedules?chat_id=${chat.id}`).catch(() => []);
  const d = dialog(`Instellingen van # ${chat.name}`, `
    <h3>Algemeen</h3>
    <label class="field"><span>Naam</span><input name="name" required value="${esc(st.name)}" ${dis}></label>
    <label class="field"><span>Intentie</span><textarea name="intent" rows="4" maxlength="${st.intent_max}" placeholder="Waar is deze chat voor en wat moet hij opleveren? Bijv. een actueel kostenoverzicht van Azure, wekelijks bijgewerkt." ${dis}>${esc(st.intent)}</textarea>
      <small>Elke bot in deze chat houdt hier rekening mee. Alleen mensen kunnen de intentie wijzigen.</small></label>
    <h3>Notities</h3>
    <label class="field"><textarea name="notes" rows="5" maxlength="${st.notes_max}" placeholder="Bijv. opgeloste PR's, besluiten of een samenvatting" ${dis}>${esc(st.notes)}</textarea>
      <small>Mensen en bots vullen dit aan; bots voegen zelf regels toe, bijvoorbeeld na een merge.${st.notes_updated_at ? ` Laatst gewijzigd ${esc(dateTimeOf(st.notes_updated_at))} door ${esc(st.notes_updated_by || '?')}.` : ''}</small></label>
    <h3>Info</h3>
    <div class="kv muted small">
      <div>Aangemaakt door <b>${esc(st.created_by || 'onbekend')}</b> op ${esc(dateTimeOf(st.created_at))}</div>
      <div>Laatste bericht: ${st.last_message_at ? `${esc(dateTimeOf(st.last_message_at))} door <b>${esc(st.last_message_by || '?')}</b>` : 'nog geen'} · ${st.messages} berichten</div>
    </div>
    <h3>Resultaten</h3>
    <div class="reslist">${res.map((r) => `<div class="setrow"><span class="small">🎯 <b>${esc(r.title)}</b> · <code>${esc(r.kind === 'url' ? r.url : r.path)}</code>${r.missing ? ' · <i class="muted">bestaat nog niet</i>' : ''}</span><button type="button" class="btn sm" data-res="${r.id}">Wijzigen…</button></div>`).join('') || '<p class="muted small">Nog geen resultaten.</p>'}</div>
    <div class="setrow"><a class="small" href="${esc(resultsUrl(chat))}" target="_blank" rel="noopener">Resultatenpagina ↗</a>${chat.archived ? '' : '<button type="button" class="btn sm" data-open="result">Resultaat toevoegen…</button>'}</div>
    ${scm ? `<h3>${scm.provider === 'github' ? 'Issues' : 'Werkitems'}</h3>
    <div class="setrow"><span class="muted small">${items.length ? items.map((w) => `<a href="${esc(w.url)}" target="_blank" rel="noopener">${esc(w.label)}</a> ${esc(w.title)}`).join('<br>') : 'Niets gekoppeld.'}</span><button type="button" class="btn sm" data-open="items">Beheren…</button></div>` : ''}
    <h3>Gepland</h3>
    <div class="setrow"><span class="muted small">${sched.length ? sched.map((x) => `@${esc(x.bot ? x.bot.handle : '?')} · ${esc(x.cron ? x.description : `eenmalig ${x.run_at}`)}${x.enabled ? '' : ' (uit)'}`).join('<br>') : 'Niets gepland.'}</span><button type="button" class="btn sm" data-open="sched">Beheren…</button></div>
    ${chat.archived ? '' : '<div class="setrow"><span class="muted small">Laat een bot de resultaten regelmatig bijwerken volgens de intentie.</span><button type="button" class="btn sm" data-open="refresh">Resultaten periodiek bijwerken…</button></div>'}
    ${chat.can_delete ? `<h3>Gevarenzone</h3><div class="setrow"><span class="muted small">Verwijder deze gearchiveerde chat definitief.</span><button type="button" class="btn sm danger" data-open="delete">Verwijderen…</button></div>` : ''}`, {
    onOk: chat.archived ? null : async (el) => {
      const v = (n) => el.querySelector(`[name=${n}]`).value;
      const body = { name: v('name') };
      if (v('intent').trim() !== st.intent) body.intent = v('intent');
      if (v('notes').trim() !== st.notes) body.notes = v('notes');
      await api(`/api/chats/${chat.id}`, { method: 'PATCH', body });
      await refreshProject();
      toast('Opgeslagen');
    },
  });
  const sub = { result: () => deliverableDialog(chat), items: () => workItemsDialog(chat), sched: () => guard(schedulesDialog)(chat), delete: () => deleteChatDialog(chat), refresh: () => refreshResultsDialog(chat) };
  for (const b of d.querySelectorAll('[data-open]')) b.onclick = () => { d.close(); sub[b.dataset.open](); };
  for (const b of d.querySelectorAll('[data-res]')) b.onclick = () => { d.close(); deliverableDialog(chat, res.find((r) => r.id === +b.dataset.res)); };
}

// ---------------------------------------------------------------- planned tasks (app/schedules.py)
// Per chat: what is planned, switch on/off, run now, delete; and a form to plan a new task. A run is a message
// from whoever planned it, with @bot in front.
const SCHEDULE_PRESETS = [
  ['werkdagen', 'Elke werkdag', (h, m) => `${m} ${h} * * 1-5`],
  ['dagelijks', 'Elke dag', (h, m) => `${m} ${h} * * *`],
  ['maandag', 'Elke maandag', (h, m) => `${m} ${h} * * 1`],
  ['vrijdag', 'Elke vrijdag', (h, m) => `${m} ${h} * * 5`],
  ['uur', 'Elk uur (werkdagen 8-18)', (h, m) => `${m} 8-18 * * 1-5`],
  ['eenmalig', 'Eenmalig', null],
  ['cron', 'Eigen cron', null],
];

async function schedulesDialog(chat) {
  const rows = await api(`/api/projects/${S.project.id}/schedules?chat_id=${chat.id}`);
  const bots = S.bots.filter((b) => !b.deleted_at && !b.disabled);
  const item = (s) => `<div class="sched ${s.enabled ? '' : 'off'}" data-sid="${s.id}">
      <div><b>@${esc(s.bot ? s.bot.handle : '?')}</b> · ${esc(s.cron ? s.description : `eenmalig ${s.run_at}`)}${s.enabled ? '' : ' · <i>uit</i>'}</div>
      <div class="muted small">${esc(s.content.length > 160 ? s.content.slice(0, 160) + '…' : s.content)}</div>
      <div class="muted small">door ${esc(s.creator)}${s.enabled && s.upcoming.length ? ` · volgende: ${esc(s.upcoming.join(', '))}` : ''}${s.last_run_at ? ` · laatst: ${timeOf(s.last_run_at)} (${esc(s.last_status || '?')})` : ''}${s.note ? ` · ${esc(s.note)}` : ''}</div>
      <div class="sched-act">
        ${s.can_edit || (s.can_manage && s.enabled) ? `<button type="button" class="btn" data-a="toggle">${s.enabled ? 'Uitzetten' : 'Aanzetten'}</button>` : ''}
        ${s.can_edit ? '<button type="button" class="btn" data-a="run">Nu draaien</button>' : ''}
        ${s.can_manage ? '<button type="button" class="btn danger" data-a="del">Verwijderen</button>' : ''}
      </div></div>`;
  const now = new Date(Date.now() + 3600e3);
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60e3).toISOString().slice(0, 16);
  const d = dialog(`Gepland in # ${chat.name}`, `
    <div class="schedlist">${rows.map(item).join('') || '<p class="muted">Nog niets gepland in deze chat.</p>'}</div>
    ${chat.archived ? '' : `<h3>Nieuwe opdracht</h3>
    <label class="field"><span>Bot</span><select name="bot">${bots.map((b) => `<option value="${b.id}">${esc(b.name)} (@${esc(b.handle)})</option>`).join('')}</select></label>
    <label class="field"><span>Opdracht</span><textarea name="content" rows="3" placeholder="Bijv. vat de pull requests van gisteren samen"></textarea>
      <small>De bot krijgt alleen deze tekst en de chat; schrijf hem als volledige opdracht. Hij draait namens jou.</small></label>
    <label class="field"><span>Wanneer</span><select name="preset">${SCHEDULE_PRESETS.map(([k, l]) => `<option value="${k}">${esc(l)}</option>`).join('')}</select></label>
    <label class="field" data-w="time"><span>Tijd</span><input type="time" name="time" value="08:00"></label>
    <label class="field" data-w="once" hidden><span>Moment</span><input type="datetime-local" name="run_at" value="${local}"></label>
    <label class="field" data-w="cron" hidden><span>Cron (minuut uur dag maand weekdag, 0 = zondag)</span><input name="cron" placeholder="0 8 * * 1-5"></label>
    <p class="muted small" data-preview></p>`}`, chat.archived || !bots.length ? {} : {
    ok: 'Plannen',
    onOk: async (dl) => {
      const v = (n) => dl.querySelector(`[name=${n}]`).value;
      const body = { bot_id: Number(v('bot')), content: v('content') };
      const when = schedWhen(dl);
      if (when.run_at) body.run_at = when.run_at; else body.cron = when.cron;
      await api(`/api/chats/${chat.id}/schedules`, { method: 'POST', body });
      toast('Gepland');
    },
  });
  for (const b of d.querySelectorAll('.sched button')) {
    b.onclick = guard(async () => {
      const id = Number(b.closest('.sched').dataset.sid); const s = rows.find((x) => x.id === id);
      if (b.dataset.a === 'toggle') await api(`/api/schedules/${id}`, { method: 'PATCH', body: { enabled: !s.enabled } });
      if (b.dataset.a === 'run') { await api(`/api/schedules/${id}/run`, { method: 'POST' }); toast('Gestart'); }
      if (b.dataset.a === 'del') { if (!confirm('Deze geplande opdracht verwijderen?')) return; await api(`/api/schedules/${id}`, { method: 'DELETE' }); }
      d.close(); await schedulesDialog(chat);
    });
  }
  const preset = d.querySelector('[name=preset]');
  if (!preset) return;
  const update = async () => {
    const k = preset.value;
    d.querySelector('[data-w=time]').hidden = k === 'eenmalig' || k === 'cron';
    d.querySelector('[data-w=once]').hidden = k !== 'eenmalig';
    d.querySelector('[data-w=cron]').hidden = k !== 'cron';
    const out = d.querySelector('[data-preview]'); const w = schedWhen(d);
    if (!w.cron) { out.textContent = ''; return; }
    try {
      const r = await api(`/api/schedules/preview?cron=${encodeURIComponent(w.cron)}`);
      out.textContent = `Volgende keren: ${r.upcoming.join(', ')} (${r.timezone})`;
    } catch (e) { out.textContent = e.message; }
  };
  for (const n of ['preset', 'time', 'cron']) d.querySelector(`[name=${n}]`).addEventListener('change', update);
  d.querySelector('[name=cron]').addEventListener('input', update);
  update();
}

function schedWhen(d) {
  const k = d.querySelector('[name=preset]').value;
  if (k === 'eenmalig') return { run_at: d.querySelector('[name=run_at]').value };
  if (k === 'cron') return { cron: d.querySelector('[name=cron]').value.trim() };
  const [hh, mm] = (d.querySelector('[name=time]').value || '08:00').split(':').map(Number);
  return { cron: SCHEDULE_PRESETS.find(([x]) => x === k)[2](hh, mm) };
}

function archiveChatDialog(chat) {
  dialog('Chat archiveren', `<p>Chat <b># ${esc(chat.name)}</b> archiveren? De chat blijft leesbaar onder <i>Gearchiveerd</i>, maar niemand kan er nog berichten in plaatsen; lopende bot-beurten worden gestopt. Je kunt hem later terughalen. Verwijderen kan alleen bij een gearchiveerde chat.</p>`, {
    ok: 'Archiveren',
    onOk: async () => {
      await api(`/api/chats/${chat.id}/archive`, { method: 'POST' });
      if (S.chatId === chat.id) setArchiveOpen(S.project.id, true);  // keep the open chat visible in the sidebar
      await refreshProject();
    },
  });
}

const unarchiveChat = guard(async (chat) => {
  await api(`/api/chats/${chat.id}/archive`, { method: 'DELETE' });
  await refreshProject();
  toast(`# ${chat.name} teruggehaald`);
});

function deleteChatDialog(chat) {
  dialog('Chat verwijderen', `<p>Chat <b># ${esc(chat.name)}</b> verwijderen? De chat verdwijnt voor iedereen in het project; lopende bot-beurten worden gestopt.</p>`, {
    ok: 'Verwijderen', danger: true,
    onOk: async () => { await api(`/api/chats/${chat.id}`, { method: 'DELETE' }); await refreshProject(); },
  });
}

function renderView() {
  const col = $('#col'); const dock = $('#dock');
  dock.replaceChildren();
  col.classList.toggle('wide', S.view === 'docs' || S.view === 'results');
  if (S.view === 'docs') return; // filled by showDocs (docs.js)
  if (S.view === 'chat') { renderMessages(); renderComposer(); return; }
  if (S.view === 'files') return; // filled by showFiles
  if (S.view === 'admin' || S.view === 'overview') return; // filled by showAdmin / showOverview
  if (S.view === 'settings') { renderSettings(); return; }
  if (S.view === 'context') { renderContext(); return; }
  if (S.view === 'planned') { guard(renderPlanned)(); return; }
  if (S.view === 'results') { guard(renderResults)(); return; }
  col.innerHTML = `<div class="empty"><img class="logo" src="/static/icon.svg" alt="" style="width:52px;height:52px">
    <h1>${S.projects.length ? 'Kies een project' : 'Welkom bij TeamBots'}</h1>
    <p>${S.projects.length ? 'Open links een project en een chat.' : 'Maak een eigen project, of vraag een eigenaar om een uitnodigingslink.'}</p>
    <p><button class="btn primary" id="emptyNew">Nieuw project</button></p></div>`;
  $('#emptyNew').onclick = newProjectDialog;
}

// ---------------------------------------------------------------- chat
function nearBottom() { const v = $('#view'); return v && v.scrollHeight - v.scrollTop - v.clientHeight < 120; }
function scrollDown() { const v = $('#view'); if (v) v.scrollTop = v.scrollHeight; }

const isLive = (t) => t.status === 'running' || t.status === 'queued';
const pad2 = (n) => String(n).padStart(2, '0');
function sinceText(iso) {
  const t = new Date(iso).getTime(); if (!iso || isNaN(t)) return '';
  const s = Math.max(0, Math.floor((Date.now() - t) / 1000)); const m = Math.floor(s / 60);
  return m >= 60 ? `${Math.floor(m / 60)}:${pad2(m % 60)}:${pad2(s % 60)}` : `${m}:${pad2(s % 60)}`;
}
// Times in the run bar count on locally between progress updates.
setInterval(() => document.querySelectorAll('[data-since]').forEach((el) => { el.textContent = sinceText(el.dataset.since); }), 1000);

function openWork(turnId) {
  S.workOpen[turnId] = true;
  const w = document.querySelector(`[data-work="${turnId}"]`);
  if (w) { w.open = true; w.scrollIntoView({ block: 'end', behavior: 'smooth' }); }
}

function renderMessages() {
  const col = $('#col');
  col.replaceChildren();
  if (!S.messages.length) {
    col.append(h(`<div class="empty"><p>Nog geen berichten. Spreek een bot aan met <span class="mention">@naam</span>.</p></div>`));
  }
  // Steps and approvals of a turn are folded into one line under the bot's name; open while the turn runs.
  const live = new Set(S.turns.filter(isLive).map((t) => t.id));
  let work = null; let workTurn = null;
  for (const m of S.messages) {
    if (m.kind === 'notice') {
      work = null; workTurn = null;
      const n = h(`<div class="notice"><span class="muted">${timeOf(m.created_at)}</span> <span class="tx"></span></div>`);
      n.querySelector('.tx').innerHTML = md(m.content);
      col.append(n);
      continue;
    }
    if (m.kind === 'step' || m.kind === 'approval' || m.kind === 'relogin' || m.kind === 'secret_request') {
      if (workTurn !== m.turn_id || !work) {
        const wrap = h(`<div class="msg bot"><div class="who"><span class="av bot">${initials(m.author.name)}</span>${esc(m.author.name)}${ownerTag(m.author)}<time>${timeOf(m.created_at)}</time></div><div class="body"></div></div>`);
        work = h(`<details class="work"><summary><span class="tn">Stappen</span><span class="muted" data-n></span></summary><div class="steps"></div></details>`);
        wrap.querySelector('.body').append(work);
        col.append(wrap);
        workTurn = m.turn_id;
        work._n = 0;
        work.dataset.work = m.turn_id;
        work.open = S.workOpen[m.turn_id] ?? live.has(m.turn_id);
        const w = work; const tid = m.turn_id;
        w.querySelector('summary').onclick = () => { S.workOpen[tid] = !w.open; };
      }
      if (m.kind === 'step' && m.meta && m.meta.note) {
        const note = h(`<div class="stepnote"></div>`); note.innerHTML = md(m.content);
        work.querySelector('.steps').append(note);
      } else if (m.kind === 'step') {
        work._n++;
        work.querySelector('[data-n]').textContent = `${work._n} ${work._n === 1 ? 'stap' : 'stappen'}`;
        work.querySelector('.steps').append(renderStep(m));
      } else {
        // Approval and re-login cards always show, outside the folded steps.
        work.parentElement.append(m.kind === 'approval' ? renderApproval(m) : m.kind === 'secret_request' ? renderSecretRequest(m) : renderRelogin(m));
      }
      continue;
    }
    work = null; workTurn = null;
    col.append(renderMessage(m));
  }
  renderRunning();
}

function renderStep(m) {
  const out = (m.meta && m.meta.output) || '';
  const el = h(`<details class="step"><summary><span class="tn">${esc(m.meta.tool)}</span><span class="targ">${esc(m.content.split(': ').slice(1).join(': '))}</span></summary>
    <div class="in"><div class="lbl">Invoer</div><pre></pre><div class="lbl">Uitvoer</div><pre></pre></div></details>`);
  const [inp, outp] = el.querySelectorAll('pre');
  inp.textContent = JSON.stringify(m.meta.args, null, 2);
  outp.textContent = out;
  // Claude Code writes an image a tool returned (screenshot, rendered diagram) as `[Image: source: /workspace/…png]`:
  // show those images under the output.
  const imgs = [...out.matchAll(/\[Image: source: (\/workspace\/[^\]\n]+?\.(?:png|jpe?g|gif|webp))\]/gi)];
  if (imgs.length) outp.insertAdjacentHTML('afterend', imgs.map(([, p]) => wsImage('', 'afbeelding', esc(p))).join(''));
  // renderMessages rebuilds the chat on every new step: keep unfolded steps open and where they were scrolled.
  const kept = S.stepOpen[m.id];
  if (kept) {
    el.open = true;
    requestAnimationFrame(() => { inp.scrollTop = kept[0]; outp.scrollTop = kept[1]; });
  }
  el.ontoggle = () => { if (el.open) S.stepOpen[m.id] = S.stepOpen[m.id] || [0, 0]; else delete S.stepOpen[m.id]; };
  inp.onscroll = () => { if (S.stepOpen[m.id]) S.stepOpen[m.id][0] = inp.scrollTop; };
  outp.onscroll = () => { if (S.stepOpen[m.id]) S.stepOpen[m.id][1] = outp.scrollTop; };
  return el;
}

function renderApproval(m) {
  const meta = m.meta || {};
  const pending = meta.status === 'pending';
  const mine = meta.requested_by === S.me.id;
  const labels = { allow_once: 'Eenmalig toegestaan', allow_always: 'Altijd toegestaan in deze chat', deny: 'Geweigerd', expired: 'Verlopen' };
  const el = h(`<div class="askbox ${pending ? '' : 'done'}"><span class="t">${esc(m.content)}${pending && !mine ? ' <span class="muted">(wacht op wie de bot aansprak)</span>' : ''}${!pending ? ` · <b>${esc(labels[meta.status] || meta.status)}</b>` : ''}</span>
    ${pending ? `<button class="btn sm" data-d="allow_once" ${mine ? '' : 'disabled'}>Eenmalig toestaan</button>
    ${meta.always === false ? '' : `<button class="btn sm" data-d="allow_always" ${mine ? '' : 'disabled'}>Altijd toestaan</button>`}
    <button class="btn sm danger" data-d="deny" ${mine ? '' : 'disabled'}>Weigeren</button>` : ''}<pre></pre></div>`);
  el.querySelector('pre').textContent = meta.tool === 'run_command' ? meta.args.command : JSON.stringify(meta.args, null, 2);
  el.querySelectorAll('[data-d]').forEach((b) => {
    b.onclick = guard(async () => { await api(`/api/approvals/${meta.approval_id}`, { method: 'POST', body: { decision: b.dataset.d } }); });
  });
  return el;
}

// A bot asks for a secret (request_secret): any member types the values here; they go to /workspace/.secrets/<name>.env
// and never into the chat. Keys that already exist may stay empty (unchanged). Kept open while S.messages re-renders.
function renderSecretRequest(m) {
  const meta = m.meta || {}; const open = meta.status === 'open';
  const done = { set: `gezet door ${esc(meta.by || '?')}`, dismissed: `afgewezen door ${esc(meta.by || '?')}` }[meta.status] || '';
  const el = h(`<form class="askbox secreq ${open ? '' : 'done'}" autocomplete="off"><span class="t">🔑 ${esc(m.content)} <small class="muted">${esc(meta.path || '')}</small>${done ? ` · <b>${done}</b>` : ''}</span></form>`);
  if (!open) return el;
  S.secretDraft = S.secretDraft || {};
  const draft = S.secretDraft[m.id] = S.secretDraft[m.id] || {};
  const existing = new Set(meta.existing || []);
  for (const k of meta.keys || []) {
    const row = h(`<label class="secrow"><code>${esc(k)}</code><input type="password" autocomplete="new-password" placeholder="${existing.has(k) ? 'ongewijzigd' : 'waarde'}" ${existing.has(k) ? '' : 'required'}></label>`);
    const inp = row.querySelector('input'); inp.value = draft[k] || ''; inp.oninput = () => { draft[k] = inp.value; };
    const fk = `${m.id}:${k}`; inp.onfocus = () => { S.secretFocus = fk; }; inp.onblur = () => { if (S.secretFocus === fk) S.secretFocus = null; };
    if (S.secretFocus === fk) requestAnimationFrame(() => inp.focus());
    inp.dataset.k = k; el.append(row);
  }
  el.append(h('<div class="rowbtns"><button class="btn sm primary">Opslaan</button><button type="button" class="btn sm" data-x>Afwijzen</button></div>'));
  const send = (body) => api(`/api/messages/${m.id}/secret`, { method: 'POST', body }).then(() => { delete S.secretDraft[m.id]; });
  el.onsubmit = guard(async (ev) => {
    ev.preventDefault();
    await send({ entries: [...el.querySelectorAll('input[data-k]')].map((i) => ({ key: i.dataset.k, value: i.value })) });
    toast(`Opgeslagen in ${meta.path}`);
  });
  el.querySelector('[data-x]').onclick = guard(async () => { await send({ dismiss: true }); });
  return el;
}

function renderRelogin(m) {
  const mine = m.meta && m.meta.user_id === S.me.id;
  let next = urlOf();
  let login = (m.meta && m.meta.login) || '/auth/azure-devops/link';
  if (S.config.gateway && S.project && S.project.org) {
    const org = (S.fleet || []).find((i) => i.org === S.project.org);
    if (org && login.startsWith('/') && !login.startsWith('//')) login = org.url + login;
    const target = new URL(next, location.origin);
    target.searchParams.set('project', S.project.id.split(':')[1]);
    next = target.pathname + target.search;
  }
  const label = login === '/auth/login' ? 'Opnieuw inloggen' : `Koppel ${(m.meta && m.meta.label) || 'account'}`;
  return h(`<div class="askbox"><span class="t">${esc(m.content)}</span>${mine ? `<a class="btn sm primary" href="${esc(login)}?next=${encodeURIComponent(next)}">${esc(label)}</a>` : ''}</div>`);
}

function renderMessage(m) {
  const isBot = m.author.type === 'bot';
  const mine = !isBot && m.author.id === S.me.id;
  const el = h(`<div data-mid="${m.id}" class="msg ${isBot ? 'bot' : 'user'} ${mine ? 'mine' : ''} ${m.kind === 'error' ? 'error' : ''} ${!mine && mentionsMe(m.content) ? 'tome' : ''}">
    <div class="who"><span class="av ${isBot ? 'bot' : ''}">${initials(m.author.name)}</span>${esc(m.author.name)}${ownerTag(m.author)}${m.meta && m.meta.via && m.meta.via.client === 'spraak' ? ' <span class="muted" title="Ingesproken">🎙</span>' : ''}${m.meta && m.meta.schedule && m.meta.schedule.description ? ` <span class="muted" title="Geplande opdracht ${m.meta.schedule.id}: ${esc(m.meta.schedule.description)}">🕒 gepland</span>` : ''}${m.meta && m.meta.pr_watch ? ` <span class="muted" title="Automatisch bericht: TeamBots volgt PR ${esc(String(m.meta.pr_watch.pr))} voor de bot">🔔 PR</span>` : ''}<time>${timeOf(m.created_at)}</time></div>
    <div class="body"></div></div>`);
  el.querySelector('.body').innerHTML = md(m.content);
  if (m.meta && m.meta.federation_issuer) {
    el.querySelector('.who').append(h(`<small class="muted"> · ${esc(m.meta.source_bot)} via ${esc(m.meta.federation_issuer)}, namens ${esc(m.author.name)}</small>`));
  }
  markAutoMention(el, m);
  if (mine && m.meta && m.meta.mention_options) el.append(mentionPicker(m));
  return el;
}

// In doubt the router names nobody, but offers the author the likely recipients: one click sends it on.
function mentionPicker(m) {
  const opts = m.meta.mention_options;
  const name = (o) => {
    const b = S.bots.find((x) => x.handle === o.handle); const p = (S.members || []).find((x) => x.handle === o.handle);
    return b ? b.name : p ? (p.name || p.email) : o.handle;
  };
  const box = h(`<div class="askbox pick"><span class="t">Je noemde niemand, dus niemand reageert. Bedoelde je:</span>
    ${opts.map((o) => `<button class="btn sm ${o === opts[0] ? 'primary' : ''}" data-h="${esc(o.handle)}" title="${o.confidence ? `${Math.round(o.confidence * 100)}% volgens het model` : 'Nog geen gesprek om op af te gaan'}">@${esc(o.handle)} <small>${esc(name(o))}${o.bot ? ' (bot)' : ''}</small></button>`).join('')}
    <button class="btn sm" data-h="">Niemand</button></div>`);
  for (const b of box.querySelectorAll('button')) {
    b.onclick = guard(async () => {
      box.querySelectorAll('button').forEach((x) => { x.disabled = true; });
      await api(`/api/messages/${m.id}/mention`, { method: 'POST', body: { handle: b.dataset.h || null } });
    });
  }
  return box;
}

// A mention TeamBots added itself (router.py) looks different, with how sure the model was.
function markAutoMention(el, m) {
  const auto = m.meta && m.meta.auto_mention;
  if (!auto) return;
  const span = [...el.querySelectorAll('.body .mention')].find((s) => s.textContent.slice(1).toLowerCase() === auto.handle);
  if (!span) return;
  span.classList.add('auto');
  span.title = `Automatisch toegevoegd (${Math.round((auto.confidence || 0) * 100)}% zeker)`;
}

function renderRunning() {
  const dock = $('#dock'); if (!dock) return;
  let bar = $('#runbar');
  if (!bar) { bar = h(`<div id="runbar"></div>`); dock.prepend(bar); }
  const active = S.turns.filter((t) => t.status === 'running' || t.status === 'queued');
  bar.replaceChildren();
  for (const t of active) {
    const bot = S.bots.find((b) => b.id === t.bot_id);
    const p = t.progress || {};
    const name = esc(bot ? bot.name : 'Bot');
    let line;
    if (t.status !== 'running') line = t.waiting_for === 'slot'
      ? `${name} wacht op vrije plek${t.slots ? ` (${t.slots.busy}/${t.slots.max} bezig)` : ''}` : `${name} wacht op zijn beurt`;
    else if (!p.activity) line = `${name} is bezig`;
    else {
      line = `<b>${name}</b> · <span class="act">${esc(p.activity)}</span>`
        + (p.since ? ` <span class="muted">(<span data-since="${esc(p.since)}">${sinceText(p.since)}</span>)</span>` : '')
        + (p.steps ? ` · ${p.steps} ${p.steps === 1 ? 'stap' : 'stappen'}` : '')
        + (p.started ? ` · <span data-since="${esc(p.started)}">${sinceText(p.started)}</span>` : '');
    }
    const todos = t.status === 'running' && Array.isArray(p.todos) ? p.todos : [];
    const mark = { completed: '☑', in_progress: '▶' };
    const row = h(`<div class="running ${t.status === 'running' ? 'live' : ''}" ${t.status === 'running' ? 'title="Klik om de stappen te zien"' : ''}>
      <div class="rline">${t.status === 'running' ? '<span class="spin"></span>' : ''}<span class="grow">${line}</span>
      <button class="cbtn stop">Stop</button></div>
      ${t.status === 'running' && p.note ? `<div class="rnote">${esc(p.note)}</div>` : ''}
      ${todos.length ? `<div class="rtodos">${todos.map((d) => `<span class="todo ${esc(d.status)}">${mark[d.status] || '☐'} ${esc(d.text)}</span>`).join('')}</div>` : ''}</div>`);
    row.querySelector('button').onclick = guard((ev) => { ev.stopPropagation(); return api(`/api/turns/${t.id}/stop`, { method: 'POST' }); });
    if (t.status === 'running') row.onclick = () => openWork(t.id);
    bar.append(row);
  }
}

// Voice (beta, app/voice.py): the microphone goes as PCM16 24 kHz over a websocket to the app, which relays it to
// GPT-Live; GPT-Live's audio comes back the same way. Questions go to the chosen bot as a normal turn.
const V = { ws: null, ctx: null, stream: null, bot: null, chatId: null, next: 0, status: '', heard: '', said: '' };
const voiceOn = () => !!(S.project && S.project.voice && S.project.voice.enabled);
const MIC_WORKLET = `class Mic extends AudioWorkletProcessor {
  constructor() { super(); this.buf = []; this.pos = 0; this.step = sampleRate / 24000; }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0]; if (!ch) return true;
    for (; this.pos < ch.length; this.pos += this.step) {
      const i = Math.floor(this.pos); const f = this.pos - i; const a = ch[i]; const b = i + 1 < ch.length ? ch[i + 1] : a;
      const v = Math.max(-1, Math.min(1, a + (b - a) * f)); this.buf.push(v < 0 ? v * 0x8000 : v * 0x7fff);
    }
    this.pos -= ch.length;
    if (this.buf.length >= 2400) { this.port.postMessage(Int16Array.from(this.buf).buffer); this.buf = []; }
    return true;
  }
}
registerProcessor('tb-mic', Mic);`;

function pickVoiceBot(anchor, text) {
  if (V.ws) { stopVoice(); return; }
  const live = S.bots.filter((b) => !b.disabled);
  const named = live.find((b) => new RegExp(`(^|\\s)@${b.handle}\\b`, 'i').test(text || ''));
  if (named || live.length === 1) { startVoice(named || live[0]); return; }
  if (!live.length) { toast('Er is nog geen bot in dit project', true); return; }
  const menu = h(`<div class="mmenu"><div class="voice-pick-help">
    <b>Met welke bot wil je praten?</b>
    <p>Je kiest de bot die je vragen en opdrachten oppakt, niet het spraakmodel. GPT-Live verzorgt het luisteren en spreken; de gekozen bot gebruikt zijn eigen model en tools.</p>
    </div></div>`);
  for (const b of live) {
    const r = h(`<button type="button" class="mrow"><span class="av bot" style="width:22px;height:22px;font-size:10px">${initials(b.name)}</span><b>@${esc(b.handle)}</b><span class="md">${esc(b.name)}</span></button>`);
    r.onmousedown = (ev) => { ev.preventDefault(); menu.remove(); startVoice(b); };
    menu.append(r);
  }
  anchor.closest('form').append(menu);
  setTimeout(() => document.addEventListener('mousedown', () => menu.remove(), { once: true }), 0);
}

async function startVoice(bot) {
  // The AudioContext is made right away, inside the click: made after the microphone prompt it can start
  // "suspended" (autoplay rules), and then the microphone is never read and nothing is played.
  const ctx = new AudioContext();
  try {
    V.stream = await navigator.mediaDevices.getUserMedia({ audio: micConstraints(localStorage.getItem('tb-mic')) });
  } catch (e) { ctx.close(); toast('Geen toegang tot de microfoon', true); return; }
  V.ctx = ctx;
  await ctx.resume();
  await ctx.audioWorklet.addModule(URL.createObjectURL(new Blob([MIC_WORKLET], { type: 'text/javascript' })));
  const src = ctx.createMediaStreamSource(V.stream); V.src = src;
  const node = new AudioWorkletNode(ctx, 'tb-mic');
  // A node that leads nowhere may not be processed; a muted path to the speakers keeps the worklet running.
  const mute = ctx.createGain(); mute.gain.value = 0;
  src.connect(node); node.connect(mute); mute.connect(ctx.destination); V.node = node;
  Object.assign(V, { bot, chatId: S.chatId, next: 0, status: 'verbinden…', heard: '', said: '', started: Date.now(), loudAt: 0, heardAt: 0, chunks: 0 });
  const ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${gatewayPath(`/api/chats/${S.chatId}/voice/ws?bot=${bot.id}`)}`);
  ws.binaryType = 'arraybuffer';
  V.ws = ws;
  node.port.onmessage = (ev) => {
    const pcm = new Int16Array(ev.data); let peak = 0;
    for (let i = 0; i < pcm.length; i += 8) peak = Math.max(peak, Math.abs(pcm[i]));
    V.chunks += 1; V.level = Math.max(peak, (V.level || 0) * 0.7); if (peak > 1500) V.loudAt = Date.now();
    if (ws.readyState === 1) ws.send(ev.data);
  };
  V.timer = setInterval(renderVoiceBar, 1000);
  ws.onmessage = (ev) => {
    if (typeof ev.data !== 'string') { playVoice(ev.data); return; }
    const e = JSON.parse(ev.data);
    if (e.type === 'ready') V.status = 'luistert';
    else if (e.type === 'heard') { V.heard = (V.heard + e.delta).slice(-160); V.said = ''; V.heardAt = Date.now(); }
    else if (e.type === 'said') { V.said = (V.said + e.delta).slice(-160); V.heardAt = 0; }
    else if (e.type === 'working') V.status = `${bot.name} is bezig…`;
    else if (e.type === 'answered') V.status = 'luistert';
    else if (e.type === 'error') toast(e.message || 'Fout bij spraak', true);
    else if (e.type === 'hangup') { // hung up by voice: let the goodbye finish playing, then close as the button does
      V.status = 'opgehangen'; const ctx = V.ctx; const left = ctx ? Math.max(0, V.next - ctx.currentTime) : 0;
      if (V.ws === ws) V.ws = null;
      setTimeout(() => { V.ws = ws; stopVoice(); toast('Opgehangen'); }, Math.min(left, 5) * 1000);
    }
    renderVoiceBar();
  };
  ws.onclose = (ev) => {
    if (V.ws === ws) { if (ev.code === 1008) toast('Spraak staat niet aan voor dit project', true); stopVoice(); }
  };
  renderVoiceUi();
}

const micConstraints = (deviceId) => ({ echoCancellation: true, noiseSuppression: true, autoGainControl: true,
  ...(deviceId ? { deviceId: { exact: deviceId } } : {}) });

// Another microphone during the call: a new stream into the same worklet; the choice is remembered for next time.
async function switchMic(deviceId) {
  let stream;
  try { stream = await navigator.mediaDevices.getUserMedia({ audio: micConstraints(deviceId) }); } catch (e) { toast('Die microfoon lukt niet', true); return; }
  if (!V.ctx) { stream.getTracks().forEach((t) => t.stop()); return; }
  const src = V.ctx.createMediaStreamSource(stream);
  if (V.src) V.src.disconnect();
  src.connect(V.node);
  if (V.stream) V.stream.getTracks().forEach((t) => t.stop());
  Object.assign(V, { stream, src, level: 0, loudAt: 0, started: Date.now() });
  localStorage.setItem('tb-mic', deviceId);
  renderVoiceBar();
}

async function pickMic(anchor) {
  const devices = (await navigator.mediaDevices.enumerateDevices()).filter((d) => d.kind === 'audioinput' && d.deviceId !== 'default' && d.deviceId !== 'communications');
  const current = V.stream && V.stream.getAudioTracks()[0] && V.stream.getAudioTracks()[0].getSettings().deviceId;
  const menu = h(`<div class="mmenu micmenu"></div>`);
  for (const d of devices) {
    const r = h(`<button type="button" class="mrow ${d.deviceId === current ? 'sel' : ''}">🎤 <span class="md">${esc(d.label || 'Microfoon')}</span></button>`);
    r.onmousedown = (ev) => { ev.preventDefault(); menu.remove(); switchMic(d.deviceId); };
    menu.append(r);
  }
  if (!devices.length) menu.append(h(`<div class="mrow">Geen microfoons gevonden</div>`));
  anchor.closest('#dock').append(menu);
  setTimeout(() => document.addEventListener('mousedown', () => menu.remove(), { once: true }), 0);
}

function playVoice(buf) {
  const pcm = new Int16Array(buf); if (!pcm.length || !V.ctx) return;
  const ab = V.ctx.createBuffer(1, pcm.length, 24000); const ch = ab.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) ch[i] = pcm[i] / 0x8000;
  const src = V.ctx.createBufferSource(); src.buffer = ab; src.connect(V.ctx.destination);
  const now = V.ctx.currentTime;
  if (V.next < now || V.next > now + 1) V.next = now + 0.05; // never let playback drift behind the conversation
  src.start(V.next); V.next += ab.duration;
}

function stopVoice() {
  const ws = V.ws; V.ws = null;
  if (ws) { try { ws.send(JSON.stringify({ type: 'stop' })); } catch (e) { /* closed */ } ws.close(); }
  if (V.stream) V.stream.getTracks().forEach((t) => t.stop());
  clearInterval(V.timer);
  if (V.ctx) V.ctx.close();
  Object.assign(V, { ctx: null, stream: null, bot: null, chatId: null });
  renderVoiceUi();
}

// Re-render just the bits the voice state touches: the mic button and the bar above the composer.
function renderVoiceUi() {
  const mic = document.querySelector('.composer .mic');
  if (mic) { mic.classList.toggle('on', !!V.ws); mic.title = V.ws ? 'Stoppen met praten' : 'Praten met een bot (beta)'; }
  renderVoiceBar();
}

function renderVoiceBar() {
  if (V.ws && V.chatId !== S.chatId) { stopVoice(); return; }
  const dock = $('#dock'); if (!dock) return;
  let bar = $('#voicebar');
  if (!V.ws) { if (bar) bar.remove(); return; }
  if (!bar) { bar = h(`<div id="voicebar"></div>`); dock.prepend(bar); }
  // What goes wrong is said in the bar: no sound from the microphone, or GPT-Live heard something but stays quiet.
  const now = Date.now(); let hint = '';
  const track = V.stream && V.stream.getAudioTracks ? V.stream.getAudioTracks()[0] : null;
  // Microphone level, so you see whether your voice arrives: 0-5 bars on a log scale of the peak.
  const bars = Math.max(0, Math.min(5, Math.round(Math.log10(Math.max(1, V.level || 0)) * 2 - 3)));
  const meter = `<button type="button" class="micsel" title="${esc(track ? track.label : '')} · klik om een andere microfoon te kiezen">🎤${'▮'.repeat(bars)}${'▯'.repeat(5 - bars)} ▾</button>`;
  if (V.ctx && V.ctx.state !== 'running') hint = 'geluid staat uit in de browser, klik op deze balk';
  else if (V.status === 'luistert' && !V.chunks && now - V.started > 3000) hint = 'microfoon levert niets';
  else if (track && (track.muted || track.readyState !== 'live')) hint = `microfoon staat uit of op stil (${track.label || 'onbekend'})`;
  else if (V.status === 'luistert' && now - V.started > 6000 && now - V.loudAt > 6000 && !V.heard) hint = `geen geluid van ${track && track.label ? track.label : 'je microfoon'}; kies een andere via het slotje in de adresbalk`;
  else if (V.heardAt && now - V.heardAt > 10000) hint = 'geen antwoord ontvangen';
  bar.innerHTML = `<span class="dot"></span><b>🎙 ${esc(V.bot.name)}</b> <span class="muted">${esc(V.status)} · beta</span> ${meter}${hint ? ` <span class="tag warn">${esc(hint)}</span>` : ''}
    <span class="grow cap">${V.said ? `<span class="muted">${esc(V.bot.name)}:</span> ${esc(V.said)}` : V.heard ? `<span class="muted">Jij:</span> ${esc(V.heard)}` : ''}</span>
    <button class="btn sm danger">Ophangen</button>`;
  bar.querySelector('.btn').onclick = stopVoice;
  bar.querySelector('.micsel').onclick = (ev) => { ev.stopPropagation(); pickMic(bar); };
  bar.onclick = () => { if (V.ctx && V.ctx.state !== 'running') V.ctx.resume(); };
}

function renderComposer() {
  const dock = $('#dock');
  const chat = S.project && S.project.chats.find((c) => c.id === S.chatId);
  if (chat && chat.archived) {
    const note = h(`<div class="archnote"><span class="grow">Deze chat is gearchiveerd en alleen nog te lezen.</span><button class="btn sm">Terughalen</button></div>`);
    note.querySelector('button').onclick = () => unarchiveChat(chat);
    dock.append(note);
    return;
  }
  const el = h(`<form class="composer"><div class="catt" hidden></div><textarea rows="1" placeholder="Bericht aan het team, of @bot ..."></textarea>
    <div class="crow"><button type="button" class="cbtn" title="Bestand toevoegen">📎</button>${voiceOn() ? '<button type="button" class="cbtn mic" title="Praten met een bot (beta)">🎙</button>' : ''}
    <span class="hint">Enter verstuurt, Shift+Enter nieuwe regel. ${S.project && S.project.auto_mention && S.project.auto_mention.enabled
      ? 'Zonder @ kiest TeamBots zelf een ontvanger als het zeker genoeg is.' : 'Bots reageren alleen op @naam.'}</span>
    <button class="send" title="Versturen" disabled>↑</button></div>
    <input type="file" hidden multiple></form>`);
  dock.append(el);
  renderRunning();
  const ta = el.querySelector('textarea'); const send = el.querySelector('.send'); const file = el.querySelector('input[type=file]');
  const chatId = S.chatId;
  // Attached images show as thumbnails above the text; their ![..](/workspace/..) refs go after the text on send.
  const IMG_REF = /!\[([^\]]*)\]\((\/workspace\/[^)\s]+)\)/g;
  const catt = el.querySelector('.catt');
  let atts = [];
  const full = () => [ta.value.trim(), ...atts].filter(Boolean).join('\n');
  const grow = () => {
    ta.style.height = 'auto'; ta.style.height = `${Math.min(ta.scrollHeight, 220)}px`; send.disabled = !full();
    setDraft(chatId, full());
  };
  const renderAtts = () => {
    catt.hidden = !atts.length;
    catt.innerHTML = atts.map((r, i) => `<span class="th">${r.replace(IMG_REF, (_, alt, path) => wsImage(_, esc(alt), path))}<button type="button" class="x" data-i="${i}" title="Weghalen">×</button></span>`).join('');
    catt.querySelectorAll('.x').forEach((b) => { b.onclick = () => { atts.splice(+b.dataset.i, 1); renderAtts(); grow(); ta.focus(); }; });
  };
  const ac = mentionAuto(ta, el, grow);
  // Typing a space or punctuation right after an emoticon like ;-) turns it into its emoji, as in chat apps.
  // Not inside `code`; Ctrl+Z undoes it where the browser supports execCommand.
  const emojify = (ev) => {
    if (!ev || ev.inputType !== 'insertText' || !/^[\s.,!?]$/.test(ev.data || '')) return;
    const end = ta.selectionStart - 1; const before = ta.value.slice(0, end);
    if ((before.match(/`/g) || []).length % 2) return;
    const m = /(^|\s)(\S+)$/.exec(before); if (!m) return;
    const emoji = EMOTICONS[m[2].replace(/</g, '&lt;')]; if (!emoji) return;
    ta.setSelectionRange(end - m[2].length, end);
    if (!document.execCommand || !document.execCommand('insertText', false, emoji)) ta.setRangeText(emoji, end - m[2].length, end, 'end');
    ta.selectionStart = ta.selectionEnd = end - m[2].length + emoji.length + 1;
  };
  ta.oninput = (ev) => { emojify(ev); grow(); ac.input(); };
  ta.onkeydown = (ev) => {
    if (ac.key(ev)) return;
    if (ev.key === 'Enter' && !ev.shiftKey && !ev.isComposing) { ev.preventDefault(); el.requestSubmit(); }
  };
  el.onsubmit = guard(async (ev) => {
    ev.preventDefault();
    const text = full(); if (!text) return;
    send.disabled = true;
    const m = await api(`/api/chats/${chatId}/messages`, { method: 'POST', body: { content: text } });
    ta.value = ''; atts = []; renderAtts(); grow();
    if (!S.messages.some((x) => x.id === m.id)) { S.messages.push(m); renderMessages(); }
    scrollDown();
    S.turns = await api(`/api/chats/${S.chatId}/turns`); renderRunning();
  });
  const upload = guard(async (files) => {
    for (const f of files) {
      const fd = new FormData(); fd.append('file', f);
      const r = await api(`/api/projects/${S.project.id}/files`, { method: 'POST', body: fd });
      const path = `/workspace/${r.path}`;
      if (/\.(png|jpe?g|gif|webp)$/i.test(r.name)) { atts.push(`![${r.name.replace(/[[\]]/g, '')}](${encodeURI(path).replace(/[()]/g, escape)})`); renderAtts(); } else {
        ta.value += `${ta.value && !/\s$/.test(ta.value) ? '\n' : ''}${path}\n`;
        toast(`${r.name} geupload`);
      }
    }
    grow(); ta.focus();
  });
  el.querySelector('.cbtn').onclick = () => file.click();
  const mic = el.querySelector('.mic');
  if (mic) mic.onclick = () => pickVoiceBot(mic, ta.value);
  renderVoiceUi();
  file.onchange = () => { upload([...file.files]); file.value = ''; };
  el.ondragover = (ev) => { ev.preventDefault(); el.classList.add('drop'); };
  el.ondragleave = () => el.classList.remove('drop');
  el.ondrop = (ev) => { ev.preventDefault(); el.classList.remove('drop'); upload([...ev.dataTransfer.files]); };
  ta.onpaste = (ev) => {
    const imgs = [...(ev.clipboardData ? ev.clipboardData.files : [])].filter((f) => f.type.startsWith('image/'));
    if (!imgs.length) return;
    ev.preventDefault();
    const stamp = new Date().toISOString().slice(0, 19).replace(/[-:]/g, '').replace('T', '-');
    upload(imgs.map((f, i) => new File([f], `plak-${stamp}${imgs.length > 1 ? `-${i + 1}` : ''}.${(f.type.split('/')[1] || 'png').replace('jpeg', 'jpg')}`, { type: f.type })));
  };
  const draft = getDraft(chatId);
  atts = draft.match(IMG_REF) || [];
  ta.value = draft.replace(IMG_REF, '').replace(/\n{3,}/g, '\n\n').trim(); renderAtts(); grow();
  ta.focus();
}

// ---------------------------------------------------------------- dialogs
function newProjectDialog() {
  const organisations = (S.fleet || []).filter((i) => i.linked);
  if (S.config.home) organisations.unshift({org: '', label: 'Deze instance'});
  if (S.config.gateway && !organisations.length) { guard(fleetDialog)(); return; }
  const orgField = S.config.gateway ? `<label class="field"><span>Organisatie</span><select name="org">${organisations.map((i) => `<option value="${esc(i.org)}">${esc(i.label)}</option>`).join('')}</select></label>` : '';
  dialog('Nieuw project', `${orgField}<label class="field"><span>Naam</span><input name="name" required autofocus></label>
    <label class="field"><span>Omschrijving</span><textarea name="description" rows="2"></textarea></label>`, {
    ok: 'Aanmaken',
    onOk: async (d) => {
      const body = { name: d.querySelector('[name=name]').value, description: d.querySelector('[name=description]').value };
      if (S.config.gateway) body.org = d.querySelector('[name=org]').value;
      const path = S.config.home && body.org ? '/api/fleet/projects' : '/api/projects';
      if (S.config.home && !body.org) delete body.org;
      const p = await api(path, { method: 'POST', body });
      await loadProjects(); await openProject(p.id);
    },
  });
}

async function fleetDialog() {
  const rows = await api('/api/fleet');
  const d = dialog('Organisaties koppelen', `<p>Log per organisatie in met het account dat je daar gebruikt. Projectrechten blijven bij de organisatie.</p>
    ${rows.map((i) => `<div class="li"><div class="tx"><b>${esc(i.label)}</b><small>${i.linked ? esc(i.email) : 'Nog niet gekoppeld'} · <a href="${esc(i.url)}" target="_blank" rel="noopener">Rechtstreeks openen</a>${i.error ? '<br>' + esc(i.error) : ''}</small></div>
    <div class="li-act"><a class="btn sm" href="/auth/fleet/${encodeURIComponent(i.org)}">${i.linked ? 'Opnieuw koppelen' : 'Koppelen'}</a>
    ${i.linked ? `<button class="btn sm" data-unlink="${esc(i.org)}">Ontkoppelen</button>` : ''}</div></div>`).join('')}`);
  for (const b of d.querySelectorAll('[data-unlink]')) b.onclick = guard(async () => {
    if (!confirm('Dit account ontkoppelen van de voordeur? De gegevens blijven bij de organisatie.')) return;
    await api(`/api/fleet/${b.dataset.unlink}`, { method: 'DELETE' });
    location.href = '/';
  });
}

async function fleetStatus() {
  const [data, status] = await Promise.all([api(S.config.home ? '/api/fleet/me/open-items' : '/api/v1/me/open-items'), api('/api/fleet/status')]);
  const labels = { questions: 'Vragen aan jou', approvals: 'Goedkeuringen', bot_tasks: 'Bezige bots', notifications: 'Meldingen' };
  dialog('Open acties over alle organisaties', `<h3>Projecten</h3>${status.projects.map((p) => `<div class="li"><div class="tx"><b>${esc(p.org_label)} · ${esc(p.name)}</b><small>${p.reachable
    ? `${p.open_actions} acties · ${p.pending_approvals} goedkeuringen · ${p.busy_bots} bezige bots${p.last_used_at ? ' · laatst gebruikt ' + esc(dateTimeOf(p.last_used_at)) : ''}`
    : esc(p.error)}</small></div></div>`).join('')}
    ${(data.errors || []).map((e) => `<p class="warnnote">${esc(e.org)}: ${esc(e.error)}</p>`).join('')}
    ${Object.entries(labels).map(([key, title]) => `<h3>${title}</h3>${(data[key] || []).map((item) => `<div class="li"><div class="tx"><a href="${esc(item.url)}">${esc(item.title)}</a><small>${esc(remoteProject(item.project_id) ? item.project_id.split(':')[0] : 'Deze instance')} · ${esc(item.project)} · ${esc(item.channel)}</small></div></div>`).join('') || '<p class="muted">Geen</p>'}`).join('')}`);
}

async function federationAccess() {
  const [rows, audit] = await Promise.all([api('/api/federation/access'), api('/api/federation/audit')]);
  const d = dialog('Toegang van andere instances', `<p>Sta alleen thuisinstances toe die je vertrouwt. Zij kunnen namens jou bij jouw projecten. Intrekken blokkeert nieuwe verzoeken direct; open streams sluit je zelf.</p>
    ${rows.map((r, n) => `<label class="check"><input type="checkbox" data-grant="${n}" ${r.enabled ? 'checked' : ''}><span>${esc(r.issuer)}</span></label>`).join('')}
    <h3>Recente chatacties</h3>${audit.slice(0, 20).map((a) => `<p>${esc(a.action)} · ${esc(a.peer)} · ${esc(a.outcome)}</p>`).join('') || '<p>Geen</p>'}`);
  for (const box of d.querySelectorAll('[data-grant]')) box.onchange = guard(async () => {
    try { await api('/api/federation/access', {method: 'PUT', body: {issuer: rows[box.dataset.grant].issuer, enabled: box.checked}}); }
    catch (e) { box.checked = !box.checked; throw e; }
  });
}

function newChatDialog() {
  const scm = S.project.scm;
  const what = scm && scm.provider === 'github' ? 'issue' : 'werkitem';
  dialog('Nieuwe chat', `<label class="field"><span>Naam</span><input name="name" autofocus></label>
    ${scm ? `<label class="field"><span>Of vanuit een ${what}</span><input name="ref" placeholder="${what === 'issue' ? 'repo#12 of link' : 'AB#123 of link'}">
      <small>Opent de chat die al bij dit ${what} hoort, of maakt er een met de titel ervan en koppelt ze.</small></label>` : ''}`, {
    ok: 'Aanmaken',
    onOk: async (d) => {
      const ref = scm ? d.querySelector('[name=ref]').value.trim() : '';
      const name = d.querySelector('[name=name]').value.trim();
      if (!ref && !name) throw new Error('Geef een naam of een ' + what);
      const c = ref
        ? await api(`/api/projects/${S.project.id}/work-item-chat`, { method: 'POST', body: { ref } })
        : await api(`/api/projects/${S.project.id}/chats`, { method: 'POST', body: { name } });
      await refreshProject(); await openChat(c.id);
    },
  });
}

function personDialog(m) {
  const canEdit = m.user_id === S.me.id || S.project.role === 'owner';
  const roleField = canEdit
    ? `<label class="field"><span>Rol in dit project</span><textarea name="description" rows="5" maxlength="2000" placeholder="Bijvoorbeeld: productowner, beslist over scope, wil korte samenvattingen zonder code.">${esc(m.description)}</textarea>
        <small>Bots lezen dit en stemmen hun antwoord af op wie het vraagt.</small></label>`
    : `<div class="field"><span>Rol in dit project</span><p>${m.description ? esc(m.description) : '<span class="muted">Nog geen rol beschreven.</span>'}</p></div>`;
  dialog(m.name || m.email, `<p class="muted">@${esc(m.handle)} · ${esc(m.email)}${m.role === 'owner' ? ' · eigenaar' : ''}</p>${roleField}`, {
    ok: 'Opslaan',
    onOk: canEdit ? async (d) => {
      await api(`/api/projects/${S.project.id}/members/${m.user_id}`, { method: 'PATCH', body: { description: d.querySelector('[name=description]').value } });
      await refreshProject();
    } : null,
  });
}

// A personal bot (besluit 031) shows whose it is, so everyone sees that only that person can address it.
const ownerTag = (a) => (a && a.owner ? ` <span class="muted" title="Persoonlijke bot: alleen ${esc(a.owner.name)} kan hem aanspreken">van ${esc(a.owner.name)}</span>` : '');

async function botDialog(bot) {
  if (!S.models) { try { S.models = await api('/api/models'); } catch (e) { S.models = []; toast(e.message, true); } }
  // The Copilot models come from your own login (your plan), per project because that runs in your own computer.
  try {
    const own = await api(`/api/projects/${S.project.id}/copilot/models`);
    S.models = S.models.filter((m) => m.format !== 'Copilot').concat(own);
  } catch (e) { /* keep the list without a login */ }
  const kind = bot ? bot.kind : 'chat';
  // A personal bot (besluiten 031, 033, 038) runs on your own account: a GitHub model, the Copilot CLI or Claude Code
  // on your own Claude subscription (both also for coding). Project coding bots run Claude Code or OpenCode on Foundry.
  let engine = bot && bot.engine === 'opencode' ? 'opencode' : 'claude-code';
  const own = (m) => m.format === 'GitHub' || m.format === 'Copilot' || m.format === 'Claude';
  const canPersonal = S.models.some(own);
  const modelsFor = (k, personal) => {
    const list = S.models.filter((m) => own(m) === personal
      && (k !== 'coding' || (personal ? ['Copilot', 'Claude'].includes(m.format)
        : engine === 'opencode' ? ['Anthropic', 'OpenAI'].includes(m.format) : m.format === 'Anthropic'))).map((m) => m.name);
    if (bot && bot.model && !list.includes(bot.model) && !S.models.some((m) => m.name === bot.model)) list.unshift(bot.model);
    return list;
  };
  const opt = (m, sel) => `<option ${sel === m ? 'selected' : ''}>${esc(m)}</option>`;
  const options = (k, personal) => {
    const list = modelsFor(k, personal);
    const group = (name) => (S.models.find((m) => m.name === name) || {}).group;
    const regular = list.filter((m) => group(m) !== 'extra' && group(m) !== 'default');
    const extra = list.filter((m) => group(m) === 'extra');
    const defaults = list.filter((m) => group(m) === 'default');
    const opts = (names) => names.map((m) => opt(m, bot && bot.model)).join('');
    return opts(regular)
      + (extra.length ? `<optgroup label="Overige modellen van je abonnement">${opts(extra)}</optgroup>` : '')
      + (defaults.length ? `<optgroup label="Standaard, nog niet ingelogd">${opts(defaults)}</optgroup>` : '');
  };
  const modelHint = (personal) => {
    if (!personal) return 'Deployments in AI Foundry tandi-openai, betaald door het project.';
    let text = 'Van je eigen account: github:… via GitHub Models, copilot:… via de Copilot CLI (log in bij Instellingen → Copilot), claude:… via je Claude-abonnement (log in bij Instellingen → Claude).';
    if (S.models.some((m) => m.group === 'extra')) text += ' Overige modellen van je abonnement: Copilot biedt deze niet in zijn eigen keuzelijst aan.';
    if (S.models.some((m) => m.group === 'default')) text += ' Standaard, nog niet ingelogd: dit is geen bevestiging dat deze modellen voor jou werken. Log eerst in om je abonnementsmodellen op te halen.';
    return text;
  };
  const personal0 = !!(bot && bot.personal);
  const scm = S.project.scm;
  const linked = !!scm;
  const repoOn = linked && (bot ? bot.scm_enabled : true);  // on by default for a new bot in a linked project
  const d = dialog(bot ? `Bot ${bot.name}` : 'Nieuwe bot', `
    <label class="field"><span>Naam</span><input name="name" required value="${esc(bot ? bot.name : '')}"><small>Aanspreken met @${esc(bot ? bot.handle : 'naam')}</small></label>
    <label class="field"><span>Soort</span><select name="kind" ${bot ? 'disabled' : ''}>
      <option value="chat" ${kind === 'chat' ? 'selected' : ''}>Chatbot</option>
      <option value="coding" ${kind === 'coding' ? 'selected' : ''}>Coding-bot</option></select>
      <small>Een coding-bot werkt zelfstandig in /workspace: als projectbot met Claude Code of OpenCode op de projectcomputer, als persoonlijke bot met jouw GitHub Copilot of je eigen Claude-abonnement in je eigen computer. De soort ligt vast na het aanmaken.</small></label>
    ${bot ? (personal0 ? '<p class="muted">Persoonlijke bot: alleen jij ziet, stelt in en spreekt hem aan; hij draait op je eigen account (GitHub, Copilot of Claude). Anderen zien zijn antwoorden in de chat.</p>' : '')
      : `<label class="check ${canPersonal ? '' : 'off'}"><input type="checkbox" name="personal" ${canPersonal ? '' : 'disabled'}><span>Persoonlijke bot
      <small>${canPersonal ? 'Alleen voor jou, op je eigen account en kosten (GitHub-modellen, Copilot of je Claude-abonnement). Anderen zien zijn antwoorden in de chat, maar kunnen hem niet aanspreken of instellen.' : 'Koppel eerst GitHub (Context › Connectors) of log in bij Copilot of Claude (Instellingen) om een persoonlijke bot op je eigen account te maken.'}</small></span></label>`}
    <label class="field" data-engine ${kind === 'coding' && !personal0 ? '' : 'hidden'}><span>Coding-engine</span><select name="engine">
      <option value="claude-code" ${engine === 'claude-code' ? 'selected' : ''}>Claude Code</option>
      <option value="opencode" ${engine === 'opencode' ? 'selected' : ''}>OpenCode</option></select>
      <small>OpenCode gebruikt Claude- en GPT-deployments uit AI Foundry. Wisselen start een nieuwe agentsessie.</small></label>
    <label class="field"><span>Model</span><select name="model">${options(kind, personal0)}</select>
      <small data-modelhint>${modelHint(personal0)}</small></label>
    <label class="field"><span>Instructies</span><textarea name="instructions" rows="5">${esc(bot ? bot.instructions : '')}</textarea></label>
    <label class="check"><input type="checkbox" name="auto_approve" ${bot && bot.auto_approve ? 'checked' : ''}><span>Commando's automatisch goedkeuren
      <small>Terminal-commando's en het schrijven van bestanden vragen dan geen goedkeuring. Dit geldt niet voor pushes en andere wijzigingen in de repo's: die vragen om goedkeuring van wie de bot aanspreekt.</small></span></label>
    <label class="check ${linked ? '' : 'off'}"><input type="checkbox" name="scm_enabled" ${repoOn ? 'checked' : ''} ${linked ? '' : 'disabled'}><span>Repo's gebruiken
      <small>${linked ? `De bot werkt in ${esc(scm.org)} / ${esc(scm.project)} (${esc(scm.label || scm.provider)}), altijd namens wie hem aanspreekt.` : 'Dit project heeft geen repo-koppeling (Context › Connectors).'}</small></span></label>
    ${bot ? `<label class="check"><input type="checkbox" name="disabled" ${bot.disabled ? 'checked' : ''}><span>Bot uitzetten
      <small>Een bot die uit staat reageert niet op @${esc(bot.handle)}, wordt niet gekozen bij automatisch noemen en start niet via andere bots of geplande opdrachten. Instellingen en geschiedenis blijven bewaard.</small></span></label>` : ''}
    ${bot ? `<label class="check"><input type="checkbox" name="push_auto" ${bot.my_push_auto ? 'checked' : ''}><span>Mijn pushes naar feature-branches automatisch toestaan
      <small>Alleen voor jou: pusht deze bot in jouw opdracht naar een feature-branch, dan vraagt hij niet om je goedkeuring. Pushes naar main en master en andere wijzigingen in de repo's vragen wel om goedkeuring.</small></span></label>` : ''}
    <div class="field"><span>Skills</span><div class="skillpick" data-skills><small>Laden…</small></div>
      <small>Stappenplannen van dit project (Context › Skills). De bot ziet van zijn skills de naam en beschrijving en laadt de stappen als hij ze nodig heeft.</small></div>
    ${bot ? '<div class="rowbtns"><button type="button" class="btn sm danger" data-del>Bot verwijderen</button></div>' : ''}`, {
    ok: bot ? 'Opslaan' : 'Aanmaken',
    onOk: async (dl) => {
      const body = {
        name: dl.querySelector('[name=name]').value, model: dl.querySelector('[name=model]').value,
        instructions: dl.querySelector('[name=instructions]').value,
        auto_approve: dl.querySelector('[name=auto_approve]').checked, scm_enabled: linked ? dl.querySelector('[name=scm_enabled]').checked : undefined,  // unlinked: keep what it was
      };
      if (bot) body.disabled = dl.querySelector('[name=disabled]').checked;
      if (!bot) { body.kind = dl.querySelector('[name=kind]').value; body.personal = !!(dl.querySelector('[name=personal]') || {}).checked; }
      if (dl.querySelector('[name=kind]').value === 'coding' && !(bot ? bot.personal : body.personal)) {
        body.engine = dl.querySelector('[name=engine]').value;
      }
      if (!body.model) throw new Error('Kies een model');
      const saved = bot ? await api(`/api/bots/${bot.id}`, { method: 'PATCH', body })
        : await api(`/api/projects/${S.project.id}/bots`, { method: 'POST', body });
      const picked = dl.querySelector('[data-skills]').dataset.loaded
        ? [...dl.querySelectorAll('[data-skills] input:checked')].map((i) => i.value) : null;
      if (picked && (bot || picked.length)) await api(`/api/bots/${saved.id}/skills`, { method: 'PUT', body: { skills: picked } });
      const pushAuto = dl.querySelector('[name=push_auto]');
      if (bot && pushAuto && pushAuto.checked !== !!bot.my_push_auto) {
        await api(`/api/bots/${bot.id}/push-auto`, { method: 'PUT', body: { enabled: pushAuto.checked } });
      }
      await refreshProject();
    },
  });
  guard(fillSkillPick)(d.querySelector('[data-skills]'), bot);
  const kindSel = d.querySelector('[name=kind]'); const modelSel = d.querySelector('[name=model]');
  const personalCb = d.querySelector('[name=personal]');
  const engineSel = d.querySelector('[name=engine]');
  const refill = () => {
    const personal = personalCb ? personalCb.checked : personal0;
    const previous = modelSel.value;
    engine = engineSel.value;
    d.querySelector('[data-engine]').hidden = kindSel.value !== 'coding' || personal;
    modelSel.innerHTML = options(kindSel.value, personal);
    if ([...modelSel.options].some((o) => o.value === previous)) modelSel.value = previous;
    d.querySelector('[data-modelhint]').textContent = modelHint(personal);
  };
  kindSel.onchange = refill;
  engineSel.onchange = refill;
  if (personalCb) personalCb.onchange = refill;
  const del = d.querySelector('[data-del]');
  if (del) del.onclick = guard(async () => {
    if (!confirm(`Bot ${bot.name} verwijderen? Zijn berichten blijven staan.`)) return;
    await api(`/api/bots/${bot.id}`, { method: 'DELETE' }); d.close(); await refreshProject();
  });
}

// The checkboxes in the bot dialog: every skill of the project, ticked when the bot has it. A new bot starts without.
async function fillSkillPick(box, bot) {
  const [all, mine] = await Promise.all([api(`/api/projects/${S.project.id}/skills`),
    bot ? api(`/api/bots/${bot.id}/skills`) : Promise.resolve({ skills: [] })]);
  box.innerHTML = all.length ? all.map((s) => `<label class="check"><input type="checkbox" value="${esc(s.name)}" ${mine.skills.includes(s.name) ? 'checked' : ''}>
    <span><code>${esc(s.name)}</code><small>${esc(s.description || '(geen beschrijving)')}</small></span></label>`).join('')
    : '<div class="none">Dit project heeft nog geen skills.</div>';
  box.dataset.loaded = '1';
}

// ---------------------------------------------------------------- draw.io
// The project computer's screen (app/api/screen.py): a browser on a virtual display, off by default. A person
// turns it on here or a bot does (tool screen), for example so someone can log in on a site for the bots. The
// viewer is noVNC (/novnc/), over a websocket the app only opens for project members. Its logins are shared with
// the whole project, hence the banner. One screen per project: the list in the bar chooses which chat's tab it shows,
// so a bot working in another chat does not take it over; opened from a chat, it shows that chat's tab if it has one.
async function openScreen() {
  if (!S.project) return;
  const pid = S.project.id;
  const d = h(`<dialog class="dlg screen" aria-label="Scherm van de projectcomputer">
    <div class="screenbar"><span class="title">Scherm</span><span class="sub grow">${esc(S.project.name)}</span>
      <select class="screenpick" title="Welke chat het scherm laat zien" hidden></select>
      <button class="btn sm" data-act="toggle" disabled>…</button><button class="ib" data-act="close" title="Sluiten">✕</button></div>
    <div class="screenwarn" role="note">⚠ Dit is de browser van de projectcomputer. Waar je hier inlogt, deel je met het hele project:
      alle projectleden en bots kunnen die login gebruiken. Log alleen in met accounts die daarvoor bedoeld zijn.</div>
    <div class="screenview"><div class="screenmsg muted">Even kijken of het scherm aanstaat…</div></div></dialog>`);
  document.body.append(d);
  const view = d.querySelector('.screenview'), toggle = d.querySelector('[data-act=toggle]'), pick = d.querySelector('.screenpick');
  const fromChat = S.view === 'chat' ? S.chatId : null;
  let picked = false, poll = null;
  // The tabs bots have open, by chat; '' follows whichever bot acted last.
  function renderPick(st) {
    const tabs = st.tabs || [];
    pick.hidden = !st.on || !tabs.length;
    pick.innerHTML = `<option value="">Volgt de laatste actie</option>` + tabs.map((t) =>
      `<option value="${esc(t.key)}" title="${esc(t.url)}">${esc(t.chat)} · ${esc(t.bot)}</option>`).join('');
    pick.value = tabs.some((t) => t.key === st.shown) ? st.shown : '';
  }
  async function refreshPick() {
    if (closed || !on) return;
    const st = await api(`/api/projects/${pid}/screen`);
    if (closed) return;
    if (!picked && !st.shown && fromChat) {
      const mine = (st.tabs || []).find((t) => t.chat_id === fromChat);
      if (mine) st.shown = (await api(`/api/projects/${pid}/screen/show`, { method: 'POST', body: { key: mine.key } })).shown;
    }
    picked = true;
    renderPick(st);
  }
  pick.onchange = guard(async () => {
    await api(`/api/projects/${pid}/screen/show`, { method: 'POST', body: { key: pick.value || null } });
  });
  let rfb = null, on = false, closed = false, viewer = true; // viewer false: this installation cannot relay the screen
  const msg = (text) => { view.innerHTML = `<div class="screenmsg muted">${esc(text)}</div>`; };
  const disconnect = () => { if (rfb) { const r = rfb; rfb = null; try { r.disconnect(); } catch (e) { /* already gone */ } } };
  async function connect() {
    if (rfb || closed) return;
    if (!viewer) { msg('Het scherm staat aan, maar deze installatie kan het niet in de app laten zien: de projectcomputer geeft het beeld niet door. Bots kunnen het scherm wel gebruiken.'); return; }
    let RFB;
    try { ({ default: RFB } = await import('/novnc/core/rfb.js')); } catch (e) { msg('De schermviewer ontbreekt in deze installatie.'); return; }
    if (rfb || closed || !on) return;
    view.innerHTML = '';
    const url = `${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${gatewayPath(`/api/projects/${pid}/screen/ws`)}`;
    const r = new RFB(view, url, { shared: true });
    r.scaleViewport = true; r.resizeSession = false; r.focusOnClick = true;
    r.addEventListener('disconnect', () => {
      if (rfb !== r) return;
      rfb = null;
      if (!closed && on) { msg('Verbinding met het scherm verbroken, opnieuw verbinden…'); setTimeout(() => { if (on) connect(); }, 2000); }
    });
    rfb = r;
  }
  function show(state) {
    on = state; S.screenOn = state;
    toggle.disabled = false;
    toggle.textContent = on ? 'Scherm uitzetten' : 'Scherm aanzetten';
    toggle.classList.toggle('danger', on);
    if (on) { connect(); guard(refreshPick)(); } else { pick.hidden = true; disconnect(); msg('Het scherm staat uit. Zet het aan om de browser van de projectcomputer te zien en te gebruiken, bijvoorbeeld om in te loggen voor de bots. Het kost geheugen: zet het weer uit als niemand het nodig heeft.'); }
  }
  S.screenView = show;
  toggle.onclick = guard(async () => {
    toggle.disabled = true;
    try { show((await api(`/api/projects/${pid}/screen`, { method: 'POST', body: { on: !on } })).on); }
    finally { toggle.disabled = false; }
    renderSide();
  });
  let overlay = null;
  poll = setInterval(() => { if (on && document.activeElement !== pick) guard(refreshPick)(); }, 10000);
  const close = () => { closed = true; clearInterval(poll); disconnect(); if (S.screenView === show) S.screenView = null; d.close(); d.remove(); overlayClosed(overlay); };
  d.querySelector('[data-act=close]').onclick = close;
  d.addEventListener('cancel', (ev) => { ev.preventDefault(); close(); });
  d.showModal();
  overlay = overlayOpened(close); // browser back closes the screen
  try { const st = await api(`/api/projects/${pid}/screen`); viewer = st.viewer !== false; show(st.on); }
  catch (e) { msg(e.message || 'De projectcomputer reageerde niet.'); }
}

// A terminal in the project computer (app/api/terminal.py): xterm.js (/xterm/) over a websocket the app only opens for
// project members. It is a tmux session per person, so closing the tab or losing the connection keeps it running.
async function openTerminal() {
  if (!S.project) return;
  const pid = S.project.id;
  const d = h(`<dialog class="dlg screen" aria-label="Terminal van de projectcomputer">
    <div class="screenbar"><span class="title">Terminal</span><span class="sub grow">${esc(S.project.name)}</span>
      <button class="ib" data-act="close" title="Sluiten">✕</button></div>
    <div class="screenview"><div class="termview"></div></div></dialog>`);
  document.body.append(d);
  const view = d.querySelector('.termview');
  const msg = (text) => { view.innerHTML = `<div class="screenmsg muted">${esc(text)}</div>`; };
  let ws = null, term = null, fit = null, closed = false, ro = null, timer = null, overlay = null;
  const close = () => { closed = true; clearTimeout(timer); if (ro) ro.disconnect(); if (ws) ws.close(); if (term) term.dispose(); d.close(); d.remove(); overlayClosed(overlay); };
  d.querySelector('[data-act=close]').onclick = close;
  d.addEventListener('cancel', (ev) => { ev.preventDefault(); close(); });
  d.showModal();
  overlay = overlayOpened(close);
  let Terminal, FitAddon;
  try {
    ({ Terminal } = await import('/xterm/xterm/lib/xterm.mjs'));
    ({ FitAddon } = await import('/xterm/addon-fit/lib/addon-fit.mjs'));
  } catch (e) { msg('De terminal ontbreekt in deze installatie.'); return; }
  if (closed) return;
  if (!document.getElementById('xterm-css')) document.head.append(Object.assign(document.createElement('link'), { id: 'xterm-css', rel: 'stylesheet', href: '/xterm/xterm/css/xterm.css' }));
  term = new Terminal({ cursorBlink: true, fontSize: 14, fontFamily: 'ui-monospace, Menlo, Consolas, monospace', scrollback: 5000 });
  fit = new FitAddon();
  term.loadAddon(fit);
  view.innerHTML = '';
  term.open(view);
  const enc = new TextEncoder();
  const sendSize = () => { if (ws && ws.readyState === 1) ws.send(JSON.stringify({ resize: [term.cols, term.rows] })); };
  term.onData((data) => { if (ws && ws.readyState === 1) ws.send(enc.encode(data)); });
  term.onBinary((data) => { if (ws && ws.readyState === 1) ws.send(Uint8Array.from(data, (c) => c.charCodeAt(0))); });
  term.onResize(sendSize);
  ro = new ResizeObserver(() => { try { fit.fit(); } catch (e) { /* not visible yet */ } });
  ro.observe(view);
  const connect = () => {
    ws = new WebSocket(`${location.protocol === 'https:' ? 'wss' : 'ws'}://${location.host}${gatewayPath(`/api/projects/${pid}/terminal/ws`)}`);
    ws.binaryType = 'arraybuffer';
    ws.onopen = () => { fit.fit(); sendSize(); term.focus(); };
    ws.onmessage = (ev) => term.write(new Uint8Array(ev.data));
    ws.onclose = (ev) => {
      if (closed) return;
      if (ev.code === 1008 || ev.code === 1011) { msg('Geen toegang tot de terminal, of deze computer heeft er geen.'); return; }
      term.write('\r\n\x1b[33m[verbinding verbroken, opnieuw verbinden…]\x1b[0m\r\n');
      timer = setTimeout(connect, 2000);
    };
  };
  fit.fit();
  connect();
}

// The self-hosted draw.io editor (/drawio/, docker-compose.yml) in embed mode, in an iframe over the page.
// It only talks to us with postMessage; reading and saving go through /api/projects/{id}/diagram, which
// refuses a save when the file changed in the meantime. While the editor is open it looks every 10 s (and when the
// window gets focus) whether a bot or someone else saved a newer version: without own changes that version is
// loaded, with own changes draw.io merges it in. A refused save merges too, then the person saves again.
// Saving also writes a PNG next to the .drawio file, for ![..](/workspace/....png) in the chat.
document.addEventListener('click', (ev) => {
  const b = ev.target.closest && ev.target.closest('[data-drawio]');
  if (b) { ev.preventDefault(); openDiagram(b.dataset.drawio); }
});
// A [name](/workspace/...) link in the chat: show that file in the Bestanden page, in its own folder.
document.addEventListener('click', (ev) => {
  const a = ev.target.closest && ev.target.closest('[data-wsfile]');
  if (!a || !S.project) return;
  ev.preventDefault();
  const raw = a.dataset.wsfile.replace(/^\/workspace\//, '');
  if (/\.md$/i.test(raw)) { guard(() => openDoc(raw))(); return; } // markdown opens in the editor (docs.js)
  const rel = raw.replace(/\/+$/, '') || '.';
  if (raw.endsWith('/') || rel === '.') { FILES.path = rel; FILES.open = null; } // a folder
  else { FILES.path = rel.includes('/') ? rel.slice(0, rel.lastIndexOf('/')) : '.'; FILES.open = rel; }
  guard(showFiles)();
});

async function openDiagram(path, { create = false } = {}) {
  if (!S.project) return;
  const pid = S.project.id;
  const url = `/api/projects/${pid}/diagram?path=${encodeURIComponent(path)}`;
  // The file as it is now: { xml, etag }, null when it does not exist, or 'same' when it still has etag.
  const fetchDiagram = async (etag) => {
    const r = await fetch(url, { credentials: 'same-origin', cache: 'no-store', headers: etag ? { 'If-None-Match': etag } : {} });
    if (r.status === 304) return 'same';
    if (r.status === 404) return null;
    if (!r.ok) { let msg = `HTTP ${r.status}`; try { msg = (await r.json()).detail || msg; } catch (e) { /* no JSON */ } throw new Error(msg); }
    return { xml: await r.text(), etag: r.headers.get('ETag') };
  };
  let xml = '', etag = null;
  if (!create) {
    let cur;
    try { cur = await fetchDiagram(null); } catch (e) { toast(e.message || 'Diagram kon niet geladen worden', true); return; }
    if (cur === null) { if (!confirm(`${path} bestaat niet. Een nieuw diagram maken?`)) return; }
    else ({ xml, etag } = cur);
  }
  const name = path.split('/').pop();
  const params = new URLSearchParams({ embed: 1, proto: 'json', spin: 1, modified: 'unsavedChanges', saveAndExit: 0,
    noExitBtn: 0, lang: 'nl', stealth: 1, pwa: 0, configure: 0 });
  if (document.documentElement.dataset.theme === 'dark'
      || (!document.documentElement.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches)) params.set('dark', 1);
  const d = h(`<dialog class="dlg drawio" aria-label="${esc(name)} bewerken"><iframe title="draw.io: ${esc(name)}" src="/drawio/?${params}"></iframe></dialog>`);
  const frame = d.querySelector('iframe');
  const post = (msg) => frame.contentWindow.postMessage(JSON.stringify(msg), location.origin);
  const status = (message, modified) => post({ action: 'status', message, modified });
  let pendingXml = null;   // being saved: waits for the PNG export
  let dirty = false;       // changes in the editor that are not saved yet (draw.io's autosave events; nothing is saved then)
  let busy = false;        // a save or a check for a newer version is running
  let merging = null;      // the newer version being merged in, until draw.io answers
  let timer = null;

  // Someone else (a bot, a colleague) saved the file while it is open here. Without own changes the editor
  // simply loads their version; with own changes draw.io merges theirs in, so nothing is lost on either side.
  function takeIn(cur, why) {
    if (!dirty) {
      ({ xml, etag } = cur);
      post({ action: 'load', xml, title: name, autosave: 1 });
      status(`${why}Bijgewerkt naar de nieuwste versie.`, false);
      return;
    }
    merging = cur;
    post({ action: 'merge', xml: cur.xml });
  }
  async function check() {
    if (busy || merging || !etag || downSince) return;
    busy = true;
    try {
      const cur = await fetchDiagram(etag);
      if (cur === null) status('Let op: het bestand is intussen verwijderd. Opslaan maakt het opnieuw aan.', dirty);
      else if (cur !== 'same') takeIn(cur, 'Iemand anders heeft het diagram gewijzigd. ');
    } catch (e) { /* try again on the next tick */ } finally { busy = false; }
  }
  let overlay = null;
  const close = () => {
    clearInterval(timer); window.removeEventListener('message', onMsg); window.removeEventListener('focus', check); d.remove();
    overlayClosed(overlay);
  };
  async function save(png) {
    const headers = etag ? { 'If-Match': etag } : { 'If-None-Match': '*' };
    try {
      const r = await api(url, { method: 'PUT', body: { xml: pendingXml, png }, headers });
      etag = r.etag; xml = pendingXml; dirty = false;
      status('Opgeslagen', false);
      if (r.png) refreshImages(r.png);
      toast(`${name} opgeslagen`);
    } catch (e) {
      if (e instanceof Unavailable) return;
      if (e.status !== 409) { status('Niet opgeslagen', true); toast(e.message, true); return; }
      // Changed, created or deleted since we last saw it: merge it in, let the person check, then save again.
      let cur = null;
      try { cur = await fetchDiagram(null); } catch (e2) { /* treated as gone */ }
      dirty = true;
      if (cur && cur !== 'same') {
        takeIn(cur, '');
        toast('Het diagram was intussen gewijzigd. De wijzigingen worden samengevoegd: controleer en sla opnieuw op.');
      } else { etag = null; status('Niet opgeslagen: het bestand is intussen verwijderd. Sla opnieuw op om het aan te maken.', true); }
    }
  }
  async function onMsg(ev) {
    if (ev.source !== frame.contentWindow || ev.origin !== location.origin || typeof ev.data !== 'string') return;
    let msg; try { msg = JSON.parse(ev.data); } catch (e) { return; }
    if (msg.event === 'init') post({ action: 'load', xml, title: name, autosave: 1 });
    else if (msg.event === 'autosave') dirty = true;
    else if (msg.event === 'merge') {
      const cur = merging; merging = null;
      if (!cur) return;
      etag = cur.etag;  // either way, what is saved next replaces this version
      if (msg.error) {
        // draw.io could not merge: the person's version stays; saving it replaces the other one
        status('Iemand anders heeft het diagram gewijzigd en samenvoegen lukte niet. Opslaan overschrijft hun versie.', true);
        toast('Het diagram is intussen door iemand anders gewijzigd; samenvoegen lukte niet.', true);
      } else status('Wijzigingen van iemand anders zijn samengevoegd met de jouwe. Nog niet opgeslagen.', true);
    } else if (msg.event === 'save') {
      if (busy || merging) { status('Er wordt een nieuwere versie verwerkt. Sla daarna opnieuw op.', true); return; }
      busy = true;
      pendingXml = msg.xml;
      post({ action: 'export', format: 'xmlpng', xml: msg.xml, spinKey: 'saving' });
    } else if (msg.event === 'export') {
      if (pendingXml === null) return;
      const png = typeof msg.data === 'string' && msg.data.startsWith('data:image/png;base64,') ? msg.data.split(',')[1] : null;
      try { await save(png); } finally { pendingXml = null; busy = false; }
    } else if (msg.event === 'exit') {
      if ((msg.modified || dirty) && !confirm('Er zijn niet-opgeslagen wijzigingen. Toch sluiten?')) return;
      close();
    }
  }
  window.addEventListener('message', onMsg);
  window.addEventListener('focus', check);   // back from another tab: look right away
  timer = setInterval(check, 10000);
  d.addEventListener('cancel', (ev) => ev.preventDefault()); // Esc belongs to the editor; close with its own button
  document.body.append(d);
  d.showModal();
  // Browser back closes the editor too, but not over unsaved changes without asking.
  overlay = overlayOpened(() => { if (dirty && !confirm('Er zijn niet-opgeslagen wijzigingen. Toch sluiten?')) return false; close(); });
}

// After a save the chat's copy of the PNG is stale (cached for a minute): load it again.
function refreshImages(path) {
  const q = `path=${encodeURIComponent(path)}`;
  for (const img of document.querySelectorAll('a.chatimg img')) {
    const src = img.getAttribute('src');
    if (src.split('&v=')[0].endsWith(q)) img.src = `${src.split('&v=')[0]}&v=${Date.now()}`;
  }
}

// ---------------------------------------------------------------- pages
// The whole /workspace: it opens in the coding worktree of the current chat (work/chat-<id>/<repo>); the
// worktree list and the path above lead to the other worktrees and folders. Uploads keep their own section.
const FILES = { path: null, open: null, hidden: false }; // folder shown; file opened in it; .git and friends
const fmtSize = (n) => (n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} kB` : `${(n / 1048576).toFixed(1)} MB`);
const fmtDate = (t) => { if (!t) return ''; const d = typeof t === 'number' ? new Date(t * 1000) : new Date(t); return isNaN(d) ? '' : d.toLocaleString('nl-NL', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' }); };
const wtOf = (wts, path) => wts.find((w) => path === w.path || path.startsWith(w.path + '/'));
const wtLabel = (w) => `${w.chat_name ? '# ' + esc(w.chat_name) : 'chat ' + w.chat_id} · ${esc(w.branch || 'losse commit')}`;

// path undefined: stay where you are (refresh); null: the default (the chat's worktree); else that folder.
async function showFiles(path, fallback = false) {
  if (!fallback) navStart();
  if (path !== undefined) { FILES.path = path; FILES.open = null; }
  S.view = 'files'; render();
  const pid = S.project.id;
  const [wts, uploads] = await Promise.all([
    api(`/api/projects/${pid}/worktrees${S.chatId ? `?chat_id=${S.chatId}` : ''}`).catch(() => []),
    api(`/api/projects/${pid}/files`),
  ]);
  if (FILES.path == null) { const a = wts.find((w) => w.active); FILES.path = a ? a.path : '.'; }
  let listing;
  try {
    listing = await api(`/api/projects/${pid}/tree?path=${encodeURIComponent(FILES.path)}${FILES.hidden ? '&hidden=1' : ''}`);
  } catch (e) {
    if (FILES.path === '.' || (e.status !== 404 && e.status !== 400)) throw e;
    FILES.path = '.'; FILES.open = null; return showFiles(undefined, true);
  }
  if (S.view !== 'files') return;
  syncUrl();
  const col = $('#col');
  col.innerHTML = `<div class="page files"><h1>Bestanden</h1>
    <p class="muted">De hele /workspace van de projectcomputer. HTML en CSV kun je hier bewerken; markdown open je in Documenten. Repobestanden wijzigen via een PR. Je begint in de worktree van deze chat; via het pad ga je naar andere mappen.</p>
    <h2>Worktrees</h2><div id="wtl"></div>
    <h2>Map</h2><div class="crumbs" id="crumbs"></div><div id="wtinfo"></div>
    <label class="hidtog"><input type="checkbox" id="hid" ${FILES.hidden ? 'checked' : ''}> Verborgen mappen tonen (.git, node_modules, …)</label>
    <div id="tl"></div>
    <h2>Uploads</h2><p class="muted">In /workspace/uploads. Iedereen en elke bot in het project kan ze lezen. Max 25 MB per bestand.</p>
    <div class="rowbtns"><button class="btn primary" id="up">Uploaden</button><button class="btn" id="newdia">Nieuw diagram</button><input type="file" id="upf" hidden multiple></div><div id="fl"></div></div>`;

  // worktrees, the chat's own first
  const wtl = $('#wtl');
  if (!wts.length) wtl.append(h(`<div class="none">Nog geen worktrees. Die maakt @code per chat in work/chat-&lt;id&gt;/.</div>`));
  for (const w of [...wts].sort((a, b) => b.active - a.active)) {
    const on = wtOf([w], FILES.path);
    const row = h(`<div class="li wt ${on ? 'on' : ''}"><div class="tx"><a href="#">${esc(w.repo)}</a> <span class="muted">${wtLabel(w)}</span>
      ${w.active ? '<span class="tag ok">deze chat</span>' : ''}${w.dirty ? ' <span class="tag warn">gewijzigd</span>' : ''}
      <small class="mono">${esc(w.path)}${w.commit ? ` · ${esc(w.commit.hash)} ${esc(w.commit.subject)} · ${fmtDate(w.commit.date)}` : ''}</small></div></div>`);
    row.querySelector('a').onclick = (ev) => { ev.preventDefault(); guard(showFiles)(w.path); };
    wtl.append(row);
  }

  // breadcrumb: workspace › work › chat-27 › teambots (› file)
  const crumbs = $('#crumbs');
  const parts = listing.path === '.' ? [] : listing.path.split('/');
  const crumb = (label, p) => {
    const a = h(`<a href="#">${esc(label)}</a>`);
    a.onclick = (ev) => { ev.preventDefault(); guard(showFiles)(p); };
    return a;
  };
  crumbs.append(crumb('workspace', '.'));
  parts.forEach((part, i) => { crumbs.append(h('<span class="sep">›</span>'), crumb(part, parts.slice(0, i + 1).join('/'))); });
  if (FILES.open) crumbs.append(h('<span class="sep">›</span>'), h(`<b>${esc(FILES.open.split('/').pop())}</b>`));

  const wt = wtOf(wts, listing.path);
  if (wt) $('#wtinfo').append(h(`<div class="wtinfo"><span class="mono">/workspace/${esc(wt.path)}</span> · branch <b>${esc(wt.branch || 'losse commit')}</b>
    ${wt.commit ? ` · <span class="mono">${esc(wt.commit.hash)}</span> ${esc(wt.commit.subject)} <span class="muted">(${fmtDate(wt.commit.date)})</span>` : ''}</div>`));
  $('#hid').onchange = (ev) => { FILES.hidden = ev.target.checked; guard(showFiles)(); };

  const tl = $('#tl');
  if (FILES.open) await showFileIn(tl, FILES.open);
  else {
    if (!listing.entries.length) tl.append(h(`<div class="none">Lege map.</div>`));
    for (const e of listing.entries) {
      const w = e.is_dir ? wts.find((x) => x.path === e.path) : null;
      const chatDir = e.is_dir && /^work\/chat-(\d+)$/.exec(e.path);
      const chat = chatDir && S.project.chats.find((c) => c.id === Number(chatDir[1]));
      const note = w ? wtLabel(w) : chat ? `# ${esc(chat.name)}` : '';
      const meta = e.is_dir ? fmtDate(e.mtime) : `${fmtSize(e.size)} · ${fmtDate(e.mtime)}`;
      const row = h(`<div class="li tr"><span class="ic">${e.is_dir ? '▸' : '·'}</span><div class="tx"><a href="#">${esc(e.name)}${e.is_dir ? '/' : ''}</a>
        ${note ? `<span class="muted"> ${note}</span>` : ''}${e.outside ? ' <span class="tag warn">buiten /workspace</span>' : ''}</div>
        <small class="muted">${meta}</small></div>`);
      row.querySelector('a').onclick = (ev) => {
        ev.preventDefault();
        if (e.is_dir) guard(showFiles)(e.path); else { FILES.open = e.path; guard(showFiles)(); }
      };
      tl.append(row);
    }
    if (listing.truncated) tl.append(h(`<div class="none">Alleen de eerste ${listing.entries.length} items.</div>`));
  }

  const fl = $('#fl');
  if (!uploads.length) fl.append(h(`<div class="none">Nog geen bestanden.</div>`));
  for (const f of uploads) {
    const url = `/api/projects/${pid}/files/${encodeURIComponent(f.name)}`;
    const row = h(`<div class="li"><div class="tx"><a href="${url}" target="_blank" rel="noopener">${esc(f.name)}</a><small>${(f.size / 1024).toFixed(1)} kB</small></div>
      <div class="li-act">${/\.drawio$/i.test(f.name) ? '<button class="btn sm edit">Bewerken</button>' : ''}<button class="btn sm danger">Verwijderen</button></div></div>`);
    const edit = row.querySelector('.edit');
    if (edit) edit.onclick = () => openDiagram(`/workspace/uploads/${f.name}`);
    row.querySelector('.danger').onclick = guard(async () => {
      if (!confirm(`${f.name} verwijderen?`)) return;
      await api(url, { method: 'DELETE' }); await showFiles();
    });
    fl.append(row);
  }
  $('#up').onclick = () => $('#upf').click();
  $('#newdia').onclick = () => {
    const name = (prompt('Naam van het diagram') || '').trim().replace(/\.drawio$/i, '').replace(/[^A-Za-z0-9._ -]/g, '_').replace(/^[. ]+/, '');
    if (!name) return;
    if (uploads.some((f) => f.name === `${name}.drawio`)) { toast(`${name}.drawio bestaat al`, true); return; }
    openDiagram(`/workspace/uploads/${name}.drawio`, { create: true });
  };
  $('#upf').onchange = guard(async () => {
    for (const f of $('#upf').files) { const fd = new FormData(); fd.append('file', f); await api(`/api/projects/${pid}/files`, { method: 'POST', body: fd }); }
    await showFiles();
  });
}

// One file of the workspace: text in a <pre>, an image inline, anything else (or too large) as a download.
async function showFileIn(el, path) {
  const base = `/api/projects/${S.project.id}/tree/file?path=${encodeURIComponent(path)}`;
  const box = h(`<div class="fview"><div class="rowbtns"><button class="btn sm" id="fclose">Terug naar de map</button>
    ${/\.md$/i.test(path) ? '<button class="btn sm primary" id="fdoc">Bewerken en opmerkingen</button>' : ''}
    ${/\.(html?|csv)$/i.test(path) && !path.startsWith('repos/') ? '<button class="btn sm" id="fsource">Bron bewerken</button>' : ''}
    <a class="btn sm" href="${base}&download=1">Downloaden</a>
    <button class="btn sm" id="fres" title="Maak dit het resultaat van een chat">🎯 Aan chat hangen</button>${resultChatTags(path)}</div><div class="fbody"><div class="spin"></div></div></div>`);
  el.append(box);
  box.querySelector('#fclose').onclick = () => { FILES.open = null; guard(showFiles)(); };
  const fdoc = box.querySelector('#fdoc'); if (fdoc) fdoc.onclick = () => guard(openDoc)(path);
  const fsource = box.querySelector('#fsource'); if (fsource) fsource.onclick = guard(() => openTextSource(path));
  box.querySelector('#fres').onclick = () => attachResultDialog(path);
  const body = box.querySelector('.fbody');
  const r = await fetch(base, { credentials: 'same-origin' });
  const ctype = r.headers.get('Content-Type') || '';
  if (r.ok && ctype.startsWith('image/')) body.replaceChildren(h(`<img alt="${esc(path)}" src="${base}">`));
  else if (r.ok && ctype.startsWith('text/plain')) { const pre = document.createElement('pre'); pre.textContent = await r.text(); body.replaceChildren(pre); }
  else if (r.ok) body.replaceChildren(h(`<div class="none">Dit bestand kan hier niet getoond worden; download het om het te openen.</div>`));
  else if (r.status === 413) body.replaceChildren(h(`<div class="none">Te groot om hier te tonen (meer dan 1 MB); download het.</div>`));
  else { let d = `HTTP ${r.status}`; try { d = (await r.json()).detail || d; } catch (e) { /* no JSON */ } body.replaceChildren(h(`<div class="none">${esc(d)}</div>`)); }
}

async function openTextSource(path) {
  const pid = S.project.id;
  const url = `/api/projects/${pid}/tree/file?path=${encodeURIComponent(path)}`;
  const res = await fetch(url, { credentials: 'same-origin', cache: 'no-store' });
  if (!res.ok) {
    const data = await res.json();
    throw new Error(data.detail || `HTTP ${res.status}`);
  }
  const version = res.headers.get('X-Content-Version');
  if (!(res.headers.get('Content-Type') || '').startsWith('text/plain') || !version) throw new Error('Geen bewerkbaar tekstbestand');
  const text = await res.text();
  let saved = false;
  const d = dialog(`Bron bewerken · ${path.split('/').pop()}`, `
    <label class="field"><span>${esc(path)}</span><textarea name="source" rows="20" class="mono" spellcheck="false">${esc(text)}</textarea></label>
    <p class="muted small">Opslaan controleert of een bot of collega het bestand intussen heeft gewijzigd.</p>`, {
    onOk: async (dlg) => {
      await api(url, { method: 'PUT', body: { text: dlg.querySelector('[name=source]').value, base_version: version } });
      saved = true; toast('Opgeslagen');
      if (S.project?.id === pid && S.view === 'results') resultsRefreshSoon();
      else if (S.project?.id === pid && S.view === 'files') await showFiles();
    },
  });
  const dirty = () => !saved && d.querySelector('[name=source]').value !== text;
  const mayClose = () => !dirty() || confirm('Er zijn niet-opgeslagen wijzigingen. Toch sluiten?');
  d.querySelector('[data-x]').onclick = () => { if (mayClose()) d.close(); };
  d.addEventListener('cancel', (ev) => { if (!mayClose()) ev.preventDefault(); });
  const leaving = (ev) => { if (dirty()) { ev.preventDefault(); ev.returnValue = ''; } };
  window.addEventListener('beforeunload', leaving);
  d.addEventListener('close', () => window.removeEventListener('beforeunload', leaving), { once: true });
}

function renderSettings() {
  const p = S.project; const owner = p.role === 'owner';
  const col = $('#col');
  col.innerHTML = `<div class="page"><h1>${esc(p.name)}</h1>
    <form id="pform"><h2>Project</h2>
      <label class="field"><span>Naam</span><input name="name" required value="${esc(p.name)}"></label>
      <label class="field"><span>Omschrijving</span><textarea name="description" rows="2">${esc(p.description)}</textarea></label>
      <button class="btn primary">Opslaan</button></form>
    <h2>Automatische @mention <span class="beta">beta</span></h2><div id="automention"></div>
    <div id="githubmodels"></div>
    <div id="copilotlogin"></div>
    <div id="claudelogin"></div>
    <h2>Spraak <span class="beta">beta</span></h2><p class="muted">${p.voice && p.voice.enabled
      ? 'Staat aan: met 🎙 naast 📎 in een chat praat je met een bot (GPT-Live).'
      : 'Staat uit. Een TeamBots-admin zet het per project aan via Beheer → Spraak (beta).'}${S.me.is_admin ? ' <a href="?view=admin">Naar Beheer</a>' : ''}</p>
    <h2>Coding-runs</h2><div id="coding"></div>
    <h2>Projectcomputer</h2><div id="computer"></div>
    <h2>Geheimen</h2><div id="secrets"></div>
    <h2>SSH (VS Code) <span class="beta">beta</span></h2><div id="sshkeys"></div>
    <h2>Leden</h2><div id="members"></div>
    ${owner ? '<h2>Uitnodigingslinks</h2><div id="invites"></div><div class="rowbtns"><button class="btn" id="newInvite">Nieuwe link</button></div>' : ''}
  </div>`;
  $('#pform').onsubmit = guard(async (ev) => {
    ev.preventDefault();
    const f = ev.target;
    await api(`/api/projects/${p.id}`, { method: 'PATCH', body: { name: f.name.value, description: f.description.value } });
    await loadProjects(); await refreshProject(); toast('Opgeslagen');
  });
  renderAutoMention(owner);
  renderGithubModels(owner);
  renderCopilotLogin();
  renderClaudeLogin();
  renderCoding(owner);
  guard(renderComputer)();
  guard(renderSecrets)();
  guard(renderSshKeys)(owner);
  guard(renderMembers)(owner);
  if (owner) { guard(renderInvites)(); $('#newInvite').onclick = guard(async () => { await api(`/api/projects/${p.id}/invites`, { method: 'POST' }); await renderInvites(); }); }
}

// Skills of the project (app/api/skills.py): /workspace/knowledge/skills/<name>/SKILL.md, one git commit per change.
// Every member may create, change and delete them; which bots have a skill is chosen here or in the bot's dialog.
async function renderSkills() {
  const p = S.project;
  const list = await api(`/api/projects/${p.id}/skills`);
  const box = $('#skills'); if (!box || S.project !== p) return;
  box.replaceChildren(h(`<small class="muted secnote">Stappenplannen voor taken die terugkomen, centraal voor het hele project in /workspace/knowledge/skills (git: elke wijziging is te zien en terug te draaien). Een bot gebruikt alleen de skills die hij heeft, en kan zelf skills maken en bijwerken. Met @skill:naam in een bericht geef je een skill direct mee.</small>`));
  if (!list.length) box.append(h('<div class="none">Nog geen skills.</div>'));
  for (const sk of list) {
    const who = sk.bots.length ? sk.bots.map((b) => '@' + esc(b.handle)).join(', ') : 'geen bot';
    const row = h(`<div class="li"><div class="tx"><code>${esc(sk.name)}</code>${sk.valid ? '' : ' <span class="beta">frontmatter onvolledig</span>'} <small>${esc(sk.description || '')}<br>${who}</small></div>
      <div class="li-act"><button class="btn sm" data-e>Bewerken</button><button class="btn sm" data-h>Historie</button><button class="btn sm" data-m title="Meer">⋯</button></div></div>`);
    row.querySelector('[data-e]').onclick = guard(() => skillDialog(sk.name));
    row.querySelector('[data-h]').onclick = guard(() => skillHistory(sk.name));
    row.querySelector('[data-m]').onclick = (ev) => { ev.stopPropagation(); popMenu(ev.currentTarget, [
      ['Hernoemen', guard(() => renameSkillDialog(sk))],
      ['Verwijderen', guard(async () => {
        if (!confirm(`Skill ${sk.name} verwijderen? Hij verdwijnt bij alle bots; de historie blijft in git.`)) return;
        await api(`/api/projects/${p.id}/skills/${encodeURIComponent(sk.name)}?base_version=${sk.version}`, { method: 'DELETE' });
        toast('Verwijderd'); await renderSkills();
      })]]); };
    box.append(row);
  }
  const add = h('<div class="rowbtns"><button class="btn" type="button">Nieuwe skill</button></div>');
  add.firstElementChild.onclick = guard(() => skillDialog(null));
  box.append(add);
}

async function skillDialog(name) {
  const p = S.project;
  const sk = name ? await api(`/api/projects/${p.id}/skills/${encodeURIComponent(name)}`) : null;
  const has = new Set((sk ? sk.bots : []).map((b) => b.id));
  const bots = S.bots || [];
  const d = dialog(sk ? `Skill ${sk.name}` : 'Nieuwe skill', `
    ${sk ? '' : '<label class="field"><span>Naam</span><input name="name" required pattern="[a-z0-9][a-z0-9\\-]{0,62}" placeholder="deploy-teambots" autocapitalize="off" spellcheck="false"><small>Kleine letters, cijfers en -. Wordt skills/&lt;naam&gt;/SKILL.md.</small></label>'}
    <label class="field"><span>Beschrijving</span><input name="description" required maxlength="300" value="${esc(sk ? sk.description : '')}"><small>Eén regel: wat de skill doet en wanneer een bot hem gebruikt. Dit ziet de bot altijd.</small></label>
    <label class="field"><span>Stappen</span><textarea name="body" rows="14" class="mono">${esc(sk ? sk.body : '')}</textarea><small>Markdown. De bot laadt dit pas als hij de skill nodig heeft.</small></label>
    <div class="field"><span>Bots met deze skill</span>${bots.length ? bots.map((b) => `<label class="check"><input type="checkbox" value="${b.id}" ${has.has(b.id) ? 'checked' : ''}><span>${esc(b.name)} <small>@${esc(b.handle)}</small></span></label>`).join('') : '<div class="none">Dit project heeft nog geen bots.</div>'}</div>`, {
    ok: sk ? 'Opslaan' : 'Aanmaken',
    onOk: async (dl) => {
      const description = dl.querySelector('[name=description]').value; const body = dl.querySelector('[name=body]').value;
      const picked = new Set([...dl.querySelectorAll('.field input[type=checkbox]:checked')].map((i) => Number(i.value)));
      let skillName = name;
      if (!sk) {
        skillName = dl.querySelector('[name=name]').value.trim();
        await api(`/api/projects/${p.id}/skills`, { method: 'POST', body: { name: skillName, description, body, bots: [...picked] } });
      } else {
        await saveSkill(sk, description, body);
        for (const b of bots) {
          if (picked.has(b.id) === has.has(b.id)) continue;
          const cur = (await api(`/api/bots/${b.id}/skills`)).skills.filter((n) => n !== skillName);
          await api(`/api/bots/${b.id}/skills`, { method: 'PUT', body: { skills: picked.has(b.id) ? [...cur, skillName] : cur } });
        }
      }
      toast('Opgeslagen'); await renderSkills();
    },
  });
  d.classList.add('skilldlg');
}

// Saving checks the version the editor started from; changed in the meantime: show who and what, and let the person
// choose to overwrite it anyway.
async function saveSkill(sk, description, body, force = false) {
  const p = S.project;
  try {
    await api(`/api/projects/${p.id}/skills/${encodeURIComponent(sk.name)}`, { method: 'PUT', body: { description, body, base_version: sk.version, force } });
  } catch (e) {
    if (e.status !== 409 || !e.detail || typeof e.detail !== 'object') throw e;
    const c = e.detail;
    await new Promise((resolve, reject) => {
      const cd = dialog('Skill is intussen gewijzigd', `<p>Gewijzigd door <b>${esc(c.author || 'iemand anders')}</b>${c.date ? ` (${esc(new Date(c.date).toLocaleString('nl-NL'))})` : ''}. Opslaan overschrijft die wijziging.</p>
        <pre class="skilldiff">${esc(c.diff || '')}</pre>`, { ok: 'Toch opslaan', danger: true, onOk: async () => { await saveSkill(sk, description, body, true); resolve(); } });
      cd.addEventListener('close', () => reject(new Error('Niet opgeslagen: de skill is intussen gewijzigd')));
    });
  }
}

function renameSkillDialog(sk) {
  const p = S.project;
  dialog(`Skill ${sk.name} hernoemen`, `<label class="field"><span>Nieuwe naam</span><input name="new_name" required pattern="[a-z0-9][a-z0-9\\-]{0,62}" value="${esc(sk.name)}" autocapitalize="off" spellcheck="false"><small>Bots met deze skill houden hem.</small></label>`, {
    onOk: async (dl) => {
      await api(`/api/projects/${p.id}/skills/${encodeURIComponent(sk.name)}/rename`, { method: 'POST', body: { new_name: dl.querySelector('[name=new_name]').value.trim(), base_version: sk.version } });
      toast('Hernoemd'); await renderSkills();
    },
  });
}

async function skillHistory(name) {
  const p = S.project;
  const commits = await api(`/api/projects/${p.id}/skills/${encodeURIComponent(name)}/history`);
  const d = dialog(`Historie van ${name}`, `<div class="skillhist">${commits.length ? commits.map((c) => `<div class="li"><div class="tx">${esc(c.message)}<small>${esc(c.author)} · ${esc(new Date(c.date).toLocaleString('nl-NL'))} · <code>${esc(c.sha)}</code></small></div>
    <div class="li-act"><button type="button" class="btn sm" data-sha="${esc(c.sha)}">Wijziging</button></div></div>`).join('') : '<div class="none">Nog geen historie.</div>'}</div><pre class="skilldiff" hidden></pre>
    <small class="muted">Terugdraaien: vraag een bot om <code>git -C /workspace/knowledge revert &lt;commit&gt;</code>, of bewerk de skill.</small>`);
  const pre = d.querySelector('.skilldiff');
  d.querySelectorAll('[data-sha]').forEach((b) => { b.onclick = guard(async () => {
    const c = await api(`/api/projects/${p.id}/skills/${encodeURIComponent(name)}/history/${b.dataset.sha}`);
    pre.textContent = c.diff || '(geen wijziging in dit bestand)'; pre.hidden = false;
  }); });
}

// ---------------------------------------------------------------- Context (sidebar, under Project)
// What a bot gets: instructions, skills, connectors and knowledge. Settings keeps only the management.
const CTX_TABS = { instructies: ['≡', 'Instructies'], skills: ['✦', 'Skills'], connectors: ['⇄', 'Connectors'], kennis: ['❖', 'Kennis'] };

function renderContext() {
  const p = S.project; const owner = p.role === 'owner';
  if (!CTX_TABS[S.ctx]) S.ctx = 'instructies';
  const col = $('#col');
  const intro = {
    instructies: 'Wat alle bots van dit project altijd meekrijgen, en wat elke bot daarbovenop krijgt.',
    skills: 'Stappenplannen voor taken die terugkomen. Een bot gebruikt alleen de skills die hij heeft.',
    connectors: 'Waarmee bots buiten TeamBots werken: de repo van dit project en MCP-servers.',
    kennis: 'Geheugen en profielen in /workspace/knowledge. Bots lezen en schrijven dit zelf ook.',
  }[S.ctx];
  const body = {
    instructies: '<form id="ctxInstr"></form><h2>Instructies per bot</h2><div id="ctxBots"></div>',
    skills: '<div id="skills"></div>',
    connectors: '<h2>Repo-koppeling</h2><div id="scm"></div><h2>MCP-servers</h2><div id="mcpservers"></div>',
    kennis: '<div id="knowledge"></div>',
  }[S.ctx];
  col.innerHTML = `<div class="page"><h1>${esc(CTX_TABS[S.ctx][1])}</h1><p class="muted">${esc(intro)}</p>${body}</div>`;
  if (S.ctx === 'instructies') renderInstructions();
  else if (S.ctx === 'skills') guard(renderSkills)();
  else if (S.ctx === 'connectors') { renderScm(owner); guard(renderMcpServers)(owner); }
  else guard(renderKnowledge)();
}

function renderInstructions() {
  const p = S.project;
  const f = $('#ctxInstr');
  f.innerHTML = `<h2>AGENTS.md van het project</h2>
    <label class="field"><textarea name="agents_md" rows="12" class="mono">${esc(p.agents_md)}</textarea>
      <small>Gedeelde instructies voor alle bots in dit project. Elk lid kan dit aanpassen.</small></label>
    <button class="btn primary">Opslaan</button>`;
  f.onsubmit = guard(async (ev) => {
    ev.preventDefault();
    await api(`/api/projects/${p.id}`, { method: 'PATCH', body: { agents_md: f.agents_md.value } });
    await loadProjects(); await refreshProject(); toast('Opgeslagen');
  });
  const box = $('#ctxBots');
  const bots = S.bots.filter((b) => !b.deleted_at);
  if (!bots.length) { box.append(h('<div class="none">Dit project heeft nog geen bots.</div>')); return; }
  for (const b of bots) {
    const text = (b.instructions || '').trim();
    const row = h(`<div class="li"><div class="tx">${esc(b.name)} <span class="muted">@${esc(b.handle)}</span>
      <small>${text ? esc(text.length > 140 ? text.slice(0, 140) + '…' : text) : 'Geen eigen instructies'}</small></div>
      <div class="li-act"><button class="btn sm" type="button">Bewerken</button></div></div>`);
    row.querySelector('button').onclick = () => botDialog(b);
    box.append(row);
  }
}

// memory/ and users/ of /workspace/knowledge (app/api/knowledge.py); every change is a git commit there.
const KNOWLEDGE_AREAS = { memory: 'Geheugen', users: 'Profielen' };

async function renderKnowledge() {
  const p = S.project;
  const files = await api(`/api/projects/${p.id}/knowledge`);
  const box = $('#knowledge'); if (!box || S.project !== p) return;
  box.replaceChildren();
  for (const [area, label] of Object.entries(KNOWLEDGE_AREAS)) {
    box.append(h(`<h2>${label}</h2>`));
    const mine = files.filter((f) => f.path.startsWith(area + '/'));
    if (!mine.length) box.append(h('<div class="none">Nog niets.</div>'));
    for (const f of mine) {
      const row = h(`<div class="li"><div class="tx"><code>${esc(f.path.slice(area.length + 1))}</code>
        <small>${f.size} tekens · gewijzigd ${esc(new Date(f.mtime * 1000).toLocaleString('nl-NL'))}</small></div>
        <div class="li-act"><button class="btn sm" type="button">Openen</button></div></div>`);
      row.querySelector('button').onclick = guard(() => knowledgeDialog(f.path));
      box.append(row);
    }
  }
  const add = h('<div class="rowbtns"><button class="btn" type="button">Nieuw bestand</button></div>');
  add.firstElementChild.onclick = () => knowledgeDialog(null);
  box.append(add);
}

async function knowledgeDialog(path) {
  const p = S.project;
  const url = `/api/projects/${p.id}/knowledge/file?path=`;
  const cur = path ? await api(url + encodeURIComponent(path)) : null;
  const d = dialog(path ? path : 'Nieuw bestand', `
    ${path ? '' : `<label class="field"><span>Map</span><select name="area">${Object.entries(KNOWLEDGE_AREAS).map(([k, v]) => `<option value="${k}">${v} (${k}/)</option>`).join('')}</select></label>
    <label class="field"><span>Naam</span><input name="name" required pattern="[A-Za-z0-9][A-Za-z0-9._\\-]*\\.(md|txt)" placeholder="notities.md" autocapitalize="off" spellcheck="false"><small>Eindigt op .md of .txt.</small></label>`}
    <label class="field"><span>Tekst</span><textarea name="text" rows="16" class="mono">${esc(cur ? cur.text : '')}</textarea></label>
    ${path ? '<div class="rowbtns"><button type="button" class="btn danger" data-del>Verwijderen</button></div>' : ''}`, {
    onOk: async (dl) => {
      const target = path || `${dl.querySelector('[name=area]').value}/${dl.querySelector('[name=name]').value.trim()}`;
      await api(url + encodeURIComponent(target), { method: 'PUT', body: { text: dl.querySelector('[name=text]').value, base_mtime: cur ? cur.mtime : null } });
      toast('Opgeslagen'); await renderKnowledge();
    } });
  const del = d.querySelector('[data-del]');
  if (del) del.onclick = guard(async () => {
    if (!confirm(`${path} verwijderen? De historie blijft in git.`)) return;
    await api(url + encodeURIComponent(path), { method: 'DELETE' });
    d.close(); toast('Verwijderd'); await renderKnowledge();
  });
}

// ---------------------------------------------------------------- Gepland (all planned tasks of the project)
async function renderPlanned() {
  const p = S.project;
  const rows = await api(`/api/projects/${p.id}/schedules`);
  const col = $('#col'); if (S.view !== 'planned' || S.project !== p) return;
  col.innerHTML = `<div class="page"><h1>Gepland</h1>
    <p class="muted">Alle geplande opdrachten van dit project. Een nieuwe plan je in een chat, via ⋯ › Instellingen › Gepland.</p><div id="plannedList"></div></div>`;
  const box = $('#plannedList');
  if (!rows.length) { box.append(h('<div class="none">Nog niets gepland.</div>')); return; }
  for (const s of rows) {
    const chat = chatById(s.chat_id);
    const el = h(`<div class="sched ${s.enabled ? '' : 'off'}">
      <div><b>@${esc(s.bot ? s.bot.handle : '?')}</b> · ${esc(s.cron ? s.description : `eenmalig ${s.run_at}`)}${s.enabled ? '' : ' · <i>uit</i>'}
        · ${chat ? `<a href="#" data-chat>#${esc(chat.name)}</a>` : '<span class="muted">chat weg</span>'}</div>
      <div class="muted small">${esc(s.content.length > 160 ? s.content.slice(0, 160) + '…' : s.content)}</div>
      <div class="muted small">door ${esc(s.creator)}${s.enabled && s.upcoming.length ? ` · volgende: ${esc(s.upcoming.join(', '))}` : ''}${s.last_run_at ? ` · laatst: ${timeOf(s.last_run_at)} (${esc(s.last_status || '?')})` : ''}${s.note ? ` · ${esc(s.note)}` : ''}</div>
      <div class="sched-act">
        ${s.can_edit || (s.can_manage && s.enabled) ? `<button type="button" class="btn" data-a="toggle">${s.enabled ? 'Uitzetten' : 'Aanzetten'}</button>` : ''}
        ${s.can_edit ? '<button type="button" class="btn" data-a="run">Nu draaien</button>' : ''}
        ${s.can_manage ? '<button type="button" class="btn danger" data-a="del">Verwijderen</button>' : ''}
      </div></div>`);
    const link = el.querySelector('[data-chat]');
    if (link) link.onclick = guard(async (ev) => { ev.preventDefault(); navStart(); await openChat(s.chat_id); });
    el.querySelectorAll('[data-a]').forEach((b) => { b.onclick = guard(async () => {
      if (b.dataset.a === 'toggle') await api(`/api/schedules/${s.id}`, { method: 'PATCH', body: { enabled: !s.enabled } });
      if (b.dataset.a === 'run') { await api(`/api/schedules/${s.id}/run`, { method: 'POST' }); toast('Gestart'); }
      if (b.dataset.a === 'del') { if (!confirm('Deze geplande opdracht verwijderen?')) return; await api(`/api/schedules/${s.id}`, { method: 'DELETE' }); }
      await renderPlanned();
    }); });
    box.append(el);
  }
}

// A message without @ gets one when the router model is sure enough; owner only, as each message costs a model call.
function renderAutoMention(owner) {
  const p = S.project; const box = $('#automention'); const a = p.auto_mention;
  if (!box || !a) return;
  const why = 'Beta, standaard uit. Een bericht zonder @ gaat dan naar de persoon of bot voor wie het volgens het gesprek bedoeld is, als het model zeker genoeg is. Zo\'n mention is gestippeld.';
  if (!a.available) { box.innerHTML = `<div class="li"><div class="tx">Niet beschikbaar<small>Op deze server is geen routermodel ingesteld (TB_ROUTER_MODEL).</small></div></div>`; return; }
  box.innerHTML = `<label class="check ${owner ? '' : 'off'}"><input type="checkbox" name="auto_mention" ${a.enabled ? 'checked' : ''} ${owner ? '' : 'disabled'}><span>Ontvanger automatisch kiezen
    <small>${why}${owner ? '' : ' Alleen een eigenaar kan dit aanpassen.'}</small></span></label>`;
  if (!owner) return;
  const cb = box.querySelector('input');
  cb.onchange = guard(async () => {
    await api(`/api/projects/${p.id}`, { method: 'PATCH', body: { auto_mention: cb.checked } });
    await refreshProject(); toast(cb.checked ? 'Automatische mention staat aan' : 'Automatische mention staat uit');
  });
}

// GitHub models (besluit 030) are paid by the person who addresses the bot, or by the organisation set here; owner only.
// Copilot CLI login for personal bots (besluit 034), per GitHub host, for yourself only: TeamBots starts the CLI's
// device login in your own computer and shows the code; you enter it on the host. While waiting, it looks again.
let copilotPoll = null;
function renderCopilotLogin() {
  const pid = S.project.id; const box = $('#copilotlogin');
  if (!box) return;
  clearTimeout(copilotPoll);
  guard(async () => {
    const hosts = await api(`/api/projects/${pid}/copilot`);
    const models = hosts.length ? await api(`/api/projects/${pid}/copilot/models`) : [];
    if (!hosts.length || !$('#copilotlogin') || S.project.id !== pid) { box.innerHTML = ''; return; }
    box.innerHTML = '<h2>Copilot (persoonlijke bots)</h2>';
    let waiting = false;
    for (const x of hosts) {
      let text; let btns;
      if (x.state === 'linked') {
        text = 'Ingelogd: je persoonlijke bots met een copilot:-model draaien op je eigen Copilot-licentie, in je eigen computer.';
        btns = '<button class="btn sm" data-out>Uitloggen</button>';
      } else if (x.state === 'waiting') {
        waiting = true;
        text = `Ga naar <a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.url)}</a> en voer deze code in: <b class="mono">${esc(x.code)}</b>. Daarna staat hier "Ingelogd".`;
        btns = '';
      } else if (x.state === 'starting') {
        waiting = true; text = 'Inloggen wordt gestart…'; btns = '';
      } else {
        text = (x.state === 'failed' ? 'Inloggen is niet gelukt; probeer het opnieuw. ' : 'Niet ingelogd. ')
          + 'Je logt in met een code op de site van GitHub; TeamBots krijgt je wachtwoord niet te zien.';
        btns = '<button class="btn sm primary" data-in>Inloggen met code</button>';
      }
      const defaults = models.filter((m) => m.group === 'default'
        && (m.model.includes('/') ? m.model.split('/')[0] : 'github.com') === x.host);
      if (defaults.length) text += `<br><b>Standaard, nog niet ingelogd</b>: ${defaults.map((m) => esc(m.model)).join(', ')}. Dit is een vaste voorbeeldlijst, geen bevestiging dat deze modellen voor jou werken. Log in om de modellen van je abonnement op te halen.`;
      const row = h(`<div class="li"><div class="tx">${esc(x.host)}<small>${text}</small></div><div class="li-act">${btns}</div></div>`);
      const inBtn = row.querySelector('[data-in]');
      if (inBtn) inBtn.onclick = guard(async () => {
        inBtn.disabled = true;
        await api(`/api/projects/${pid}/copilot/${encodeURIComponent(x.host)}/login`, { method: 'POST' });
        renderCopilotLogin();
      });
      const outBtn = row.querySelector('[data-out]');
      if (outBtn) outBtn.onclick = guard(async () => {
        await api(`/api/projects/${pid}/copilot/${encodeURIComponent(x.host)}/login`, { method: 'DELETE' });
        renderCopilotLogin();
      });
      box.append(row);
    }
    if (waiting) copilotPoll = setTimeout(() => { if ($('#copilotlogin')) renderCopilotLogin(); }, 3000);
  })();
}

// Claude Code on your own Claude subscription for personal bots (besluit 038), for yourself only: TeamBots starts
// `claude setup-token` in your own computer; you sign in at claude.ai in your browser and paste the code shown there.
let claudePoll = null;
function renderClaudeLogin() {
  const pid = S.project.id; const box = $('#claudelogin');
  if (!box) return;
  clearTimeout(claudePoll);
  guard(async () => {
    const x = await api(`/api/projects/${pid}/claude`);
    if (x.state === 'off' || !$('#claudelogin') || S.project.id !== pid) { box.innerHTML = ''; return; }
    box.innerHTML = '<h2>Claude (persoonlijke bots)</h2>';
    let text; let btns = ''; let poll = false;
    if (x.state === 'linked') {
      text = 'Token opgeslagen: je persoonlijke bots met een claude:-model draaien op je eigen Claude-abonnement, in je eigen computer. De CLI controleert de geldigheid bij de eerstvolgende beurt.';
      btns = '<button class="btn sm" data-out>Uitloggen</button>';
    } else if (x.state === 'waiting') {
      text = `1. Open <a href="${esc(x.url)}" target="_blank" rel="noopener">claude.ai</a> en log in met je eigen account.<br>2. Kopieer de code die claude.ai daarna toont en plak hem hier:
        <form data-code class="row" style="margin-top:.4em"><input name="code" required autocomplete="off" placeholder="code van claude.ai" style="flex:1"><button class="btn sm primary">Versturen</button></form>`;
      btns = '<button class="btn sm" data-out>Annuleren</button>';
    } else if (x.state === 'checking') {
      poll = true; text = 'Code wordt gecontroleerd…';
    } else if (x.state === 'starting') {
      poll = true; text = 'Inloggen wordt gestart…';
    } else {
      text = (x.state === 'failed' ? `Inloggen is niet gelukt; probeer het opnieuw.${x.detail ? ` <span class="mono">${esc(x.detail.slice(-160))}</span>` : ''} ` : 'Niet ingelogd. ')
        + 'Je logt in via de browser op claude.ai (Pro of Max nodig); TeamBots krijgt je wachtwoord niet te zien.';
      btns = '<button class="btn sm primary" data-in>Inloggen via browser</button>';
    }
    const row = h(`<div class="li"><div class="tx">claude.ai<small>${text}</small></div><div class="li-act">${btns}</div></div>`);
    const inBtn = row.querySelector('[data-in]');
    if (inBtn) inBtn.onclick = guard(async () => {
      inBtn.disabled = true;
      await api(`/api/projects/${pid}/claude/login`, { method: 'POST' });
      renderClaudeLogin();
    });
    const outBtn = row.querySelector('[data-out]');
    if (outBtn) outBtn.onclick = guard(async () => {
      await api(`/api/projects/${pid}/claude/login`, { method: 'DELETE' });
      renderClaudeLogin();
    });
    const form = row.querySelector('[data-code]');
    if (form) form.onsubmit = guard(async (e) => {
      e.preventDefault();
      form.querySelector('button').disabled = true;
      try {
        await api(`/api/projects/${pid}/claude/login/code`, { method: 'POST', body: { code: form.querySelector('[name=code]').value } });
      } finally { renderClaudeLogin(); }
    });
    box.append(row);
    if (!['starting', 'waiting', 'checking'].includes(x.state)) {
      const tokenForm = h(`<form data-claude-token>
        <label class="field"><span>Eigen Claude setup-token</span>
          <input name="token" type="password" required autocomplete="new-password" spellcheck="false" placeholder="sk-ant-oat…">
          <small>Al getest op je eigen computer? Voer daar <code>claude setup-token</code> uit en plak het token hier, nooit in de chat of bij Geheimen.
          Het blijft in jouw eigen container en geldt voor al je projecten. Gebruik alleen een abonnement en databeleid waarmee je bedrijfscode mag verwerken.</small></label>
        <div class="rowbtns"><button class="btn sm primary">${x.state === 'linked' ? 'Token vervangen' : 'Token opslaan'}</button></div>
        <p class="muted">Maak daarna een persoonlijke coding-bot met claude:opus of claude:sonnet. Azure Claude en Copilot blijven apart werken.</p>
      </form>`);
      tokenForm.onsubmit = guard(async (e) => {
        e.preventDefault();
        const input = tokenForm.querySelector('input'); const button = tokenForm.querySelector('button');
        button.disabled = true;
        try {
          await api(`/api/projects/${pid}/claude/login/token`, { method: 'PUT', body: { token: input.value } });
          input.value = '';
          toast('Claude-token opgeslagen; de CLI controleert het bij de eerstvolgende beurt');
          renderClaudeLogin();
        } finally { button.disabled = false; }
      });
      box.append(tokenForm);
    }
    if (poll) claudePoll = setTimeout(() => { if ($('#claudelogin')) renderClaudeLogin(); }, 3000);
  })();
}

function renderGithubModels(owner) {
  const p = S.project; const box = $('#githubmodels'); const g = p.github_models;
  if (!box) return;
  if (!g || !g.available) { box.innerHTML = ''; return; }
  box.innerHTML = `<h2>GitHub-modellen</h2>
    <label class="field"><span>Betalende GitHub-organisatie</span><input name="github_models_org" value="${esc(g.org)}" placeholder="leeg: ieder op eigen abonnement" ${owner ? '' : 'disabled'}>
      <small>Bots met een GitHub-model draaien op het GitHub-account van wie ze aanspreekt. Met een organisatie gaan de aanroepen via die organisatie: zij betaalt en haar beleid bepaalt de modellen.${owner ? '' : ' Alleen een eigenaar kan dit aanpassen.'}</small></label>
    ${owner ? '<div class="rowbtns"><button type="button" class="btn sm" data-save>Opslaan</button></div>' : ''}`;
  renderGithubHosts(box);
  if (!owner) return;
  box.querySelector('[data-save]').onclick = guard(async () => {
    const org = box.querySelector('[name=github_models_org]').value.trim();
    await api(`/api/projects/${p.id}`, { method: 'PATCH', body: { github_models_org: org } });
    await refreshProject(); toast(org ? `GitHub-modellen via ${org}` : 'GitHub-modellen op eigen abonnement');
  });
}

// GHE hosts (e.g. ictgroup.ghe.com) have no GitHub App: each person pastes their own fine-grained token, per host.
function renderGithubHosts(box) {
  guard(async () => {
    for (const g of await api('/api/github/hosts')) {
      const howto = `Maak op <a href="${esc(g.token_url)}" target="_blank" rel="noopener">${esc(g.host)}</a> een fine-grained token met Account permissions → <b>Models: Read-only</b>, en plak het hier. Het wordt versleuteld bewaard; verloopt het, dan vraagt een bot om een nieuw.`;
      const row = h(`<div class="li"><div class="tx">Jouw account op ${esc(g.host)}<small>${g.linked ? `Gekoppeld als <b>@${esc(g.account)}</b>. ` : 'Niet gekoppeld. '}${howto}</small>
        <input type="password" name="ghe_token" autocomplete="off" placeholder="github_pat_…"></div>
        <div class="li-act"><button class="btn sm primary" data-save>${g.linked ? 'Vervangen' : 'Koppelen'}</button>${g.linked ? '<button class="btn sm" data-off>Ontkoppel</button>' : ''}</div></div>`);
      row.querySelector('[data-save]').onclick = guard(async () => {
        const input = row.querySelector('input'); const token = input.value.trim();
        if (!token) throw new Error('Plak eerst een token');
        const r = await api(`/api/github/hosts/${encodeURIComponent(g.host)}/token`, { method: 'PUT', body: { token } });
        input.value = '';
        toast(r.models ? `Gekoppeld als @${r.account}` : `Gekoppeld als @${r.account}, maar GitHub Models werkt nog niet op ${g.host} (HTTP ${r.models_status})`, !r.models);
        renderGithubModels(S.project.role === 'owner');
      });
      const off = row.querySelector('[data-off]');
      if (off) off.onclick = guard(async () => {
        await api(`/api/github/hosts/${encodeURIComponent(g.host)}/token`, { method: 'DELETE' });
        renderGithubModels(S.project.role === 'owner');
      });
      box.append(row);
    }
  })();
}

// How many coding bots may run at the same time; owner only. Empty follows the advice for the computer's size.
function renderCoding(owner) {
  const p = S.project; const box = $('#coding'); const c = p.coding;
  if (!box || !c) return;
  const advice = `Advies: ${c.advised} (${c.memory_gb} GB, ${c.cpus} CPU's)`;
  const warn = (n) => n > c.advised
    ? `<small class="warnnote">Meer dan het advies: kans op vastlopen door geheugentekort. Vraag een admin om meer geheugen.</small>` : '';
  if (!owner) {
    box.innerHTML = `<div class="li"><div class="tx">${c.limit} tegelijk${c.max_parallel ? '' : ' (advies)'}<small>${advice}. Alleen een eigenaar kan dit aanpassen.</small></div></div>${warn(c.limit)}`;
    return;
  }
  box.innerHTML = `<form id="cform"><label class="field"><span>Coding-runs tegelijk</span>
      <input name="max" type="number" min="1" max="6" placeholder="${c.advised}" value="${c.max_parallel ?? ''}">
      <small>${advice}. Leeg volgt het advies. Beurten daarboven wachten op een vrije plek.</small><span id="cwarn">${warn(c.limit)}</span></label>
    <div class="rowbtns"><button class="btn primary">Opslaan</button><button type="button" class="btn" id="cadvice">Advies volgen</button></div></form>`;
  const f = $('#cform');
  f.max.oninput = () => { $('#cwarn').innerHTML = warn(Number(f.max.value) || c.advised); };
  const save = async (value) => {
    await api(`/api/projects/${p.id}`, { method: 'PATCH', body: { max_parallel_coding: value } });
    await refreshProject(); toast('Opgeslagen');
  };
  f.onsubmit = guard(async (ev) => { ev.preventDefault(); await save(f.max.value === '' ? null : Number(f.max.value)); });
  $('#cadvice').onclick = guard(() => save(null));
}

// Restart the project computer (app/api/screen.py): it then runs on the newest image. Files stay; running bots stop.
// Without a restart an outdated computer moves over by itself once no bot works in the project (app/idle.py).
async function renderComputer() {
  const p = S.project; const box = $('#computer');
  if (!box) return;
  const c = await api(`/api/projects/${p.id}/computer`);
  if (S.project !== p) return;
  const note = c.outdated
    ? `Er staat een nieuwere versie klaar. De computer gaat vanzelf over zodra er geen bot bezig is${c.busy ? ' (nu is er een bot bezig)' : ''}, of herstart hem nu.`
    : 'Draait op de nieuwste versie.';
  box.innerHTML = `<div class="li"><div class="tx">${c.outdated ? 'Nieuwere versie beschikbaar' : 'Actueel'}<small>${note} Bestanden blijven staan; lopend werk van bots stopt.</small></div>
    <div class="li-act"><button class="btn sm ${c.outdated ? 'primary' : ''}" id="restartComputer">Herstarten</button></div></div>`;
  $('#restartComputer').onclick = guard(async () => {
    if (!confirm(c.busy ? 'Er is een bot bezig; die stopt. Projectcomputer herstarten?' : 'Projectcomputer herstarten?')) return;
    const b = $('#restartComputer'); b.disabled = true; b.textContent = 'Herstarten…';
    try { await api(`/api/projects/${p.id}/computer/restart`, { method: 'POST' }); toast('Projectcomputer herstart'); }
    finally { await renderComputer(); }
  });
}

// Secrets for the bots (app/api/project_secrets.py), written to /workspace/.secrets/<name>.env on the project computer.
// Every member sees names and keys and adds, changes and deletes them inline. A value never comes back from the server:
// an empty value field keeps the value a key has now.
async function renderSecrets() {
  const p = S.project;
  const list = await api(`/api/projects/${p.id}/secrets`);
  const box = $('#secrets'); if (!box || S.project !== p) return;
  box.replaceChildren(h(`<small class="muted secnote">Voor API-sleutels en wachtwoorden die bots nodig hebben, zonder ze in de chat te zetten. Bots lezen ze uit het bestand; een waarde die in hun uitvoer opduikt wordt gemaskeerd. Waarden zijn na opslaan niet meer te zien.</small>`));
  if (!list.length) box.append(h('<div class="none">Nog geen geheimen.</div>'));
  for (const sec of list) {
    const row = h(`<div class="li"><div class="tx"><code>${esc(sec.name)}</code> <small>${sec.keys.map(esc).join(', ')} · ${esc(sec.path)}<br>gezet door ${esc(sec.updated_by || '?')}, ${esc(new Date(sec.updated_at).toLocaleString('nl-NL'))}</small></div>
      <div class="li-act"><button class="btn sm" data-e>Wijzigen</button><button class="btn sm danger" data-d>Verwijderen</button></div></div>`);
    row.querySelector('[data-e]').onclick = () => secretEditor(row, sec);
    row.querySelector('[data-d]').onclick = guard(async () => {
      if (!confirm(`Geheim ${sec.name} verwijderen? Bots die het gebruiken werken dan niet meer.`)) return;
      await api(`/api/projects/${p.id}/secrets/${encodeURIComponent(sec.name)}`, { method: 'DELETE' });
      toast('Verwijderd'); await renderSecrets();
    });
    box.append(row);
  }
  const add = h('<div class="rowbtns"><button class="btn" type="button">Nieuw geheim</button></div>');
  add.firstElementChild.onclick = () => secretEditor(add, null);
  box.append(add);
}

// The inline editor replaces the row (or the "Nieuw geheim" button) it was opened from; Annuleren puts it back.
function secretEditor(anchor, sec) {
  const p = S.project;
  const open = $('#secrets form'); if (open) open.querySelector('[data-cancel]').click();
  const f = h(`<form class="secedit" autocomplete="off">
    ${sec ? `<div class="sechead"><code>${esc(sec.name)}</code> <small class="muted">${esc(sec.path)}</small></div>`
      : '<label class="field"><span>Naam</span><input name="name" required pattern="[a-z0-9][a-z0-9_\\-]{0,39}" placeholder="gmail" autocapitalize="off" spellcheck="false"><small>Wordt /workspace/.secrets/&lt;naam&gt;.env. Kleine letters, cijfers, - en _.</small></label>'}
    <div class="seckeys"></div>
    <div class="rowbtns"><button type="button" class="btn sm" data-add>+ Sleutel</button></div>
    <div class="rowbtns"><button class="btn primary">Opslaan</button><button type="button" class="btn" data-cancel>Annuleren</button></div></form>`);
  const keys = f.querySelector('.seckeys');
  const line = (key = '', existing = false) => {
    const r = h(`<div class="secrow"><input class="mono" data-k placeholder="SLEUTEL" value="${esc(key)}" autocapitalize="off" spellcheck="false" required>
      <input type="password" data-v placeholder="${existing ? 'ongewijzigd' : 'waarde'}" autocomplete="new-password" ${existing ? '' : 'required'}>
      <button type="button" class="btn sm" data-x title="Sleutel weghalen">×</button></div>`);
    r.dataset.existing = existing ? key : '';
    r.querySelector('[data-x]').onclick = () => r.remove();
    keys.append(r);
    return r;
  };
  if (sec) sec.keys.forEach((k) => line(k, true)); else line();
  f.querySelector('[data-add]').onclick = () => line().querySelector('[data-k]').focus();
  f.querySelector('[data-cancel]').onclick = () => f.replaceWith(anchor);
  f.onsubmit = guard(async (ev) => {
    ev.preventDefault();
    const name = sec ? sec.name : f.name.value.trim();
    const entries = [...keys.querySelectorAll('.secrow')].map((r) => {
      const key = r.querySelector('[data-k]').value.trim(); const value = r.querySelector('[data-v]').value;
      // Unchanged and still under the same key: keep the stored value.
      return { key, value: value === '' && r.dataset.existing === key ? null : value };
    });
    await api(`/api/projects/${p.id}/secrets/${encodeURIComponent(name)}`, { method: 'PUT', body: { entries } });
    toast(`Opgeslagen in /workspace/.secrets/${name}.env`); await renderSecrets();
  });
  anchor.replaceWith(f);
  (f.name || f.querySelector('[data-v]'))?.focus();
}

// External MCP servers the bots use (app/api/mcp_servers.py, besluit 027). They run in the project computer.
// Every member sees them and their tools; owners add, change and delete them and choose per tool on/off and
// read (no approval) or write (asks approval). "Alleen eigenaar": the tools are only there when its owner addresses the bot.
async function renderMcpServers(owner) {
  const p = S.project;
  const list = await api(`/api/projects/${p.id}/mcp-servers`);
  const box = $('#mcpservers'); if (!box || S.project !== p) return;
  box.replaceChildren(h(`<small class="muted secnote">Externe MCP-servers waarvan chatbots en coding-bots de tools gebruiken. Ze draaien op de projectcomputer; inloggegevens komen uit een geheim. Een tool op <b>lezen</b> mag zonder goedkeuring, <b>schrijven</b> vraagt eerst goedkeuring.${owner ? '' : ' Alleen een eigenaar kan servers toevoegen of wijzigen.'}</small>`));
  if (!list.length) box.append(h('<div class="none">Nog geen MCP-servers.</div>'));
  for (const srv of list) {
    const where = srv.transport === 'stdio' ? srv.command : srv.url;
    const row = h(`<div class="mcpsrv"><div class="li"><div class="tx"><code>${esc(srv.name)}</code>${srv.enabled ? '' : ' <small>(uit)</small>'}
        <small><span class="mono">${esc(where)}</span>${srv.secret ? ` · geheim <code>${esc(srv.secret)}</code>` : ''}<br>
        van ${esc(srv.owner || '?')}${srv.owner_only ? ' · alleen als die de bot aanspreekt' : ' · voor iedereen in het project'} · ${srv.tools.length} tools</small>
        ${srv.error ? `<small class="warnnote">Fout bij ophalen van de tools: ${esc(srv.error)}</small>` : ''}</div>
      <div class="li-act"><button class="btn sm" data-t>Tools</button>${srv.can_edit ? '<button class="btn sm" data-r>Vernieuwen</button><button class="btn sm" data-e>Wijzigen</button><button class="btn sm danger" data-d>Verwijderen</button>' : ''}</div></div>
      <div class="mcptools" hidden></div></div>`);
    const toolsBox = row.querySelector('.mcptools');
    for (const t of srv.tools) {
      const tr = h(`<div class="mcptool"><label class="check ${srv.can_edit ? '' : 'off'}"><input type="checkbox" ${t.enabled ? 'checked' : ''} ${srv.can_edit ? '' : 'disabled'}><span><code>${esc(t.name)}</code><small>${esc(t.description || '')}</small></span></label>
        <select ${srv.can_edit ? '' : 'disabled'}><option value="read" ${t.access === 'read' ? 'selected' : ''}>lezen</option><option value="write" ${t.access === 'write' ? 'selected' : ''}>schrijven</option></select></div>`);
      const patch = (body) => api(`/api/projects/${p.id}/mcp-servers/${encodeURIComponent(srv.name)}/tools/${encodeURIComponent(t.name)}`, { method: 'PATCH', body });
      tr.querySelector('input').onchange = guard(async (ev) => { await patch({ enabled: ev.target.checked }); toast('Opgeslagen'); });
      tr.querySelector('select').onchange = guard(async (ev) => { await patch({ access: ev.target.value }); toast('Opgeslagen'); });
      toolsBox.append(tr);
    }
    if (!srv.tools.length) toolsBox.append(h('<div class="none">Geen tools.</div>'));
    row.querySelector('[data-t]').onclick = () => { toolsBox.hidden = !toolsBox.hidden; };
    if (srv.can_edit) {
      row.querySelector('[data-r]').onclick = guard(async (ev) => {
        ev.target.disabled = true; ev.target.textContent = 'Bezig…';
        try { await api(`/api/projects/${p.id}/mcp-servers/${encodeURIComponent(srv.name)}/refresh`, { method: 'POST' }); toast('Tools opgehaald'); }
        finally { await renderMcpServers(owner); }
      });
      row.querySelector('[data-e]').onclick = () => mcpEditor(row, srv, owner);
      row.querySelector('[data-d]').onclick = guard(async () => {
        if (!confirm(`MCP-server ${srv.name} verwijderen? Bots kunnen de tools dan niet meer gebruiken.`)) return;
        await api(`/api/projects/${p.id}/mcp-servers/${encodeURIComponent(srv.name)}`, { method: 'DELETE' });
        toast('Verwijderd'); await renderMcpServers(owner);
      });
    }
    box.append(row);
  }
  if (!owner) return;
  const add = h('<div class="rowbtns"><button class="btn" type="button">Nieuwe MCP-server</button><button class="btn" type="button" data-log>Logboek</button></div>');
  add.firstElementChild.onclick = () => mcpEditor(add, null, owner);
  add.querySelector('[data-log]').onclick = guard(async () => {
    const rows = await api(`/api/projects/${p.id}/mcp-calls`);
    const old = $('#mcplog'); if (old) { old.remove(); return; }
    box.append(h(`<div id="mcplog">${rows.length ? rows.map((c) => `<div class="li"><div class="tx"><code>${esc(c.server)}/${esc(c.tool)}</code> ${esc(c.outcome)}<small>${esc(new Date(c.at).toLocaleString('nl-NL'))} · ${esc(c.bot)} voor ${esc(c.user)} · ${c.duration_ms} ms${c.detail ? ' · ' + esc(c.detail) : ''}</small></div></div>`).join('') : '<div class="none">Nog geen aanroepen.</div>'}</div>`));
  });
  box.append(add);
}

function mcpEditor(anchor, srv, owner) {
  const p = S.project;
  const open = $('#mcpservers form'); if (open) open.querySelector('[data-cancel]').click();
  const hdrs = Object.entries(srv?.headers || {}).map(([k, v]) => `${k}: ${v}`).join('\n');
  const f = h(`<form class="secedit" autocomplete="off">
    ${srv ? `<div class="sechead"><code>${esc(srv.name)}</code></div>`
      : '<label class="field"><span>Naam</span><input name="name" required pattern="[a-z0-9][a-z0-9\\-]{0,19}" placeholder="github" autocapitalize="off" spellcheck="false"><small>Kleine letters, cijfers en -. De tools heten mcp__&lt;naam&gt;__&lt;tool&gt;.</small></label>'}
    <label class="field"><span>Type</span><select name="transport"><option value="stdio">stdio (commando op de projectcomputer)</option><option value="http">http (URL)</option></select></label>
    <label class="field" data-stdio><span>Commando</span><input name="command" class="mono" placeholder="npx -y @modelcontextprotocol/server-everything" value="${esc(srv?.command || '')}" spellcheck="false"><small>Draait op de projectcomputer, per aanroep. De sleutels van het geheim staan in zijn omgeving.</small></label>
    <label class="field" data-http><span>URL</span><input name="url" class="mono" placeholder="https://example.org/mcp" value="${esc(srv?.url || '')}" spellcheck="false"></label>
    <label class="field" data-http><span>Headers</span><textarea name="headers" rows="2" class="mono" placeholder="Authorization: Bearer \${TOKEN}">${esc(hdrs)}</textarea><small>Eén per regel. \${SLEUTEL} wordt de waarde uit het geheim.</small></label>
    <label class="field"><span>Geheim (optioneel)</span><input name="secret" class="mono" placeholder="naam bij Geheimen" value="${esc(srv?.secret || '')}" autocapitalize="off" spellcheck="false"></label>
    <label class="check"><input type="checkbox" name="owner_only" ${srv && !srv.owner_only ? '' : 'checked'}><span>Alleen voor de eigenaar<small>De tools zijn er alleen als de eigenaar (${esc(srv?.owner || 'jij')}) de bot aanspreekt. Zet dit aan voor persoonlijke koppelingen, zoals je eigen mail.</small></span></label>
    <label class="check"><input type="checkbox" name="enabled" ${srv && !srv.enabled ? '' : 'checked'}><span>Aan</span></label>
    <div class="rowbtns"><button class="btn primary">Opslaan</button><button type="button" class="btn" data-cancel>Annuleren</button></div></form>`);
  f.transport.value = srv?.transport || 'stdio';
  const kind = () => { f.querySelectorAll('[data-stdio]').forEach((e) => { e.hidden = f.transport.value !== 'stdio'; }); f.querySelectorAll('[data-http]').forEach((e) => { e.hidden = f.transport.value !== 'http'; }); };
  f.transport.onchange = kind; kind();
  f.querySelector('[data-cancel]').onclick = () => f.replaceWith(anchor);
  f.onsubmit = guard(async (ev) => {
    ev.preventDefault();
    const name = srv ? srv.name : f.name.value.trim();
    const headers = {};
    for (const line of f.headers.value.split('\n')) { const i = line.indexOf(':'); if (i > 0) headers[line.slice(0, i).trim()] = line.slice(i + 1).trim(); }
    const btn = f.querySelector('.primary'); btn.disabled = true; btn.textContent = 'Tools ophalen…';
    try {
      const r = await api(`/api/projects/${p.id}/mcp-servers/${encodeURIComponent(name)}`, { method: 'PUT', body: {
        transport: f.transport.value, command: f.command.value, url: f.url.value.trim(), headers,
        secret: f.secret.value.trim(), owner_only: f.owner_only.checked, enabled: f.enabled.checked } });
      toast(r.error ? 'Opgeslagen, maar de tools ophalen mislukte' : `Opgeslagen: ${r.tools.length} tools`);
      await renderMcpServers(owner);
    } finally { btn.disabled = false; btn.textContent = 'Opslaan'; }
  });
  anchor.replaceWith(f);
  (f.name || f.command)?.focus();
}

// SSH keys for the project computer (app/api/ssh_keys.py): people open it in VS Code Remote-SSH as user bot.
// Each member adds their own public keys; everyone sees whose keys there are; an owner can remove any.
async function renderSshKeys(owner) {
  const p = S.project;
  const d = await api(`/api/projects/${p.id}/ssh-keys`);
  const box = $('#sshkeys'); if (!box || S.project !== p) return;
  box.replaceChildren(h(`<small class="muted secnote">Met je publieke SSH-sleutel open je de projectcomputer in VS Code (Remote-SSH) als gebruiker <code>bot</code>, poort ${d.port}. Je werkt dan in dezelfde bestanden als de bots. Verbinden kan zodra de projectcomputer een eigen netwerk heeft (Tailscale); de sleutels staan dan al klaar. Agent forwarding staat uit, zodat bots je sleutels niet kunnen gebruiken.</small>`));
  if (!d.keys.length) box.append(h('<div class="none">Nog geen SSH-sleutels.</div>'));
  for (const k of d.keys) {
    const row = h(`<div class="li"><div class="tx">${esc(k.label || k.type)} <small>${esc(k.owner)} · <code>${esc(k.fingerprint)}</code><br>${esc(k.type)}, toegevoegd ${esc(new Date(k.created_at).toLocaleString('nl-NL'))}</small></div>
      ${k.mine || owner ? '<div class="li-act"><button class="btn sm danger" data-d>Verwijderen</button></div>' : ''}</div>`);
    const del = row.querySelector('[data-d]');
    if (del) del.onclick = guard(async () => {
      if (!confirm(`SSH-sleutel ${k.label || k.fingerprint} verwijderen? Open SSH-sessies op de projectcomputer worden dan gesloten.`)) return;
      await api(`/api/projects/${p.id}/ssh-keys/${k.id}`, { method: 'DELETE' });
      toast('Verwijderd'); await renderSshKeys(owner);
    });
    box.append(row);
  }
  if (d.host_key) box.append(h(`<small class="muted secnote">Hostsleutel van ${esc(d.host)}: <code class="mono">${esc(d.host_key)}</code></small>`));
  const add = h('<div class="rowbtns"><button class="btn" type="button">SSH-sleutel toevoegen</button></div>');
  add.firstElementChild.onclick = () => {
    const f = h(`<form class="secedit" autocomplete="off">
      <label class="field"><span>Publieke sleutel</span><textarea name="public_key" rows="3" class="mono" required placeholder="ssh-ed25519 AAAA… jij@laptop" spellcheck="false"></textarea>
        <small>De inhoud van bijvoorbeeld <code>~/.ssh/id_ed25519.pub</code>. Nooit je privésleutel.</small></label>
      <label class="field"><span>Naam (optioneel)</span><input name="label" maxlength="80" placeholder="laptop"></label>
      <div class="rowbtns"><button class="btn primary">Toevoegen</button><button type="button" class="btn" data-cancel>Annuleren</button></div></form>`);
    f.querySelector('[data-cancel]').onclick = () => f.replaceWith(add);
    f.onsubmit = guard(async (ev) => {
      ev.preventDefault();
      await api(`/api/projects/${p.id}/ssh-keys`, { method: 'POST', body: { public_key: f.public_key.value, label: f.label.value } });
      toast('SSH-sleutel toegevoegd'); await renderSshKeys(owner);
    });
    add.replaceWith(f); f.public_key.focus();
  };
  box.append(add);
}

function renderScm(owner) {
  const p = S.project; const box = $('#scm');
  if (p.scm) {
    const what = p.scm.provider === 'github' ? `github.com/${esc(p.scm.org)}: ${esc(p.scm.project.split(',').join(', '))}` : `${esc(p.scm.org)} / ${esc(p.scm.project)}`;
    box.innerHTML = `<div class="li"><div class="tx">${what}<small>${esc(p.scm.label || p.scm.provider)}. Bots met "Repo's gebruiken" werken hier namens wie ze aanspreekt.</small></div>
      ${owner ? '<div class="li-act"><button class="btn sm danger" id="unlink">Ontkoppelen</button></div>' : ''}</div>`;
    if (owner) $('#unlink').onclick = guard(async () => { await api(`/api/projects/${p.id}/scm`, { method: 'DELETE' }); await loadProjects(); await refreshProject(); });
    if (p.scm.provider === 'github') renderGithubAccount(box);
    checkScm(box);
    return;
  }
  if (!owner) { box.innerHTML = '<div class="none">Niet gekoppeld. Alleen een eigenaar kan dit project koppelen.</div>'; return; }
  box.innerHTML = '<div class="none">Laden ...</div>';
  guard(async () => {
    const providers = await api('/api/scm/providers');
    const gh = providers.find((x) => x.name === 'github');
    box.innerHTML = `<form id="scmform">
      ${providers.length > 1 ? `<label class="field"><span>Waar staan de repo's?</span><select name="provider">${providers.map((x) => `<option value="${esc(x.name)}">${esc(x.label)}</option>`).join('')}</select></label>` : '<input type="hidden" name="provider" value="azure-devops">'}
      <div id="scmfields"></div><button class="btn primary">Koppelen</button></form>`;
    const f = $('#scmform'); const fields = $('#scmfields');
    const devops = () => {
      fields.innerHTML = `<label class="field"><span>Organisatie</span><input name="org" value="ictnv" required></label>
        <label class="field"><span>Project</span><select name="project"><option value="">Laden ...</option></select></label>`;
      const load = async () => {
        try {
          const list = await api(`/api/scm/projects?org=${encodeURIComponent(f.org.value)}`, { allow401: true });
          f.project.innerHTML = list.map((n) => `<option>${esc(n)}</option>`).join('') || '<option value="">Geen projecten gevonden</option>';
        } catch (e) {
          if (e.status === 401) f.project.innerHTML = '<option value="">Log opnieuw in voor DevOps</option>';
          else f.project.innerHTML = `<option value="">${esc(e.message)}</option>`;
        }
      };
      f.org.onchange = load; load();
    };
    const github = () => {
      const next = `/?project=${remoteProject(p.id) ? p.id.split(':')[1] : p.id}&view=context&tab=connectors&github=1`;
      if (!gh.linked) {
        fields.innerHTML = `<div class="none">Koppel eerst je GitHub-account. De bots werken op GitHub namens wie ze aanspreekt.</div>
          <div class="rowbtns"><a class="btn" href="${esc(gh.login)}?next=${encodeURIComponent(next)}">Koppel GitHub</a></div>`;
        return;
      }
      fields.innerHTML = `<div class="none">${gh.account ? `Je bent gekoppeld als <b>@${esc(gh.account)}</b>. ` : ''}Eerst installeert een owner van het GitHub-account of de organisatie de TeamBots GitHub App, voor alle repo's of een selectie. Daarna kies je hier welke van die repo's de bots mogen gebruiken.</div>
        <label class="field"><span>GitHub-account of organisatie</span><select name="org" required><option value="">Laden ...</option></select></label>
        <div id="ghaccounts"></div>
        <div class="field"><span>Repo's</span><div id="ghrepos"><small>Kies eerst het account.</small></div>
        <small>Alleen repo's waar de TeamBots GitHub App is geïnstalleerd en waar jouw GitHub-account bij kan.${gh.install_url ? ` <a href="${esc(gh.install_url)}" target="_blank" rel="noopener">App installeren of repo's toevoegen</a>, daarna <a href="#" data-refresh>lijst verversen</a>.` : ''}</small></div>`;
      const list = $('#ghrepos');
      f.org.onchange = guard(async () => {
        if (!f.org.value) return;
        list.innerHTML = '<small>Laden ...</small>';
        try {
          const repos = await api(`/api/scm/projects?provider=github&org=${encodeURIComponent(f.org.value.trim())}`, { allow401: true });
          list.innerHTML = repos.map((n) => `<label class="check"><input type="checkbox" name="repo" value="${esc(n)}"><span>${esc(n)}</span></label>`).join('')
            || '<small>Geen repo\'s gevonden. Is de GitHub App op dit account geïnstalleerd?</small>';
        } catch (e) {
          const org = f.org.value.trim();
          if (e.status === 401) list.innerHTML = `<small>Je GitHub-koppeling is verlopen. <a href="${esc(gh.login)}?next=${encodeURIComponent(next)}">Koppel GitHub opnieuw</a></small>`;
          else if (e.status === 409) {
            list.innerHTML = `<small class="warnnote">De TeamBots GitHub App is niet geïnstalleerd op ${esc(org)}${gh.account ? `, of @${esc(gh.account)} ziet die installatie niet` : ''}. Bij een organisatie doet een owner dat; een gewoon lid kan het alleen aanvragen.</small>
              ${gh.install_url ? `<div class="rowbtns"><a class="btn sm primary" href="${esc(gh.install_url)}" target="_blank" rel="noopener">Installeer de App op ${esc(org)}</a><button type="button" class="btn sm" data-again>Opnieuw zoeken</button></div>` : ''}`;
            const again = list.querySelector('[data-again]');
            if (again) again.onclick = () => f.org.onchange();
          } else list.innerHTML = `<small>${esc(e.message)}</small>`;
        }
      });
      // The accounts where the app is installed (and this person sees it); one is picked right away.
      const note = $('#ghaccounts');
      const loadAccounts = guard(async () => {
        note.innerHTML = '';
        let accounts;
        try { accounts = await api('/api/scm/github/accounts', { allow401: true }); } catch (e) {
          f.org.innerHTML = '<option value="">Niet gelukt</option>';
          note.innerHTML = e.status === 401 ? `<small>Je GitHub-koppeling is verlopen. <a href="${esc(gh.login)}?next=${encodeURIComponent(next)}">Koppel GitHub opnieuw</a></small>` : `<small>${esc(e.message)}</small>`;
          return;
        }
        const was = f.org.value;
        f.org.innerHTML = accounts.length ? accounts.map((a) => `<option>${esc(a)}</option>`).join('') : '<option value="">Nog nergens geïnstalleerd</option>';
        const mine = accounts.find((a) => a.toLowerCase() === (gh.account || '').toLowerCase());
        if (accounts.includes(was)) f.org.value = was; else if (mine) f.org.value = mine;  // your own account first
        if (!accounts.length) {
          list.innerHTML = '<small>Kies eerst het account.</small>';
          note.innerHTML = `<small class="warnnote">De TeamBots GitHub App is nog op geen enkel account of organisatie geïnstalleerd die jij kunt zien. Installeer hem eerst, bij een organisatie doet een owner dat.</small>
            <div class="rowbtns">${gh.install_url ? `<a class="btn sm primary" href="${esc(gh.install_url)}" target="_blank" rel="noopener">App installeren</a>` : ''}<button type="button" class="btn sm" data-reload>Opnieuw zoeken</button></div>`;
          note.querySelector('[data-reload]').onclick = loadAccounts;
          return;
        }
        f.org.onchange();
      });
      loadAccounts();
      const refresh = fields.querySelector('[data-refresh]');
      if (refresh) refresh.onclick = (ev) => { ev.preventDefault(); loadAccounts(); };
    };
    const show = () => (f.provider.value === 'github' ? github() : devops());
    if (f.provider.tagName === 'SELECT') f.provider.onchange = show;
    show();
    f.onsubmit = guard(async (ev) => {
      ev.preventDefault();
      const provider = f.provider.value;
      let project = f.project ? f.project.value : '';
      if (provider === 'github') {
        project = [...f.querySelectorAll('[name=repo]:checked')].map((x) => x.value).join(',');
        if (!project) throw new Error("Kies minstens één repo");
      }
      await api(`/api/projects/${p.id}/scm`, { method: 'PUT', body: { provider, org: f.org.value.trim(), project } });
      await loadProjects(); await refreshProject(); toast('Gekoppeld');
    });
  })();
}

// Each person links their own GitHub account; the bots act on GitHub as whoever addresses them.
function renderGithubAccount(box) {
  guard(async () => {
    const gh = (await api('/api/scm/providers')).find((x) => x.name === 'github');
    if (!gh) return;
    const next = `/?project=${remoteProject(S.project.id) ? S.project.id.split(':')[1] : S.project.id}&view=context&tab=connectors&github=1`;
    const linkUrl = `${esc(gh.login)}?next=${encodeURIComponent(next)}`;
    const as = gh.account ? `Gekoppeld als <b>@${esc(gh.account)}</b>` : 'Gekoppeld';
    const row = h(`<div class="li"><div class="tx">Jouw GitHub-account<small>${gh.linked ? `${as}: bots werken op GitHub namens dit account als jij ze aanspreekt, met de rechten die het daar heeft. Verkeerd account? Log op github.com eerst in met het goede en koppel opnieuw.` : 'Niet gekoppeld: bots kunnen op GitHub niets voor jou doen.'}</small></div>
      <div class="li-act">${gh.linked ? `<a class="btn sm" href="${linkUrl}">Opnieuw koppelen</a><button class="btn sm" data-off>Ontkoppel</button>` : `<a class="btn sm primary" href="${linkUrl}">Koppel GitHub</a>`}</div></div>`);
    const off = row.querySelector('[data-off]');
    if (off) off.onclick = guard(async () => { await api('/api/scm/github/link', { method: 'DELETE' }); renderScm(S.project.role === 'owner'); });
    box.append(row);
  })();
}

// The app may have been removed from the GitHub account or a repo from its selection; then every bot call fails.
// Checked with this person's own token, so it also shows when they themselves cannot reach a linked repo.
function checkScm(box) {
  const pid = S.project.id;
  api(`/api/projects/${pid}/scm/check`).then((r) => {
    if (r.ok !== false || !S.project || S.project.id !== pid || !box.isConnected) return;
    box.prepend(h(`<div class="li"><div class="tx"><span class="tag warn">De koppeling werkt niet (meer) voor jou</span><small class="warnnote">${esc(r.message || '')}</small></div></div>`));
  }).catch(() => {});
}

// Owners: every owner manages the members, other owners included. Only an existing member can become owner and
// one owner always stays, so the buttons of the last owner are off (the server checks the same).
function ownerButtons(m, owners, url, after) {
  const last = m.role === 'owner' && owners === 1;
  const btn = h(`<button class="btn sm" ${last ? 'disabled title="Een project heeft altijd minstens één eigenaar"' : ''}>${m.role === 'owner' ? 'Maak lid' : 'Maak eigenaar'}</button>`);
  btn.onclick = guard(async () => {
    const make = m.role !== 'owner';
    if (!confirm(make ? `${m.email} eigenaar maken? Alle eigenaars mogen het project beheren.` : `${m.email} terugzetten naar lid?`)) return;
    await api(url, { method: 'PUT', body: { owner: make } });
    await after();
  });
  return btn;
}

async function renderMembers(owner) {
  const p = S.project; const list = await api(`/api/projects/${p.id}/members`);
  const box = $('#members'); if (!box) return;
  box.replaceChildren();
  const owners = list.filter((m) => m.role === 'owner').length;
  for (const m of list) {
    const row = h(`<div class="li"><span class="av">${initials(m.name || m.email)}</span><div class="tx">${esc(m.name || m.email)}${m.role === 'owner' ? ' <span class="tag">eigenaar</span>' : ''}<small>${esc(m.email)} · ${m.role === 'owner' ? 'eigenaar' : 'lid'}</small></div><div class="li-act"></div></div>`);
    if (owner) {
      const act = row.querySelector('.li-act');
      const self = m.user_id === S.me.id;
      const tr = ownerButtons(m, owners, `/api/projects/${p.id}/members/${m.user_id}/owner`, async () => { await loadProjects(); await refreshProject(); });
      const last = m.role === 'owner' && owners === 1;
      const rm = h(`<button class="btn sm danger" ${last ? 'disabled title="Een project heeft altijd minstens één eigenaar"' : ''}>${self ? 'Verlaten' : 'Verwijderen'}</button>`);
      rm.onclick = guard(async () => {
        if (!confirm(self ? `Het project ${p.name} verlaten?` : `${m.email} uit het project verwijderen?`)) return;
        await api(`/api/projects/${p.id}/members/${m.user_id}`, { method: 'DELETE' });
        if (self) { S.project = null; S.chatId = null; await loadProjects(); render(); return; }
        await renderMembers(owner);
      });
      act.append(tr, rm);
    }
    row.dataset.uid = m.user_id;
    box.append(row);
  }
  checkMembersScm(box);
}

// Whether every member can reach the linked repo, each checked with their own token (app/api/scm.py): a bot acts
// with the rights of whoever addresses it, so a member without access gets nothing done there.
function checkMembersScm(box) {
  const pid = S.project.id;
  if (!S.project.scm) return;
  api(`/api/projects/${pid}/scm/members-check`).then((r) => {
    if (!S.project || S.project.id !== pid || !box.isConnected) return;
    for (const m of r.members || []) {
      const tx = box.querySelector(`[data-uid="${m.user_id}"] .tx`);
      if (!tx || m.ok === true) continue;
      const tag = m.ok === false ? '<span class="tag warn">geen repo-toegang</span>'
        : `<span class="tag warn">repo-toegang onbekend</span>`;
      const why = m.ok === false ? m.message : m.relogin ? 'Moet (opnieuw) inloggen in TeamBots' + (S.project.scm.provider === 'github' ? ' en GitHub koppelen' : '') + ' om dit te kunnen controleren.' : m.message;
      tx.querySelector('small').insertAdjacentHTML('beforebegin', ` ${tag}`);
      tx.append(h(`<small class="warnnote">${esc(why || '')}</small>`));
    }
  }).catch(() => {});
}

async function renderInvites() {
  const p = S.project; const list = await api(`/api/projects/${p.id}/invites`);
  const box = $('#invites'); if (!box) return;
  box.replaceChildren();
  if (!list.length) box.append(h(`<div class="none">Geen actieve links.</div>`));
  for (const inv of list) {
    const row = h(`<div class="li"><div class="copyrow tx"><code>${esc(inv.url)}</code></div><div class="li-act"><button class="btn sm" data-c>Kopieren</button><button class="btn sm danger" data-r>Intrekken</button></div></div>`);
    row.querySelector('[data-c]').onclick = () => { navigator.clipboard.writeText(inv.url).then(() => toast('Link gekopieerd')); };
    row.querySelector('[data-r]').onclick = guard(async () => { await api(`/api/projects/${p.id}/invites/${inv.id}`, { method: 'DELETE' }); await renderInvites(); });
    box.append(row);
  }
}

async function showAdmin() {
  if (S.config.home) {
    S.project = null; S.me = S.homeMe;
    if (S.es) S.es.close();
  }
  navStart(); S.view = 'admin'; render();
  const [rows, targets, inst] = await Promise.all([api('/api/admin/projects'), api('/api/admin/compute-targets'), api('/api/admin/settings')]);
  const col = $('#col');
  col.innerHTML = `<div class="page"><h1>Beheer</h1>
    <h2>AI Foundry</h2>
    <label class="check"><input type="checkbox" data-foundry ${inst.foundry_blocked ? 'checked' : ''}><span>AI Foundry dichtzetten voor alle projecten
      <small>Om kosten te besparen. Projectbots (chat, Claude Code, OpenCode) en spraak draaien dan niet en melden dat in de chat; een lopende run stopt bij de volgende modelaanroep. Persoonlijke bots op een eigen GitHub-, Copilot- of Claude-account blijven werken.</small></span></label>
    <h2>Projecten</h2><p class="muted">Alle projecten. Je ziet geen inhoud van projecten waar je geen lid van bent. Een gearchiveerd project is voor niemand toegankelijk; de gegevens blijven bewaard. Het geheugen per projectcomputer delen alle projecten samen (16 GB op de VM).</p><div id="adm"></div></div>`;
  const foundry = $('[data-foundry]');
  foundry.onchange = guard(async () => {
    try {
      const r = await api('/api/admin/settings', { method: 'PUT', body: { foundry_blocked: foundry.checked } });
      foundry.checked = r.foundry_blocked;
      toast(r.foundry_blocked ? 'AI Foundry staat dicht voor alle projecten' : 'AI Foundry staat weer open');
    } catch (e) { foundry.checked = !foundry.checked; throw e; }
  });
  const box = $('#adm');
  if (!rows.length) box.append(h(`<div class="none">Geen projecten.</div>`));
  for (const r of rows) {
    const row = h(`<div class="li"><div class="tx">${esc(r.name)} ${r.archived ? '<span class="tag warn">gearchiveerd</span>' : ''}<small>${r.owners.length ? `eigenaar${r.owners.length === 1 ? '' : 's'}: ${r.owners.map(esc).join(', ')}` : 'geen eigenaar'} · ${r.member_count} ${r.member_count === 1 ? 'lid' : 'leden'}</small></div>
      <div class="li-act">${targets.length > 1 ? `<select class="target" title="Waar de projectcomputer draait">${targets.map((t) => `<option value="${esc(t.name)}" ${r.compute_target === t.name ? 'selected' : ''}>${esc(t.label)}</option>`).join('')}</select>` : ''}
      <select class="mem" title="Geheugen van de projectcomputer">${[2, 4, 8].map((g) => `<option value="${g}" ${r.memory_gb === g ? 'selected' : ''}>${g} GB</option>`).join('')}</select>
      <label class="check" style="margin:0;align-items:center;font-size:13px" title="Beta: praten met de bots via GPT-Live"><input type="checkbox" data-v ${r.voice_beta ? 'checked' : ''}><span>Spraak (beta)</span></label>
      <button class="btn sm" data-o>Overzicht</button>
      ${r.devcontainer && r.devcontainer.enabled ? `<button class="btn sm" data-d title="Projectcomputer uit de devcontainer.json van een repo">Devcontainer${r.devcontainer.repo ? ` <span class="tag ${r.devcontainer.status === 'failed' ? 'warn' : ''}">${esc(r.devcontainer.repo)}</span>` : ''}</button>` : ''}
      <button class="btn sm" data-m>Leden</button>
      <button class="btn sm ${r.archived ? '' : 'danger'}" data-a>${r.archived ? 'Terugzetten' : 'Archiveren'}</button></div></div>`);
    row.querySelector('[data-m]').onclick = guard(() => adminMembers(r));
    row.querySelector('[data-o]').onclick = guard(() => showOverview(r.id));
    const dc = row.querySelector('[data-d]');
    if (dc) dc.onclick = guard(() => adminDevcontainer(r));
    row.querySelector('[data-v]').onchange = guard(async (ev) => {
      await api(`/api/admin/projects/${r.id}`, { method: 'PATCH', body: { voice_beta: ev.target.checked } });
      r.voice_beta = ev.target.checked;
      toast(`${r.name}: spraak ${ev.target.checked ? 'aan' : 'uit'}`);
    });
    const target = row.querySelector('select.target');
    if (target) target.onchange = guard(async (ev) => {
      const t = targets.find((x) => x.name === ev.target.value);
      if (!confirm(`${r.name} verplaatsen naar ${t.label}? De projectcomputer stopt en start daar leeg: de bestanden gaan (nog) niet mee.`)) {
        ev.target.value = r.compute_target; return;
      }
      try {
        await api(`/api/admin/projects/${r.id}`, { method: 'PATCH', body: { compute_target: ev.target.value } });
      } catch (e) { ev.target.value = r.compute_target; throw e; }
      r.compute_target = ev.target.value;
      toast(`${r.name}: draait nu op ${t.label}`);
    });
    row.querySelector('select.mem').onchange = guard(async (ev) => {
      await api(`/api/admin/projects/${r.id}`, { method: 'PATCH', body: { memory_gb: Number(ev.target.value) } });
      toast(`${r.name}: ${ev.target.value} GB geheugen`);
    });
    row.querySelector('[data-a]').onclick = guard(async () => {
      if (!r.archived && !confirm(`${r.name} archiveren? Niemand kan er dan nog bij.`)) return;
      await api(`/api/admin/projects/${r.id}/${r.archived ? 'restore' : 'archive'}`, { method: 'POST' });
      await loadProjects();
      if (S.project && S.project.id === r.id && !r.archived) { S.project = null; S.chatId = null; }
      await showAdmin();
    });
    box.append(row);
  }
}

// Project computer from a repo's devcontainer.json (app/devcontainer.py, decision 034); admins only.
const DC_STATUS = { building: 'wordt gebouwd', ok: 'gebouwd', failed: 'mislukt', '': 'nog niet gebouwd' };
function adminDevcontainer(r) {
  const dc = r.devcontainer;
  const d = dialog(`Devcontainer van ${r.name}`, `<p class="muted">De projectcomputer wordt gebouwd uit <code>.devcontainer/devcontainer.json</code> op de standaardbranch van deze repo, zoals die in <code>/workspace/repos/&lt;repo&gt;</code> staat. Alleen <code>image</code> of <code>build</code> en <code>features</code> worden overgenomen; daarboven komt de vaste TeamBots-laag (alleen Debian of Ubuntu). Leeg: het standaardimage.</p>
    <label class="field"><span>Repo</span><input name="repo" placeholder="naam van de repo" value="${esc(dc.repo || '')}"></label>
    ${dc.repo ? `<p>Status: <b>${esc(DC_STATUS[dc.status] || dc.status)}</b>${dc.image ? `<br><small class="muted">${esc(dc.image)}</small>` : ''}</p>` : ''}
    ${dc.error ? `<pre class="log" style="max-height:240px;overflow:auto;white-space:pre-wrap">${esc(dc.error)}</pre>` : ''}
    ${dc.repo ? '<p><button type="button" class="btn sm" data-b>Opnieuw bouwen</button></p>' : ''}`, {
    onOk: async (dlg) => {
      const repo = dlg.querySelector('[name=repo]').value.trim();
      r.devcontainer = await api(`/api/admin/projects/${r.id}/devcontainer`, { method: 'PUT', body: { repo } });
      toast(repo ? `${r.name}: projectcomputer wordt gebouwd uit ${repo}` : `${r.name}: standaard projectcomputer`);
      await showAdmin();
    },
  });
  const b = d.querySelector('[data-b]');
  if (b) b.onclick = guard(async () => {
    r.devcontainer = await api(`/api/admin/projects/${r.id}/devcontainer/build`, { method: 'POST' });
    toast(`${r.name}: bouwen gestart`); d.close();
  });
}

// Members and owners of any project, also for an admin who is not a member; the same rules as in the project.
async function adminMembers(r) {
  const list = await api(`/api/admin/projects/${r.id}/members`);
  const owners = list.filter((m) => m.role === 'owner').length;
  const d = dialog(`Leden van ${r.name}`, `<div data-list>${list.length ? '' : '<div class="none">Geen leden.</div>'}</div>`);
  const box = d.querySelector('[data-list]');
  for (const m of list) {
    const row = h(`<div class="li"><span class="av">${initials(m.name || m.email)}</span><div class="tx">${esc(m.name || m.email)}<small>${esc(m.email)} · ${m.role === 'owner' ? 'eigenaar' : 'lid'}</small></div><div class="li-act"></div></div>`);
    row.querySelector('.li-act').append(ownerButtons(m, owners, `/api/admin/projects/${r.id}/members/${m.user_id}/owner`, async () => {
      d.close(); await loadProjects(); await showAdmin(); await adminMembers(r);
    }));
    box.append(row);
  }
}

// ---------------------------------------------------------------- start
async function start() {
  try { S.config = await api('/api/config', { allow401: true }); } catch (e) { S.config = {}; }
  try { S.me = await api('/api/me', { allow401: true }); } catch (e) { S.me = null; }
  S.homeMe = S.me;
  if (!S.me) { render(); return; }
  const qs = new URLSearchParams(location.search);
  const fleetItem = qs.get('fleet_item');
  if (S.config.gateway && /^\/f\/[a-z][a-z0-9-]*\/(?:projects\/\d+(?:\/(?:actions|approvals|notifications)\/[\w-]+)?|p\/\d+\/c\/\d+\/resultaten)$/.test(fleetItem || '')) {
    location.replace(fleetItem); return;
  }
  const invite = qs.get('invite');
  if (invite) {
    try {
      const org = qs.get('org');
      if (S.config.gateway && (!S.config.home || org) && !/^[a-z][a-z0-9-]*$/.test(org || '')) throw new Error('Open de uitnodiging rechtstreeks op de instance van de organisatie');
      const prefix = S.config.gateway && org ? `/f/${org}` : '';
      qs.set('project', (await api(`${prefix}/api/invites/${encodeURIComponent(invite)}/accept`, { method: 'POST' })).project_id);
      qs.delete('chat'); toast('Je bent lid van het project');
    } catch (e) { toast(e.message, true); }
  }
  await loadProjects();
  await guard(applyUrl)(qs); // also replaces the URL by the clean one: invite, github and message are used once
  if (qs.get('fleet_error')) toast(qs.get('fleet_error'), true);
  const ghError = qs.get('github_error');
  if (ghError) toast(`GitHub koppelen mislukt (${ghError})`, true);
  else if (qs.get('github')) toast('GitHub gekoppeld');
}

start();

// ---------------------------------------------------------------- project overview (owners and admins)
// Members, bots, model costs (since usage was recorded), and from DevOps/GitHub with the viewer's own token: repos,
// pipeline runs with a link to their log, open work items/issues. The provider part loads after the rest.
const usd = (n) => (n >= 100 ? `$${n.toFixed(0)}` : n >= 1 ? `$${n.toFixed(2)}` : n > 0 ? `$${n.toFixed(4)}` : '$0');
const kTok = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)}M` : n >= 1e3 ? `${(n / 1e3).toFixed(0)}k` : String(n));
const costLine = (c) => `${c.calls} ${c.calls === 1 ? 'aanroep' : 'aanroepen'} · ${kTok(c.input_tokens)} tokens in / ${kTok(c.output_tokens)} uit${c.unpriced_calls ? ` · ${c.unpriced_calls} zonder bekende prijs` : ''}`;
const runTag = (r) => {
  const res = r.result || r.status;
  const cls = ['succeeded', 'success'].includes(res) ? 'ok'
    : ['failed', 'failure', 'canceled', 'cancelled', 'partiallySucceeded', 'timed_out'].includes(res) ? 'warn' : '';
  return `<span class="tag ${cls}">${esc(res || '?')}</span>`;
};
const extLink = (url, text) => (url ? `<a href="${esc(url)}" target="_blank" rel="noopener">${text}</a>` : text);

async function showOverview(pid) {
  const o = await api(`/api/projects/${pid}/overview`);
  // An owner's own project: open it too, so the sidebar shows it (an admin may look at a project without being a member).
  if (S.projects.some((x) => x.id === pid) && (!S.project || S.project.id !== pid)) await openProject(pid, null, { chat: false });
  navStart(); S.view = 'overview'; S.overviewId = pid; S.overviewName = o.project.name; render();
  const p = o.project; const c = o.costs;
  $('#col').innerHTML = `<div class="page"><h1>${esc(p.name)} ${p.archived ? '<span class="tag warn">gearchiveerd</span>' : ''}</h1>
    <p class="muted">${p.description ? esc(p.description) + '<br>' : ''}Aangemaakt ${esc(fmtDate(p.created_at))}${p.last_used_at ? ` · laatst gebruikt ${esc(fmtDate(p.last_used_at))}` : ''} · projectcomputer ${p.memory_gb} GB</p>
    <p class="muted" id="ovScmLink"></p>
    <h2>Kosten (modelgebruik)</h2><div id="ovCost"></div>
    <h2>Gebruikers (${o.members.length})</h2><div id="ovMembers"></div>
    <h2>Bots (${o.bots.filter((b) => !b.deleted).length})</h2><div id="ovBots"></div>
    <h2>Repo's</h2><div id="ovRepos" class="none">Laden ...</div>
    <h2>Deployments (pipeline-runs)</h2><div id="ovRuns" class="none">Laden ...</div>
    <h2>Open issues en werkitems</h2><div id="ovIssues" class="none">Laden ...</div></div>`;
  const cost = $('#ovCost');
  if (!c.total.calls) cost.append(h(`<div class="none">Nog geen modelgebruik vastgelegd; de kosten worden bijgehouden vanaf deze versie.</div>`));
  else {
    for (const [label, v] of [['Deze maand', c.this_month], ['Vorige maand', c.last_month], [`Totaal sinds ${fmtDate(c.since)}`, c.total]]) {
      cost.append(h(`<div class="li"><div class="tx">${esc(label)}<small>${costLine(v)}</small></div><b>${usd(v.cost_usd)}</b></div>`));
    }
    if (c.per_model.length > 1) cost.append(h(`<div class="li"><div class="tx">Per model<small>${c.per_model.map((m) => `${esc(m.model)}: ${m.unpriced_calls === m.calls ? 'prijs onbekend' : usd(m.cost_usd)}`).join(' · ')}</small></div></div>`));
    if (c.per_month.length > 1) cost.append(h(`<div class="li"><div class="tx">Per maand<small>${c.per_month.map((m) => `${esc(m.month)}: ${usd(m.cost_usd)}`).join(' · ')}</small></div></div>`));
    cost.append(h(`<p class="muted" style="font-size:12.5px">Schatting in USD tegen de lijstprijs per model; de factuur van de AI Foundry is leidend. Claude Code meldt een totaal per run; OpenCode wordt per modelaanroep geteld.</p>`));
  }
  const mem = $('#ovMembers');
  for (const m of o.members) mem.append(h(`<div class="li"><span class="av">${initials(m.name || m.email)}</span><div class="tx">${esc(m.name || m.email)}${m.role === 'owner' ? ' <span class="tag">eigenaar</span>' : ''}<small>${m.handle ? '@' + esc(m.handle) + ' · ' : ''}${esc(m.email)}</small></div></div>`));
  const bots = $('#ovBots');
  if (!o.bots.length) bots.append(h(`<div class="none">Geen bots.</div>`));
  for (const b of o.bots) {
    bots.append(h(`<div class="li"><div class="tx">${esc(b.name)} <span class="muted">@${esc(b.handle)}</span>${b.deleted ? ' <span class="tag">verwijderd</span>' : ''}<small>${b.kind === 'coding' ? 'coding bot' : 'chatbot'} · ${esc(b.model || '?')} · ${b.turns} ${b.turns === 1 ? 'beurt' : 'beurten'}${b.last_turn_at ? `, laatst ${esc(fmtDate(b.last_turn_at))}` : ''}</small></div><b>${usd(b.cost_usd)}</b></div>`));
  }
  const parts = ['ovRepos', 'ovRuns', 'ovIssues'];
  if (!p.scm_provider) {
    for (const id of parts) $('#' + id).textContent = 'Dit project is niet gekoppeld aan Azure DevOps of GitHub (Context › Connectors).';
    return;
  }
  let scm;
  try { scm = await api(`/api/projects/${pid}/overview/scm`); } catch (e) {
    for (const id of parts) { const el = $('#' + id); if (el) el.textContent = e.message; }
    return;
  }
  if (S.view !== 'overview' || S.overviewId !== pid) return; // navigated away meanwhile
  const fill = (id, part, empty, row) => {
    const box = $('#' + id); box.className = ''; box.replaceChildren();
    if (part.error) box.append(h(`<div class="none">${esc(part.error)}</div>`));
    else if (!part.items.length) box.append(h(`<div class="none">${empty}</div>`));
    for (const it of part.items) box.append(h(row(it)));
  };
  $('#ovScmLink').innerHTML = extLink(scm.url, `${scm.provider === 'github' ? 'GitHub' : 'Azure DevOps'}: ${esc(scm.org)}${scm.provider === 'github' ? '' : ' / ' + esc(scm.project)}`);
  fill('ovRepos', scm.repos, 'Geen repo\'s.', (r) => `<div class="li"><div class="tx">${extLink(r.url, esc(r.name))}<small>${r.default_branch ? 'standaard: ' + esc(r.default_branch) : ''}</small></div></div>`);
  fill('ovRuns', scm.runs, 'Nog geen pipeline-runs.', (r) => `<div class="li"><div class="tx">${extLink(r.url, esc(r.pipeline) + (r.number ? ' ' + esc(r.number) : ''))} ${runTag(r)}<small>${esc(r.branch || '')}${r.by ? ' · ' + esc(r.by) : ''}${r.started_at ? ' · ' + esc(fmtDate(r.started_at)) : ''}</small></div><div class="li-act">${extLink(r.log_url, 'Log')}</div></div>`);
  fill('ovIssues', scm.issues, 'Geen open issues.', (i) => `<div class="li"><div class="tx">${extLink(i.url, esc(i.title))}<small>${esc(i.type)} · ${esc(i.state)}${i.assigned_to ? ' · ' + esc(i.assigned_to) : ''}${i.updated_at ? ' · ' + esc(fmtDate(i.updated_at)) : ''}</small></div></div>`);
}


// ---------------------------------------------------------------- results page (app/deliverables.py)
// All results of one chat, each as a card: a link opens the app, markdown is rendered, HTML (e.g. charts) runs in a
// sandboxed iframe (the content endpoint sends CSP sandbox allow-scripts: no access to the session or the API),
// images and .drawio (its PNG) are shown, csv becomes a table. Opened in its own tab from the chat menu.
let resultsRender = 0;
let resultsTimer = null;
function resultsRefreshSoon() {
  if (S.view !== 'results' || document.visibilityState !== 'visible') return;
  clearTimeout(resultsTimer);
  resultsTimer = setTimeout(() => { if (S.view === 'results') guard(renderResults)(); }, 200);
}
window.addEventListener('focus', resultsRefreshSoon);
document.addEventListener('visibilitychange', resultsRefreshSoon);

function resultEditor(r, pid) {
  if (r.kind === 'url') return `<a class="btn sm primary" href="${esc(r.url)}" target="_blank" rel="noopener">Openen ↗</a>`;
  const p = r.path;
  if (r.repo) return `<a class="btn sm" href="${esc(resultFileUrl(pid, p))}" target="_blank" rel="noopener">Bekijken · wijzigen via PR ↗</a>`;
  if (/\.md$/i.test(p)) return `<a class="btn sm" href="${esc(resultFileUrl(pid, p))}" target="_blank" rel="noopener">Bewerken en opmerkingen ↗</a>`;
  if (/\.drawio$/i.test(p)) return `<button class="btn sm" data-drawio="/workspace/${esc(p)}">Bewerken in draw.io</button>`;
  if (/\.(html?|csv)$/i.test(p)) return `<button class="btn sm" data-source="${esc(p)}">Bron bewerken</button>`;
  return `<a class="btn sm" href="${esc(resultFileUrl(pid, p))}" target="_blank" rel="noopener">Openen in TeamBots ↗</a>`;
}

function resultFileUrl(pid, path, thread = null) {
  const q = new URLSearchParams({ project: pid, view: /\.md$/i.test(path) ? 'docs' : 'files' });
  if (/\.md$/i.test(path)) {
    q.set('doc', path);
    if (thread) { q.set('line', thread.line_start); q.set('thread', thread.id); }
  } else q.set('open', path);
  return `/?${q}`;
}

async function renderResults() {
  const generation = ++resultsRender;
  const col = $('#col');
  const chat = chatById(S.resultsChat);
  if (!chat) { col.innerHTML = '<div class="empty"><p class="muted">Deze chat bestaat niet (meer).</p></div>'; return; }
  const pid = S.project.id;
  const [st, rows] = await Promise.all([api(`/api/chats/${chat.id}/settings`), api(`/api/chats/${chat.id}/deliverables`)]);
  if (generation !== resultsRender || S.project?.id !== pid || S.view !== 'results' || S.resultsChat !== chat.id) return;
  const scroll = $('#view').scrollTop;
  const last = rows.map((r) => (r.changed && r.changed.at) || r.updated_at).filter(Boolean).sort().pop();
  col.innerHTML = `<div class="results">
    <div class="reshead"><h1>Resultaten · # ${esc(chat.name)}</h1>
      <div class="muted small">${rows.length} ${rows.length === 1 ? 'resultaat' : 'resultaten'}${last ? ` · laatst bijgewerkt ${esc(dateTimeOf(last))}` : ''} · <a href="/?project=${S.project.id}&chat=${chat.id}">naar de chat</a></div>
      ${st.intent ? `<details class="intent"><summary>Intentie</summary><div class="md">${md(st.intent)}</div></details>` : ''}</div>
    ${rows.map((r) => `<section class="rescard" data-rid="${r.id}">
      <div class="reshd"><h2>🎯 ${esc(r.title)}</h2><span class="muted small">${esc(r.kind === 'url' ? r.url : r.path)}${r.changed ? ` · bijgewerkt door ${esc(r.changed.bot || r.changed.user || '?')} op ${esc(dateTimeOf(r.changed.at))}` : ''}</span>
        ${resultEditor(r, pid)}</div>
      ${r.brief ? `<details class="brief"><summary class="muted small">Opdracht</summary><div class="small">${md(r.brief)}</div></details>` : ''}
      ${r.repo ? '<div class="resprs small" aria-live="polite">Open PR’s controleren…</div>' : ''}
      ${r.kind === 'file' && /\.md$/i.test(r.path) ? '<div class="resreview small" aria-live="polite">Opmerkingen laden…</div>' : ''}
      <div class="resbody"><div class="spin"></div></div></section>`).join('') || `<div class="empty"><p class="muted">Deze chat heeft nog geen resultaten. Voeg er een toe via ⋯ → Instellingen, of vraag een bot.</p></div>`}
  </div>`;
  $('#view').scrollTop = scroll;
  col.querySelectorAll('[data-source]').forEach((b) => { b.onclick = guard(() => openTextSource(b.dataset.source)); });
  for (const r of rows) {
    const card = col.querySelector(`[data-rid="${r.id}"]`);
    guard(fillResult)(card.querySelector('.resbody'), chat, r);
    if (r.kind === 'file' && /\.md$/i.test(r.path)) fillResultReview(card.querySelector('.resreview'), pid, chat, r);
    if (r.repo) fillResultPrs(card.querySelector('.resprs'), pid, r);
  }
}

async function fillResultPrs(box, pid, r) {
  try {
    const prs = await api(`/api/projects/${pid}/scm/file-prs?path=${encodeURIComponent(r.path)}`, { allow401: true });
    box.innerHTML = `<span class="muted">Repobestand · wijzigen via PR.</span> ${prs.length
      ? prs.map((p) => `<a href="${esc(p.url)}" target="_blank" rel="noopener">PR ${p.id}: ${esc(p.title)}</a>`).join(' · ')
      : '<span class="muted">Geen open PR die dit bestand wijzigt.</span>'}`;
  } catch (e) { box.textContent = `Open PR's niet beschikbaar: ${e.message === 'relogin' ? 'meld je opnieuw aan bij de repo-provider' : e.message}`; }
}

const openResultThreads = (data) => data.threads.filter((t) => t.status === 'open');
function latestResultRemark(threads) {
  return threads.flatMap((t) => t.items.filter((i) => i.body).map((i) => ({ thread: t, item: i })))
    .sort((a, b) => b.item.id - a.item.id)[0];
}

async function fillResultReview(box, pid, chat, r) {
  try {
    const data = await api(`/api/projects/${pid}/doc-comments?path=${encodeURIComponent(r.path)}`);
    const threads = openResultThreads(data);
    const latest = latestResultRemark(threads);
    box.innerHTML = `<a class="tag" href="${esc(resultFileUrl(pid, r.path, latest?.thread))}" target="_blank" rel="noopener">💬 ${threads.length} open</a>
      ${threads.length && !chat.archived ? '<button class="btn sm" data-process>Opmerkingen laten verwerken…</button>' : ''}
      ${latest ? `<p>Laatste open opmerking · ${esc(latest.item.author.name)} · ${esc(dateTimeOf(latest.item.created_at))}<br>
        <a href="${esc(resultFileUrl(pid, r.path, latest.thread))}" target="_blank" rel="noopener">${esc(latest.item.body.slice(0, 240))}</a></p>` : ''}`;
    const process = box.querySelector('[data-process]');
    if (process) process.onclick = guard(() => resultRemarksDialog(pid, chat, r));
  } catch (e) { box.textContent = `Opmerkingen niet beschikbaar: ${e.message}`; }
}

function resultRemarksPrompt(r, threads) {
  const remarks = threads.map((t) => `Opmerking #${t.id}, regels ${t.line_start}–${t.line_end}${t.quote ? `\nCitaat:\n${t.quote}` : ''}\n`
    + t.items.filter((i) => i.body).map((i) => `${i.author.name}: ${i.body}`).join('\n')).join('\n\n');
  return `Verwerk de onderstaande open opmerkingen in /workspace/${r.path}. Lees eerst de nieuwste bestandsversie en beperk je tot deze opmerkingen. `
    + (r.repo ? 'Dit is een repobestand: werk uitsluitend in een eigen chat-worktree en branch en bied de wijziging via een PR aan; wijzig nooit de gedeelde clone. ' : '')
    + `Schrijf daarna met chat_notes_append kort in de notities wat er veranderde. Laat opmerkingen open voor menselijke controle.\n\n${remarks}`;
}

async function resultRemarksDialog(pid, chat, r) {
  const bots = S.bots.filter((b) => !b.deleted_at && (!r.repo || b.scm_enabled));
  if (!bots.length) throw new Error(r.repo ? 'Er is geen beschikbare bot met repo-toegang' : 'Dit project heeft nog geen bots');
  const data = await api(`/api/projects/${pid}/doc-comments?path=${encodeURIComponent(r.path)}`);
  const threads = openResultThreads(data);
  if (!threads.length) { toast('Er zijn geen open opmerkingen meer'); resultsRefreshSoon(); return; }
  dialog(`Opmerkingen verwerken · ${r.title}`, `
    <label class="field"><span>Bot</span><select name="bot">${bots.map((b) => `<option value="${b.id}">${esc(b.name)} (@${esc(b.handle)})</option>`).join('')}</select></label>
    <label class="field"><span>Bericht in # ${esc(chat.name)}</span><textarea name="content" rows="12">${esc(resultRemarksPrompt(r, threads))}</textarea></label>`, {
    ok: 'In chat versturen',
    onOk: async (d) => {
      const bot = bots.find((b) => b.id === Number(d.querySelector('[name=bot]').value));
      const text = d.querySelector('[name=content]').value.trim();
      if (!text) throw new Error('Vul een opdracht in');
      await api(`/api/chats/${chat.id}/deliverables/${r.id}/process-comments`, { method: 'POST', body: { bot_id: bot.id, content: text } });
      if (S.project?.id !== pid) await openProject(pid, chat.id); else await openChat(chat.id);
    },
  });
}

async function fillResult(body, chat, r) {
  const src = gatewayPath(`/api/chats/${chat.id}/deliverables/${r.id}/content`);
  const p = (r.path || '').toLowerCase();
  if (r.kind === 'url') { body.innerHTML = `<p class="muted small">Een link; open hem met de knop hierboven.</p>`; return; }
  if (/\.(html?)$/.test(p)) {
    body.innerHTML = `<iframe class="reshtml" sandbox="allow-scripts allow-popups allow-forms" src="${esc(src)}" title="${esc(r.title)}" loading="lazy"></iframe>`;
    return;
  }
  if (/\.(png|jpe?g|gif|webp|svg|drawio)$/.test(p)) {
    body.innerHTML = `<img class="resimg" alt="${esc(r.title)}" src="${esc(src)}">`;
    body.querySelector('img').onerror = () => { body.innerHTML = `<p class="muted">${/\.drawio$/.test(p) ? 'Er staat nog geen PNG naast dit diagram.' : 'Het bestand bestaat (nog) niet.'}</p>`; };
    return;
  }
  const res = await fetch(src, { credentials: 'same-origin', cache: 'no-store' });
  if (res.status === 404) { body.innerHTML = '<p class="muted">Het bestand bestaat (nog) niet.</p>'; return; }
  if (!res.ok) { body.innerHTML = `<p class="muted">Kon het bestand niet laden (HTTP ${res.status}).</p>`; return; }
  if (!(res.headers.get('Content-Type') || '').startsWith('text/')) {
    body.innerHTML = `<p class="muted">Geen tekstbestand; open het in TeamBots om het te downloaden.</p>`; return;
  }
  const text = await res.text();
  if (/\.md$/.test(p)) body.innerHTML = `<div class="md">${md(text)}</div>`;
  else if (/\.csv$/.test(p)) body.innerHTML = csvTable(text);
  else body.innerHTML = `<pre class="restext">${esc(text)}</pre>`;
}

// A csv file as a table: comma or semicolon, "quoted" fields; at most 500 rows.
function csvTable(text) {
  const first = text.split('\n', 1)[0];
  const sep = (first.match(/;/g) || []).length > (first.match(/,/g) || []).length ? ';' : ',';
  const rows = []; let row = [], cell = '', q = false;
  for (let i = 0; i < text.length && rows.length <= 500; i++) {
    const ch = text[i];
    if (q) { if (ch === '"' && text[i + 1] === '"') { cell += '"'; i++; } else if (ch === '"') q = false; else cell += ch; }
    else if (ch === '"') q = true;
    else if (ch === sep) { row.push(cell); cell = ''; }
    else if (ch === '\n' || ch === '\r') { if (ch === '\r' && text[i + 1] === '\n') i++; row.push(cell); rows.push(row); row = []; cell = ''; }
    else cell += ch;
  }
  if (cell || row.length) { row.push(cell); rows.push(row); }
  if (!rows.length) return '<p class="muted">Leeg bestand.</p>';
  const [head, ...rest] = rows;
  return `<div class="restable"><table><thead><tr>${head.map((c) => `<th>${esc(c)}</th>`).join('')}</tr></thead><tbody>${rest.filter((r) => r.some((c) => c !== '')).map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>${rows.length > 500 ? '<p class="muted small">Alleen de eerste 500 regels.</p>' : ''}`;
}


// Shortcut in the chat settings: a planned task (app/schedules.py) that has a bot update the chat's results.
const REFRESH_TEXT = 'Werk de resultaten van deze chat bij volgens de intentie en de opdracht per resultaat. Zet daarna in één regel in de notities wat er veranderde (chat_notes_append); is er niets veranderd, zeg dat dan kort.';
function refreshResultsDialog(chat) {
  const bots = S.bots.filter((b) => !b.deleted_at && !b.disabled);
  if (!bots.length) { toast('Dit project heeft nog geen bots', true); return; }
  const when = [['0 8 * * 1-5', 'Elke werkdag om 08:00'], ['0 8 * * *', 'Elke dag om 08:00'], ['0 8 * * 1', 'Elke maandag om 08:00'], ['0 8-18 * * 1-5', 'Elk uur (werkdagen 8-18)']];
  dialog(`Resultaten van # ${chat.name} bijwerken`, `
    <label class="field"><span>Bot</span><select name="bot">${bots.map((b) => `<option value="${b.id}">${esc(b.name)} (@${esc(b.handle)})</option>`).join('')}</select></label>
    <label class="field"><span>Wanneer</span><select name="cron">${when.map(([c, l]) => `<option value="${c}">${esc(l)}</option>`).join('')}</select></label>
    <label class="field"><span>Opdracht</span><textarea name="content" rows="4">${esc(REFRESH_TEXT)}</textarea>
      <small>Een geplande opdracht: de bot draait namens jou. Je ziet en beheert hem onder Gepland.</small></label>`, {
    ok: 'Plannen',
    onOk: async (d) => {
      const v = (n) => d.querySelector(`[name=${n}]`).value;
      await api(`/api/chats/${chat.id}/schedules`, { method: 'POST', body: { bot_id: Number(v('bot')), cron: v('cron'), content: v('content').trim() } });
      toast('Gepland');
    },
  });
}
