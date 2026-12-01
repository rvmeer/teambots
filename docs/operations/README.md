# Beheer

| Document | Inhoud |
|---|---|
| [uitrollen.md](uitrollen.md) | Lokaal draaien, tests, `deploy.sh`, CI/CD, VM-beheer (in het Engels, uit de README) |
| [self-host.md](self-host.md) | TeamBots op een eigen server: Hetzner/VPS, Coolify, Dokploy, Synology, Unraid; login, persoonlijke Copilot-bots en installatiechecklist (`deploy/selfhost/`) |
| [configuratie.md](configuratie.md) | Omgevingsvariabelen en secrets |
| [inloggen-google-github.md](inloggen-google-github.md) | Inloggen met Google en GitHub naast Microsoft: registreren, secrets, wie er binnen mag |
| [github-app.md](github-app.md) | GitHub App registreren, secrets, installeren per organisatie |
| [observability.md](observability.md) | Traces, metrics, logs en queries in Application Insights |
| [organisatie-instances.md](organisatie-instances.md) | Fleet-register, operator-owned SSH-targets, digest-gepinde Compose-releases, gatewayprovisioning en fleet-pipeline |

Bekende valkuilen (26-11):
- Na een merge die `infra/` wijzigt rolt niets meer uit tot een Owner `./scripts/deploy.sh` lokaal draait.
- Twee deploys tegelijk geven op de VM "Run command extension execution is in progress": wachten en de pipeline opnieuw starten.
- Een push of PR van een coding-bot wacht op de goedkeuringskaart, maximaal 90 minuten (`MAX_MINUTES`); een "ja" in de chat telt niet ([014](../decisions/014-beschrijvende-branchnamen.md)).
