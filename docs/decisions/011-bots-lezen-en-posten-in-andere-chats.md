# Besluit 011: bots lezen en posten in andere chats en sturen elkaar aan

- **Status:** genomen (Koen, 26-11-2026, chat #1; PR 97700 en 97704)
- **Code:** `app/chat_tools.py`, `app/bridge.py`

## Besluit
- `list_chats` en `read_chat`: alleen het eigen project, geen verwijderde chats, alleen tekstberichten, **zonder goedkeuring** (elk lid ziet alle chats al).
- `post_chat(chat, text)`: **zonder goedkeuring en zonder limiet**, zodat een overview-bot per chat een samenvatting kan zetten. Niet naar gearchiveerde/verwijderde chats.
- Altijd zichtbaar wie het stuurt: *"bot, namens persoon, vanuit #chat"*.
- Een `@bot` in een antwoord of geplaatst bericht **start die bot** voor dezelfde persoon. Een keten stopt nadat bots elkaar **5** keer gestart hebben (`MAX_BOT_CHAIN`, tegen eindeloze lussen); een bot start zichzelf niet.

## Gevolgen
Bots schrijven alleen `@bot` als die bot echt moet beginnen; anders "de code-bot".
