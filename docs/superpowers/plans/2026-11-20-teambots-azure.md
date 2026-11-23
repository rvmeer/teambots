# TeamBots op Azure, bouwplan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** TeamBots (projecten met gedeelde chats, bots met een terminal in een projectcontainer en een DevOps-koppeling namens de aanspreker) bouwen en draaiend krijgen op een Azure-VM in `rg-teambots`, met Entra-login en modellen uit `tandi-openai`.

**Architecture:** FastAPI-app met SQLite en een UI zonder build-stap. Achter een Caddy-proxy op een VM met docker compose. Projectcontainers worden alleen door `sandboxd` beheerd (de enige met de Docker-socket, bereikbaar via een Unix-socket). Modellen, Key Vault en Azure DevOps worden aangeroepen met tokens: managed identity voor Azure, het gedelegeerde Entra-token van de aanspreker voor DevOps.

**Tech Stack:** Python 3.12, FastAPI, SQLModel/SQLite, httpx, msal, azure-identity, azure-keyvault-secrets, cryptography, pytest; vanilla JS/CSS; Docker, docker compose, Caddy 2, tmux; Bicep, az CLI.

**Spec:** `docs/superpowers/specs/2026-11-20-teambots-azure-design.md` (lees die naast dit plan).

## Global Constraints

