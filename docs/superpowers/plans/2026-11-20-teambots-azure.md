# TeamBots op Azure (v1) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** TeamBots draait op ICT-Azure met Entra-login, projecten met rollen en invites, bots op Azure AI Foundry, een sandbox per project met Linux-users per mens en bot, en opdrachten die per repo een `git clone --shared` krijgen en via Azure DevOps met een 4-ogen-check naar een PR gaan.

**Architecture:** Nieuwe repo `teambots_devops`, gevuld met een selectie uit `../teambots` (Task 0). De app en `sandboxd` draaien met docker compose op een factory-VM in een private VNet, achter Application Gateway. Alle tokens (Foundry, ADO, Key Vault, Entra client-assertion) komen van de user-assigned managed identity `id-teambots`, alleen in de app-container. Sandboxen draaien onder gVisor zonder toegang tot IMDS.

**Tech Stack:** Python 3.12, FastAPI, SQLModel/SQLite, `msal`, `azure-identity`, `azure-keyvault-secrets`, httpx, pytest, vanilla JS, Docker + gVisor, Bicep.

**Spec:** `docs/superpowers/specs/2026-11-20-teambots-azure-design.md`

## Global Constraints

- Geen API-key, client secret of PAT in code, config, database of sandbox voor Foundry, ADO, Entra of Key Vault. Alleen `azure_auth.get_token(scope)`.
- `azure_auth.get_token` wordt alleen in de app-container aangeroepen, nooit in `sandboxd` of de sandbox. Tokens gaan naar `sandboxd` alleen als base64 in het request voor de `git-worker`, zoals de huidige push-token.
- Bots pushen alleen naar `refs/heads/opdracht/<id>-<slug>`; nooit force.
- Alleen project-admins maken, wijzigen of verwijderen bots, leden, rollen, invites en de ADO-koppeling. De server controleert dit, niet alleen de UI.
- `TB_AUTH=dev` is alleen toegestaan als `TB_ENV != "production"`; anders weigert `main.py` te starten.
- Elke route die nu bestaat maar buiten scope valt, is weg (404), niet verborgen.
- Schrijfstijl in UI-teksten en docs: Nederlands, geen em dashes.
- Elke task eindigt met `pytest -q` groen en een commit.

## Review Focus

- **Rechten**: een member kan via de API geen bot maken of wijzigen, geen rol zetten, geen invite maken (Task 3, Task 5).
- **Laatste admin**: kan niet worden gedegradeerd of verwijderd (Task 3).
- **Invite-misbruik**: verlopen of ingetrokken invite, e-mail-invite met ander e-mailadres, gast zonder `TB_ALLOW_GUESTS` (Task 2, Task 3).
- **IMDS en WireServer** onbereikbaar vanuit een sandbox; wel bereikbaar vanuit de app (Task 13, handmatige check in Task 14).
- **Push**: andere branch, force, commit zonder trailer, push van andermans opdracht: allemaal geweigerd (Task 10).
- **four-eyes**: requester-approve, approve door `id-teambots`, approve door een niet-lid of verkeerde rol: allemaal `pending` (Task 11).
- **Mirror**: geen `gc --prune=now`; clone blijft geldig na een fetch waarbij een remote branch is verwijderd (Task 9).

---

### Task 0: Repo vullen vanuit `teambots` en afslanken

**Files:**
- Create: alles hieronder, gekopieerd uit `../teambots`
- Delete (na kopiëren): `app/home.py`, `app/home_api.py`, `app/coding.py`, `app/claude_cli.py`, `app/copilot.py`, `app/llm_router.py`, `app/routines.py`, `app/mcp_client.py`, `app/mcp_oauth.py`, `app/oauth.py` en hun tests
- Modify: `app/api.py`, `app/agent.py`, `app/prompt.py`, `app/main.py`, `app/static/app.js`, `requirements.txt`, `README.md`

- [ ] **Step 1: Kopiëren**

```bash
cd ~/git/teambots_devops
rsync -a --exclude .git --exclude .venv --exclude __pycache__ --exclude .pytest_cache \
  --exclude data --exclude .env --exclude '.env.*' --exclude 'Claude outputs' \
  --exclude 'docs/superpowers' ../teambots/ ./
```

