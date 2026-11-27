# Besluit 013: een wijziging in `infra/` stopt de automatische uitrol

- **Status:** genomen (Ralf; README *CI/CD*)
- **Code:** `azure-pipelines.yml`, `scripts/deploy.sh`

## Besluit
- Elke merge naar `main` draait tests en daarna `TB_APP_ONLY=1 scripts/deploy.sh` (images + app, geen Bicep/app-registratie/Key Vault).
- De pipeline-identiteit `id-teambots-deploy` (workload identity federation, Contributor op `rg-teambots`) kan geen rollen uitdelen. Daarom stopt de deploy als `infra/` afwijkt van de tag `teambots-infra-tree`; een **Owner** draait dan eerst `./scripts/deploy.sh` lokaal.
- Branch policy op `main`: dezelfde tests verplicht per PR.

## Gevolgen
Zolang de infra niet is uitgerold, rolt **niets** uit (zo gebeurd na PR 97707, 26-11).
