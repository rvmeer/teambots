# Inloggen met Google en GitHub

Naast *Inloggen met Microsoft* (Entra) kan TeamBots inloggen met een Google-account (OpenID Connect) en een GitHub-account (OAuth). Elke provider staat pas aan als de client-id en het secret er zijn; het loginscherm toont dan een knop per provider (`/api/config` → `login_providers`). Code: `app/social_login.py`.

## Registreren

**Google** ([Google Cloud Console](https://console.cloud.google.com/apis/credentials)):
1. *OAuth consent screen*: type *External* (gmail.com-accounts) of *Internal* (alleen de eigen Workspace), scopes `openid`, `email`, `profile`.
2. *Credentials → Create credentials → OAuth client ID*, type *Web application*.
3. *Authorized redirect URI*: `https://<domein>/auth/login/google/callback`.
4. Secrets `teambots-google-client-id` en `teambots-google-client-secret`.

**GitHub** (*Settings → Developer settings → OAuth Apps → New OAuth App*, onder de organisatie of een persoon):
1. *Homepage URL* `https://<domein>`, *Authorization callback URL* `https://<domein>/auth/login/github/callback`.
2. *Generate a new client secret*.
3. Secrets `teambots-github-login-client-id` en `teambots-github-login-client-secret`.

Dit is een aparte OAuth App, los van de GitHub App waarmee mensen hun GitHub-account aan projecten koppelen ([github-app.md](github-app.md)). Inloggen met GitHub koppelt dus nog geen repo-toegang; dat blijft *Koppel GitHub* in de instellingen.

Op de Azure-VM zet je de secrets in Key Vault (ze worden binnen 5 minuten opgepakt); zonder Key Vault als `TB_SECRET_TEAMBOTS_GOOGLE_CLIENT_ID=...` enzovoort in de omgeving.

## Wie mag er binnen

Een Google- of GitHub-account kan iedereen maken. Daarom komt zo'n login alleen binnen als:
- het account al eerder heeft ingelogd, of
- het e-mailadres admin is (`teambots-admins`), of
- het e-mailadres past bij `TB_LOGIN_ALLOW`: adressen, `@domein` of `*` (kommagescheiden), of
- de login begint vanaf een geldige uitnodigingslink van een project (`/?invite=<code>`).

Anders: "Geen toegang voor <adres>" op het loginscherm, en er wordt geen gebruiker aangemaakt. Het e-mailadres moet door de provider bevestigd zijn (Google `email_verified`, bij GitHub het primaire adres met *verified*). `TB_GOOGLE_ALLOWED_HD=ict.nl` beperkt Google tot Workspace-accounts van die domeinen.

## Eén persoon, meerdere accounts

Een gebruiker is een account bij één provider (`User.tid` = `google`/`github`/de Entra-tenant, `User.oid` = het account-id daar). Inloggen met Google en met Microsoft op hetzelfde e-mailadres geeft dus twee gebruikers met elk hun eigen projecten; er wordt niets op e-mail samengevoegd, zodat een tweede account nooit stil toegang krijgt tot de projecten van het eerste. Wel gelden e-mailgebonden rechten (admin) voor elk account met dat bevestigde adres.

Een Google- of GitHub-login levert zelf geen Azure DevOps-token. Via `/auth/azure-devops/link`
kan een ingelogde gebruiker apart Azure DevOps koppelen; het bestaande TeamBots-account en de
projecten blijven daarbij behouden. Dit vereist een Entra-appregistratie voor DevOps op de instance.
Zonder die koppeling werken de DevOps-tools van bots niet voor die persoon.

Voor algemene OIDC-providers, de gezamenlijke voordeur en privé-instances:
[organisatie-instances.md](organisatie-instances.md). De bestaande Google- en GitHub-knoppen
blijven zonder hun configuratie uitgeschakeld.
