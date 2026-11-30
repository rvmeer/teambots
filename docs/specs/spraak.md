# Spraak (beta)

Praten met een bot in een chat, als een telefoongesprek. Code: `app/voice.py`, `app/api/voice.py`, de 🎙-knop in `app/static/app.js`.

## Gedrag

- **Aanzetten**: alleen een TeamBots-admin, per project, via Beheer → vinkje *Spraak (beta)*; Instellingen van het project laat zien of het aan staat en waar het zit (`Project.voice_beta`, `PATCH /api/admin/projects/{id}`). Het project laat het zien als `voice.enabled`; dan krijgt de composer een 🎙-knop.
- **Starten**: 🎙 kiest de bot die in de getypte tekst met @ genoemd staat, de enige bot van het project, of anders uit een lijstje. Boven de composer staat een balk met status, ondertitels en *Ophangen*. Naar een andere chat gaan hangt op.
- **Gesprek**: GPT-Live (full duplex) luistert, praat en doet de beurtwisseling zelf. Begroeten, doorvragen en bevestigen doet het zelf; elke vraag of opdracht delegeert het naar de bot ("ik kijk even").
- **Delegatie = gewone beurt**: wat de persoon zei wordt hun bericht `@bot …` in de chat (🎙, `meta.via.client = "spraak"`; de bot ziet "(via spraak)"). De bot draait een normale beurt met eigen model, tools en chatgeschiedenis. Het laatste tekstbericht van die beurt gaat terug naar GPT-Live (`session.commentary.append`, max ~1800 tekens; langer: "het volledige antwoord staat in de chat") en wordt uitgesproken. Er zit dus geen extra model tussen; GPT-Live is alleen mond en oren.
- **Zonder goedkeuring**: beurten die door spraak starten (`Turn.voice`) vragen nooit om goedkeuring, ook niet met `TB_APPROVALS=1` en ook niet voor pushes naar main (besluit Koen, 27-11-2026: wie praat kan niet klikken). Coding-bots draaien dan met `--dangerously-skip-permissions`.
- **Ophangen** stopt de verbinding, niet de beurten die al lopen: hun antwoord komt gewoon in de chat.
- **Ophangen via spraak**: een korte laatste zin als "hang maar op" of "stop het gesprek" (max 8 woorden, `voice.wants_hangup`) beëindigt het gesprek: GPT-Live zegt "Tot ziens!", na 3 s sluit de app de sessie en de balk verdwijnt. Een langere zin die over ophangen gaat telt niet. GPT-Live krijgt bij client-delegatie geen functies, dus de app luistert zelf mee op het transcript; zo'n zin wordt nooit een bot-beurt.
- **Geen transcript**: delegeert GPT-Live zonder dat er tekst van de persoon binnenkomt (max 4 s wachten), dan vraagt het om te herhalen; de bot krijgt geen lege opdracht.
- **Balk**: niveaumeter 🎤▮▮▮▯▯ (tooltip: naam van de microfoon; klik = andere microfoon kiezen, onthouden in de browser) en meldingen bij geen geluid, microfoon uit, geluid uit in de browser of geen antwoord binnen 10 s.
- Wat GPT-Live zelf zegt zonder te delegeren (smalltalk) komt niet in de chat.

## Techniek

```
browser (mic, AudioWorklet → PCM16 24 kHz) ──ws /api/chats/{chat}/voice/ws?bot={id}──> app ──wss──> GPT-Live
                                           <── PCM16 + JSON (ready, heard, said, working, answered, error) ──
```

- De app relayt; de key komt nooit in de browser. Websocket alleen van de eigen origin en voor leden van het project (net als het scherm).
- GPT-Live: `wss://<endpoint>/openai/v1/live/sessions`, `session.start` met `delegation: {type: "client"}`. Het stuurt continu audio, ook stilte; de browser speelt het af en laat de buffer nooit meer dan 1 s achterlopen.
- Configuratie: `TB_VOICE_ENDPOINT` (standaard `TB_FOUNDRY_ENDPOINT`), `TB_VOICE_MODEL` (standaard `gpt-live-1`), `TB_VOICE_VOICE` (`marin`). Auth: Key Vault-secret `teambots-voice-key` als die bestaat, anders de managed identity.
- Kosten: ~$0,05 per minuut gesprek (ook stilte) plus de gewone kosten van de bot-beurten. Metingen (latency ~0,7 s tot eerste geluid, Nederlands goed): `/workspace/voice-test/README.md`.

## Bekende beperkingen (beta)

- Een bot-beurt duurt vaak seconden tot minuten; GPT-Live vult de stilte, maar lange stiltes blijven.
- GPT-Live kan een bot-antwoord vrij parafraseren of, als het antwoord onbruikbaar is, zelf iets verzinnen. Het echte antwoord staat altijd in de chat.
- Geen eigen echo-onderdrukking buiten die van de browser; gebruik een headset bij luidsprekers.
