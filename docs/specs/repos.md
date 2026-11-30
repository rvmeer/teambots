# Repo's: Azure DevOps en GitHub

## Model
- Een project heeft één **repo-koppeling**; de bot alleen "Repo's gebruiken" ([002](../decisions/002-scm-provider-bij-project.md)).
- `ScmProvider` (`app/scm/base.py`) bevat per provider: REST-API, git-URL, auth-header, web-URL en teksten voor de bot. Tools, git-worker en goedkeuringen zijn gedeeld.
- Projectinstellingen → Leden toont per lid of de gekoppelde repo met diens eigen token bereikbaar is (`GET /api/projects/{id}/scm/members-check`): *geen repo-toegang* met reden, of *repo-toegang onbekend* als TeamBots geen geldig token heeft (opnieuw inloggen of GitHub koppelen).

## Azure DevOps
- Organisatie standaard `ictnv` (`TB_DEVOPS_ORG`); koppeling = één DevOps-project.
- Token: gedelegeerd Entra-token van de aanspreker (`user_impersonation`; smallere scopes staan op de roadmap).
- Rechtenfouten (zoals TF401019) geeft TeamBots ongewijzigd door; meestal mist het account van de persoon access level Basic of repo-rechten. Een uitleg per voorwaarde (zoals bij GitHub) is er nog niet.

## GitHub ([003](../decisions/003-github-app-tokens-per-persoon.md))
- Koppeling = account of organisatie + gekozen repo's; alleen repo's in de installatie van de App.
- Elke persoon koppelt één keer zijn GitHub-account; 401 → kaart "Koppel GitHub"; 403/404 → bot legt uit welke voorwaarde ontbreekt.
- Eenmalige setup per omgeving staat in [../operations/github-app.md](../operations/github-app.md).

## Git-worker
Clone/fetch/push draaien in een kortlevende container met het token via stdin, zonder hooks of config uit de repo. Met goedkeuringen aan (`TB_APPROVALS=1`) vraagt een push naar `main`/`master` altijd goedkeuring.