- [ ] **Step 2: Out-of-scope modules en hun tests verwijderen** (lijst hierboven; ook `tests/test_copilot.py`, `test_claude_cli.py`, `test_coding.py`, `test_router.py`, `test_mcp_*.py`, `test_ha_mcp.py`, `test_oauth.py`, `mock_copilot.py`, `fake_claude_code.py`, `mock_mcp.py`).
- [ ] **Step 3: Imports en routes opruimen** tot `python -c "import app.main"` werkt. Weg: `/api/home*`, `/api/v1/home*`, `/v1/*` (voice), `/api/coding-bots*`, `/api/routines*`, `/api/oauth*`, `/api/mcp*`, `/api/tokens*`, router- en copilot-endpointroutes. Tools weg in `agent.py`: `add_mcp_server`, routine-tools, `git_push` (komt terug als `opdracht_push` in Task 10). In `app.js`: Overview, Coding bots, Routines, API-tokens, MCP-tab.
- [ ] **Step 4: Sandbox-image afslanken**: `gh`, Claude Code en `GH_CONFIG_DIR`/`CLAUDE_CONFIG_DIR` uit `sandbox/Dockerfile`.
- [ ] **Step 5: Test toevoegen** `tests/test_scope.py`:

```python
import pytest
@pytest.mark.parametrize("path", ["/api/home/status", "/api/coding-bots", "/api/routines",
                                  "/v1/models", "/api/oauth/github/start"])
def test_removed_routes_are_gone(client, path):
    assert client.get(path).status_code == 404
```

- [ ] **Step 6:** `pytest -q` groen (overgebleven tests aangepast waar ze verwijderde functies gebruikten). README: korte nieuwe intro, verwijzing naar de spec. Commit `Import TeamBots core and remove out-of-scope features`.

---

### Task 1: `azure_auth` en config

**Files:**
- Create: `app/azure_auth.py`, `tests/test_azure_auth.py`
- Modify: `app/config.py`, `requirements.txt` (`azure-identity`, `msal`, `azure-keyvault-secrets`)

**Interfaces:**
- `config`: `ENV` (`TB_ENV`, default `development`), `AUTH` (`TB_AUTH`: `entra`|`dev`), `ENTRA_TENANT_ID`, `ENTRA_CLIENT_ID`, `MI_CLIENT_ID` (`TB_MI_CLIENT_ID`), `ALLOW_GUESTS` (`TB_ALLOW_GUESTS=="1"`), `PLATFORM_ADMINS: set[str]` (oids, kommagescheiden), `KEYVAULT_URL`, `SECRETS_BACKEND` (`db`|`keyvault`), `PUBLIC_URL`.
- `azure_auth.get_token(scope: str) -> str`: `ManagedIdentityCredential(client_id=config.MI_CLIENT_ID)`, cache per scope tot 5 minuten voor `expires_on`, `asyncio`-veilig (`async def aget_token`). Gooit `AzureAuthError` zonder token-inhoud in de melding.
- `azure_auth.set_provider(fn)` voor tests.
- Constanten: `SCOPE_FOUNDRY = "https://cognitiveservices.azure.com/.default"`, `SCOPE_ADO = "499b84ac-1321-427f-aa17-267ca6975798/.default"`, `SCOPE_KEYVAULT = "https://vault.azure.net/.default"`, `AUD_FIC = "api://AzureADTokenExchange/.default"`.

- [ ] **Step 1: Failing tests**: cache (provider een keer aangeroepen voor twee calls), vernieuwen bij bijna-verlopen, foutmelding bevat geen token, `main.py` start niet met `TB_ENV=production` en `TB_AUTH=dev`.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3:** `pytest -q`, commit `Add managed identity token helper and Azure config`.

---

### Task 2: Inloggen met Entra ID

**Files:**
- Create: `app/entra.py`, `tests/fake_entra.py`, `tests/test_entra.py`
- Modify: `app/db.py` (`User`, `Identity` weg, `OAuthState` vervangen door `LoginState`), `app/api.py` (login-routes), `app/static/app.js` (loginscherm)

