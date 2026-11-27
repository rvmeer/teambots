# Projecten en leden

## Inloggen en admins
- Inloggen met **Entra ID** (ICT-tenant). Tegelijk wordt een gedelegeerd DevOps-token opgehaald (`user_impersonation`).
- **Admins** staan als komma-lijst in Key Vault (`teambots-admins`); wijzigingen werken binnen 5 minuten. Admins archiveren/herstellen projecten, kiezen het geheugen per projectcomputer (2/4/8 GB) en beheren eigenaars via **Beheer**.

## Projecten
- Iedereen mag een project maken. Anderen komen alleen binnen via een **uitnodigingslink**; die maakt altijd een lid.
- Eigenaars (zie [besluit 010](../decisions/010-meerdere-eigenaars.md)): alle eigenaars gelijk, minimaal één, alleen leden kunnen eigenaar worden.
- Alleen eigenaars: leden verwijderen, uitnodigingen, repo-koppeling, "Coding-runs tegelijk", "Automatische @mention (beta)", rollen van anderen, leden eigenaar maken (of terug naar lid), chats van anderen verwijderen.
- **Gedeelde projectinstructies** (AGENTS.md) staan in de projectinstellingen (`Project.agents_md`); elk lid kan ze aanpassen en bots krijgen ze in hun instructies.

## Mensen
- Elke persoon heeft een `@handle` (voornaam, of volledige naam als die bezet is); één namespace met de bots.
- Per project een **rolbeschrijving**, te wijzigen door de persoon zelf of een eigenaar. Bots krijgen het team met rollen in hun instructies en passen zich aan wie hen aanspreekt.
