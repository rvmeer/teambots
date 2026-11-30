# Spraak (beta)

Praten met een bot in een chat, als een telefoongesprek. Een spraakmodel (GPT-Live) luistert en praat; het echte werk doet de bot in een gewone beurt in de chat. Voor leden van projecten waar een TeamBots-admin spraak heeft aangezet, bijvoorbeeld onderweg of handsfree.

## Waarom

- **Vraag:** @koen wilde met bots kunnen praten (chat *voice 2 voice model* [2529]). Spraak stond al als open punt in het ontwerp (chat *azure to github?* [920]).
- **Open-source modellen afgewezen:** Qwen3-Omni, Moshi en vergelijkbare modellen zijn zwak in het Nederlands en staan niet in de Foundry-catalogus; zelf hosten vraagt GPU's die de projectcomputer niet heeft ([2533], [2545]).
- **Gesloten diensten vergeleken** ([2545], [2550], [4801]): Grok Voice was het snelst maar zonder officieel Nederlands, EU-regio of Azure; Gemini Live draait niet op Azure; Azure Voice Live is sterk in het Nederlands, maar de beurtdetectie ondersteunt nog geen Nederlands. Metingen met zes Nederlandse testvragen ([5087], [5478]): gpt-realtime-2.1 1,5 tot 2,0 s tot het eerste geluid (~$0,065/min), de mini-variant 1,0 tot 1,6 s (~$0,019/min, inhoudelijk zwakker), **gpt-live-1 ~0,7 s en het natuurlijkst** (~$0,05/min sessietijd, ook stilte, plus de bot). Gekozen: gpt-live-1, op Azure in de eigen Foundry-resource.
- **Geen extra model ertussen.** GPT-Live kan een vraag zelf naar een model sturen (*Responses-delegatie*) of aan de client teruggeven (*client-delegatie*). Gekozen is client-delegatie: TeamBots geeft de vraag aan de bot zelf, met zijn eigen model, instructies, tools en chatgeschiedenis. GPT-Live is daarmee alleen "mond en oren" ([6207], [6211]). Alles wat de bot doet, staat zo gewoon in de chat.
- **Zonder goedkeuring.** Wie praat, kan niet op een kaart klikken. @koen besliste: een beta-optie die een admin aanzet, en via spraak "mag de bot alles zonder goedkeuring" ([6212], 27-11). Dat geldt ook voor coding-bots en pushes naar `main` ([6485]).
- **De key niet in de browser.** De audio loopt via een websocket door de app, die met GPT-Live praat. De browser krijgt nooit een key of token.

## Wat het doet

### Aanzetten

- Alleen een TeamBots-admin zet spraak aan, per project: **Beheer** > vinkje *Spraak (beta)* (`Project.voice_beta`, `PATCH /api/admin/projects/{id}`).
- Het project meldt het als `voice.enabled`. Dan staat er een 🎙-knop naast 📎 in de composer. Onder **Instellingen** van het project staat of spraak aan staat en dat een admin het aanzet.

### Een gesprek