**Interfaces:**
- `User`: `id, entra_oid (unique), tenant_id, email, display_name, is_guest: bool, created_at, last_login_at`. Geen `password_hash`, `username` = deel voor `@` van e-mail, uniek gemaakt met een volgnummer (voor `@`-mentions en Linux-namen niet gebruikt).
- `LoginState(state PK, flow_json, invite_code, created_at)`: MSAL auth-code-flow (met PKCE en nonce), 10 minuten geldig.
- `entra.app()`: `msal.ConfidentialClientApplication(client_id, authority=f"https://login.microsoftonline.com/{tenant}", client_credential={"client_assertion": lambda: azure_auth.get_token(AUD_FIC)})`.
- Routes:
  - `GET /api/auth/login?invite=<code>` -> 302 naar Entra.
  - `GET /api/auth/callback` -> valideert via `acquire_token_by_auth_code_flow`, controleert `tid == ENTRA_TENANT_ID`, maakt of vindt `User` op `oid`, verwerkt invite (Task 3), zet cookie, 302 naar `/`.
  - `POST /api/auth/logout`.
  - `GET /api/dev/login?name=<naam>` alleen bij `TB_AUTH=dev`.
- Gast: claim `acct == 1` of `idtyp`/UPN met `#EXT#` -> `is_guest`. Zonder `ALLOW_GUESTS` of zonder geldige invite: 403-pagina "Geen toegang".

- [ ] **Step 1: Failing tests** met `fake_entra` (MSAL-flow vervangen door een fake die claims teruggeeft): eerste login maakt user; tweede login met ander e-mailadres zelfde user (oid); andere tenant geweigerd; gast zonder invite geweigerd; state hergebruik geweigerd; dev-login 404 bij `TB_AUTH=entra`.
- [ ] **Step 2: Implementeren**; bestaande `_register`-helpers in tests vervangen door een fixture die `dev`-login gebruikt.
- [ ] **Step 3: UI**: loginscherm met een knop "Inloggen met Microsoft"; registratieformulier weg.
- [ ] **Step 4:** `pytest -q`, commit `Sign in with Entra ID`.

---

### Task 3: Projecten, leden, rollen en invites

**Files:**
- Modify: `app/db.py`, `app/access.py`, `app/api.py`, `app/static/app.js`
- Create: `app/roles.py`, `app/roles_default/*.md`, `tests/test_members.py`

**Interfaces:**
- `TeamMember`: `perm: str = "member"` (`admin`|`member`), `role: str = ""`.
- `RoleDef(id, team_id, key, label, kind)`; `roles.seed(s, team)` maakt de standaardrollen en schrijft `roles/<key>.md` in de kennisbank (bron: `app/roles_default/<key>.md`) met auteur "TeamBots".
- `Invite(id, team_id, code unique, created_by, perm, role, email: str = "", max_uses: int = 1, uses: int = 0, expires_at, revoked_at)`.
- `access.is_admin(s, user_id, team_id) -> bool`.
- Routes:
  - `POST /api/teams` (maker wordt `admin`, rol uit body, default `software_engineer`), roept `roles.seed`.
  - `GET /api/teams/{id}/members`; `PATCH /api/teams/{id}/members/{user_id}` `{perm?, role?}` (admin); `DELETE` (admin, of jezelf).
  - `GET/POST /api/teams/{id}/roles` (admin voor POST), `DELETE /api/teams/{id}/roles/{key}` (alleen als niemand de rol heeft).
  - `POST /api/teams/{id}/invites` `{perm, role, email?, max_uses?}` (admin) -> `{code, url}`; `GET` lijst; `DELETE` intrekken.
  - Invite verwerken in de login-callback en via `POST /api/invites/{code}/accept` voor wie al is ingelogd.
- Oude `Team.invite_code` en `TB_OPEN_REGISTRATION` weg.

- [ ] **Step 1: Failing tests**: maker is admin; member kan geen invite maken (403); invite met e-mail werkt alleen voor dat e-mailadres; verlopen/ingetrokken/opgebruikte invite 410; laatste admin degraderen of verwijderen 409; onbekende rol 400; rol verwijderen terwijl in gebruik 409; accept geeft de vooraf gezette `perm` en `role`.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3: UI**: tab "Leden" per project (lijst met rol en toegang, wijzigbaar voor admins), dialoog "Uitnodigen" (rol, toegang, e-mail of link), tab "Rollen".
- [ ] **Step 4:** `pytest -q`, commit `Project members, roles and invites`.

---

### Task 4: Foundry-verbindingen en deployments

**Files:**
- Modify: `app/db.py` (`Endpoint`, nieuw `Deployment`), `app/llm.py`, `app/usage.py`, `app/prices_seed.py`, `app/api.py`, `app/static/app.js`
- Create: `tests/fake_foundry.py`, `tests/test_foundry.py`

