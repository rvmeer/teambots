# Besluit 014: coding-bots kiezen een beschrijvende branchnaam

- **Status:** genomen (Koen, 26-11, chat #39 branch names)
- **Code:** `app/coding.py` (instructie voor coding-bots), `sandbox/tb-worktree`
- **PR:** branch `bot/code/descriptive-branch-names` (commits `64b97f7`, `0012e3a`), gemerged in `main`

## Context
Alle branches van coding-bots heetten `bot/code/chat-<id>`. In Azure DevOps zag niemand meer wat er op een branch stond.

## Besluit
- Een coding-bot maakt zijn worktree met `tb-worktree <repo> <branch>` en een naam die zegt wat het werk doet, bijvoorbeeld `bot/code/fix-login-timeout`.
- `bot/<handle>/chat-<id>` is alleen nog de terugvaloptie als er geen naam wordt meegegeven.
- De worktree-map blijft per chat: `work/chat-<id>/<repo>`. Alleen de branchnaam verandert.

## Meegenomen fix
In dezelfde branch zit `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`. Claude Code brak een MCP-aanroep af na 5 minuten stilte, ook als die aanroep op een goedkeuring wachtte (`MCP_TOOL_TIMEOUT` was al ruim). Daardoor mislukten pushes en PR's als niemand binnen 5 minuten op *Goedkeuren* klikte. Een "ja push" in de chat telt niet als goedkeuring. Alleen de goedkeuringskaart telt.

## Gevolgen
- Branches zijn in DevOps herkenbaar. Een chat kan meerdere branches hebben.
- Opruimen van worktrees bij het verwijderen van een chat werkt per chat-map, niet per branchnaam.
