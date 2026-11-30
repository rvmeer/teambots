# Besluit 003: GitHub via een GitHub App met tokens per persoon

- **Status:** genomen (Ralf/Koen, 24-11-2026, chat #1 en #22)
- **Code:** `app/scm/github.py`, `app/github_auth.py`, PR 97499

## Context
Bots moeten op GitHub werken op dezelfde manier als op DevOps: namens wie ze aanspreekt. Opties: een PAT, het installatietoken van een App (`[bot]`), of user-to-server-tokens van een App.

## Besluit
- **User-to-server-tokens van een GitHub App.** Iedereen koppelt één keer zijn eigen GitHub-account ("Koppel GitHub"). Tokens worden versleuteld per persoon opgeslagen en automatisch vernieuwd.
- **Geen PAT en geen private key.** Alleen `teambots-github-client-id`, `teambots-github-app-slug` en `teambots-github-client-secret` in Key Vault. Zonder die secrets is GitHub onzichtbaar.
- De App staat op **"Any account"**, zodat elke organisatie hem kan installeren. Eén App per TeamBots-omgeving. Eigenaar nu: het persoonlijke GitHub-account van Ralf van Meer (overdraagbaar naar een organisatie).
- Een bot werkt alleen op de repo's die aan het project gekoppeld zijn.

## Gevolgen
- Effectieve rechten = het kleinste van: repo in de installatie, permissies van de App, rechten van de persoon zelf.
- Een 401 toont opnieuw de "Koppel GitHub"-kaart; 403/404 vertelt welke voorwaarde ontbreekt. SAML-SSO-organisaties vereisen een geautoriseerd token.
- Het installatietoken (`[bot]`) is bewaard voor later, voor routines zonder aanspreker.
