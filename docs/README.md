# Documentatie TeamBots

Stand: `main` op 29-11-2026 (5ec2759). De [README](../README.md) in de root is de korte kennismaking; hier staat de uitwerking.

| Map | Wat | Begin bij |
|---|---|---|
| [architecture/](architecture/README.md) | **Design**: hoe het in elkaar zit, met diagrammen | [overzicht](architecture/overzicht.md) |
| [specs/](specs/README.md) | **Specs**: wat elke feature doet en waarom, regels, code | [wat en waarom](specs/wat-en-waarom.md) |
| [decisions/](decisions/README.md) | **Besluiten** (ADR's) uit de chats, met datum en chat | [index](decisions/README.md) |
| [specs/voorstellen.md](specs/voorstellen.md) | **Voorstellen**: wat ontworpen is maar nog niet gebouwd | — |
| [operations/](operations/README.md) | **Beheer**: uitrollen, configuratie, GitHub App, observability | [uitrollen](operations/uitrollen.md) |
| [plans/](plans/) | **Plannen**: nog niet (helemaal) gebouwd of geparkeerd; per plan staat de stand bovenaan | [modelselector](plans/model-router.md) |
| [diagrams/](diagrams/README.md) | Alle `.drawio` + `.png` en hun generatoren | [endpoints](architecture/endpoints.md) |
| [superpowers/](superpowers/) | Historisch: het oorspronkelijke ontwerp (20-11) en bouwplannen | — |
| [vergelijking-teambots-openshell.md](vergelijking-teambots-openshell.md) | Vergelijking met OpenShell als sandboxlaag | — |

![Architectuur](diagrams/architectuur.png)

## Afspraken
- Een nieuwe ontwerpkeuze uit een chat wordt een besluit in `decisions/` (volgend nummer); een nieuwe feature krijgt of wijzigt een spec.
- Diagrammen altijd als `.drawio` met PNG ernaast, gelinkt vanuit de md.
- Roadmap: Epic [333053](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333053) in Azure DevOps.
