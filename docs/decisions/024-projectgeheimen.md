# Besluit 024: geheimen voor bots via Instellingen, niet via de chat

- **Status:** gebouwd (Koen, chat over secrets, 27-11)
- **Code:** `app/project_secrets.py`, `app/api/project_secrets.py`, `renderSecrets` in `app/static/app.js`

## Context
Bots hebben soms een API-sleutel of wachtwoord nodig (Gmail, een voice-API). Er was geen veilige plek om die te geven: alles in de chat, `/workspace/uploads` en de kennisbank kan het hele project lezen, en alleen iemand met shell-toegang tot de machine kon een bestand neerzetten.

## Besluit
- Onder **Instellingen > Geheimen** zet elk lid een geheim: een naam en `KEY=value`-regels, inline bewerkt in de lijst (geen dialoog).
- De app schrijft `/workspace/.secrets/<naam>.env` op de projectcomputer (map 700, bestand 600, atomisch, geen symlinks gevolgd) en bewaart de waarden versleuteld (Fernet, `teambots-secret-key`) in de database.
- Een waarde komt nooit meer terug uit de app: leden zien naam, sleutels, pad, wie en wanneer. Een leeg waardeveld bij wijzigen houdt de huidige waarde.
- Elke bekende waarde (vanaf 6 tekens) wordt gemaskeerd als `[geheim]` in berichten, stappen en voortgang van bots, en in tool-uitvoer voordat het model van een chatbot die ziet.
- De bots krijgen in hun instructies: laad het bestand in een script, print, kopieer of commit het nooit, en vraag een ontbrekende sleutel met `request_secret` (een kaart in de chat) in plaats van hem in de chat te laten plakken. Wie de kaart wegklikt, zet "@bot Geheim `x` vul ik niet in." in de chat.
- Grenzen (`app/project_secrets.py`): naam `[a-z0-9][a-z0-9_-]{0,39}`, sleutel `[A-Za-z_][A-Za-z0-9_]{0,63}`, max 30 sleutels per geheim, waarde max 8000 tekens op één regel; maskeren vanaf 6 tekens.

## Gevolgen
- Elke bot in het project kan het bestand lezen; dat is de bedoeling. Het geheim is afgeschermd van de chat en git, niet van de bots van het project.
- Een coding-bot (Claude Code) ziet tool-uitvoer wel ongemaskeerd in zijn eigen sessie; alleen wat in de chat komt is gemaskeerd.
- Elk lid zet, wijzigt en verwijdert geheimen (Koen); wie wat wanneer zette staat in de lijst.
- Een bot vraagt zelf om een geheim met de tool `request_secret` (chat- en coding-bots): een kaart in de chat met een wachtwoordveld per sleutel. Elk lid vult hem in of wijst af; de waarden gaan direct naar het bestand (andere sleutels erin blijven staan), de kaart toont alleen "gezet door". Daarna plaatst de app namens dat lid `@bot Geheim <naam> is gezet ...`, zodat de bot verder gaat.
