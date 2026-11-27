# Besluit 019 (voorstel): website en projectcomputers loskoppelen

- **Status:** **voorgesteld**, wacht op keuzes van Koen (26-11, chat #37 Vps)
- **Bron:** `/workspace/docs/voorstel-compute-loskoppelen.md` (volledig voorstel met kosten)
- **Raakt:** `app/sandbox`, `app/sandboxd.py`, `infra/`, projectinstelling `compute_target` (nieuw)

![Compute loskoppelen](../diagrams/compute-loskoppelen.png)
[compute-loskoppelen.drawio](../diagrams/compute-loskoppelen.drawio)

## Context
Alles draait op één VM (D4as_v5, 4 vCPU, 16 GB) die altijd aan staat: website, `sandboxd` en alle projectcontainers. Goed voor de afscherming, duur in kosten (ruwweg €160/maand). De app praat al via één koppeling met `sandboxd`, dus die kan ook een andere host aanspreken.

## Opties
| Optie | Voordeel | Nadeel |
|---|---|---|
| **A1. Aparte sandbox-VM die uitgaat bij stilte** (advies, ~€95/maand) | Minste ombouw, zelfde afscherming, data blijft op de disk | Koude start VM 60–90 s |
| A2. Azure Container Instance per project | Hyper-V-isolatie per project | Trage opslag voor git/`node_modules` |
| A3. Container Apps Dynamic Sessions | Kost niets bij stilstand | Grote ombouw (SQLite → Postgres), terminals passen slecht |
| A4. AKS | Goede isolatie | Te veel beheer voor deze schaal |
| H. Hetzner-server, altijd aan (€15–35/maand) | Goedkoop, container start in ~2 s | Code buiten Azure (wel EU); tunnel (WireGuard) nodig |

Een container start in 1–3 s; de minuut wachttijd komt alleen van een uitgeschakelde VM. Te beperken met vooraf opstarten (bij inloggen of chat openen) of een schema (werkdagen 08–18).

## Voorstel
1. Website en containers op aparte VM's in hetzelfde VNet.
2. Containers stoppen na ~5 min stilte (nooit midden in een opdracht; coding-bots die op goedkeuring wachten max. 30 min), sandbox-VM na 15 min zonder containers. De site toont "projectcomputer wordt gestart…".
3. Projectinstelling `compute_target`, alleen door admins te wijzigen.
4. Hetzner als tweede doel. 5. Later eventueel ACI als derde.

## Open beslissingen (@koen)
1. Mag projectcode naar Hetzner, en bepalen admins dat per project?
2. Vooraf opstarten, een schema, of allebei?
3. Mag de sandbox-VM een Spot-VM zijn?

Past bij [besluit 001](001-project-pod.md): de project-pod is de eenheid die op elk doel kan draaien.