**Interfaces:**
- `Endpoint`: `team_id = 0`, `provider = "azure_foundry"`, `base_url`, `name`. Velden `api_key_enc`, `github_domain`, `rules_json`, `owner_id`, `shared` weg.
- `Deployment(id, endpoint_id, name, vision: bool, tools: bool, price_in, price_cached_in, price_out, currency="EUR")`.
- `llm.chat(...)`: bij `azure_foundry` header `Authorization: Bearer {await azure_auth.aget_token(SCOPE_FOUNDRY)}`; `model` = deployment-naam; base_url moet eindigen op `/openai/v1/` en host op `.openai.azure.com` of `.services.ai.azure.com` (anders 400 bij opslaan).
- `usage`: prijs uit `Deployment`; `billing_mode="token"`.
- Routes (alleen platform-admins): `GET/POST/PATCH/DELETE /api/platform/endpoints`, `.../{id}/deployments`, `POST .../{id}/test` (chat met tool-call, zoals de huidige test). Voor iedereen in een project: `GET /api/deployments` (naam, vision, tools).

- [ ] **Step 1: Failing tests**: `fake_foundry` weigert zonder juiste Bearer; chat met tool-call komt goed door `llm.chat`; kosten berekend uit `Deployment`; niet-platform-admin krijgt 403 op `/api/platform/*`; ongeldige base_url 400.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3: UI**: pagina "Platform" (alleen zichtbaar voor platform-admins) met verbindingen en deployments; connection test-knop.
- [ ] **Step 4:** `pytest -q`, commit `Azure AI Foundry connections with managed identity`.

---

### Task 5: Bots alleen door admins, met rol

**Files:**
- Modify: `app/db.py` (`Bot`), `app/api.py`, `app/access.py`, `app/agent.py`, `app/static/app.js`
- Create: `app/roles_default/bot_*.md`, `tests/test_bots_admin.py`

**Interfaces:**
- `Bot`: `role: str`, `tools_json: str` (lijst toegestane toolnamen, leeg = default van de rol), `deployment_id: int`. `is_team = True`, `published = True` altijd. Velden `is_home`, `local_only`, `runner`, `workdir`, `access` weg; `BotAccess` weg (iedereen in het project kan elke bot gebruiken).
- `roles.default_tools(bot_role) -> list[str]`: `analyst`/`product`-achtig: kennisbank, `http_request`, geen shell; `developer`/`tester`: plus `run_command`, bestanden, `opdracht_*`; `reviewer`: lezen, geen `opdracht_push`.
- `agent` biedt alleen tools uit `tools_json` (of de default) aan.
- Routes `POST/PATCH/DELETE /api/teams/{id}/bots...`: alleen admin (403 voor members). Bij aanmaken: instructies vooringevuld met `app/roles_default/bot_<rol>.md`.

- [ ] **Step 1: Failing tests**: member 403 op aanmaken/wijzigen/verwijderen; admin kan; tools van de bot beperkt tot `tools_json`; bot zonder geldige deployment 400.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3: UI**: botformulier met rol, deployment (combobox), toegestane tools (vinkjes), computer use; alleen admins zien de knoppen.
- [ ] **Step 4:** `pytest -q`, commit `Admin-only bots with roles and tool lists`.

---

### Task 6: Rolbewuste prompt

**Files:**
- Modify: `app/prompt.py`, `app/agent.py` (berichtvoorvoegsel in channels)
- Modify: `app/roles_default/software_engineer.md`, `domain_expert.md`, `product_owner.md`
- Test: `tests/test_prompt.py`

**Interfaces:**
- `prompt.build` voegt sectie `who` toe (laag `context`):
  - dm: `## Wie je spreekt\n<naam>, rol: <label>\n\n<roles/<rol>.md, max 1500>`;
  - channel: `## Rollen in dit gesprek` met regels `- <naam>: <label>` en daarna de rolteksten van de voorkomende rollen (samen max 3000).
- Channel-berichten in de historie: `"<naam> (<label>): <tekst>"`.
- Een mens zonder rol: label "onbekend", geen roltekst.

- [ ] **Step 1: Failing tests**: dm met domeinexpert bevat de domeinexpert-tekst en niet die van de engineer; channel met beide bevat beide en de lijst; wijziging van `roles/domain_expert.md` in de kennisbank komt in de volgende prompt; limiet wordt gerespecteerd met "ingekort"-melding.
- [ ] **Step 2: Implementeren**; standaardteksten schrijven (kort, concreet, uit de spec).
- [ ] **Step 3:** `pytest -q`, commit `Role-aware prompts`.

