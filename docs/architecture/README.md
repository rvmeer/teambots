# Architectuur

Hoe TeamBots in elkaar zit: de onderdelen, hoe een beurt loopt en hoe projectcomputers zijn afgeschermd. Het *waarom* van keuzes staat in [../decisions/](../decisions/README.md); het gedrag per feature in [../specs/](../specs/README.md).

| Document | Inhoud |
|---|---|
| [overzicht.md](overzicht.md) | Het geheel op Azure, met het architectuurdiagram |
| [componenten.md](componenten.md) | De modules in `app/` en wat ze doen |
| [beurt.md](beurt.md) | Een beurt van bericht tot antwoord (sequentiediagram) |
| [sandbox-en-netwerk.md](sandbox-en-netwerk.md) | Projectcomputers, sandboxd, git-worker, bridge, netwerkregels en het doelbeeld project-pod |
| [endpoints.md](endpoints.md) | Alle HTTP-endpoints: Caddy, app, `/api/v1`, `/mcp`, bridge, sandboxd |