1. **Bot kiezen.** 🎙 kiest de bot die in de getypte tekst met `@` genoemd staat, anders de enige bot van het project, anders een bot uit een lijstje. Boven dat lijstje staat waarom: je kiest de bot die je vragen en opdrachten oppakt, niet het spraakmodel. GPT-Live verzorgt het luisteren en spreken; de gekozen bot gebruikt zijn eigen model en tools.
2. **Verbinden.** De browser vraagt om de microfoon (met de echo-onderdrukking, ruisonderdrukking en volumeregeling van de browser) en opent `ws /api/chats/{chat}/voice/ws?bot={id}`. Boven de composer staat een balk met de bot, de status (*verbinden…*, *luistert*, *<bot> is bezig…*), ondertitels van wat je zei en wat GPT-Live zegt, en **Ophangen**.
3. **De app** start een sessie bij GPT-Live met instructies: spreek Nederlands tenzij de gebruiker een andere taal spreekt, houd het kort, doe zelf alleen begroeten, doorvragen en bevestigen, delegeer elke vraag of opdracht, vat het resultaat samen zonder opmaak, lijstjes of code, en verzin geen inhoudelijke antwoorden. Stem: `TB_VOICE_VOICE`.
4. **Luisteren en praten.** De browser stuurt PCM16 mono 24 kHz in blokken van 0,1 s; de app zet ze door. GPT-Live doet de beurtwisseling zelf en stuurt continu audio terug, ook stilte. De browser speelt die af en laat de buffer nooit meer dan 1 s achterlopen.
5. **Delegeren.** Wil GPT-Live iets van de bot, dan wacht de app 0,8 s op de laatste woorden van het transcript en zet wat de persoon zei als **hun bericht** in de chat: `@bot <tekst>` met 🎙 (`meta.via.client = "spraak"`). Is er niets verstaan, dan is de tekst "(niet verstaan)". Daarna start een gewone beurt van de bot met `Turn.voice = true`. In de geschiedenis van de bot staat zo'n bericht als "(via spraak)".
6. **Antwoord.** De app wacht tot de beurt klaar is en geeft het laatste tekst- of foutbericht van die beurt aan GPT-Live (`session.commentary.append`), dat het uitspreekt. Langer dan ~1800 tekens: de eerste 1800 tekens plus "Het volledige antwoord staat in de chat". Geen antwoord: "De bot gaf geen antwoord."; gestopt zonder bericht: "De bot is gestopt."; na 15 minuten: "Dit duurt langer dan verwacht; het antwoord komt in de chat."
7. **Ophangen** (of naar een andere chat gaan) sluit de verbinding, niet de beurten: die lopen door en hun antwoord komt gewoon in de chat.
8. **Ophangen via spraak.** Een korte laatste zin als "hang maar op" of "stop het gesprek" (max 8 woorden, `voice.wants_hangup`) beeindigt het gesprek: GPT-Live zegt "Tot ziens!", na 3 s sluit de app de sessie en de balk verdwijnt. Een langere zin die over ophangen gaat, telt niet. GPT-Live krijgt bij client-delegatie geen functies, dus de app leest zelf het transcript; zo'n zin wordt nooit een beurt van de bot (commit `ed04769`).

**De balk** toont een niveaumeter 🎤▮▮▮▯▯ met als tooltip de naam van de microfoon. Een klik erop kiest een andere microfoon; die keuze onthoudt de browser. Er komen meldingen bij geen geluid, microfoon uit, geluid uit in de browser, of geen antwoord binnen 10 s (commits `3b4f5d5`, `7980d80`).

Wat GPT-Live zelf zegt zonder te delegeren (smalltalk, bevestigen) komt niet in de chat. Meerdere delegaties in één gesprek kunnen tegelijk openstaan; ze komen als losse beurten in de wachtrij van die bot in die chat.

### Goedkeuringen

- Een beurt met `Turn.voice` vraagt nooit om goedkeuring, ook niet met `TB_APPROVALS=1`, ook niet voor `always`-tools (`scm_push`, schrijvende `scm_api`, `schedule_create`) en ook niet voor een push naar `main`/`master` (`tools.needs_approval` geeft direct `False`).
- Een coding-bot draait in zo'n beurt met `--dangerously-skip-permissions`, en zijn MCP-aanroepen via de bridge vragen ook niets.
- Beurten die een spraakbeurt verder in gang zet, erven dit niet: start de bot met `@anderebot` een andere bot, dan is dat een gewone beurt die wel om goedkeuring vraagt (zie [bots.md](bots.md)).

## Regels en randgevallen

- **Toegang:** de websocket weigert (code 1008) als de origin niet de eigen site is, de gebruiker geen lid is, spraak uit staat, de chat gearchiveerd is, of de bot niet (meer) bij het project hoort. De browser toont dan "Spraak staat niet aan voor dit project".
- **Wie handelt:** de spreker is de afzender van het bericht en handelt in de beurt ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md)): DevOps en git met diens token. Elk gesproken bericht noemt de bot met `@`, dus het is een nieuwe taak en sluit open vragen van die bot aan de spreker.
- **Geen transcript:** delegeert GPT-Live zonder dat er tekst van de persoon binnenkomt (de app wacht max 4 s), dan vraagt het om te herhalen; de bot krijgt geen lege opdracht.
- **Fouten:** een fout van GPT-Live gaat als melding naar de browser; valt de verbinding weg, dan meldt de app "Spraak gestopt: ..." en sluit hij.
- **Herstart van de app:** de websocket valt weg; de beurten zelf worden hervat zoals elke beurt ([besluit 021](../decisions/021-beurten-overleven-een-herstart.md)), hun antwoord komt in de chat maar niet meer als spraak.
- **Capaciteit:** de deployment heeft capaciteit 10, het maximum van de subscription in die regio ([8618]); veel gelijktijdige sprekers kunnen tegen het quotum lopen.

## Techniek

```
browser (mic, AudioWorklet → PCM16 24 kHz) ──ws /api/chats/{chat}/voice/ws?bot={id}──> app ──wss──> GPT-Live
                                           <── PCM16 + JSON (ready, heard, said, working, answered, error) ──
```

