# Diagrammen

Elk diagram is een `.drawio` (te openen in de draw.io-editor in TeamBots) met een `.png` ernaast. De bron staat in `src/` (Python + Pillow): `python3 src/gen_<naam>.py <naam>` maakt beide opnieuw. Wie een diagram in de editor bewerkt, moet het generatorscript niet meer draaien (of het script bijwerken), anders gaan wijzigingen verloren.

| Diagram | Gebruikt in |
|---|---|
| [architectuur](architectuur.drawio) | [architecture/overzicht.md](../architecture/overzicht.md) |
| [beurt](beurt.drawio) | [architecture/beurt.md](../architecture/beurt.md) |
| [project-pod](project-pod.drawio) | [architecture/sandbox-en-netwerk.md](../architecture/sandbox-en-netwerk.md) |
| [uitrol](uitrol.drawio) | [operations/uitrollen.md](../operations/uitrollen.md) |
| [compute-loskoppelen](compute-loskoppelen.drawio) | [decisions/019](../decisions/019-compute-loskoppelen.md) |
| [endpoints](endpoints.drawio) | [architecture/endpoints.md](../architecture/endpoints.md) |
