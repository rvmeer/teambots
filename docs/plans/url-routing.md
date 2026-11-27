# Voorstel: URL volgt de app, browser-terug werkt

Status: **voorstel** (chat #51, 27-11-2026). Nog niets gebouwd.

## Probleem
De webapp is één pagina op `/`. Wisselen van chat, project of pagina (Bestanden, Documenten, Instellingen, Beheer) verandert de URL niet:
- **Terug** in de browser (of de terug-knop/-veeg op Android) verlaat TeamBots in plaats van naar de vorige chat te gaan.
- De URL in de adresbalk is niet te delen of als bladwijzer te bewaren; *vernieuwen* brengt je terug naar het laatste project, niet naar waar je was.
- `start()` wist zelfs de meegegeven `?project=&chat=` direct na het laden (`history.replaceState(null, '', '/')`).

Links die de server al uitdeelt gebruiken wél query-parameters: `/?project=12&chat=34` (`app/api/v1.py`), `&message=56` (`app/mcp/tools.py`), en `reloadHere()` bouwt dezelfde vorm na een deploy.

## Voorstel in het kort
1. **De URL beschrijft steeds wat je ziet**, in de vorm die we al gebruiken (query-parameters op `/`).
2. **Elke navigatie door de gebruiker = één `history.pushState`**; correcties (fallback naar eerste chat, verwijderde chat) = `replaceState`.
3. **`popstate` leest de URL en toont die toestand**, zonder zelf weer te pushen.

## URL-vorm
| Wat je ziet | URL |
|---|---|
| Chat | `/?project=12&chat=34` |
| Bericht in chat (bestaande link) | `/?project=12&chat=34&message=56` (scrollt erheen, highlight) |
| Bestanden | `/?project=12&view=files&path=work/chat-34/teambots/docs` |
| Bestand open | `…&view=files&path=…&open=docs/README.md` |
| Documenten | `/?project=12&view=docs&doc=docs/plans/x.md` |
| Instellingen | `/?project=12&view=settings` (al in gebruik na GitHub koppelen) |
| Beheer | `/?view=admin` |
| Geen project | `/` |

**Waarom query-parameters en geen paden** (`/p/12/c/34`): alle bestaande links blijven werken, de server hoeft geen catch-all route te krijgen, de service worker en relatieve `/static/`-paden veranderen niet, en `index.html` blijft één route. Mooiere paden kunnen later nog, met een redirect.

## Wat er in de code verandert (`app/static/app.js`, `docs.js`)
Geschat 80–120 regels, geen serverwijziging.

```js
// De URL van de huidige toestand.
function urlOf() {
  const q = new URLSearchParams();
  if (S.view === 'admin') q.set('view', 'admin');
  else if (S.project) {
    q.set('project', S.project.id);
    if (S.view === 'chat' && S.chatId) q.set('chat', S.chatId);
    if (S.view === 'files') { q.set('view', 'files'); if (FILES.path && FILES.path !== '.') q.set('path', FILES.path); if (FILES.open) q.set('open', FILES.open); }
    if (S.view === 'docs') { q.set('view', 'docs'); if (D.cur) q.set('doc', D.cur); }
    if (S.view === 'settings') q.set('view', 'settings');
  }
  const s = q.toString(); return '/' + (s ? `?${s}` : '');
}

let restoring = false;            // true terwijl popstate een toestand herstelt
function syncUrl(replace = false) {
  if (restoring) return;
  const url = urlOf();
  if (url === location.pathname + location.search) return;   // geen dubbele history-items
  history[replace ? 'replaceState' : 'pushState'](null, '', url);
}
```

- **`render()`** roept aan het eind `syncUrl()` aan en zet `document.title` (`# chatnaam · Project — TeamBots`), zodat ook de lange-druk-op-terug-lijst leesbaar is. Omdat `syncUrl` niets doet als de URL gelijk blijft, geven her-renders door live-events geen extra history-items.
- **Correcties met `replace`**: `openProject` die zelf de eerste chat kiest, `refreshProject` als de open chat verdwenen is, `showFiles` die terugvalt naar `.`, en `start()`.
- **`popstate`** → `applyUrl(new URLSearchParams(location.search))` met `restoring = true`:
  - ander project → `openProject(id, chat)`; project niet (meer) toegankelijk → toast + `replaceState` naar het laatste project;
  - `chat` → `openChat`; `view=files` → `showFiles(path)` (+ open bestand); `view=docs` → `openDoc(doc)`; `settings`/`admin` → die pagina.
- **`start()`** gebruikt dezelfde `applyUrl` in plaats van eigen parsing; wist alleen nog `invite` en `github_error` (eenmalig) en zet daarna met `replaceState` de nette URL. `localStorage tb_project` blijft de fallback als de URL geen project noemt.
- **`reloadHere()`** wordt `location.reload()`: de URL klopt al.
- **`&message=`** wordt eindelijk gebruikt: na `openChat` naar dat bericht scrollen (nu wordt de parameter genegeerd).

## Gedrag dat we expliciet kiezen
- **Wel een history-item**: ander project, andere chat, pagina wisselen (chat ↔ bestanden ↔ documenten ↔ instellingen ↔ beheer), map of bestand openen in Bestanden, ander document-tabblad.
- **Geen history-item**: berichten die binnenkomen, scrollen, stappen uitklappen, thema, zijbalkbreedte, typen in de composer.
- **Niet-opgeslagen werk gaat niet verloren**: drafts in de composer staan al in `localStorage`, open documenten en hun wijzigingen blijven in `D.files` bij heen-en-weer. Er komt dus geen "weet je het zeker?" bij terug.
- **Uitloggen / niet ingelogd**: de URL blijft staan, zodat je na inloggen terugkomt waar de link naartoe wees (`next` met de huidige URL meegeven aan `/auth/login`).

## Fase 2 (optioneel, mobiel)
Op de telefoon verwacht je dat *terug* eerst een overlay sluit:
- open **zijbalk** (`sideopen`), het **scherm** (`openScreen`) en de **draw.io-editor** (`openDiagram`) krijgen bij openen een `pushState` met `{ overlay: true }` op dezelfde URL; `popstate` sluit dan de overlay in plaats van te navigeren, en sluiten via ✕ doet `history.back()`.
- Gewone dialogen (hernoemen, nieuwe chat) niet: die sluiten al met Esc en zijn kort.

## Testen
- Met de skill `teambots-local-ui-test` (jsdom): chat A → chat B → Bestanden → map → `history.back()` ×3 komt in chat A; `forward` werkt; live-event in chat B voegt geen history-item toe; opstart met `?project=&chat=&message=` scrollt naar het bericht; ongeldig project valt terug met `replaceState`.
- Handmatig op Android (PWA standalone): terug-veeg gaat naar de vorige chat, op de eerste pagina sluit de app.

## Open vragen voor Koen
1. Akkoord met query-parameters, of liever nu al nette paden (`/p/12/c/34`, vergt catch-all route in `main.py`)?
2. Fase 2 (terug sluit zijbalk/scherm/diagram) meteen meenemen?
3. Moet wisselen van document-tabblad een history-item zijn, of alleen de stap naar Documenten zelf?
