# Bots

## Soorten
- **Chat-bot**: TeamBots' eigen tool-loop met een model uit AI Foundry `tandi-openai`: OpenAI-deployments via chat completions, Sol-modellen via de Responses API (alleen daar met tools), Claude via de Anthropic Messages API. Met `TB_GITHUB_MODELS=1` kan een **persoonlijke bot** ([026](../decisions/026-persoonlijke-bots.md)) GitHub-modellen (`github:<publisher>/<model>`) van het eigen GitHub-account gebruiken ([025](../decisions/025-github-models-op-eigen-account.md)); alleen de eigenaar ziet en spreekt hem aan.
- **Coding-bot**: Claude Code in de projectcomputer, zie [coding-bots.md](coding-bots.md). De keuze blijft zichtbaar ([besluit 006](../decisions/006-chat-en-coding-bots-apart.md)).

## Instellingen per bot
Naam/`@handle`, instructies, model, "Commando's automatisch goedkeuren", "Repo's gebruiken" ([002](../decisions/002-scm-provider-bij-project.md)), en per persoon "Mijn pushes naar feature-branches automatisch toestaan".

## Tools
| Tool | Wat | Goedkeuring |
|---|---|---|
| `run_command` | Shell in de eigen tmux-sessie (per bot per chat) | default |
| `read_file`, `list_files`, `view_image` | Lezen in `/workspace` | never |
| `write_file` | Schrijven in `/workspace` | default |
| `list_chats`, `read_chat` | Andere chats van het project lezen (alleen tekst) | never |
| `post_chat` | Bericht in een andere chat, met "bot, namens X, vanuit #chat" | never |
| `scm_api`, `scm_clone`, `scm_fetch`, `scm_push` | Repo's, PR's, work items, pipelines | GET/clone/fetch never; schrijven en push always (een push naar `main`/`master` vraagt altijd, zonder "Altijd toestaan") |

Goedkeuringen gelden alleen met `TB_APPROVALS=1`: in productie aan via `scripts/deploy.sh`, in de code standaard uit (dan mag elke actie zonder kaart). Een `always`-tool vraagt niet opnieuw als dezelfde persoon in die chat "Altijd toestaan" koos, of voor pushes naar feature-branches "Mijn pushes automatisch toestaan" aanzette (`app/tools.py`).

Zie [besluit 005](../decisions/005-goedkeuringsniveaus.md) en [besluit 011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md).

## Gedrag
- Een bot ziet alleen de chat waarin hij is aangesproken, plus wat hij met `read_chat` ophaalt. Hij onthoudt niets tussen chats; gedeeld zijn alleen `/workspace` en de repo's.
- Een bot werkt alleen als hij wordt aangesproken: geen timers of achtergrondtaken (een scheduler staat op de wensenlijst, chat #29).
