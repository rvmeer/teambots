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
