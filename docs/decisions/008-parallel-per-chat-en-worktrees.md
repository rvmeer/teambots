# Besluit 008: parallel werken per chat, met een worktree per chat

- **Status:** genomen (Ralf, 23-11-2026, chat #6; fase 1 gemerged)
- **Code:** `app/agent.py`, `app/coding.py`, `sandbox/tb-worktree`
- **Plan:** `/workspace/docs/plan-parallelle-coding-bots.md`

## Besluit
- Eén lock **per bot per chat**: binnen een chat op volgorde, verschillende chats parallel.
- Instelling **"Coding-runs tegelijk"** (`max_parallel_coding`, 1–6) per project; **alleen de eigenaar** wijzigt. Advies volgt het geheugen: 2 GB → 1, 4 GB → 2, 8 GB → 4 (≈1,5 GB en 1 CPU per run + 1 GB basis). Een wachtende beurt toont "wacht op vrije plek".
- `tb-worktree <repo> [branch]` geeft elke chat een eigen git worktree op `bot/<handle>/<beschrijving>` (beschrijvende branchnamen, chat #39). Git weigert dezelfde branch twee keer.
- Stop-knop per chat; CPU's gaan mee met het geheugen (admins kiezen 2/4/8 GB); pids-limiet 1024.

## Later (fase 2)
Doortypen tijdens een beurt: een klein model bepaalt of een nieuw bericht *stop*, *toevoegen* of *erna* betekent (idee Koen).
