# Besluit 016: iedereen mag archiveren, alleen toevoeger en eigenaar mogen verwijderen

- **Status:** genomen (Ralf, 23-11, chat #5 chats verwijderen)
- **Code:** `app/api/chats.py`, `app/static/app.js` (⋯-menu, lijst "Gearchiveerd (n)")
- **PR:** 97420

## Besluit
- **Archiveren en terughalen** mag elk lid van het project. Een gearchiveerde chat is alleen nog leesbaar en staat onder "Gearchiveerd (n)" in de zijbalk.
- **Verwijderen** mag alleen wie de chat heeft toegevoegd en de eigenaar(s) van het project ([besluit 010](010-meerdere-eigenaars.md)).
- Bij verwijderen worden de worktrees van de chat opgeruimd, behalve als er niet-gecommitte wijzigingen in staan.

## Gevolgen
Archiveren is de veilige standaard: niemand verliest geschiedenis. Bots kunnen gearchiveerde chats nog lezen ([besluit 011](011-bots-lezen-en-posten-in-andere-chats.md)).
