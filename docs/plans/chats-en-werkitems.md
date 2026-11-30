# Plan: chats en werkitems, vervolg

Advies uit chat #62 (opus, 28-11-2026). Keuzes van Koen: na de merge direct Done; niet elke chat krijgt een item; OKR-items vallen erbuiten.

Gebouwd ([besluit 029](../decisions/026-chats-en-werkitems.md), [spec](../specs/werkitems.md)):
1. Koppeling chat ↔ werkitem/issue, in beide richtingen (PR 97817).
2. Status volgt de PR's; melding bij archiveren met open item.
3. Besluiten terugschrijven met `work_item_note`.
4. Roadmap alleen in Azure DevOps; README en voorstellen.md verwijzen ernaar.
5. Wekelijks rapport `work_item_report`, via een geplande opdracht.

Nog te doen:
6. **Herleidbaarheid**: zodra `TurnLink` er is (plan herleidbaarheid, branch `bot/code/herleidbaarheid-stap1`), de koppeling chat ↔ item daarin opnemen, zodat beurt → PR → item te volgen is.
