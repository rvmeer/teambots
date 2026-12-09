# GitHub App instellen

Voor repositorykoppelingen is een **GitHub App** nodig, geen gewone **OAuth App**. Oude OAuth App-inloggegevens kunnen de login laten slagen, maar hebben geen toegang tot de installatie- en repositorylijsten. Stel de client-id en het client-secret van de GitHub App in; laat gebruikers daarna opnieuw koppelen. Een fout over dit verschil is een configuratiefout, geen serverherstart.

Eenmalig per TeamBots-omgeving. Achtergrond: [besluit 003](../decisions/003-github-app-tokens-per-persoon.md).

1. Register a GitHub App. The account that owns it manages it (settings, client secret, permissions, callback URLs). Today that is Ralf van Meer's personal GitHub account (not Koen's, corrected 30-11), so only that account can change the app (for example add the *Models: read* permission) or renew its client secret; GitHub can transfer an app to an organisation later (app settings, Advanced, Transfer ownership), after which every owner of that organisation can manage it. The secrets and installations stay valid after a transfer. The app's name, and so its slug (`github.com/apps/<slug>`) and client id, are unique on all of GitHub; a free-looking name (404 on `github.com/apps/<name>`) may still be taken by a private app, which you only find out when creating it. Callback URL `https://<fqdn>/auth/github/callback`, "Expire user authorization tokens" on, webhook off, repository permissions Contents and Pull requests read and write (Metadata read). For GitHub Models in chat bots ([030](../decisions/030-github-models-op-eigen-account.md)) also the account permission **Models: read**; people who linked before approve the new permission once on GitHub (or unlink and link again). GHE hosts with data residency (`*.ghe.com`) need no app: people paste their own fine-grained token there (`TB_GITHUB_HOSTS`, see [configuratie.md](configuratie.md)). Under "Where can this GitHub App be installed?" choose **Any account**, otherwise it can only be installed on the account that owns the app. No private key is needed: TeamBots only uses tokens per person.
2. Put `teambots-github-client-id`, `teambots-github-app-slug` (the app's URL name) and `teambots-github-client-secret` in Key Vault. GitHub shows up in the project settings within five minutes; without these secrets it stays hidden.
3. Per organisation (or personal account): an **owner** installs the app there, for all repos or a selection (`https://github.com/apps/<slug>/installations/new`; the project settings show this button when the app is missing). The project settings then offer the accounts and organisations where the app is installed (and the person sees that installation) as a list, their own account first. A member can only request the installation.

One app per TeamBots environment: a test or customer environment gets its own app (e.g. `teambots-ict-test`) with its own three secrets. An app can have up to 10 callback URLs, so environments could share one, but then they share the client secret too.

What is global and what is per organisation:

| What | How often | Who |
|---|---|---|
| Create the GitHub App ("Any account") | once per TeamBots environment | the app's owner (now Ralf van Meer's GitHub account) |
| The three secrets in Key Vault | once per TeamBots environment | a TeamBots admin |
| Install the app on an organisation or account | per organisation | an owner of that organisation |
| Link your own GitHub account | once per person, for all organisations | everyone |
| Choose the organisation and repos | per TeamBots project | the project's owner |

The secrets belong to the app, not to an organisation: the client secret is the app's own secret, not a key that grants access to an organisation. Which organisations take part is decided on GitHub, by installing the app; a new organisation needs no change in Key Vault, and people who already linked GitHub do not link again. "Any account" lets any organisation that has the link install the app (it is not listed in the Marketplace); that alone gives nothing, because only TeamBots users can link a project, and the three conditions below still apply.

What a bot may do on GitHub is always the smallest of three things: the repo is in the app's installation, the app's permissions allow the action, and the GitHub account of the person who addresses the bot has those rights on the repo itself (owner, collaborator, organisation base permission, team or role). Someone with read access can clone through a bot but not push. A project link stores only the account and the chosen repos, no installation or token; the project settings warn when a linked repo is no longer reachable with your own account. People see which GitHub account they linked ("Gekoppeld als @login"); a 401 from GitHub shows the "Koppel GitHub" card again, and a 403 or 404 tells the bot which condition is missing. Organisations with **SAML SSO** only count when the token is authorised for them: link GitHub with an active SSO session for that organisation, otherwise its repos behave as if there is no access (404).

