# Projecten en leden

Wie mag in TeamBots wat, en hoe kom je binnen. Een **project** is de afgeschermde ruimte waarin een team met bots werkt: eigen chats, bots, projectcomputer, repo-koppeling en geheimen. Deze spec beschrijft inloggen, de TeamBots-admins, het maken en archiveren van projecten, uitnodigingen, eigenaars en leden, en de `@handle` en rolbeschrijving die elke persoon per project heeft. Voor iedereen die TeamBots gebruikt of beheert.

## Waarom

- **Inloggen met Entra ID, met een gedelegeerd DevOps-token.** Een bot handelt in Azure DevOps met de rechten van wie hem aanspreekt ([besluit 004](../decisions/004-handelen-namens-de-aanspreker.md)). Daarom haalt het inloggen meteen een token voor Azure DevOps op. Minimale `vso.*`-scopes zijn geprobeerd (commit `2fd1a51`) en weer teruggedraaid naar `user_impersonation` (`1e349de`), omdat de app-registratie alleen die toestemming heeft; smallere scopes staan op de roadmap (commentaar in `app/auth.py`).
- **Admins in Key Vault, niet in de database.** Zo kan niemand zichzelf via de app admin maken, en een wijziging werkt zonder uitrol. De eerste lijst komt bij de eerste uitrol uit `TB_FIRST_ADMINS`, zodat er geen e-mailadres in de repo staat (commit `3db422c`).
- **Admins zien geen projectinhoud.** Het beheerscherm toont namen, eigenaars, aantallen en instellingen, geen chats. Bij het verwijderen van chats is "beheerder" daarom uitgelegd als *eigenaar van het project*, niet als TeamBots-admin: "De admins van de app kunnen niet in chats kijken" (chat #5 *chats (channels) verwijderen*, bericht 280, bevestigd in 281).
- **Iedereen mag een project maken, binnenkomen gaat alleen via een uitnodiging.** Een project is gesloten: wie geen lid is, ziet het niet (404, ook voor admins).
- **Meerdere, gelijke eigenaars** ([besluit 010](../decisions/010-meerdere-eigenaars.md), chat #24 *meerdere eigenaars per project*). Met één eigenaar hing een project aan één persoon die op vakantie kan gaan of kan vertrekken. Afwegingen uit de chat (berichten 1943 tot 1948):
  - Geen "hoofdeigenaar": alle eigenaars mogen elkaar terugzetten of verwijderen, zolang er minstens één overblijft.
  - Eigenaar worden kan alleen als bestaand lid; een uitnodiging maakt altijd een lid. Zo blijft er één weg naar binnen.
  - Een TeamBots-admin kan eigenaars aanpassen via Beheer, ook zonder lid te zijn, om een project zonder bereikbare eigenaar te redden.
  - Een admin kan **geen** leden toevoegen; dat is bewust buiten scope gelaten ("laat dit even", bericht 1948).
- **Instellingen die geld of gedrag van het hele project raken zijn voor eigenaars.** Toen een lid automatische mentions niet kon aanzetten (chat #31 *admin rechten*, bericht 2453), was de oplossing hem mede-eigenaar te maken (bericht 2980), niet de regel te verruimen. Het alternatief "rechten per instelling" is voorgesteld (bericht 2456) maar niet gebouwd.
- **`@handle` en rol per persoon** (commit `02f64b2`). Bots moeten mensen kunnen aanspreken en vragen stellen ([chats-en-mentions.md](chats-en-mentions.md)), en hun antwoord afstemmen op wie het vraagt. De handle deelt één naamruimte met de bots, zodat `@naam` altijd eenduidig is.
- **Repo-toegang van alle leden controleren** (chat #57 *Diff between repo access and people in project*). Een bot kan in de repo alleen wat de aanspreker kan; een lid zonder toegang krijgt daar niets gedaan. De controle gebruikt het opgeslagen token van elk lid, ook zonder dat die persoon iets doet; daar is bewust voor gekozen ("No all members", bericht 6762).

## Wat het doet

### Inloggen
1. Wie niet ingelogd is, ziet het inlogscherm met **Inloggen met Microsoft**. Komt iemand binnen via een uitnodigingslink, dan staat er "Je bent uitgenodigd voor een project. Log in om mee te doen."
2. Inloggen gaat via Entra ID van de ICT-tenant (OIDC, authorization code met PKCE via MSAL). TeamBots vraagt `email` en de Azure DevOps-scope `user_impersonation`.
3. Na inloggen kom je terug op de URL waar je heen wilde (parameter `next`, alleen paden binnen de app).
4. De gebruiker wordt herkend aan `oid` en `tid`; naam en e-mail worden bij elke login bijgewerkt. Het refresh-token voor Azure DevOps wordt versleuteld opgeslagen (`UserToken`), zodat bots later namens deze persoon kunnen werken.
5. De sessie is een cookie `tb_session` (httponly, `secure` op https, `samesite=lax`) die 30 dagen geldig is. **Uitloggen** (menu onder je naam) verwijdert de sessie.
6. Gaat inloggen mis, dan kom je terug op het inlogscherm met de foutmelding en een knop **Opnieuw inloggen**.

### Admins
- De lijst staat als komma-gescheiden e-mailadressen in Key Vault-secret `teambots-admins`. De app leest hem elke 5 minuten opnieuw; lukt dat niet, dan blijft de laatst bekende lijst gelden.
- Een admin ziet in de zijbalk **Beheer**. Daar staan alle projecten (ook gearchiveerde) met eigenaars, aantal leden, en per project:

| Actie | Wat het doet |
|---|---|
| Geheugen (2, 4 of 8 GB) | Geheugen van de projectcomputer; alle projecten delen 16 GB op de VM. Wordt direct toegepast. |
| Spraak (beta) | Zet spraak aan of uit voor het project ([spraak.md](spraak.md)). |
| Overzicht | Opent het projectoverzicht, ook zonder lidmaatschap ([projectoverzicht.md](projectoverzicht.md)). |
| Leden | Ledenlijst met **Maak eigenaar** / **Maak lid**, zelfde regels als in het project. Elke wijziging wordt gelogd met het adres van de admin. |
| Archiveren / Terugzetten | Zie *Project archiveren* hieronder. |

### Project maken
- Iedereen die ingelogd is maakt een project met **+** naast TeamBots (of **Nieuw project** in de projectkiezer): naam (verplicht) en omschrijving.
- De maker wordt eigenaar, en het project krijgt meteen een chat **algemeen**.
- `Project.owner_id` legt alleen vast wie het project maakte; het geeft geen rechten.

### Projectkiezer
Bovenaan de zijbalk staat het huidige project als kaart met je rol (*eigenaar* of *lid*) en de repo-koppeling. Een klik opent de lijst met je andere projecten, elk met een rode badge voor ongelezen meldingen ([chats-en-mentions.md](chats-en-mentions.md)). Je ziet alleen projecten waar je actief lid van bent en die niet gearchiveerd zijn.

### Uitnodigen
1. Een eigenaar maakt onder Instellingen → **Uitnodigingslinks** een **Nieuwe link** (`/?invite=<code>`), en kan hem kopieren of **Intrekken**.
2. Wie de link opent en inlogt, wordt **lid** (nooit eigenaar) en komt in het project terecht met de melding "Je bent lid van het project".
3. Was die persoon eerder lid en verwijderd, dan wordt het oude lidmaatschap weer actief (met dezelfde handle).
4. Een link blijft bruikbaar voor meerdere mensen tot hij wordt ingetrokken; er is geen vervaldatum.

### Leden en eigenaars
In Instellingen → **Leden** ziet elk lid de leden met naam, e-mail en rol. Heeft het project een repo-koppeling, dan krijgt een lid zonder toegang de markering **geen repo-toegang** met de reden, of **repo-toegang onbekend** als TeamBots geen geldig token van die persoon heeft (opnieuw inloggen, of bij GitHub het account koppelen). Wie toegang heeft, krijgt geen markering.

Een eigenaar ziet per lid ook:
- **Maak eigenaar** of **Maak lid** (met bevestiging);
- **Verwijderen**, en bij zichzelf **Verlaten**.

Bij de laatste eigenaar zijn deze knoppen uitgeschakeld ("Een project heeft altijd minstens één eigenaar").

### Handle en rol
- Elk lid krijgt per project automatisch een `@handle`: de voornaam, anders de volledige naam, anders de volledige naam met een volgnummer (`-2`, `-3`, ...). Kleine letters, cijfers en streepjes. Een handle die al bij een bot of een ander lid hoort, wordt overgeslagen.
- Onder **Mensen** in de zijbalk staat ieder lid met handle; de tooltip toont de rol. Een klik opent de persoonsdialoog met **Rol in dit project** (max 2000 tekens), bijvoorbeeld "productowner, beslist over scope, wil korte samenvattingen zonder code".
- Bots krijgen in hun instructies het team (naam, handle, rol) en wie hen aanspreekt, en passen hun antwoord daarop aan.

### Projectinstellingen
Instellingen bevat, in deze volgorde: Project (naam, omschrijving), Automatische @mention, Spraak, Coding-runs, Projectcomputer, Geheimen, SSH (VS Code), Leden en (eigenaars) Uitnodigingslinks. De rest van wat bots meekrijgen staat onder **Context** (Instructies, Skills, Connectors, Kennis). AGENTS.md (Context › Instructies) zijn gedeelde instructies die elke bot van het project meekrijgt (afgekapt op 12.000 tekens in de prompt).

### Project archiveren
Alleen een admin archiveert (Beheer → **Archiveren**, met bevestiging "Niemand kan er dan nog bij"):
- lopende en wachtende bot-beurten stoppen en de projectcomputer stopt;
- het project verdwijnt voor alle leden (ook voor de admin als lid); API-aanroepen geven 404, de live-verbinding stopt, uitnodigingslinks werken niet meer;
- de gegevens blijven bewaard. **Terugzetten** maakt het project weer zoals het was.

Het projectoverzicht blijft voor admins ook bij een gearchiveerd project te openen.

## Regels en randgevallen

### Wie mag wat

| Actie | Lid | Eigenaar | Admin (zonder lidmaatschap) |
|---|---|---|---|
| Project maken | ja (iedereen) | | |
| Naam, omschrijving, AGENTS.md wijzigen | ja | ja | nee |
| Eigen rolbeschrijving wijzigen | ja | ja | nee |
| Rol van een ander wijzigen | nee | ja | nee |
| Uitnodigingslinks maken, zien, intrekken | nee | ja | nee |
| Lid verwijderen (ook een andere eigenaar, of zichzelf) | nee | ja | nee |
| Lid eigenaar maken / terugzetten | nee | ja | ja (Beheer → Leden) |
| Repo koppelen en ontkoppelen | nee | ja | nee |
| Coding-runs tegelijk, Automatische @mention | nee | ja | nee |
| Projectoverzicht | nee | ja | ja, elk project |
| Geheugen, Spraak, archiveren, terugzetten | nee | nee | ja |
| Projectcomputer herstarten, geheimen zetten | ja | ja | nee |
| Chat van een ander verwijderen | nee | ja | nee |

### Foutmeldingen

| Situatie | Code | Melding |
|---|---|---|
| Geen of verlopen sessie | 401 | Niet ingelogd |
| Meer dan 10 verzoeken per minuut per IP op `/auth/*` | 429 | Te veel inlogpogingen, probeer het over een minuut opnieuw |
| Project bestaat niet, is gearchiveerd, of je bent geen lid | 404 | Project niet gevonden |
| Eigenaarsactie door een lid | 403 | Alleen een eigenaar van het project mag dit |
| Niet-lid eigenaar maken | 400 | Alleen leden kunnen eigenaar worden |
| Laatste eigenaar terugzetten of verwijderen | 409 | Een project heeft altijd minstens één eigenaar; maak eerst een ander lid eigenaar |
| Rol van een ander als lid | 403 | Alleen een eigenaar of de persoon zelf kan deze rol aanpassen |
| Rolbeschrijving te lang | 400 | Maximaal 2000 tekens |
| Lege projectnaam | 400 | Naam is verplicht |
| Ingetrokken link of gearchiveerd project | 404 | Uitnodiging ongeldig of ingetrokken |
| Beheer-endpoint door een niet-admin | 403 | Alleen voor admins |
| Geheugen anders dan 2, 4 of 8 | 400 | Kies 2, 4 of 8 GB |

### Randgevallen
- **Herhaalde login-callback.** Telefoons openen de callback soms twee keer (een in-app browser die de link aan Chrome geeft, of een wissel van wifi naar mobiel). De code is dan al gebruikt. Binnen 120 seconden krijgt de browser met dezelfde flow-cookie toch een sessie voor dezelfde gebruiker (commit `995237f`).
- **Verlopen DevOps-token.** Kan het refresh-token geen nieuw toegangstoken meer opleveren, dan geldt dat als "opnieuw inloggen": een bot zet een kaart in de chat met een knop voor wie hem aansprak.
- **Lid verwijderd.** Het lidmaatschap krijgt `removed_at`; het project verdwijnt voor die persoon en de live-verbinding stopt bij het eerstvolgende event. Had die persoon SSH-sleutels op de projectcomputer, dan worden die weggehaald en sluiten open SSH-sessies.
- **Migratie.** Projecten van voor besluit 010 hadden alleen `owner_id`. Bij het opstarten krijgt een project zonder eigenaar de maker weer als eigenaar, als die nog lid is.
- **Handle blijft.** Een eenmaal gekozen handle verandert niet als de naam in Entra verandert. Een bot kan geen naam krijgen waarvan de handle al bij een lid hoort (409 "@x is al de naam van een lid van dit project").
- **Admin is geen lid.** Een admin die geen lid is, kan het project niet openen en ziet geen chats; alleen Beheer en het Overzicht.

## Configuratie

| Instelling | Betekenis |
|---|---|
| `TB_TENANT_ID`, `TB_CLIENT_ID` | Entra-tenant en app-registratie voor het inloggen |
| `TB_PUBLIC_URL` | Basis-URL; bepaalt de redirect `…/auth/callback` en of cookies `secure` zijn |
| Key Vault `teambots-entra-client-secret` | Client secret van de app-registratie |
| Key Vault `teambots-admins` | Komma-lijst met admin-adressen, binnen 5 minuten actief |
| `TB_FIRST_ADMINS` | Alleen voor `deploy.sh`: de eerste admin-lijst als `teambots-admins` nog niet bestaat |
| `TB_DEV_LOGIN=1` | Inloggen zonder wachtwoord op e-mailadres, alleen voor tests en lokaal; nooit op een server |

## Waar in de code

- `app/auth.py`: `login`, `callback` (met `REDEEM_GRACE_SECONDS`), `dev_login`, `logout`, `/api/me` (met `is_admin`), `get_devops_token`, `RateLimiter`.
- `app/admins.py`: `is_admin`, `refresh_admins` (`CACHE_SECONDS = 300`).
- `app/access.py`: alle toegangsregels: `member_project`, `owner_project`, `is_owner`, `set_owner`, `remove_member`, `_guard_last_owner`.
- `app/people.py`: `pick_handle`, `ensure_handles`, `team`, `DESCRIPTION_LIMIT`.
- `app/api/projects.py`: `GET/POST /api/projects`, `GET/PATCH /api/projects/{id}`, `GET /api/projects/{id}/members`, `PATCH/DELETE /api/projects/{id}/members/{user_id}`, `PUT …/members/{user_id}/owner`, `GET/POST /api/projects/{id}/invites`, `DELETE …/invites/{invite_id}`, `POST /api/invites/{code}/accept`.
- `app/api/admin.py`: `GET /api/admin/projects`, `GET /api/admin/projects/{id}/members`, `PUT …/members/{user_id}/owner`, `PATCH /api/admin/projects/{id}` (geheugen, spraak), `POST …/archive`, `POST …/restore`; `on_archive` (in `app/main.py` gekoppeld aan `stop_archived`).
- `app/api/scm.py`: `GET /api/projects/{id}/scm/members-check`.
- `app/db.py`: `User` (`oid`, `tid`, `email`, `name`), `LoginSession`, `UserToken`, `Project` (`owner_id`, `archived_at`, `memory_gb`, `voice_beta`, `auto_mention`, `max_parallel_coding`, `agents_md`), `Membership` (`role`, `handle`, `description`, `removed_at`), `Invite` (`code`, `revoked_at`).
- `app/static/app.js`: `renderAuth`, `renderSide` (projectkiezer, Mensen), `personDialog`, `renderSettings`, `renderMembers`, `ownerButtons`, `checkMembersScm`, `renderInvites`, `showAdmin`, `adminMembers`, `start` (uitnodiging accepteren).

## Geschiedenis en bronnen

| Commit | Datum | Onderwerp |
|---|---|---|
| `8c66a0e` | 20-11 | Entra-login en sessies |
| `82e07db` | 20-11 | Admins uit Key Vault |
| `8e8f800` | 20-11 | Projecten, leden, uitnodigingen en archiveren |
| `3888c2c` | 20-11 | Archiveren stopt lopende en wachtende beurten |
| `2fd1a51`, `1e349de` | 23-11 | Minimale DevOps-scopes geprobeerd, terug naar `user_impersonation` |
| `995237f` | 23-11 | Herhaalde login-callback en leesbare inlogfouten |
| `02f64b2` | 23-11 | Mensen in de zijbalk met `@naam` en rol per project |
| `7f520ba`, `b52ebcd` | 23-11 | Projectkeuze als (zwevende) dropdown |
| `314a529` | 24-11 | Meerdere eigenaars per project (PR 97502) |
| `f66dadc` | 27-11 | Repo-toegang van alle projectleden controleren (PR 97811) |
| `3db422c` | 30-11 | Eerste admins alleen uit `TB_FIRST_ADMINS` |

Chats: #24 *meerdere eigenaars per project* (berichten 1938 tot 2024), #31 *admin rechten* (2453, 2456, 2980), #5 *chats (channels) verwijderen* (258, 280, 281), #57 *Diff between repo access and people in project* (6717 tot 6849).

## Open punten

- **Een gewoon lid kan een project niet zelf verlaten.** Verwijderen (ook van jezelf) vraagt eigenaarsrechten; alleen een eigenaar ziet **Verlaten**. In chat #24 werd "zelf het project verlaten" alleen voor eigenaars besproken.
- **Terugkeer na verwijderen behoudt de oude rol.** `accept_invite` zet alleen `removed_at` terug; `role` blijft staan. Een verwijderde eigenaar die een uitnodiging accepteert, is daardoor weer eigenaar. Dat botst met "een uitnodiging maakt altijd een lid" (besluit 010). Volgt uit de code, niet getest.
- **Uitnodigingslinks verlopen niet** en zijn herbruikbaar tot een eigenaar ze intrekt.
- **Admin kan geen lid toevoegen.** Heeft een project geen bereikbaar lid meer dat eigenaar kan worden, dan kan een admin het niet redden zonder databasewijziging (bewust uitgesteld, chat #24 bericht 1948).
- **Rechten per instelling** (bijvoorbeeld automatische mention door leden laten aanzetten) is voorgesteld in chat #31 (bericht 2456), niet gebouwd.
- **Smallere DevOps-scopes** dan `user_impersonation` staan op de roadmap (commentaar in `app/auth.py`).
- **Admins en projectinhoud.** `app/api/admin.py` zegt dat admins "nooit projectinhoud" zien. Het projectoverzicht toont admins wel e-mailadressen van leden, bots, kosten en (met hun eigen token) repo's, runs en issues; geen chats. Dat is een verruiming die niet als besluit is vastgelegd.
