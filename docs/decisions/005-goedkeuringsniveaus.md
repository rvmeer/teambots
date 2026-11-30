# Besluit 005: drie niveaus van goedkeuring

- **Status:** genomen (ontwerp 20-11; aangevuld door Ralf 23-11, chat #6; `TB_APPROVALS` in PR 97681)
- **Code:** `app/tools.py` (`needs_approval`), `app/scm/tools.py`, `app/bridge.py`

| Niveau | Wanneer vragen | Tools |
|---|---|---|
| `never` | nooit | `read_file`, `list_files`, `view_image`, `list_chats`, `read_chat`, `post_chat`, `scm_clone`, `scm_fetch`, `scm_api` GET, `request_secret`, `schedule_list`, `link_work_item`, `work_item_report`, `browser_snapshot`, `drawio_render`, `browser_screenshot` zonder `url` |
| `default` | tenzij de bot "Commando's automatisch goedkeuren" aan heeft | `run_command`, `write_file`, `schedule_delete`, `work_item_note`, `browser_open/click/type/press`, `screen`, `browser_screenshot` met `url`, tools van Claude Code |
| `always` | ook met auto-goedkeuren | `scm_push`, `scm_api` POST/PUT/PATCH/DELETE, `schedule_create` |

## Besluit
- Schrijven naar DevOps/GitHub gebeurt met het token van de aanspreker, dus vraagt **altijd** diens goedkeuring; de bot-vlag kan dat niet overrulen. Uitzondering: `work_item_note` (een korte notitie bij een gekoppeld werkitem) is `default`.
- **"Altijd toestaan"** op een kaart onthoudt de keuze per bot en chat; voor tools van niveau `always` ook per persoon (`app/agent.py`, `app/tools.py`).
- Per persoon per bot: **"Mijn pushes naar feature-branches automatisch toestaan"**. Een push naar `main`/`master` vraagt altijd, zonder knop "Altijd toestaan".
- Beurten die via spraak starten vragen nooit om goedkeuring ([spraak](../specs/spraak.md)).
- `TB_APPROVALS=1` zet goedkeuringen aan; standaard uit, sinds 30-11-2026 ook in productie (besluit Koen: de kaarten voor scm_api-schrijfacties hielden het werk op).
- Een coding-bot wacht op een kaart via de MCP-bridge; `MCP_TOOL_TIMEOUT` is verhoogd zodat een late klik nog telt.
