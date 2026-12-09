# Besluit 006: chat-bots en coding-bots blijven apart

- **Status:** genomen (Ralf, 26-11-2026, chat #1). Vervangt het voorstel "één soort bot" (work item 333062).
- **Code:** `db.Bot.kind` (`chat` | `coding`), `app/agent.py`, `app/coding.py`

## Context
Koen wilde niet hoeven kiezen tussen chat en coding: een chat-bot zou codewerk zelf doorgeven aan Claude Code.

## Besluit
De keuze chat/coding blijft zichtbaar in het bot-scherm. Er komen meer coding-engines (Claude Code, opencode, Copilot CLI); met aparte coding-bots kies je de engine expliciet, net zoals je een bot kiest, in plaats van dat die keuze verstopt zit in een chat-bot.

## Gevolgen
- Het veld `engine` bestaat al (`db.Bot.engine`, nu altijd `claude-code`); later kies je daar de engine.
- README-roadmap en work item 333062 moeten dit besluit nog weergeven.
