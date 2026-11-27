# Besluit 004: een bot handelt namens wie hem aanspreekt

- **Status:** genomen (ontwerp 20-11-2026; uitgebreid in `fix/acting-person`, PR 97494; bots-sturen-bots in PR 97704)
- **Code:** `app/agent.py`, `app/people.py`, `app/scm/tools.py`

## Besluit
- DevOps- en GitHub-acties lopen met het **gedelegeerde token van de aanspreker**. Commits, PR's en work items staan op diens naam; de bot kan nooit meer dan die persoon.
- **Goedkeuringen** gaan naar de aanspreker.
- **Wie een vraag beantwoordt, handelt.** Stelt een bot een vraag aan `@persoon`, dan gaat diens volgende bericht in die chat (binnen 72 uur) terug naar de bot. In die beurt keurt de antwoorder goed en lopen DevOps/git met diens token. De taak blijft van de oorspronkelijke opdrachtgever.
- **Een bot die een andere bot start** (via `@handle` in een antwoord of via `post_chat`) laat die bot werken voor **dezelfde persoon**. Een keten stopt nadat bots elkaar 5 keer gestart hebben (`MAX_BOT_CHAIN`); een bot start zichzelf niet.

## Gevolgen
- Rechtenproblemen (bijv. TF401019) liggen altijd bij het account van de persoon, niet bij de bot.
- De audit trail in DevOps/GitHub toont de echte persoon.
