# Besluit 018: tijdens een deploy een overlay in plaats van foutmeldingen

- **Status:** genomen (Ralf, 24-11, chat #9 notificaties)
- **Code:** `app/static/app.js`, `app/static/app.css`, `deploy/Caddyfile`, `scripts/deploy.sh`
- **PR:** 97455

## Besluit
- Zodra de app niet antwoordt (ook als de live-verbinding wegvalt) komt er een modale popup "TeamBots wordt bijgewerkt". Hij gaat niet weg met Esc; foutmeldingen worden verborgen.
- Antwoordt de app weer, dan herlaadt de pagina in dezelfde chat. Niet-verstuurde tekst blijft bewaard.
- **Caddy** probeert bij een herstart 5 seconden opnieuw en geeft daarna een herkenbaar antwoord. Een volledige paginalaad tijdens de deploy krijgt een eigen pagina die elke 5 seconden ververst.
- `deploy.sh` herlaadt Caddy met de nieuwe config vóór de app herstart.

## Gevolgen
- Een bot die bezig is tijdens een deploy gaat sinds [021](021-beurten-overleven-een-herstart.md) na de herstart verder. De popup zegt nog dat bezige bots gestopt worden (`app/static/app.js`); die tekst is verouderd.
- De popup verschijnt ook bij een storing en zegt dan toch "wordt bijgewerkt".
- Verwant: het pulserende **bezig-bolletje** bij chats waarin een bot werkt (PR 97452), zie [specs/app-en-ui.md](../specs/app-en-ui.md).
