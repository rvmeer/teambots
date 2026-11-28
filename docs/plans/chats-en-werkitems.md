# Plan: chats en werkitems, vervolg

Advies uit chat #62 (opus, 28-11-2026). Stap 1 en 2 zijn gebouwd: [besluit 025](../decisions/025-chats-en-werkitems.md), [spec](../specs/werkitems.md). Keuzes van Koen: na de merge direct Done; niet elke chat krijgt een item; OKR-items vallen erbuiten.

Nog te bouwen, elk een eigen PR:
3. **Besluiten terugschrijven**: na een besluit of merge zet de bot een korte samenvatting als comment bij het item, met link naar de chat. (De statusregel in de geschiedenis is er al.)
4. **Roadmap op één plek**: de roadmap in de README wordt een link naar de DevOps-query, of wordt daaruit gegenereerd.
5. **Wekelijkse controle** (via de geplande opdrachten, [geplande-opdrachten.md](geplande-opdrachten.md)): chats zonder item met veel werk, items die 30 dagen niet veranderden, gemergde PR's met een open item; bij archiveren van een chat met een open item voorstellen het te sluiten.
6. **Herleidbaarheid**: als `TurnLink` er komt (plan herleidbaarheid), de koppeling chat ↔ item daarin opnemen, zodat ook beurt → PR → item te volgen is.