---

### Task 7: Geheimen in Key Vault

**Files:**
- Create: `app/secret_store.py`, `tests/fake_keyvault.py`, `tests/test_secret_store.py`
- Modify: `app/secrets_http.py`, `app/db.py` (`BotSecret` of huidige secret-tabel: waarde-kolom alleen voor backend `db`), `app/main.py` (`TB_SECRET_KEY` uit Key Vault bij `SECRETS_BACKEND=keyvault`)

**Interfaces:**
- `secret_store.put(team_id, name, value, hosts, author_id)`, `get(team_id, name) -> str`, `delete(team_id, name)`, `list(team_id) -> list[dict]` (zonder waarden).
- Backend `keyvault`: secretnaam `tb-p{team_id}-{name}` (naam: `[A-Za-z0-9-]{1,64}`), tags `team`, `hosts`; client `SecretClient(KEYVAULT_URL, credential)` met dezelfde MI; cache 5 minuten, geleegd bij `put`/`delete`. Verwijderen = soft delete (purge protection staat aan).
- Backend `db`: zoals nu.
- `secrets_http` vraagt waarden alleen via `secret_store.get` op het moment van gebruik; masking blijft.

- [ ] **Step 1: Failing tests** voor beide backends met `fake_keyvault`: put/get/list zonder waarde/delete; cache; naam-validatie; secret van project A niet leesbaar vanuit project B.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3:** `pytest -q`, commit `Store bot secrets in Key Vault`.

---

### Task 8: Sandbox met Linux-users

**Files:**
- Modify: `app/sandboxd.py` (`ExecReq.user`, nieuwe route `/provision`), `app/sandbox.py`, `app/screen.py`, `app/agent.py`, `sandbox/Dockerfile`
- Create: `app/sandbox_users.py`, `tests/test_sandbox_users.py`

**Interfaces:**
- `sandbox_users.uid_for_user(user_id) = 20000 + user_id`, `uid_for_bot(bot_id) = 40000 + bot_id`, `gid_op(opdracht_id) = 50000 + id`, `GID_PROJ = 30000`, `UID_MIRROR = 30001`.
- `sandbox_users.passwd_group(s, team_id) -> tuple[str, str]`: volledige inhoud van `/etc/passwd` en `/etc/group` (systeemregels uit het image plus `h-*`, `b-*`, `mirror`, `proj`, `op-*`), deterministisch gesorteerd.
- `sandboxd`: `POST /provision {name, passwd_b64, group_b64}` schrijft beide bestanden via `docker exec -u 0` met `cat >`; valideert dat elke regel het juiste formaat heeft en dat uid/gid `>= 20000` zijn of in het image al bestonden; maakt `/workspace/{home,uploads,repos,op,.screens}` met de juiste modus.
- `ExecReq.user: str = ""` -> `docker exec -u <uid>:<gid>`; `sandboxd` weigert uid 0 behalve voor `/provision`.
- `sandbox.sb_exec(key, argv, *, user: str)` en `sb_spawn(..., user=...)`; `user` is verplicht (geen default) zodat elke aanroep een keuze maakt.
- `sandbox.ensure(key)` roept na het (her)starten van de container `provision` aan; ook na wijzigingen in leden, bots of opdrachten (hook in `api.py` en Task 9).
- `screen.py`: desktop en vnc per bot als `b-<bot_id>`.
- `sandbox/Dockerfile`: geen `useradd bot`; `/workspace` eigendom van root, modus `755`; image draait standaard als `nobody`.
- Backend `local`: `user` wordt genegeerd (gelogd), voor ontwikkeling.

- [ ] **Step 1: Failing tests**: `passwd_group` bevat de juiste regels na toevoegen/verwijderen van lid/bot; `sandboxd` weigert uid 0 bij exec; weigert ongeldige passwd-regels; `sb_exec` zonder `user` is een TypeError. Met marker `docker`: bestand van `b-1` niet leesbaar voor `b-2` in `/workspace/home`; `h-1` kan in `/workspace/uploads` schrijven.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3:** `pytest -q` (en `pytest -m docker` lokaal), commit `Linux users per person and bot in the project sandbox`.

---

### Task 9: ADO-koppeling, mirrors en opdrachten

