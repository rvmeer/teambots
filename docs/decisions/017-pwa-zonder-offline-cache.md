# Besluit 017: installeerbaar als app (PWA), zonder offline-cache en pushmeldingen

- **Status:** genomen (Koen, 26-11, chat #41 PWA)
- **Code:** `app/static/manifest.webmanifest`, `app/static/sw.js`, `app/main.py` (serveert beide vanaf `/`), iconen in `app/static/`
- **PR:** 97676 (live sinds 26-11 22:11)

## Besluit
- TeamBots is een **Progressive Web App**: installeerbaar op Android (Chrome: *App installeren*) en iOS (Safari: *Zet op beginscherm*). Geen aparte native app.
- De service worker **slaat niets op**: chats zijn live data. Zonder netwerk toont hij alleen een pagina "Geen verbinding".
- **Geen pushmeldingen** in deze stap.
- `/sw.js` en `/manifest.webmanifest` staan op de root, zodat de service worker de hele app dekt.

## Gevolgen
- HTTPS is nodig (in productie via Caddy). Lokaal werkt installeren alleen in Chrome op `localhost`.
- Nog niet op een echte telefoon getest.
- Pushmeldingen voor mentions zijn een mogelijke volgende stap (zie [specs/voorstellen.md](../specs/voorstellen.md)).
