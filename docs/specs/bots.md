# Bots

## Soorten
- **Chat-bot**: TeamBots' eigen tool-loop met een model uit AI Foundry `tandi-openai`: OpenAI-deployments via chat completions, Sol-modellen via de Responses API (alleen daar met tools), Claude via de Anthropic Messages API. Met `TB_GITHUB_MODELS=1` kan een **persoonlijke bot** ([031](../decisions/031-persoonlijke-bots.md)) GitHub-modellen (`github:<publisher>/<model>`) van het eigen GitHub-account gebruiken ([030](../decisions/030-github-models-op-eigen-account.md)); alleen de eigenaar ziet en spreekt hem aan.
- **Coding-bot**: Claude Code in de projectcomputer, zie [coding-bots.md](coding-bots.md). De keuze blijft zichtbaar ([besluit 006](../decisions/006-chat-en-coding-bots-apart.md)).

## Instellingen per bot
Naam/`@handle`, instructies, model, "Commando's automatisch goedkeuren", "Repo's gebruiken" ([002](../decisions/002-scm-provider-bij-project.md)), en per persoon "Mijn pushes naar feature-branches automatisch toestaan".

## Tools
| Tool | Wat | Goedkeuring |
|---|---|---|
| `run_command` | Shell in de eigen tmux-sessie (per bot per chat) | default |
| `read_file`, `list_files`, `view_image` | Lezen in `/workspace` | never |
| `write_file` | Schrijven in `/workspace` | default |
| `use_skill`, `skill_manage` | Eigen skills laden; skills maken, aanpassen, verwijderen ([skills.md](skills.md)) | use never, manage default |
| `list_chats`, `read_chat` | Andere chats van het project lezen (alleen tekst) | never |
| `post_chat` | Bericht in een andere chat, met "bot, namens X, vanuit #chat" | never |
| `request_secret` | Om een geheim vragen met een kaart in de chat ([024](../decisions/024-projectgeheimen.md)) | never |
| `schedule_create`, `schedule_list`, `schedule_delete` | Geplande opdrachten ([025](../decisions/025-geplande-opdrachten.md)) | create always, list never, delete default |
| `browser_open`, `browser_click`, `browser_type`, `browser_press`, `browser_snapshot`, `browser_screenshot`, `screen` | Browser en scherm van de projectcomputer | snapshot never; screenshot never zonder `url`, default met `url`; de rest default |
| `drawio_render` | Een `.drawio` als PNG renderen en bekijken | never |
| `link_work_item`, `work_item_report`, `work_item_note` | Werkitems bij de chat ([werkitems.md](werkitems.md)) | link en report never, note default |
| `scm_api`, `scm_clone`, `scm_fetch`, `scm_push` | Repo's, PR's, work items, pipelines | GET/clone/fetch never; schrijven en push always (een push naar `main`/`master` vraagt altijd, zonder "Altijd toestaan") |

Goedkeuringen gelden alleen met `TB_APPROVALS=1`: standaard uit, sinds 30-11-2026 ook in productie (`scripts/deploy.sh`) (dan mag elke actie zonder kaart). Een `always`-tool vraagt niet opnieuw als dezelfde persoon in die chat "Altijd toestaan" koos, of voor pushes naar feature-branches "Mijn pushes automatisch toestaan" aanzette (`app/tools.py`). Beurten die via spraak starten (`Turn.voice`) vragen nooit om goedkeuring ([spraak.md](spraak.md)).

Zie [besluit 005](../decisions/005-goedkeuringsniveaus.md) en [besluit 011](../decisions/011-bots-lezen-en-posten-in-andere-chats.md).

## Gedrag
- Een bot ziet alleen de chat waarin hij is aangesproken, plus wat hij met `read_chat` ophaalt. Hij onthoudt niets tussen chats; gedeeld zijn alleen `/workspace` en de repo's.
- Een bot werkt alleen als hij wordt aangesproken: met een getypt bericht, door een andere bot, of door een geplande opdracht die als gewoon bericht in de chat komt ([025](../decisions/025-geplande-opdrachten.md)).
