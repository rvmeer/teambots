# Plan: coding-bot (Claude Code via Azure AI Foundry)

Datum: 2026-11-23 · Status: voorstel

## Doel

Een nieuw soort bot, `coding`, die een coding-agent draait in plaats van de eigen LLM-toolloop.
De eerste engine is **Claude Code**. Later komen er andere engines bij.
Claude Code praat via env-variabelen met **Azure AI Foundry**.

## 1. Claude Code in het sandbox-image

- `sandbox/Dockerfile`: `npm i -g @anthropic-ai/claude-code` (Node staat al in het image).

## 2. Foundry-configuratie (env)

```
CLAUDE_CODE_USE_FOUNDRY=1
ANTHROPIC_FOUNDRY_BASE_URL=<proxy-url>/anthropic   # of ANTHROPIC_FOUNDRY_RESOURCE=tandi-openai
ANTHROPIC_FOUNDRY_API_KEY=<kortlevend token>
ANTHROPIC_DEFAULT_SONNET_MODEL=<deploymentnaam>
ANTHROPIC_DEFAULT_OPUS_MODEL=<deploymentnaam>
```

Zonder key valt Claude Code terug op Entra ID.

## 3. Authenticatie: Foundry-proxy (het echte werk)

Waarom een proxy nodig is:

- `deploy/sandbox-net.sh` blokkeert vanuit de projectcontainers de managed identity
  (169.254.169.254), de app (172.31/16) en de VM zelf. Entra ID werkt daar dus niet.
- Een Foundry-key in de env is onveilig. Elk projectlid kan hem met `env` lezen, en de key
  geeft toegang tot heel `tandi-openai`.

Voorstel:

- Een kleine proxy in de app, of als aparte service.
- Alleen `POST /anthropic/v1/messages` mag erdoor, en alleen voor toegestane modellen.
- De proxy zet het MI-token op het request (hergebruik `llm._auth_headers`).
- De sandbox krijgt `ANTHROPIC_FOUNDRY_BASE_URL=http://<proxy>/anthropic` en een kortlevend
  token per beurt als `ANTHROPIC_FOUNDRY_API_KEY`.
- `sandbox-net.sh` krijgt één ACCEPT-regel voor de proxy-poort.
- Bijkomend voordeel: gebruik en quotum per bot of project bijhouden. Verlopen tokens worden geweigerd.

## 4. Type per bot

- `db.Bot` krijgt de velden `kind` (`chat` | `coding`) en `engine` (`claude-code`, later andere).
- DB-migratie, keuze in de UI en in `api/bots.py`.

## 5. Runner in `agent.py`

- Voor `kind=coding` draait geen LLM-toolloop, maar
  `claude -p "<prompt>" --output-format stream-json --resume <session>` in de tmux-sessie van de bot.
- Het session-id wordt per bot+chat bewaard, zodat het gesprek doorloopt.
- Stream-events worden omgezet naar chatberichten en voortgang. Stop = proces killen.
- Het systeemprompt (team, AGENTS.md) gaat mee via `--append-system-prompt`.

## 6. Goedkeuring van commando's

Claude Code heeft een eigen permissiemodel. Twee opties:

- `--permission-prompt-tool` via een MCP-server die de bestaande TeamBots-approval-flow aanroept.
- Bij "automatisch goedkeuren": `--dangerously-skip-permissions`. Dat is acceptabel, want de container is al geïsoleerd.

## 7. Azure DevOps

Het token van de gebruiker komt nu alleen in losse git-commando's terecht. Twee opties:

- De bestaande `scm`-tools aanbieden als MCP-server, met dezelfde goedkeuring.
- Of git-push buiten Claude Code laten lopen via de bestaande flow.

## 8. Resources

- `--memory 2g` is krap voor Claude Code met builds of tests. Per project instelbaar maken.

## Volgorde

1. Foundry-proxy, netwerkregel en Claude Code in het sandbox-image. Daarna handmatig
   `claude -p` testen in een container.
2. `kind`/`engine` op Bot, migratie, UI/API.
3. Coding-runner in `agent.py` (stream-json, sessies, stop).
4. Goedkeuringen via MCP en DevOps-integratie.
5. Resource-limieten per project.

## Besluiten (2026-11-23)

- Goedkeuring: zonder "automatisch goedkeuren" via `--permission-prompt-tool mcp__teambots__approve`, dus
  dezelfde goedkeuringskaart in de chat. Met "automatisch goedkeuren": `--dangerously-skip-permissions`.
- DevOps: de bestaande `scm_*`-tools via dezelfde MCP-server, met dezelfde goedkeuring. Het DevOps-token
  komt nooit in de container.
- Geheugen per project: alleen TeamBots-admins kiezen 2, 4 of 8 GB (Beheer). Standaard 2 GB.

## Uitwerking

- **Brug** (`app/bridge.py`): een tweede HTTP-server in het app-proces op poort 8091, gepubliceerd op
  alleen `172.30.0.1` (gateway van tb-sandbox). Twee routes, verder niets:
  `POST /anthropic/v1/messages` (proxy naar Foundry met het MI-token, alleen Claude-deployments, streaming)
  en `POST /mcp` (MCP over HTTP: `approve` en de `scm_*`-tools). Toegang met een token per beurt dat
  vervalt als de beurt klaar is.
- **Netwerk**: `sandbox-net.sh` laat van br-tbsandbox alleen tcp/8091 naar de app door, plus antwoordverkeer.
- **Bot**: velden `kind` (`chat` | `coding`) en `engine` (`claude-code`). Een coding-bot heeft een
  Claude-deployment als model.
- **Runner** (`app/coding.py`): start `claude -p ... --output-format stream-json` op de achtergrond in de
  projectcontainer, schrijft naar `/tmp/tb-cc/<beurt>/out.jsonl` en leest dat elke seconde bij. Tool-gebruik
  wordt stappen in de chat, het resultaat het antwoord. Session-id per bot en chat (tabel `codingsession`)
  voor `--resume`. Stop = het proces killen.
- **Project**: veld `memory_gb`; sandboxd past een draaiende container aan met `docker update`.
