# Repo's: Azure DevOps en GitHub

## Model
- Een project heeft één **repo-koppeling**; de bot alleen "Repo's gebruiken" ([002](../decisions/002-scm-provider-bij-project.md)).
- `ScmProvider` (`app/scm/base.py`) bevat per provider: REST-API, git-URL, auth-header, web-URL en teksten voor de bot. Tools, git-worker en goedkeuringen zijn gedeeld.

## Azure DevOps
- Organisatie standaard `ictnv` (`TB_DEVOPS_ORG`); koppeling = één DevOps-project.
- Token: gedelegeerd Entra-token van de aanspreker (`user_impersonation`; smallere scopes staan op de roadmap).
- Rechtenproblemen (TF401019) wijzen op het account van de persoon (access level Basic, repo-security).

## GitHub ([003](../decisions/003-github-app-tokens-per-persoon.md))
- Koppeling = account of organisatie + gekozen repo's; alleen repo's in de installatie van de App.
- Elke persoon koppelt één keer zijn GitHub-account; 401 → kaart "Koppel GitHub"; 403/404 → bot legt uit welke voorwaarde ontbreekt.
- Eenmalige setup per omgeving staat in [../operations/github-app.md](../operations/github-app.md).

## Git-worker
Clone/fetch/push draaien in een kortlevende container met het token via stdin, zonder hooks of config uit de repo. Push naar `main`/`master` vraagt altijd goedkeuring.
