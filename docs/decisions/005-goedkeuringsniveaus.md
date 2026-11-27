# Besluit 005: drie niveaus van goedkeuring

- **Status:** genomen (ontwerp 20-11; aangevuld door Ralf 23-11, chat #6; `TB_APPROVALS` in PR 97681)
- **Code:** `app/tools.py` (`needs_approval`), `app/scm/tools.py`, `app/bridge.py`

| Niveau | Wanneer vragen | Tools |
|---|---|---|
| `never` | nooit | `read_file`, `list_files`, `view_image`, `list_chats`, `read_chat`, `post_chat`, `scm_clone`, `scm_fetch`, `scm_api` GET |
| `default` | tenzij de bot "Commando's automatisch goedkeuren" aan heeft | `run_command`, `write_file`, tools van Claude Code |
| `always` | ook met auto-goedkeuren | `scm_push`, `scm_api` POST/PUT/PATCH/DELETE |

## Besluit
- Schrijven naar DevOps/GitHub gebeurt met het token van de aanspreker, dus vraagt **altijd** diens goedkeuring; de bot-vlag kan dat niet overrulen.
- **"Altijd toestaan"** op een kaart onthoudt de keuze per bot en chat; voor tools van niveau `always` ook per persoon (`app/agent.py`, `app/tools.py`).
- Per persoon per bot: **"Mijn pushes naar feature-branches automatisch toestaan"**. Een push naar `main`/`master` vraagt altijd, zonder knop "Altijd toestaan".
- `TB_APPROVALS=1` zet goedkeuringen aan; standaard (code) uit, in productie aan. *Open punt: definitieve standaard.*
- Een coding-bot wacht op een kaart via de MCP-bridge; `MCP_TOOL_TIMEOUT` is verhoogd zodat een late klik nog telt.
