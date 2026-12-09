# Besluit 015: observability met OpenTelemetry naar Application Insights, zonder chatinhoud

- **Status:** genomen (Ralf, 24-11, chat #17 logging). App-deel op `main`, infra tijdelijk teruggedraaid (zie Gevolgen).
- **Code:** `app/telemetry.py`, `infra/main.bicep` (branch `infra/observability`), `scripts/deploy.sh`
- **PR:** 97707 (feature), 97708 (infra even terug)
- **Uitwerking:** [operations/observability.md](../operations/observability.md)

## Context
Er waren alleen 8 `logging.exception`-aanroepen en de standaard access-log van uvicorn. Docker-logs op de VM zijn niet in te zien (SSH dicht) en verdwijnen na rotatie. LLM-duur, tokens, tool-aanroepen, goedkeuringen en de wachtrij van coding-runs waren onzichtbaar.

## Besluit
- **OpenTelemetry** via de Azure Monitor-distro (`azure-monitor-opentelemetry`), rechtstreeks naar **Application Insights** `appi-teambots` met Log Analytics `log-teambots` in `rg-teambots`. Geen eigen OTel Collector zolang er één VM is. Later kan er een collector tussen voor een andere backend, zonder codewijziging.
- Inloggen met de **managed identity** van de VM; `DisableLocalAuth: true`, dus geen ingestion-keys.
- **Privacy:** geen chatinhoud, prompts, toolargumenten of query strings. Alleen id's, namen, aantallen en duur.
- Eigen spans: `turn`, `chat <model>` (tokens), `execute_tool <tool>`, `approval <tool>`, coding-runs. Metrics voor turns, tokens, tools, open goedkeuringen en wachttijden.
- Zonder connection string (lokaal, tests) wordt er niets verstuurd.

## Gevolgen
- PR 97707 wijzigde `infra/`, dus de pipeline stopte met uitrollen ([besluit 013](013-infra-wijziging-stopt-pipeline.md)). Met 97708 is de infra er even uitgehaald, zodat de app weer uitrolt. **Er komt nu nog geen telemetrie binnen.**
- Aanzetten: een Owner draait `./scripts/deploy.sh` lokaal en merget daarna `infra/observability`.
- Nog open: alerts, dashboard (workbook) en fase 2 (OTel van Claude Code via de bridge, VM-logs via Azure Monitor Agent).