**Files:**
- Create: `app/ado.py`, `app/opdracht.py`, `tests/fake_ado.py`, `tests/test_ado.py`, `tests/test_opdracht.py`
- Modify: `app/db.py`, `app/sandboxd.py` (`/git/fetch`), `app/sandbox.py`, `app/agent.py`, `app/api.py`, `app/static/app.js`

**Interfaces:**
- `AdoLink(team_id PK, org, project, repos_json)`; `repos_json`: `[{"id", "name", "remote_url", "target_branch"}]`.
- `ado.Client(org)`: `list_projects()`, `list_repos(project)`, `get_pr`, `create_pr`, `update_pr`, `list_reviewers`, `post_status`, `link_work_item`. Alle calls `https://dev.azure.com/{org}/...?api-version=7.1` met MI-token (`SCOPE_ADO`). `org` alleen `[A-Za-z0-9-]{1,64}`.
- `sandboxd`: `POST /git/fetch {name, remote_url, repo, token_b64}`: one-shot worker (zelfde image en beperkingen als de push-worker) als `mirror`, met `git -c http.extraHeader="Authorization: Bearer $(cat)" fetch --prune origin "+refs/heads/*:refs/heads/*"` in `/workspace/repos/<repo>.git`; maakt de mirror bij de eerste keer (`git init --bare`, `gc.auto=0`, `gc.pruneExpire=never`). Remote-host moet `dev.azure.com` zijn.
- `Opdracht`, `OpdrachtRepo` zoals in de spec.
- `opdracht.start(s, team_id, bot, requester, title, repos, work_item=None) -> Opdracht`: fetch, provision (groep `op-<id>`), per repo als `b-<bot>`: `git clone --shared --no-checkout /workspace/repos/<r>.git /workspace/op/<id>/<r>`, `git checkout -b opdracht/<id>-<slug> origin/<target>`, `git config user.name "<bot> (TeamBots)"`, `user.email "bot-<id>@teambots.invalid"`, hook `prepare-commit-msg` met de trailers, `chmod -R g+rwX` en `chgrp -R op-<id>`.
- `slug`: kleine letters, `[a-z0-9-]`, max 40.
- Tools: `opdracht_start(title, repos, work_item?)`, `opdracht_list()`, `opdracht_info(id)`. Zolang een gesprek een actieve opdracht heeft, start `run_command` in `/workspace/op/<id>`.
- Scheduler (bestaande APScheduler): elke 15 minuten fetch voor projecten met een open opdracht.
- Routes (admin): `GET /api/ado/projects?org=`, `PUT /api/teams/{id}/ado` `{org, project, repos:[{id,target_branch}]}`; (members) `GET /api/teams/{id}/opdrachten`, `POST` (zelfde als de tool, met bot-keuze).

- [ ] **Step 1: Failing tests** met `fake_ado` en `local`-sandbox met een echte lokale bare repo als "remote" (fetch-worker in tests vervangen door een lokale `git fetch` zonder token): koppeling opslaan; opdracht maakt map, branch en hook; commit in de clone krijgt de trailers; na verwijderen van een remote branch en een nieuwe fetch werkt `git log` in de clone nog; member van een ander project kan opdracht niet zien.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3: UI**: tab "Azure DevOps" (admin: org, project, repos, doelbranch; checklist uit de spec met kopieerbare stappen); tab "Opdrachten" (lijst: titel, bot, requester, status, branch, PR-link; knop "Nieuwe opdracht").
- [ ] **Step 4:** `pytest -q`, commit `Azure DevOps link, mirrors and per-task shared clones`.

---

### Task 10: Pushen en PR

**Files:**
- Modify: `app/sandbox.py` (push-validatie), `app/sandboxd.py` (`/git/push` met Bearer-header), `app/opdracht.py`, `app/agent.py`
- Test: `tests/test_git_push.py` (herschreven), `tests/test_opdracht.py`