- GPT-Live: `wss://<endpoint>/openai/v1/live/sessions`, `session.start` met `delegation: {type: "client"}`. De app verwerkt `session.output_audio.delta`, `session.input_transcript.delta`, `session.output_transcript.delta`, `session.started`, `session.delegation.created`, `session.closed` en events met "error" in de naam; andere events negeert hij.
- Auth: Key Vault-secret `teambots-voice-key` als die bestaat, anders de managed identity. In productie is gekozen voor de managed identity, zonder key, op dezelfde Foundry-resource als de chatmodellen ([8618]).

## Configuratie

| Instelling | Standaard | Betekenis |
|---|---|---|
| `Project.voice_beta` | uit | per project, alleen admins |
| `TB_VOICE_ENDPOINT` | `TB_FOUNDRY_ENDPOINT` | Azure OpenAI-resource met GPT-Live |
| `TB_VOICE_MODEL` | `gpt-live-1` | deployment |
| `TB_VOICE_VOICE` | `marin` | stem |
| Key Vault `teambots-voice-key` | niet gezet | optionele key in plaats van de managed identity |

Vaste waarden in `app/voice.py`: `TRANSCRIPT_SETTLE` 0,8 s, `TURN_TIMEOUT` 15 min, `SPOKEN_LIMIT` 1800 tekens.

Kosten: ~$0,05 per minuut gesprek (ook stilte) plus de gewone kosten van de bot-beurten. Metingen (latency ~0,7 s tot het eerste geluid, Nederlands goed) staan in `/workspace/voice-test/README.md` op de projectcomputer van project 1.

## Waar in de code

- `app/voice.py`: `instructions`, `start_voice_turn`, `wait_for_answer`, `spoken`, `Relay` (`start`, `from_browser`, `from_upstream`, `delegate`, `run`), `enabled`.
- `app/api/voice.py`: websocket `/api/chats/{chat_id}/voice/ws`.
- `app/agent.py`: `start_turn(..., voice=True)`; `app/tools.py`: `needs_approval(..., voice)`; `app/coding.py` en `app/bridge.py`: `ctx.turn.voice`.
- `app/api/admin.py` (`voice_beta`), `app/api/projects.py` (`voice.enabled`).
- `app/static/app.js`: `pickVoiceBot`, `startVoice`, `playVoice`, `stopVoice`, `renderVoiceBar`, `MIC_WORKLET`.
- Database: `Project.voice_beta`, `Turn.voice`, `Message.meta.via`.

## Geschiedenis en bronnen

- `1842df1` (27-11): spraak (beta), PR 97784.
- `25061c5` (30-11): uitleg over spraak in Instellingen.
- Chat *voice 2 voice model*: vraag [2529]; modellen en Azure-opties [2533], [2545], [2550], [4801]; metingen [5087], [5478]; delegatie [6207], [6211]; besluit van @koen [6212]; oplevering [6485]; productie [8618]; uitleg [9054], [9080]; eerste test bleef op "luistert" [9111], [9121].

## Open punten

- **Eerste productietest bleef hangen op "luistert"** ([9111]); oorzaak onbekend. Voorgesteld, niet gebouwd: onbekende GPT-Live-events loggen en een melding als er na ~10 s niets terugkomt ([9121]).
- **Niet gebouwd:** een duidelijke quotamelding en een korte gesproken samenvatting door de bot bij lange antwoorden ([9055]).
- GPT-Live kan een bot-antwoord vrij parafraseren of, als het antwoord onbruikbaar is, zelf iets zeggen ([6485]). Het echte antwoord staat altijd in de chat.
- Lange bot-beurten geven lange stiltes; GPT-Live vult die maar deels.
- Geen eigen echo-onderdrukking buiten die van de browser; gebruik een headset bij luidsprekers.
- **Goedkeuring bij doorgegeven werk:** een bot die vanuit een spraakbeurt een andere bot start, krijgt `voice` niet mee en vraagt dan wel om goedkeuring, terwijl de spreker niet kan klikken. Andersom plant `schedule_create` in een spraakbeurt zonder goedkeuring. Geen van beide is expliciet besloten.
- De instructies verwijzen naar een omschrijving van de bot (`bot.description`), maar dat veld bestaat niet op `Bot`; de omschrijving blijft dus altijd leeg.
- Er is geen eigen besluit-bestand voor spraak; het besluit van @koen staat alleen in deze spec en in [besluit 005](../decisions/005-goedkeuringsniveaus.md).