- Repo: `/Users/rvmeer/git/teambots_devops`, branch `design/teambots-azure`. De map `~/git/teambots` is alleen referentie (UI-stijl, `tests/mock_llm.py`, `app/sandboxd.py`), niets kopieren zonder dat een taak het zegt.
- Subscription `T&I Experimentation`, resource group `rg-teambots`, regio `westeurope`.
- Foundry: `tandi-openai` in `tandi-openai-rg`, endpoint `https://tandi-openai.cognitiveservices.azure.com/`, Azure OpenAI API-versie `2024-10-21`.
- Azure DevOps: resource `499b84ac-1321-427f-aa17-267ca6975798`, scopes `vso.project`, `vso.code_write`, `vso.work_write`, `vso.build_execute` onder `499b84ac-1321-427f-aa17-267ca6975798` (was `user_impersonation`, aangepast op 2026-11-23), standaardorganisatie `ictnv`.
- Key Vault-secrets: `teambots-admins` (beginwaarde `ralf.van.meer@ict.nl`), `teambots-secret-key`, `teambots-entra-client-secret`.
- VM: `Standard_D4as_v5`, Ubuntu 24.04, OS-disk 64 GB, datadisk 128 GB Premium SSD; NSG inbound alleen 80 en 443.
- Projectcontainer: 2 CPU, 2 GB, 512 processen, alle capabilities gedropt, gebruiker `bot`, workspace `/workspace`, naam `tb-p<id>`, volume `tb-p<id>`. Stil na 120 minuten zonder gebruik.
- Limieten: max 40 tool-rondes per beurt, `run_command`-timeout standaard 60 s (max 600 s), upload max 25 MB, `AGENTS.md` max 12.000 tekens in de prompt, modellijst-cache 10 minuten, admins-cache 5 minuten, sessie 30 dagen.
- UI-teksten in het Nederlands. Stijl (kleurvariabelen, donker/licht thema, sidebar, typografie) volgt `~/git/teambots/app/static/app.css`.
- Geen geheimen in repo, images of projectcontainers. Geen em dashes in teksten.
- Elke commit eindigt met `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Gelijktijdige aanspreking van dezelfde bot uit twee chats**: de tweede beurt wacht (status `queued`) en draait daarna; geen door elkaar lopende tmux-uitvoer. Test in Task 7.
2. **Bericht met `@handle` van een verwijderde of onbekende bot, of meerdere handles in een bericht**: verwijderde/onbekende bots worden genegeerd; bij meerdere handles start per bot een beurt. Test in Task 7.
3. **Verlopen of ontbrekend DevOps-refresh token** van de aanspreker: tool geeft een nette fout en de chat krijgt een kaart "Opnieuw inloggen voor DevOps"; geen crash van de beurt. Test in Task 10.
4. **Uploads met gevaarlijke namen** (`../x`, absolute paden, lege naam, dubbele naam): naam wordt opgeschoond, blijft in `uploads/`, dubbele naam krijgt een volgnummer. Test in Task 8.
5. **Toegang tot een gearchiveerd project via een oude URL, een SSE-stream of een uitnodigingslink**: geeft 404 voor niet-admins, ook voor de SSE-stream en het accepteren van een invite. Test in Task 4.

---

## Bestandsstructuur

```
app/
  config.py        env-instellingen
  secrets.py       Key Vault-secrets met env-fallback, encrypt/decrypt
  db.py            SQLModel-modellen, engine, get_session
  auth.py          Entra OIDC-login, sessies, current_user, DevOps-tokenopslag
  admins.py        admin-lijst uit Key Vault met cache
  access.py        alle toegangsregels
  events.py        SSE-bus per project
  llm.py           Azure OpenAI-client, modeltabel, deployments via ARM
  agent.py         mentions, wachtrij per bot, agent-loop, goedkeuringen
  tools.py         tooldefinities en uitvoering
  scm/base.py      ScmProvider-interface
  scm/azure_devops.py
  sandbox/base.py  Sandbox-interface
  sandbox/local.py lokale backend (dev/tests)
  sandbox/docker.py backend via sandboxd
  sandboxd.py      dienst met de Docker-socket
  api/*.py         routes: projects, bots, chats, files, admin, scm, events
  main.py          app, routers, statische bestanden, achtergrondtaken
  static/          index.html, app.css, app.js, icon.svg
sandbox/Dockerfile
Dockerfile, docker-compose.yml, deploy/Caddyfile, deploy/sandbox-net.sh
infra/main.bicep, infra/main.bicepparam
scripts/deploy.sh, scripts/cloud-init.yaml
tests/             conftest.py, mock_llm.py, mock_devops.py, test_*.py
```

---

### Task 1: Projectskelet, config, secrets en datamodel

**Files:**
- Create: `requirements.txt`, `pytest.ini`, `.gitignore`, `app/__init__.py`, `app/config.py`, `app/secrets.py`, `app/db.py`, `tests/conftest.py`, `tests/test_db.py`

**Interfaces:**
- Produces:
  - `app.config`: `DATA_DIR`, `DB_URL`, `PUBLIC_URL`, `TENANT_ID`, `CLIENT_ID`, `KEYVAULT_URL`, `FOUNDRY_ENDPOINT`, `FOUNDRY_RESOURCE_ID`, `SANDBOX_BACKEND` (`local`|`docker`), `SANDBOXD_SOCKET`, `IDLE_MINUTES=120`, `MAX_UPLOAD_MB=25`, `MAX_STEPS=40`, `DEVOPS_ORG="ictnv"`, `DEV_LOGIN` (bool, `TB_DEV_LOGIN=1`, alleen tests/lokaal), alle uit env `TB_*`.
  - `app.secrets.get_secret(name: str) -> str`: env `TB_SECRET_<NAME_UPPER_UNDERSCORE>` heeft voorrang (bijv. `TB_SECRET_TEAMBOTS_ADMINS`), anders Key Vault via `DefaultAzureCredential`. `encrypt(value: str) -> str`, `decrypt(value: str) -> str` (Fernet, sleutel = sha256 van `teambots-secret-key`).
  - `app.db`: modellen `User(id, oid, tid, email, name, created_at)`, `LoginSession(id, token_hash, user_id, created_at, expires_at)`, `UserToken(id, user_id, provider, refresh_token_enc, updated_at)`, `Project(id, name, description, owner_id, agents_md, archived_at, scm_provider, scm_org, scm_project, last_used_at, created_at)`, `Membership(id, project_id, user_id, role, removed_at)`, `Invite(id, code, project_id, created_by, revoked_at, created_at)`, `Bot(id, project_id, name, handle, instructions, model, auto_approve, scm_enabled, deleted_at, created_at)`, `Chat(id, project_id, name, created_at)`, `Message(id, chat_id, author_user_id, author_bot_id, turn_id, kind, content, meta, created_at)` met `kind` in `text|step|approval|error|relogin`, `Turn(id, bot_id, chat_id, requested_by, trigger_message_id, status, created_at, finished_at)` met `status` in `queued|running|done|stopped|error`, `Approval(id, turn_id, message_id, tool, args, status, decided_by)` met `status` in `pending|allow_once|allow_always|deny`, `AlwaysAllow(id, bot_id, chat_id, tool)`. `init_db() -> None`, `get_session()` (FastAPI dependency).
  - `tests/conftest.py`: fixture `client` (TestClient met `TB_DATA_DIR` in tmp, `TB_DEV_LOGIN=1`, `TB_SANDBOX=local`, secrets via env), fixture `login(email, name) -> TestClient` die via de dev-login inlogt.

- [ ] **Step 1:** `requirements.txt` met `fastapi>=0.115`, `uvicorn[standard]>=0.30`, `sqlmodel>=0.0.22`, `httpx>=0.27`, `msal>=1.31`, `azure-identity>=1.19`, `azure-keyvault-secrets>=4.9`, `cryptography>=42`, `python-multipart>=0.0.9`, `apscheduler>=3.10,<4`, `pytest>=8`. Venv aanmaken en installeren: `python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt`.
- [ ] **Step 2: Failing test** `tests/test_db.py::test_models_roundtrip`: maak User, Project, Membership(role="owner"), Bot(handle="dev"), Chat, Message; lees terug; `assert bot.scm_enabled is False and bot.auto_approve is False`. En `test_secret_env_fallback`: met `TB_SECRET_TEAMBOTS_ADMINS="a@x.nl"` geeft `get_secret("teambots-admins") == "a@x.nl"`; `decrypt(encrypt("geheim")) == "geheim"`.
- [ ] **Step 3:** Run `.venv/bin/pytest tests/test_db.py -v`, verwacht FAIL (import).
- [ ] **Step 4:** Implementeer `config.py`, `secrets.py`, `db.py`, `conftest.py`.
- [ ] **Step 5:** Run `.venv/bin/pytest -q`, verwacht PASS.
- [ ] **Step 6:** Commit `feat: projectskelet, config, secrets en datamodel`.

### Task 2: Entra-login, sessies en DevOps-tokenopslag

**Files:**
- Create: `app/auth.py`, `app/main.py`, `tests/test_auth.py`

**Interfaces:**
- Consumes: `app.db`, `app.secrets`, `app.config`.
- Produces:
  - Routes: `GET /auth/login` (redirect naar Entra, scopes `openid profile email offline_access` + DevOps-scope, PKCE via `msal.ConfidentialClientApplication.initiate_auth_code_flow`, flow in een kortlevende signed cookie), `GET /auth/callback` (wissel code, upsert User op `oid`+`tid`, bewaar refresh token versleuteld in `UserToken(provider="azure-devops")`, zet cookie `tb_session`), `POST /auth/logout`, `GET /api/me` -> `{id, email, name, is_admin}`. Bij `DEV_LOGIN`: `POST /auth/dev-login {email, name}`.
  - `current_user(request, session) -> User` (FastAPI dependency, 401 zonder geldige sessie).
  - `get_devops_token(user_id: int) -> str` gooit `ReloginRequired` als er geen of een ongeldig refresh token is; gebruikt `acquire_token_by_refresh_token` en slaat een nieuw refresh token weer op.
  - `class ReloginRequired(Exception)`.
  - Cookie: HttpOnly, Secure (behalve bij `DEV_LOGIN`), SameSite=Lax, 30 dagen; in DB alleen sha256 van het token.
  - Rate limit: max 10 `/auth/*`-verzoeken per IP per minuut (eenvoudige in-memory teller).

- [ ] **Step 1: Failing tests** in `tests/test_auth.py`: `test_me_requires_login` (401), `test_dev_login_then_me` (`email` terug, `is_admin` False), `test_callback_stores_encrypted_refresh_token` (monkeypatch msal-flow zodat `acquire_token_by_auth_code_flow` `{"id_token_claims": {"oid":"o1","tid":"t1","preferred_username":"A@ict.nl","name":"A"}, "refresh_token":"rt1"}` geeft; daarna staat in `UserToken.refresh_token_enc` niet `"rt1"` en `decrypt(...) == "rt1"`; e-mail opgeslagen in kleine letters), `test_get_devops_token_without_token_raises_relogin`, `test_logout_invalidates_session`.
- [ ] **Step 2:** Run, verwacht FAIL.
- [ ] **Step 3:** Implementeer `auth.py` en een minimale `main.py` (`create_app()` die routers koppelt, `init_db()` bij startup, `/healthz` zonder login, `docs_url`, `redoc_url` en `openapi_url` op `None`).
- [ ] **Step 4:** Run `.venv/bin/pytest -q`, verwacht PASS.
- [ ] **Step 5:** Commit `feat: Entra-login en sessies`.

### Task 3: Admins uit Key Vault

**Files:**
- Create: `app/admins.py`, `tests/test_admins.py`
- Modify: `app/auth.py` (`/api/me` vult `is_admin`)

**Interfaces:**
- Produces: `is_admin(email: str) -> bool` (lijst uit `get_secret("teambots-admins")`, gesplitst op komma, getrimd, kleine letters, cache 5 minuten; bij een fout van Key Vault blijft de vorige lijst gelden). `refresh_admins() -> None`.

- [ ] **Step 1: Failing tests**: `test_admin_list_parsing` (`" Ralf.van.Meer@ict.nl , b@ict.nl"` -> beide admin, `c@ict.nl` niet), `test_admin_cache_keeps_last_list_on_error`, `test_me_shows_is_admin`.
- [ ] **Step 2:** Run, verwacht FAIL. **Step 3:** Implementeer. **Step 4:** Run `-q`, PASS.
- [ ] **Step 5:** Commit `feat: admins uit Key Vault`.

### Task 4: Projecten, leden, uitnodigingen, archiveren en SSE

**Files:**
- Create: `app/access.py`, `app/events.py`, `app/api/projects.py`, `app/api/admin.py`, `app/api/events.py`, `tests/test_projects.py`

**Interfaces:**
- Consumes: `current_user`, `is_admin`, `app.db`.
- Produces:
  - `access.member_project(session, user, project_id) -> Project` (404 als geen actief lid of project gearchiveerd), `access.owner_project(...) -> Project` (403 als lid maar geen eigenaar).
  - `events.publish(project_id: int, event: dict) -> None`, `events.subscribe(project_id: int) -> AsyncIterator[dict]`.
  - Routes: `GET/POST /api/projects` (aanmaken: maker wordt `owner`, chat `algemeen` wordt aangemaakt), `GET/PATCH /api/projects/{id}` (PATCH `name`, `description`, `agents_md`: elk lid), `GET /api/projects/{id}/members`, `DELETE /api/projects/{id}/members/{user_id}` (eigenaar; eigenaar zelf niet), `POST /api/projects/{id}/transfer {user_id}` (eigenaar), `GET/POST /api/projects/{id}/invites`, `DELETE /api/projects/{id}/invites/{invite_id}` (eigenaar), `POST /api/invites/{code}/accept`, `GET /api/projects/{id}/events` (SSE).
  - Admin-routes (403 voor niet-admin): `GET /api/admin/projects` -> lijst `{id, name, owner_email, member_count, archived}` (geen inhoud), `POST /api/admin/projects/{id}/archive`, `POST /api/admin/projects/{id}/restore`. Archiveren roept `sandbox.stop(project_id)` aan (Task 5) via een hook die hier al als functie-aanroep in staat.

- [ ] **Step 1: Failing tests** in `tests/test_projects.py`: `test_create_project_makes_owner_and_general_chat`, `test_non_member_gets_404`, `test_invite_flow_and_revoke` (geaccepteerd -> lid; ingetrokken code -> 404), `test_owner_can_remove_member_member_cannot`, `test_admin_list_has_no_content_fields`, `test_archived_project_404_for_members_and_events_and_invites` (Review Focus 5: ook `/events` en `/api/invites/{code}/accept` geven 404), `test_restore_makes_project_visible`, `test_admin_without_membership_cannot_read_chats`.
- [ ] **Step 2:** Run, FAIL. **Step 3:** Implementeer. **Step 4:** Run `-q`, PASS.
- [ ] **Step 5:** Commit `feat: projecten, leden, uitnodigingen en archiveren`.

### Task 5: Sandbox-interface, lokale backend en terminal-sessie per bot

**Files:**
- Create: `app/sandbox/__init__.py`, `app/sandbox/base.py`, `app/sandbox/local.py`, `tests/test_sandbox_local.py`

**Interfaces:**
- Produces:
  - `class Sandbox(Protocol)`: `async ensure(project_id: int) -> None`, `async stop(project_id: int) -> None`, `async exec_in_session(project_id: int, bot_id: int, command: str, env: dict[str, str], timeout: float) -> ExecResult`, `async run(project_id: int, argv: list[str], stdin: bytes | None, env: dict[str, str], timeout: float) -> ExecResult` (los proces, voor git met credentials), `async read_file(project_id, path: str) -> bytes`, `async write_file(project_id, path: str, data: bytes) -> None`, `async list_files(project_id, path: str) -> list[FileEntry]`, `async delete_file(project_id, path: str) -> None`.
  - `ExecResult(output: str, exit_code: int, timed_out: bool)`, `FileEntry(path: str, size: int, is_dir: bool)`.
  - `get_sandbox() -> Sandbox` op basis van `config.SANDBOX_BACKEND`.
  - Paden zijn relatief aan `/workspace`; `..`, absolute paden en symlinks naar buiten geven `ValueError`.
  - Sessie per bot: tmux-sessie `bot<id>`. Een commando wordt uitgevoerd door in de sessie een wrapper te sturen die output naar `/tmp/tb/<bot>/<run>.out` en de exitcode naar `.rc` schrijft, en daarop te wachten (poll elke 0,2 s tot timeout). Bij timeout: `C-c` naar de sessie, `timed_out=True`. Output ingekort tot de laatste 16.000 tekens.
  - Lokale backend: workspace `DATA_DIR/workspaces/p<id>`, tmux lokaal met socket per project (`tmux -L tb-p<id>`). Alleen voor dev en tests.

- [ ] **Step 1: Failing tests** (skip als `tmux` ontbreekt): `test_session_keeps_cwd_between_commands` (`cd sub` daarna `pwd` eindigt op `/sub`), `test_exit_code_and_timeout` (`exit 3` -> 3; `sleep 5` met timeout 1 -> `timed_out`), `test_sessions_are_per_bot` (cwd bot 1 en 2 verschillen), `test_path_escape_rejected` (`../x`, `/etc/passwd`).
- [ ] **Step 2:** Run, FAIL. **Step 3:** Implementeer. **Step 4:** Run `-q`, PASS.
- [ ] **Step 5:** Commit `feat: sandbox-interface en terminal-sessie per bot`.

### Task 6: LLM-client en modellijst

**Files:**
- Create: `app/llm.py`, `app/api/models.py`, `tests/mock_llm.py`, `tests/test_llm.py`

**Interfaces:**
- Produces:
  - `async chat(model: str, messages: list[dict], tools: list[dict]) -> dict` (één assistant-bericht met optioneel `tool_calls`). POST `{FOUNDRY_ENDPOINT}openai/deployments/{model}/chat/completions?api-version=2024-10-21`, `Authorization: Bearer` van `DefaultAzureCredential` scope `https://cognitiveservices.azure.com/.default`. Env `TB_LLM_BASE_URL` overschrijft endpoint en auth (tests: mock met vaste key `test-key` als `api-key`-header).
  - `model_params(model_name: str) -> ModelParams(context_tokens: int, use_max_completion_tokens: bool, supports_temperature: bool)`: tabel op prefix (`gpt-4o`: 128000, True, True; `gpt-4.1`: 1000000, True, True; `o`-reeks en `gpt-5`: 200000/400000, True, False); onbekend: 128000, True, False.
  - `async list_deployments() -> list[ModelInfo(name: str, model: str)]`: ARM `GET https://management.azure.com{FOUNDRY_RESOURCE_ID}/deployments?api-version=2024-10-01`, alleen `properties.capabilities.chatCompletion == "true"`, cache 10 minuten. Env `TB_MODELS` (kommagescheiden) overschrijft voor tests.
  - Route `GET /api/models` (ingelogd) -> `[{name, model}]`.
  - `tests/mock_llm.py`: FastAPI-app naar het voorbeeld van `~/git/teambots/tests/mock_llm.py`, met: `TOOL:{json}` -> die tool call; laatste bericht is tool-resultaat -> `RESULT: <tekst>`; `SLOW n` -> wacht n s; anders `ECHO[<deployment>]: <laatste user-tekst>`.

- [ ] **Step 1: Failing tests**: `test_chat_against_mock` (antwoord begint met `ECHO[gpt-4o]`), `test_tool_call_from_mock`, `test_model_params_reasoning_has_no_temperature`, `test_list_deployments_filters_non_chat` (gemockte ARM-respons met een embeddings-deployment zonder `chatCompletion` -> niet in lijst).
- [ ] **Step 2:** Run, FAIL. **Step 3:** Implementeer. **Step 4:** Run `-q`, PASS.
- [ ] **Step 5:** Commit `feat: Azure OpenAI-client en modellijst`.

### Task 7: Bots, chats, agent-loop en goedkeuringen

**Files:**
- Create: `app/api/bots.py`, `app/api/chats.py`, `app/agent.py`, `app/tools.py`, `tests/test_agent.py`, `tests/test_bots_chats.py`

**Interfaces:**
- Consumes: `access`, `events.publish`, `get_sandbox()`, `llm.chat`, `llm.model_params`.
- Produces:
  - Bot-routes: `GET/POST /api/projects/{id}/bots`, `PATCH/DELETE /api/bots/{bot_id}` (elk lid; DELETE zet `deleted_at`). `handle` = naam in kleine letters, niet-alfanumeriek -> `-`, uniek binnen het project (anders 409).
  - Chat-routes: `GET/POST /api/projects/{id}/chats`, `PATCH /api/chats/{chat_id}` (naam), `GET /api/chats/{chat_id}/messages?before=<id>&limit=50`, `POST /api/chats/{chat_id}/messages {content}`, `POST /api/approvals/{approval_id} {decision: allow_once|allow_always|deny}` (alleen `Turn.requested_by`, anders 403), `POST /api/turns/{turn_id}/stop` (elk lid).
  - `agent.parse_mentions(text: str, bots: list[Bot]) -> list[Bot]`: `@handle` als los woord, uniek, verwijderde bots niet.
  - `agent.on_human_message(message: Message) -> None`: maakt een `Turn(status="queued")` per genoemde bot en zet die in de wachtrij van die bot. Berichten van bots starten nooit een beurt.
  - Wachtrij: per `bot_id` een `asyncio.Lock`-gebaseerde worker; beurten van dezelfde bot lopen na elkaar, verschillende bots parallel.
  - Systeemprompt: vaste werkwijze (antwoord in de taal van de aanspreker, kort, doe liever dan vragen) + `bot.instructions` + `project.agents_md[:12000]` + datum/tijd Europe/Amsterdam + (Task 10) DevOps-blok. Context: de laatste berichten van de chat (mens en bot, `text`-berichten) die passen binnen `context_tokens` (schatting 4 tekens per token, reserveer 8.192 voor het antwoord), oudste eerst weg.
  - `tools.definitions(bot: Bot, project: Project) -> list[dict]` en `async tools.execute(ctx: TurnContext, name: str, args: dict) -> str`. Basistools: `run_command(command, timeout?)`, `read_file(path)`, `write_file(path, content)`, `list_files(path?)`.
  - `tools.needs_approval(bot, chat_id, name, args) -> bool`: `run_command`/`write_file` tenzij `bot.auto_approve` of `AlwaysAllow(bot, chat, name)`. Approval-bericht (`kind="approval"`) met `meta={approval_id, tool, args}`; de beurt wacht op de beslissing (asyncio.Event), event `approval` via SSE.
  - Elke tool-stap wordt een `Message(kind="step", meta={tool, args, output})`. Eindantwoord `kind="text"` van de bot. Fouten van het model -> `kind="error"`. Max `MAX_STEPS` rondes.
  - Stop: zet een annuleringsvlag; lopend commando krijgt `C-c`; status `stopped`.
  - Bij elke beurt: `project.last_used_at = now`.

- [ ] **Step 1: Failing tests** `tests/test_bots_chats.py`: `test_handle_unique_per_project`, `test_member_can_edit_and_soft_delete_bot`, `test_messages_visible_to_all_members`. `tests/test_agent.py` (mock LLM uit Task 6 via `TB_LLM_BASE_URL`, lokale sandbox): `test_bot_only_replies_on_mention`, `test_bot_message_does_not_trigger_other_bot`, `test_mentions_unknown_deleted_and_multiple` (Review Focus 2), `test_run_command_needs_approval_from_requester_only` (ander lid -> 403; aanspreker allow_once -> stap met output), `test_allow_always_scoped_to_bot_and_chat`, `test_deny_returns_refusal_to_model`, `test_auto_approve_skips_card`, `test_same_bot_two_chats_is_queued` (Review Focus 1: tweede beurt `queued` terwijl eerste met `SLOW 2` loopt, daarna `done`, uitvoer niet vermengd), `test_stop_turn`.
- [ ] **Step 2:** Run, FAIL. **Step 3:** Implementeer. **Step 4:** Run `-q`, PASS.
- [ ] **Step 5:** Commit `feat: bots, gedeelde chats en agent-loop met goedkeuring`.

### Task 8: Bestanden

**Files:**
- Create: `app/api/files.py`, `tests/test_files.py`

**Interfaces:**
- Consumes: `get_sandbox()`, `access.member_project`.
- Produces: `GET /api/projects/{id}/files` (inhoud van `uploads/`), `POST /api/projects/{id}/files` (multipart, max 25 MB -> 413), `GET /api/projects/{id}/files/{name}` (download; `Content-Disposition: attachment`, behalve png/jpg/gif/webp inline), `DELETE /api/projects/{id}/files/{name}` (elk lid). `safe_upload_name(name: str, existing: set[str]) -> str`: alleen basename, tekens buiten `[A-Za-z0-9._ -]` -> `_`, leeg -> `bestand`, dubbel -> `naam (2).ext`.

- [ ] **Step 1: Failing tests**: `test_upload_list_download_delete`, `test_upload_too_large_413`, `test_dangerous_names_sanitized` (Review Focus 4: `../x.txt`, `/etc/passwd`, `""`, dubbele naam), `test_non_member_404`, `test_bot_can_read_upload` (`read_file uploads/a.txt` via tool).
- [ ] **Step 2:** Run, FAIL. **Step 3:** Implementeer. **Step 4:** Run `-q`, PASS.
- [ ] **Step 5:** Commit `feat: bestanden uploaden naar het project`.

### Task 9: sandboxd, Docker-backend, sandbox-image en stilstand

**Files:**
- Create: `app/sandboxd.py`, `app/sandbox/docker.py`, `sandbox/Dockerfile`, `tests/test_sandboxd.py`
- Modify: `app/main.py` (achtergrondtaak stilstand)

**Interfaces:**
- Consumes: `Sandbox`-protocol uit Task 5.
- Produces:
  - `sandboxd`: FastAPI-app op een Unix-socket. Endpoints `POST /ensure {project_id}`, `POST /stop {project_id}`, `POST /exec_session {project_id, bot_id, command, env, timeout}`, `POST /run {project_id, argv, stdin_b64, env, timeout}`, `POST /read {project_id, path}`, `POST /write {project_id, path, data_b64}`, `POST /list {project_id, path}`, `POST /delete {project_id, path}`, `GET /health`. `project_id` moet een positief geheel getal zijn; container-naam altijd `tb-p<id>` (afgeleid in sandboxd, nooit van de client). Image, limieten, netwerk en runtime alleen uit sandboxd's eigen env.
  - `docker run`-argumenten voor `ensure`: `-d --name tb-p<id> --memory 2g --cpus 2 --pids-limit 512 --cap-drop ALL --security-opt no-new-privileges --network tb-sandbox -v tb-p<id>:/workspace --label teambots=1 <image> sleep infinity`. Bestaat de container al maar draait niet: `docker start`.
  - `DockerSandbox` implementeert het protocol via httpx over `TB_SANDBOXD_SOCKET`. Sessielogica (tmux-wrapper) zit in sandboxd en hergebruikt de functie uit `app/sandbox/local.py` met een `docker exec`-prefix in plaats van lokaal (deel die logica in een gedeelde helper `build_session_script(...)` in `app/sandbox/base.py`).
  - `sandbox/Dockerfile`: `python:3.12-slim` + `git curl jq ca-certificates tmux nodejs npm`, gebruiker `bot` (uid 1000), `WORKDIR /workspace`.
  - Stilstand: elke 10 minuten stopt de app via `sandbox.stop` projecten met `last_used_at` ouder dan `IDLE_MINUTES`.

- [ ] **Step 1: Failing tests** `tests/test_sandboxd.py` (zonder Docker: `docker` wordt gemockt door een fake functie die argv vastlegt): `test_ensure_args_contain_limits_and_network`, `test_container_name_derived_from_int_id` (`project_id="1; rm -rf /"` -> 422), `test_image_not_overridable_by_client`, `test_idle_projects_are_stopped` (in de app, met een fake sandbox).
- [ ] **Step 2:** Run, FAIL. **Step 3:** Implementeer. **Step 4:** Run `-q`, PASS.
- [ ] **Step 5:** Commit `feat: sandboxd, Docker-backend en sandbox-image`.

### Task 10: DevOps-koppeling en SCM-tools

**Files:**
- Create: `app/scm/__init__.py`, `app/scm/base.py`, `app/scm/azure_devops.py`, `app/api/scm.py`, `tests/mock_devops.py`, `tests/test_scm.py`
- Modify: `app/tools.py` (SCM-tools), `app/agent.py` (DevOps-blok in de prompt, `relogin`-kaart)

**Interfaces:**
- Consumes: `auth.get_devops_token`, `auth.ReloginRequired`, `get_sandbox().run`, `tools.needs_approval`.
- Produces:
  - `class ScmProvider(Protocol)`: `name: str`, `async list_projects(user_id: int, org: str) -> list[str]`, `async api(user_id: int, org: str, method: str, path: str, body: dict | None) -> tuple[int, str]`, `async git_token(user_id: int) -> tuple[str, str]` (username, token), `clone_url(org: str, project: str, repo: str) -> str`, `allowed_hosts() -> set[str]`.
  - `AzureDevOpsProvider`: basis `https://dev.azure.com/{org}/`, `api-version=7.1` toegevoegd als die ontbreekt; `path` mag geen schema, host, `..` of leidende `/` bevatten; respons ingekort tot 20.000 tekens. Env `TB_DEVOPS_BASE_URL` overschrijft de basis (tests: `tests/mock_devops.py`).
  - `get_provider(name: str) -> ScmProvider` (`"azure-devops"`).
  - Routes: `GET /api/scm/projects?org=ictnv` (projecten van de ingelogde gebruiker), `PUT /api/projects/{id}/scm {provider, org, project}` en `DELETE /api/projects/{id}/scm` (eigenaar).
  - Tools (alleen als `bot.scm_enabled` en project gekoppeld): `scm_api(method, path, body?)` (pad relatief aan de organisatie), `scm_clone(repo, branch?)` -> `/workspace/repos/<repo>`, `scm_fetch(repo)`, `scm_push(repo, branch)`. Altijd met het token van `Turn.requested_by`.
  - Git met credentials: `sandbox.run(project_id, ["sh", "-c", 'IFS= read -r TB_T; export TB_T; exec git -c credential.helper= -c "credential.helper=!f() { echo username=$TB_U; echo password=$TB_T; }; f" "$@"', "git", <git-args>...], stdin=token + "\n", env={"TB_U": username, "GIT_TERMINAL_PROMPT": "0"})`. Het token komt via stdin binnen en leeft alleen in de omgeving van dat ene kortlevende git-proces (let op: de credential helper krijgt zelf git's verzoek op stdin, daarom eerst inlezen in de wrapper). Geen token in argv, in de `env` die de app meegeeft, in de bot-sessie, de git-config of op schijf. Commando's in de bot-sessie krijgen `GIT_AUTHOR_NAME/EMAIL` en `GIT_COMMITTER_NAME/EMAIL` van de aanspreker.
  - Goedkeuring: `scm_api` met een andere methode dan GET en `scm_push` vragen altijd goedkeuring, ook bij `auto_approve`; `AlwaysAllow` per tool geldt wel.
  - `ReloginRequired` -> tool-resultaat `"DevOps-login van <naam> is verlopen"` en een bericht `kind="relogin"` voor die gebruiker; de beurt gaat door.
  - Promptblok: organisatie, project, en een korte uitleg van de tools.

- [ ] **Step 1: Failing tests** `tests/test_scm.py` (mock DevOps controleert `Authorization: Bearer <token van aanspreker>`): `test_link_requires_owner`, `test_tools_absent_without_scm_enabled_or_link`, `test_scm_api_get_uses_requester_token` (twee gebruikers met andere tokens; aanspreker B -> token B), `test_scm_api_rejects_foreign_host_and_traversal` (`https://evil.com/x`, `../../x`, `/x`), `test_write_needs_approval_even_with_auto_approve`, `test_relogin_card_on_missing_token` (Review Focus 3), `test_clone_token_not_in_argv_or_env` (fake sandbox legt argv/env vast; token alleen in stdin).
- [ ] **Step 2:** Run, FAIL. **Step 3:** Implementeer. **Step 4:** Run `-q`, PASS.
- [ ] **Step 5:** Commit `feat: koppeling met Azure DevOps namens de aanspreker`.

### Task 11: Web-UI

**Files:**
- Create: `app/static/index.html`, `app/static/app.css`, `app/static/app.js`, `app/static/icon.svg`, `tests/test_ui.py`
- Modify: `app/main.py` (static mount, `/` serveert `index.html`, niet-ingelogd -> knop "Inloggen met Microsoft")

**Interfaces:**
- Consumes: alle `/api`-routes hierboven.
- Produces: een single-page UI. Stijl: neem de kleurvariabelen, het donker/licht-thema (`data-theme`, `localStorage tb_theme`) en de sidebar-opbouw over uit `~/git/teambots/app/static/app.css`. Schermen:
  - Sidebar: projecten van de gebruiker, per project de chats en de bots; knop "Nieuw project"; gebruikersmenu (thema, uitloggen); "Beheer" alleen voor admins.
  - Chat: berichten van mensen en bots, stappen per beurt ingeklapt in één regel (klik opent commando en output), goedkeuringskaarten (knoppen alleen actief voor de aanspreker), `relogin`-kaart met link naar `/auth/login`, Stop-knop bij een lopende beurt, `@`-autocomplete van bot-handles, paperclip en slepen voor upload.
  - Project-instellingen: naam, omschrijving, `AGENTS.md`, leden, uitnodigingslinks (maken, kopieren, intrekken), DevOps-koppeling (organisatie, project uit lijst).
  - Bot-instellingen: naam, instructies, model (lijst uit `/api/models`), "Commando's automatisch goedkeuren", "DevOps gebruiken".
  - Bestanden-pagina, Beheer-pagina (archiveren/terugzetten).
  - Live updates via `EventSource` op `/api/projects/{id}/events`.
  - `/?invite=<code>`: na inloggen automatisch accepteren.

- [ ] **Step 1: Failing test** `tests/test_ui.py::test_index_served_and_assets` (`/` geeft 200 met `<title>TeamBots</title>`, `/static/app.js` en `/static/app.css` 200).
- [ ] **Step 2:** Run, FAIL. **Step 3:** Implementeer de UI.
- [ ] **Step 4:** Run `-q`, PASS. Daarna handmatig lokaal: `TB_DEV_LOGIN=1 TB_SANDBOX=local TB_LLM_BASE_URL=http://127.0.0.1:8791 TB_MODELS=gpt-4o .venv/bin/uvicorn app.main:app --port 8080` met de mock op 8791; check in de browser: project aanmaken, bot maken, `@bot TOOL:{"name":"run_command","arguments":{"command":"ls"}}`, goedkeuren, upload, beide thema's.
- [ ] **Step 5:** Commit `feat: web-UI`.

### Task 12: Container-images, compose, Caddy en netwerkisolatie

**Files:**
- Create: `Dockerfile`, `.dockerignore`, `docker-compose.yml`, `deploy/Caddyfile`, `deploy/sandbox-net.sh`

**Interfaces:**
- Produces:
  - `Dockerfile` (app en sandboxd): `python:3.12-slim` + `docker-cli git ca-certificates`, `pip install -r requirements.txt`, `COPY app`, `CMD uvicorn app.main:app --host 0.0.0.0 --port 8080 --proxy-headers --forwarded-allow-ips '*'`.
  - `docker-compose.yml` services: `sandboxd` (image `${ACR}/teambots-app:${TAG}`, Docker-socket, `network_mode: none`, Unix-socket in volume `sandboxd-run`, env `TB_SANDBOX_IMAGE=${ACR}/teambots-sandbox:${TAG}`), `app` (zelfde image, `/data` op `/datadisk/teambots/data`, env uit `/etc/teambots/app.env`, netwerk `tb-app`), `caddy` (`caddy:2`, poorten 80/443, `deploy/Caddyfile`, netwerk `tb-app`). Geen poorten van `app` naar buiten.
  - `deploy/Caddyfile`: `{$TB_DOMAIN} { reverse_proxy app:8080 }`.
  - `deploy/sandbox-net.sh` (idempotent, draait bij boot via systemd): Docker-netwerk `tb-sandbox` met `com.docker.network.bridge.enable_icc=false`; iptables in `DOCKER-USER`: drop van `tb-sandbox` naar `169.254.169.254`, naar het subnet van `tb-app` en naar het VNet-bereik.

- [ ] **Step 1:** Bouw lokaal: `docker build -t teambots-app:dev . && docker build -t teambots-sandbox:dev sandbox/`; verwacht beide geslaagd.
- [ ] **Step 2:** Lokale rooktest met `TB_DEV_LOGIN=1` en de mock-LLM in compose (override-bestand alleen lokaal, niet committen): container `tb-p1` start bij eerste commando met de limieten (`docker inspect tb-p1` toont Memory 2147483648, NanoCpus 2000000000, PidsLimit 512, CapDrop ALL).
- [ ] **Step 3:** Commit `feat: images, compose en Caddy`.

### Task 13: Azure-infrastructuur en deploy-script

**Files:**
- Create: `infra/main.bicep`, `infra/main.bicepparam`, `scripts/cloud-init.yaml`, `scripts/deploy.sh`, `README.md` (vervangt de template-README)

**Interfaces:**
- Produces:
  - `main.bicep` (scope resource group `rg-teambots`): VNet `vnet-teambots` 10.60.0.0/16 met subnet 10.60.1.0/24, NSG (inbound 80 en 443 van Internet, rest dicht), Public IP Standard statisch met DNS-label `teambots-ict`, NIC, VM `vm-teambots` (D4as_v5, Ubuntu 24.04, SSH-sleutel uit parameter, wachtwoord uit, datadisk 128 GB Premium_LRS LUN 0, system-assigned identity, cloud-init uit `scripts/cloud-init.yaml`), ACR Basic `acrteambots<uniek>` (admin uit), Key Vault `kv-teambots-<uniek>` (RBAC, soft delete, purge protection), Recovery Services-kluis met dagelijkse VM-backup (7 dagen). Rollen voor de VM-identity: AcrPull op ACR, Key Vault Secrets User op Key Vault. Module op scope `tandi-openai-rg`: Cognitive Services OpenAI User en Reader op `tandi-openai`. Rol Key Vault Secrets Officer voor de deployer (parameter `deployerObjectId`). Outputs: `fqdn`, `acrName`, `keyVaultName`, `vmName`.
  - `cloud-init.yaml`: formatteer en mount de datadisk op `/datadisk`, Docker data-root `/datadisk/docker`, installeer Docker en compose-plugin, tmux niet nodig op host, `az` CLI voor `az acr login --identity`, systemd-unit voor `deploy/sandbox-net.sh`.
  - `deploy.sh` (idempotent, `set -euo pipefail`): 1) `az group create -n rg-teambots -l westeurope`; 2) Bicep uitrollen; 3) app-registratie `TeamBots` aanmaken of bijwerken (single-tenant, redirect `https://<fqdn>/auth/callback`, gedelegeerde permissies Graph `openid profile email offline_access` en Azure DevOps `vso.project`, `vso.code_write`, `vso.work_write`, `vso.build_execute`), client secret maken als `teambots-entra-client-secret` nog niet bestaat; 4) secrets zetten: `teambots-secret-key` (alleen als die niet bestaat, `openssl rand -hex 32`), `teambots-admins` (alleen als die niet bestaat, `ralf.van.meer@ict.nl`); 5) `az acr build` voor `teambots-app` en `teambots-sandbox` met tag = korte git-hash; 6) via `az vm run-command invoke` compose-file, Caddyfile, `sandbox-net.sh` en `/etc/teambots/app.env` (alleen niet-geheime instellingen: `TB_PUBLIC_URL`, `TB_TENANT_ID`, `TB_CLIENT_ID`, `TB_KEYVAULT_URL`, `TB_FOUNDRY_ENDPOINT`, `TB_FOUNDRY_RESOURCE_ID`, `TB_SANDBOX=docker`, `TB_SANDBOXD_SOCKET`, `TB_DOMAIN`) plaatsen en `docker compose pull && docker compose up -d` draaien. Lukt stap 3 niet door ontbrekende rechten, dan stopt het script met de exacte gegevens die een Entra-beheerder moet invullen.
  - README: wat TeamBots is, lokaal draaien, testen, deployen, admins aanpassen (`az keyvault secret set`), roadmap (Container Apps, AKS, Bitbucket).

- [ ] **Step 1:** `az bicep build -f infra/main.bicep`; verwacht geen fouten. `az deployment group what-if` na het aanmaken van de RG; verwacht alleen creates.
- [ ] **Step 2:** `bash -n scripts/deploy.sh` en `shellcheck scripts/deploy.sh` (als beschikbaar); verwacht geen fouten.
- [ ] **Step 3:** Commit `feat: Azure-infrastructuur en deploy-script`.

### Task 14: Uitrollen en rooktest in Azure

**Files:**
- Modify: alleen als de rooktest fouten laat zien.

- [ ] **Step 1:** Vraag de gebruiker om akkoord voor het aanmaken van de Azure-resources (kosten) en draai `scripts/deploy.sh`. Verwacht: outputs met `fqdn`.
- [ ] **Step 2:** Als admin consent nodig is: meld de gebruiker welke Entra-beheerder wat moet goedkeuren, en wacht.
- [ ] **Step 3:** Controleer `curl -s https://<fqdn>/healthz` -> `ok` en dat `https://<fqdn>/api/me` 401 geeft.
- [ ] **Step 4:** Rooktest met de gebruiker in de browser: inloggen met Entra, project aanmaken, bot met `gpt-4o` maken, `@bot` een commando laten draaien met goedkeuring, bestand uploaden, project koppelen aan DevOps-project "Center of Innovation", bot met DevOps aan een repo laten clonen en een work item laten lezen.
- [ ] **Step 5:** Commit eventuele fixes; push de branch naar DevOps alleen na akkoord van de gebruiker.