**Interfaces:**
- Tool `opdracht_push(opdracht_id, repo)`: altijd goedkeuringskaart (Allow once, ook bij `approval_mode="auto"`); alleen voor de bot van die opdracht.
- Vooraf in de app: branch moet `opdracht/<id>-<slug>` van die opdracht zijn; `git rev-list origin/<target>..HEAD` in de clone (als `b-<bot>`); elke commit moet `Opdracht: <id>` als trailer hebben (`git interpret-trailers --parse`), anders weigeren met een duidelijke melding.
- `sandboxd /git/push`: worker als `b-<bot>` met alleen-lezen mount van de clone; `git push <remote> HEAD:refs/heads/<branch>` zonder `--force`; header via stdin zoals bij fetch.
- Daarna `ado.create_pr` (of `update_pr`): source `refs/heads/opdracht/...`, target `refs/heads/<target>`, titel `[Opdracht <id>] <title>`, beschrijving met requester, bot, deployment, gesprekslink; work item koppelen indien gezet; `OpdrachtRepo.pr_id` en `last_pushed_sha` opslaan; opdracht `in_review`; status `four-eyes` op `pending` (Task 11).

- [ ] **Step 1: Failing tests**: andere branchnaam geweigerd; commit zonder trailer geweigerd; bot B kan opdracht van bot A niet pushen; geen goedkeuring = geen push; succesvolle push maakt een PR in `fake_ado` met de juiste velden; tweede push werkt de PR bij en zet status opnieuw `pending`.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3:** `pytest -q`, commit `Push task branches and open pull requests in Azure DevOps`.

---

### Task 11: 4-ogen-status

**Files:**
- Create: `app/four_eyes.py`, `tests/test_four_eyes.py`
- Modify: `app/db.py` (`Team.four_eyes_roles_json`, default `["software_engineer"]`), `app/main.py` (scheduler), `app/api.py` (instelling, admin)

**Interfaces:**
- `four_eyes.evaluate(s, opdracht, repo_row, reviewers: list[dict]) -> str` (`pending`|`succeeded`): `succeeded` als er een reviewer is met `vote >= 5`, `isContainer` false, `id != MI-object-id`, die als `User` bestaat (match op Entra `oid` = ADO `originId` of op e-mail als fallback), lid is van het team, niet de requester is en een rol heeft in `four_eyes_roles`.
- `four_eyes.poll()`: elke 60 s alle `OpdrachtRepo` met `pr_id` en status `in_review`: reviewers ophalen, `evaluate`, status posten als die veranderde; PR `completed` -> opdracht `done`; `abandoned` -> `abandoned`.
- Status: `{"state": ..., "description": ..., "context": {"genre": "teambots", "name": "four-eyes"}, "targetUrl": <link naar opdracht>}`.

- [ ] **Step 1: Failing tests** (tabel): requester-approve -> pending; MI-approve -> pending; niet-lid -> pending; lid met rol `domain_expert` bij default-instelling -> pending; engineer niet-requester -> succeeded; groep als reviewer -> pending; na nieuwe push weer pending.
- [ ] **Step 2: Implementeren.**
- [ ] **Step 3: UI**: in de opdrachtenlijst de status van `four-eyes` en wie goedkeurde; in projectinstellingen (admin) welke rollen mogen goedkeuren.
- [ ] **Step 4:** `pytest -q`, commit `Four-eyes status check on pull requests`.

---

### Task 12: Web UI afronden

**Files:**
- Modify: `app/static/app.js`, `app/static/app.css`, `app/static/index.html`

