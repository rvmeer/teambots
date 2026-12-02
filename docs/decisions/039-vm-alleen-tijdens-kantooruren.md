# Besluit 039: de VM draait alleen tijdens kantooruren op werkdagen

- **Status:** genomen (Ralf, chat *kosten*, 02-12-2026; AB#333072)
- **Code:**
  - `infra/main.bicep`: `autoShutdown`, `autoStart` en `autoStartVm`;
  - `scripts/deploy.sh`: start de VM voor een uitrol.

## Probleem
De VM (Standard_D4as_v5) kost ongeveer €138 per maand als hij altijd aan staat. Dat is ruim 70% van de kosten van de deployment zonder Foundry. 's Avonds en 's nachts gebruikt niemand TeamBots.

## Besluit
1. **Stoppen om 18:00:** de auto-shutdown van Azure (`Microsoft.DevTestLab/schedules`) zet de VM elke dag om 18:00 uit en geeft hem vrij (deallocate). Er zijn dan geen compute-kosten.
2. **Starten om 09:00 op werkdagen:** de Logic App `logic-teambots-start` start de VM van maandag tot en met vrijdag om 09:00. In het weekend blijft hij uit (Ralf, 02-12). Daarvoor gebruikt hij zijn eigen managed identity, met de rol Virtual Machine Contributor op alleen deze VM. De containers starten vanzelf weer op (`restart: unless-stopped`).
3. **Tijden:** de tijden gelden in W. Europe-tijd, ook in de zomertijd. Je stelt ze in met `officeHoursEnabled`, `autoShutdownTime` en `autoStartHour`. De shutdown draait elke dag, zodat een VM die iemand in het weekend handmatig start om 18:00 ook weer uitgaat.
4. **Uitrollen buiten kantooruren:** `deploy.sh` start een VM die uit staat. Na de uitrol zet het script hem weer uit, behalve als het dan al een werkdag tussen 09:00 en 18:00 is.

## Gevolgen
- Dit bespaart ongeveer €100 per maand (de VM draait ~195 van de ~730 uur). De schijven, de backup en het IP blijven geld kosten.
- Tussen 18:00 en 09:00 en in het weekend is TeamBots niet bereikbaar.
  - Geplande opdrachten in die tijd worden overgeslagen (025).
  - Beurten die om 18:00 nog lopen, worden afgebroken en daarna hervat (021).
- De dagelijkse backup om 03:00 werkt ook op een VM die uit staat.
- Als je 's avonds toch moet werken, start je de VM met `az vm start -g rg-teambots -n vm-teambots` of in de portal. Om 18:00 gaat hij weer uit.
- De Logic App zit in `infra/`, dus volgens besluit 013 moet een Owner hem één keer zelf uitrollen.
