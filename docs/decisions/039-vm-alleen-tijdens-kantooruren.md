# Besluit 039: de VM draait alleen tijdens kantooruren

- **Status:** genomen (Ralf, chat *kosten*, 02-12-2026; AB#333072)
- **Code:**
  - `infra/main.bicep`: `autoShutdown`, `autoStart` en `autoStartVm`;
  - `scripts/deploy.sh`: start de VM voor een uitrol.

## Probleem
De VM (Standard_D4as_v5) kost ongeveer €138 per maand als hij altijd aan staat. Dat is ruim 70% van de kosten van de deployment zonder Foundry. 's Avonds en 's nachts gebruikt niemand TeamBots.

## Besluit
1. **Stoppen om 18:00:** de auto-shutdown van Azure (`Microsoft.DevTestLab/schedules`) zet de VM elke dag om 18:00 uit en geeft hem vrij (deallocate). Er zijn dan geen compute-kosten.
2. **Starten om 09:00:** de Logic App `logic-teambots-start` start de VM elke dag om 09:00. Daarvoor gebruikt hij zijn eigen managed identity, met de rol Virtual Machine Contributor op alleen deze VM. De containers starten vanzelf weer op (`restart: unless-stopped`).
3. **Tijden:** de tijden gelden in W. Europe-tijd, ook in de zomertijd. Je stelt ze in met `officeHoursEnabled`, `autoShutdownTime` en `autoStartHour`. Dit geldt elke dag, ook in het weekend.
4. **Uitrollen buiten kantooruren:** `deploy.sh` start een VM die uit staat. Na de uitrol zet het script hem weer uit, behalve als het dan al tussen 09:00 en 18:00 is.

## Gevolgen
- Dit bespaart ongeveer €80–90 per maand. De schijven, de backup en het IP blijven geld kosten.
- Tussen 18:00 en 09:00 is TeamBots niet bereikbaar.
  - Geplande opdrachten in die tijd worden overgeslagen (025).
  - Beurten die om 18:00 nog lopen, worden afgebroken en daarna hervat (021).
- De dagelijkse backup om 03:00 werkt ook op een VM die uit staat.
- Als je 's avonds toch moet werken, start je de VM met `az vm start -g rg-teambots -n vm-teambots` of in de portal. Om 18:00 de volgende dag gaat hij weer uit.
- De Logic App zit in `infra/`, dus volgens besluit 013 moet een Owner hem één keer zelf uitrollen.