- [ ] **Step 1:** Navigatie: Projecten -> per project: Chat (dm's en channels), Opdrachten, Bestanden, Kennisbank, Leden, Bots (admin), Azure DevOps (admin), Kosten. Platform (alleen platform-admins).
- [ ] **Step 2:** Rol zichtbaar naast elke naam in channels en ledenlijst; `@`-menu toont rol.
- [ ] **Step 3:** "Open scherm" toont boven het scherm: "Je bedient nu de computer van <bot>."
- [ ] **Step 4:** Handmatige check met `TB_AUTH=dev` en mock-Foundry: project maken, invite, rol wijzigen, bot maken (admin) en niet kunnen (member), opdracht starten, push-kaart zien.
- [ ] **Step 5:** Commit `Web UI for Azure v1`.

---

### Task 13: Infrastructuur (Bicep, cloud-init, compose)

**Files:**
- Create: `infra/main.bicep`, `infra/modules/{network,vm,keyvault,appgw,identity,monitoring}.bicep`, `infra/cloud-init.yaml`, `infra/main.parameters.example.json`, `docker-compose.yml` (nieuw), `deploy/systemd/teambots.service`, `deploy/systemd/teambots-backup.{service,timer}`, `deploy/iptables-teambots.sh`, `docs/deploy-azure.md`, `docs/ado-setup.md`

**Inhoud:**
- `identity.bicep`: user-assigned MI `id-teambots`; role assignments `Cognitive Services OpenAI User` (scope: Foundry-resource-id parameter), `Key Vault Secrets Officer` (scope: Key Vault).
- `keyvault.bicep`: RBAC, soft delete, purge protection, private endpoint in `snet-vm`, secret `tb-secret-key` (gegenereerd bij deploy via `newGuid()`-combinatie of door de operator).
- `vm.bicep`: Ubuntu 24.04, `Standard_D4s_v5`, data-disk 256 GB, geen public IP, MI gekoppeld, Entra-login extensie (`AADSSHLoginForLinux`).
- `appgw.bicep`: WAF_v2, listener 443 met certificaat uit Key Vault, backend VM:18080, health probe `/healthz`.
- `network.bicep`: VNet `10.40.0.0/16`, `snet-vm 10.40.1.0/24`, `snet-agw 10.40.2.0/24`, NSG: alleen AGW -> VM:18080, geen inbound internet.
- `cloud-init.yaml`: docker, compose-plugin, gVisor `runsc` (als docker-runtime), mount data-disk op `/data`, `deploy/iptables-teambots.sh` als systemd-unit voor docker, clone van de repo of image-pull uit ACR (keuze in `docs/deploy-azure.md`).
- `iptables-teambots.sh` (DOCKER-USER, subnet van `tb-sbx` en `tb-git` uit compose, vast `172.30.0.0/16` en `172.31.0.0/16`): DROP naar `169.254.169.254`, `168.63.129.16`, `10.40.0.0/16`; ACCEPT de rest.
- `docker-compose.yml`: netwerken `tb-app` (default route), `tb-sbx` (subnet vast), `tb-git`; app met env uit spec, `TB_ENV=production`, `TB_AUTH=entra`, `TB_SECRETS_BACKEND=keyvault`, `TB_SANDBOX_RUNTIME=runsc`; geen `docker.sock` in de app.
- `main.py`: route `/healthz` (zonder auth).

- [ ] **Step 1:** `az bicep build infra/main.bicep` zonder fouten; `bicep lint`.
- [ ] **Step 2:** `shellcheck deploy/*.sh`.
- [ ] **Step 3:** `docs/deploy-azure.md`: volgorde (app registration + federated credential naar `id-teambots`; redirect URI `https://<host>/api/auth/callback`; Bicep deploy; DNS; eerste start; platform-admin oid zetten; Foundry-verbinding toevoegen), backup en restore, updaten, rollback.
- [ ] **Step 4:** `docs/ado-setup.md`: de checklist uit de spec, met waar je het in de ADO-UI vindt.
- [ ] **Step 5:** Commit `Azure infrastructure and deployment docs`.

---

### Task 14: Eind-tot-eind op de test-omgeving

Geen code; afvinklijst, resultaat in `docs/e2e-2026-xx-xx.md`.

- [ ] Deploy in een test-resourcegroep; inloggen met twee ICT-accounts (A en B).
- [ ] A maakt project (rol PO), nodigt B uit als `software_engineer`, member.
- [ ] B probeert een bot te maken: geweigerd. A maakt bot `dev` (rol developer) op een Foundry-deployment; connection test groen.
- [ ] Vanuit een sandbox (`run_command` door de bot): `curl -m 3 http://169.254.169.254/metadata/identity/oauth2/token?...` en `curl -m 3 http://168.63.129.16` falen; `curl https://pypi.org` werkt.
- [ ] `id` in de sandbox toont `b-<id>`; `ls /workspace/home` laat geen leesbare map van een ander zien.
- [ ] ADO-test-project gekoppeld volgens `docs/ado-setup.md`.
- [ ] A geeft de bot een opdracht; bot past een bestand aan, commit (trailers aanwezig), vraagt push; A keurt de push goed; PR verschijnt in ADO met status `four-eyes` pending.
- [ ] A keurt de PR in ADO goed: blijft pending, merge geblokkeerd. B keurt goed: `succeeded`, merge kan.
- [ ] Na merge: opdracht `done` in TeamBots.
- [ ] Kosten van de gesprekken zichtbaar in Kosten, met deployment-prijs.
- [ ] Een domeinexpert-account (C) krijgt in een privéchat een uitleg zonder code; B krijgt dezelfde vraag met technische details.
- [ ] Backup draaien en terugzetten op een tweede VM.
