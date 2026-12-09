# Besluit 009: automatische @mention met een beslismodel (beta)

- **Status:** genomen (Ralf, 25-11-2026, chat #27; PR 97549 en 97640)
- **Code:** `app/router.py`, `app/decision.py`, `app/eval_router.py`

## Besluit
- Model: **Microsoft-Decision-1.1**, deployment `router-decision` op `tandi-openai` (DataZoneStandard, Sweden Central). Eigen aanroep naar `/providers/microsoft/v1/systemone`, niet via de LLM-client; Entra-token van de app.
- Eén `choice`-vraag `ontvanger`: elke handle is een optie (de auteur niet), plus fallback `_algemeen`.
- Alleen bij een bericht zonder @, zonder open vraag van een bot, en als het project het aan heeft.
- **Standaard uit, per project aan door een eigenaar** (beta).
- Mention toevoegen als: kans ≥ 0,75 (persoon) of ≥ 0,85 (bot), en ≥ 0,2 voor op nummer twee, binnen 3 s. Bij fout/time-out gaat het bericht gewoon door.
- **Bij twijfel een keuzebalk** voor de schrijver: "Bedoelde je @…?" (opties ≥ 25 %, max 3), zodat je snel ziet dat niemand reageert. Bij het **eerste bericht van een chat** komt de keuzebalk altijd, met de 3 meest waarschijnlijke ontvangers, zonder 25 %-drempel en ook als het model `_algemeen` kiest; zonder antwoord van het model eerst de bots (`app/router.py`).
- Ijken met `python -m app.eval_router` (en `--smoke`).
