# Besluit 010: meerdere, gelijke eigenaars per project

- **Status:** genomen (Ralf, 24-11-2026, chat #24; PR 97502)
- **Code:** `app/access.py` (`set_owner`, `remove_member`), `app/api/projects.py`, `app/api/admin.py`

## Besluit
- Eigenaarschap staat in `Membership.role`; `Project.owner_id` betekent alleen "aangemaakt door".
- Alle eigenaars zijn gelijk en mogen elkaar terugzetten of verwijderen, **zolang er minstens één eigenaar overblijft** (409).
- **Alleen een bestaand lid** kan eigenaar worden (400); een uitnodiging maakt altijd een lid.
- Een TeamBots-admin past eigenaars aan via het beheerscherm, ook zonder lid te zijn; dat wordt gelogd. Een admin voegt geen leden toe.
