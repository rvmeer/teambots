# Besluit 023: een bot schrijft `@handle` alleen als de andere bot iets moet doen

- **Status:** gebouwd (Koen, #45 documentatie; commit dba6c53, PR 97728, 27-11)
- **Code:** systeemprompt in `app/agent.py`

## Context
Een `@handle` in een bericht van een bot start die bot ([011](011-bots-lezen-en-posten-in-andere-chats.md)). Bots noemden elkaar ook als ze alleen *over* een andere bot schreven ("dat kan de @code-bot doen", "vanuit #42 @code 4/4"). Dan startte de code-bot voor niets en moest hij melden dat er geen opdracht was.

## Besluit
- In de instructies van elke bot: schrijf `@bot` alleen als die bot moet handelen. Schrijf je alleen over een bot, gebruik dan zijn naam zonder `@`.
- Met `post_chat` geldt hetzelfde: een `@handle` in de geplaatste tekst start die bot, voor dezelfde persoon.

## Gevolgen
- Een advies als "laat de code-bot dit bouwen" start niets meer; de persoon beslist en noemt `@code` zelf, of vraagt de bot het door te zetten.
- De ketenlimiet (5, `MAX_BOT_CHAIN`) voor bots die elkaar starten, via een antwoord of `post_chat`, blijft het vangnet tegen bots die elkaar eindeloos aanroepen.
