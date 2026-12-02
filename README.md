# TeamBots

TeamBots lets a small team work together with AI bots in shared projects. Each project has its own computer (a container), shared chats where people talk with each other and address bots with `@name`, and optionally a link to an Azure DevOps project. In DevOps a bot always acts on behalf of the person who addressed it.

Architecture, specs and design decisions are in [docs/](docs/README.md) ([architecture](docs/architecture/README.md), [specs](docs/specs/README.md), [decisions](docs/decisions/README.md), [operations](docs/operations/README.md)). The original design of 20-11 is kept in `docs/superpowers/`; a comparison with OpenShell (as a possible sandbox layer) is in `docs/vergelijking-teambots-openshell.md`.

## Fleet releases (operator setup)

For already provisioned organisation instances, use
`scripts/release-fleet.py` with one immutable `repository@sha256:...` app image
and the provided `scripts/deploy-fleet-instance.py` SSH/Compose adapter. Keep
SSH hosts, Compose paths and service names in a separate operator-owned
`targets.yaml`, selected through `TB_FLEET_TARGETS`; configure verified SSH
hostkeys and existing host/registry access first. The tool defaults to a
dry-run. An opt-in `azure-pipelines-fleet.yml` uses operator-provided Secure
Files and a dedicated release agent. See the [complete setup and rollback
instructions](docs/operations/organisatie-instances.md); the existing
single-instance deployment pipeline is unchanged. A normal instance can be a
home base with `TB_GATEWAY=on`, retaining its local workers and projects while
showing linked instances. No separate gateway is required; leave the legacy
gateway pipeline parameters empty. Remote chat tools require per-call approval
and explicit, revocable trust on the receiving instance.

## What it does

- **Sign-in** with Entra ID (ICT tenant). Admins are a comma-separated list in Key Vault (`teambots-admins`).
- **Projects** that anyone can create. Others join only through an invite link. Admins can archive and restore projects.
- **Chats** per project that every member sees in full. A bot responds to `@handle` in a message from a person, or from another bot (then it works for the same person; at most 5 bots in a row start each other). With `post_chat` a bot places a message in another chat of the project, marked with the bot, for whom and from which chat.
- **People** in the sidebar with their own `@handle` (first name, or full name when taken; one namespace with the bots). Each person has a role description per project, edited by that person or the owner. Bots get the team with roles in their instructions and adapt to who addresses them. `@person` starts no bot; it highlights the message for that person. A bot that lacks information asks the person whose role fits with `@handle`; that person's next message in the chat (within 72 hours) goes back to the bot without mentioning it, unless it names another bot or a person. The bot keeps working on the task of whoever gave it, but in that turn the person who answered acts: they approve its actions, and DevOps and git run with their token.
- **Mentions**: a message from a person or a bot that names someone with `@handle`, and an approval card for the person who has to decide, give that person a red badge with the count on that chat, on the project in the project switcher and in the tab title, until they open the chat. Live for the open project; other projects are checked every minute.
- **Bots** with their own instructions and a model from AI Foundry `tandi-openai`: OpenAI deployments through chat completions, Sol models through the Responses API (they take tools only there), Claude deployments through the Anthropic Messages API. Each bot has its own terminal session in the project computer. Commands and file writes need approval from the person who addressed the bot, unless the bot has "Commando's automatisch goedkeuren" turned on.
- **Files** upload to `/workspace/uploads` (max 25 MB).
- **Documents**: every `.md` file in `/workspace` opens under *Documenten*: tabs, source with line numbers, preview, and an editor that saves with a version check (a change by a bot or colleague in the meantime gives a conflict with a diff, never a silent overwrite). Open documents follow changes live. `docs/plan.md:12` in a chat message opens the file at that line. Files in `/workspace/repos` are read-only there; *Bewerken in worktree* opens a chat per repo per person with its own worktree and branch, so the edits end up in one PR.
- **Markdown** in chats: headings, lists, tables, quotes, code blocks, bold, italics, strikethrough and links, for messages from people and bots.
- **Images** in chats: `![description](/workspace/path.png)` shows a PNG, JPG, GIF or WebP from the project computer, for project members only. Pasting or dropping an image in the message box uploads it and inserts that reference. Bots can look at an image with the `view_image` tool.
- **Diagrams**: a link `[name](/workspace/path.drawio)` in a chat opens the file in draw.io inside TeamBots (self-hosted, the `drawio` service behind caddy at `/drawio/`). Saving writes the `.drawio` file and a `.png` of the same name; when a bot changed the file in the meantime you are asked before overwriting. The Files page has *Nieuw diagram* and *Bewerken*. Locally (without caddy) the editor is not there.
- **Shared project instructions** (AGENTS.md) in the project settings; bots get them in their instructions.
- **Other chats**: a bot sees only the chat it is addressed in, but can list the chats of its project and read one (`list_chats`, `read_chat`; text messages only, no approval needed). Coding bots get the same tools through the bridge. Every member sees every chat, so this shows nothing the person who addressed the bot could not see.
- **Project secrets** (Instellingen → Geheimen, `app/project_secrets.py`): API keys the team gives, stored encrypted and placed in the project computer as `/workspace/.secrets/<name>.env`; a bot asks for a missing one with `request_secret` (a card in the chat) and its output is masked. See [decision 024](docs/decisions/024-projectgeheimen.md).
- **Screen** (*Scherm*): each project computer has a browser and a screen (noVNC in the app) for logging in or watching a bot; bots use `browser_*`, `screen` and `drawio_render`. Instellingen → Projectcomputer restarts it.
- **Project overview** (owners and admins): costs per bot and model, members, repos, deployments and open work items ([spec](docs/specs/projectoverzicht.md)).
- **Voice (beta)**: talk with a bot through GPT-Live, per project switched on by an admin ([spec](docs/specs/spraak.md)).
- **Planned tasks** (*Gepland* in the chat menu ⋯, `app/schedules.py`): a message that TeamBots posts in a chat on a cron (e.g. every weekday at 08:00) or once, as the person who planned it and with `@bot` in front, so the bot starts as if they had typed it. Every member can plan tasks; bots plan them with `schedule_create` (always with approval), `schedule_list` and `schedule_delete`. At most once per 15 minutes and 20 active tasks per project; a moment is skipped when the previous run is still busy or TeamBots was down; a task pauses itself when its creator left, its bot or chat is gone, or 3 runs in a row failed. See decision 025.
- **Coding bots** run Claude Code (or OpenCode with another AI Foundry model, [decision 035](docs/decisions/035-opencode-als-coding-engine.md)) in the project computer instead of TeamBots' own tool loop. Claude Code reaches the AI Foundry and TeamBots only through the app's bridge (`app/bridge.py`), with a token per turn: a proxy for Claude deployments with the app's identity, and an MCP server for approvals (the usual card in the chat), the browser and screen, the chat, secret and schedule tools, and the DevOps/GitHub and work-item tools. TeamBots admins set the memory of each project computer (2, 4 or 8 GB), and can have it built from a repo's `devcontainer.json` (only `image`/`build` and `features`, plus the fixed TeamBots layer; [decision 034](docs/decisions/034-devcontainer-projectcomputer.md)).
- **Personal bots** run on their owner's own GitHub account: chat bots on GitHub Models, coding bots on the Copilot CLI in a computer of their own per person ([decisions 031](docs/decisions/031-persoonlijke-bots.md) and [033](docs/decisions/033-copilot-cli-voor-persoonlijke-bots.md)).
- **Skills and knowledge base** (`/workspace/knowledge`): skills per project, chosen per bot, backed up per project to one repo ([decisions 036](docs/decisions/036-skills-per-bot.md) and [037](docs/decisions/037-kennisbank-sync.md)).
- **Azure DevOps** (per bot, "Repo's gebruiken"; on by default for a new bot in a project with a repo link, and turned on for the existing bots when a project gets its first link):
  - the REST API (repos, pull requests, work items, pipelines);
  - clone, fetch and push, using the delegated token of the person who addressed the bot;
  - any write to DevOps always needs approval (except `work_item_note`, a short note on a linked work item, which follows the bot's auto-approve setting).
  - DevOps is one provider behind `ScmProvider` (`app/scm/base.py`): the REST API, git URL, auth header and the texts the bot sees. Tools, the git worker and approvals are shared, so another provider (GitHub, Bitbucket) is one subclass plus its sign-in.
- **GitHub** (`app/scm/github.py`, `app/github_auth.py`): a project links to a GitHub account or organisation and the repos it chooses there. Each person links their own GitHub account once (project settings, or the card a bot shows), through the TeamBots GitHub App; bots then act on GitHub as whoever addresses them, with the same tools and approvals as DevOps, and only on the linked repos. Setup, once:
  1. Register a GitHub App. The account that owns it manages it (settings, client secret, permissions, callback URLs). Today that is the personal account `koenvanwijk`, so only that account can change the app or renew its client secret; GitHub can transfer an app to an organisation later (app settings, Advanced, Transfer ownership), after which every owner of that organisation can manage it. The secrets and installations stay valid after a transfer. The app's name, and so its slug (`github.com/apps/<slug>`) and client id, are unique on all of GitHub; a free-looking name (404 on `github.com/apps/<name>`) may still be taken by a private app, which you only find out when creating it. Callback URL `https://<fqdn>/auth/github/callback`, "Expire user authorization tokens" on, webhook off, repository permissions Contents and Pull requests read and write (Metadata read). Under "Where can this GitHub App be installed?" choose **Any account**, otherwise it can only be installed on the account that owns the app. No private key is needed: TeamBots only uses tokens per person.
  2. Put `teambots-github-client-id`, `teambots-github-app-slug` (the app's URL name) and `teambots-github-client-secret` in Key Vault. GitHub shows up in the project settings within five minutes; without these secrets it stays hidden.
  3. Per organisation (or personal account): an **owner** installs the app there, for all repos or a selection (`https://github.com/apps/<slug>/installations/new`; the project settings show this button when the app is missing). The project settings then offer the accounts and organisations where the app is installed (and the person sees that installation) as a list, their own account first. A member can only request the installation.

  One app per TeamBots environment: a test or customer environment gets its own app (e.g. `teambots-ict-test`) with its own three secrets. An app can have up to 10 callback URLs, so environments could share one, but then they share the client secret too.

  What is global and what is per organisation:

  | What | How often | Who |
  |---|---|---|
  | Create the GitHub App ("Any account") | once per TeamBots environment | the app's owner (now `koenvanwijk`) |
  | The three secrets in Key Vault | once per TeamBots environment | a TeamBots admin |
  | Install the app on an organisation or account | per organisation | an owner of that organisation |
  | Link your own GitHub account | once per person, for all organisations | everyone |
  | Choose the organisation and repos | per TeamBots project | the project's owner |

  The secrets belong to the app, not to an organisation: the client secret is the app's own secret, not a key that grants access to an organisation. Which organisations take part is decided on GitHub, by installing the app; a new organisation needs no change in Key Vault, and people who already linked GitHub do not link again. "Any account" lets any organisation that has the link install the app (it is not listed in the Marketplace); that alone gives nothing, because only TeamBots users can link a project, and the three conditions below still apply.

  What a bot may do on GitHub is always the smallest of three things: the repo is in the app's installation, the app's permissions allow the action, and the GitHub account of the person who addresses the bot has those rights on the repo itself (owner, collaborator, organisation base permission, team or role). Someone with read access can clone through a bot but not push. A project link stores only the account and the chosen repos, no installation or token; the project settings warn when a linked repo is no longer reachable with your own account. People see which GitHub account they linked ("Gekoppeld als @login"); a 401 from GitHub shows the "Koppel GitHub" card again, and a 403 or 404 tells the bot which condition is missing. Organisations with **SAML SSO** only count when the token is authorised for them: link GitHub with an active SSO session for that organisation, otherwise its repos behave as if there is no access (404).

## Read-only API for assistants

`app/api/v1.py`: JSON for an assistant (or a status overview) that wants the state of a project in one call instead of reading chat by chat. Only `GET`; approving, posting and changing stay in the app. Sign-in is the same Microsoft login (the `tb_session` cookie); a personal read-only token is not there yet.

| URL | What |
|---|---|
| `GET /api/v1/projects` | your projects (id, name) |
| `GET /api/v1/projects/{projectId}/status` | `open_actions` (a bot's open question to a person, a bot busy with a task) and `pending_approvals` |
| `GET /api/v1/me/notifications[?include_read=true]` | messages that name you and approval cards for you, over all projects; unread unless asked |
| `GET /api/v1/me/approvals` | approvals that wait for you, over all projects |
| `GET /api/v1/projects/{projectId}/{actions\|approvals\|notifications}/{id}` | one item, also after it is closed (`status`) |
| `GET /api/v1/projects/{projectId}/chats[?include_archived=true]` | chats with last message time and busy bots |
| `GET /api/v1/projects/{projectId}/chats/{chatId}/messages[?before_id=&limit=]` | text messages, oldest first, page back with `before_id` |
| `GET /api/v1/projects/{projectId}/search?q=` | search the messages of all chats (case-insensitive), newest first |
| `GET /api/v1/me/open-items[?project_id=]` | what waits for you: questions, approvals, unread mentions, bot tasks for you |
| `GET /api/v1/projects/{projectId}/tasks[?status=open\|recent\|all]` | bot tasks (turns) |
| `GET /api/v1/projects/{projectId}/pull-requests[?repo=&pr_id=&status=]` | pull requests of the linked repos, read with your own Azure DevOps or GitHub token |

Ids are stable: a prefix and the database id (`q-12` open question, `turn-34` bot task, `apr-5` approval, `n-78` notification, `p-3` project), so they do not change when a text changes. Every item, in every endpoint, has the same fields: `id`, `type` (question, bot_task, approval, mention), `status` (open or closed) with `outcome` (how it closed), `title`, `summary`, `project`, `project_id`, `channel` (the chat), `chat_id`, `message_id`, `since`, `from`/`from_type`, `bot`, `tool`, `waiting_on`/`waiting_on_type` (person or bot)/`waiting_on_handle`, `url` and `api_url`; a field that does not apply is `null`. `url` is a web page on the same path without `/api/v1` that opens the chat the item comes from (through the login when signed out). Every response has `generated_at`; all times are ISO 8601 in UTC (`2026-11-25T12:00:00Z`).

Agents find the API on their own (`app/api/discovery.py`, all public, the API itself still needs the login): an OpenAPI 3 spec of `/api/v1` at `/api/v1/openapi.json` (with the response models and the cookie login), `/llms.txt`, an RFC 9727 API catalog at `/.well-known/api-catalog`, a `robots.txt` that allows only those and points to them, a `Link` header (`service-desc`, `service-doc`, `api-catalog`) on the home page and every `/api/v1` response, and the same links in the HTML head.

`TB_ENABLE_DOCS=1` adds a Swagger UI at `/api/v1/docs` on that same spec; it is off by default. It shows only `/api/v1`, never the app's other routes, and "Try it out" can only send GET. Signed in, it runs with your own session; signed out, every call gives 401. The page loads Swagger UI's script and style from the jsDelivr CDN. The spec itself stays on for agents either way.

## MCP server (Grok and other assistants)

`app/mcp/`: a remote MCP server at `/mcp` (streamable HTTP, MCP 2025-06-18 and 2025-03-26, stateless: one JSON answer per POST, no SSE, no session id), a thin layer over the read-only API above. Read tools: `projects_list`, `project_status`, `chats_list`, `chat_read`, `chats_search`, `my_open_items`, `tasks_list`, `pr_status`; each calls the same function as its `/api/v1` endpoint, as the person who owns the key, so it sees exactly what they see in the app. Write tool (scope `write`): `chat_post` posts a message in a chat as that person, through the same code as the composer (`api/chats.post_text`: auto-mention, `@bot` starts it, a reply without `@` answers the bot that asked). The server labels it in `Message.meta.via` (`source`, `credential`, `client` = the OAuth client's or key's name); the client can not set or change that. Bots see the author as `Koen (via Grok)`, `chat_read` returns `via`. It can not approve, delete or change settings. `TB_MCP_WRITES_PER_MINUTE` (default 10) per key or grant.

- **API keys** (`app/mcp/keys.py`): `POST /api/me/api-keys` `{"name", "scope": "read"|"write", "expires_days": 1-365 (default 90)}` returns `tbk_...` once; `GET /api/me/api-keys` lists them (prefix, scope, expiry, last use, status); `DELETE /api/me/api-keys/{id}` revokes. Only an HMAC-SHA256 with a pepper from Key Vault is stored. Managing keys needs the normal sign-in; a key can not manage keys. At most 20 active keys per person.
- **Calling**: `Authorization: Bearer tbk_...` (or `X-API-Key`). No, an unknown, revoked or expired key: 401 with `WWW-Authenticate: Bearer`.
- **Origin**: a request with an `Origin` header must come from the app's own origin or `TB_MCP_ALLOWED_ORIGINS` (comma-separated), else 403. Requests without Origin (servers, apps) pass.
- **Rate limits**: `TB_MCP_RATE_PER_MINUTE` per key (default 60); `TB_MCP_AUTH_FAILURES_PER_MINUTE` per IP for requests without a valid key (default 10). 429 with `Retry-After`.
- **Per tool**: the key's scope must cover the tool's (write includes read; every tool now needs read, a read key does not even see write tools), and project membership is checked on every call.
- **No secrets out**: tools return chosen fields only, and every string goes through `app/mcp/redact.py` (tokens, keys, JWTs, `password=...`, private keys, credentials in URLs) before it leaves.
- **Audit**: every request that reaches the key check is a row in `mcpaudit` (time, key, person, IP, method, tool, arguments without secrets, outcome, detail, duration), also the refused ones.
- **Off** without the Key Vault secret `teambots-mcp-key-pepper` (at least 32 characters; env `TB_SECRET_TEAMBOTS_MCP_KEY_PEPPER`): `/mcp` answers 503 and no keys can be made. Changing the pepper invalidates every key.

**OAuth** (`app/mcp/oauth.py`), for clients that connect as a person without a pasted key, such as Grok's custom connectors. TeamBots is the authorization server for `/mcp` only; who you are comes from the normal Microsoft login.

- Discovery: `/mcp` without a valid token answers 401 with `WWW-Authenticate: Bearer resource_metadata="…/.well-known/oauth-protected-resource/mcp"` (RFC 9728); `/.well-known/oauth-authorization-server` (RFC 8414) lists the endpoints.
- `POST /oauth/register` (RFC 7591): public clients only (`token_endpoint_auth_method` `none`). Redirect URIs must be https on a host in `TB_OAUTH_REDIRECT_ALLOWLIST` (default `grok.com,x.ai,localhost`; subdomains count) or http(s) on localhost/127.0.0.1 when `localhost` is in that list. Never approved: gone after 24 hours. 10 per IP per minute.
- `GET /oauth/authorize`: authorization code with PKCE S256 only, exact redirect URI, `resource` (when given) must be this `/mcp`. Signed out, through `/auth/login` first. A consent page rendered by the server (not in `app/static`) shows the client, the host it sends you back to and the scope; Toestaan/Weigeren posts back with a signed, 10-minute form.
- `POST /oauth/token`: code → access token `tbo_…` (1 hour) + refresh token `tbr_…` (30 days). A refresh rotates both; an old refresh token or a code used again revokes the whole grant. 30 per IP per minute.
- `POST /oauth/revoke` (RFC 7009). `GET`/`DELETE /api/me/oauth-grants[/{id}]` (normal login only): the apps that have access, and revoking them.
- Scopes `read` and `write` (write includes read; the consent page says what write allows). A client gets what it asks for; no scope means read. Tokens are stored as HMAC with the same pepper as the keys. An OAuth token passes the same checks in `/mcp` as an API key (scope per tool, membership, rate limit, audit with `oauth_grant_id`, redaction).

Try it with MCP Inspector: `npx @modelcontextprotocol/inspector --cli https://<host>/mcp --transport http --header "Authorization: Bearer tbk_..." --method tools/list`.

## Running locally

```bash
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/uvicorn tests.mock_llm:app --port 8791 &          # scripted model
TB_DEV_LOGIN=1 TB_SANDBOX=local TB_LLM_BASE_URL=http://127.0.0.1:8791 TB_LLM_API_KEY=test-key \
TB_MODELS=gpt-4o TB_SECRET_TEAMBOTS_SECRET_KEY=dev TB_SECRET_TEAMBOTS_ADMINS=you@ict.nl \
TB_SECRET_TEAMBOTS_ENTRA_CLIENT_SECRET=x TB_PUBLIC_URL=http://localhost:8090 \
.venv/bin/uvicorn app.main:app --port 8090
```

Open http://localhost:8090 and sign in with the development login. A message like `@bot TOOL:{"name":"run_command","arguments":{"command":"ls"}}` makes the mock call a tool. `TB_SANDBOX=local` runs commands as plain processes on your machine. It is for development only and needs `tmux`.

## Tests

```bash
.venv/bin/pytest
```

Or open the repo in a dev container (`.devcontainer/`: Python 3.12 and tmux as in the CI, Node 22); the dependencies are installed on creation.

## Deploying to Azure

```bash
./scripts/deploy.sh
```

The script runs these steps in order, and is safe to run again:

1. Creates `rg-teambots`.
2. Deploys `infra/main.bicep`: VM, network, ACR, Key Vault, backup, the office-hours schedule (VM on weekdays 09:00-18:00, [decision 039](docs/decisions/039-vm-alleen-tijdens-kantooruren.md)) and roles on `tandi-openai` (Log Analytics and Application Insights come with `infra/observability`, not yet on `main`).
3. Creates the Entra app registration `TeamBots`.
4. Sets the Key Vault secrets.
5. Builds the images in ACR.
6. Starts the app on the VM with docker compose.

Without Azure (a VPS, Coolify, Dokploy, a NAS): `deploy/selfhost/`, see [docs/operations/self-host.md](docs/operations/self-host.md). The whole stack locally with Docker (localhost, development login, mock LLM): `sh deploy/selfhost/local.sh up`.

You need Owner on the subscription and the right to create app registrations. If users in the tenant may not consent to Azure DevOps themselves, an Entra admin must grant admin consent once for the `TeamBots` app.

Change the admins:

```bash
az keyvault secret set --vault-name <kv-teambots-...> -n teambots-admins --value "a@ict.nl,b@ict.nl"
```

The app picks up the change within 5 minutes.

### CI/CD

Every push to `main` (so every merge) runs the pipeline in `azure-pipelines.yml`: the tests, and when they pass, `TB_APP_ONLY=1 scripts/deploy.sh`. That builds the images and rolls out the app; it skips Bicep, the app registration and Key Vault. A merge during a run waits for it.

The pipeline signs in through the service connection `teambots-deploy`: Azure Resource Manager with workload identity federation on the managed identity `id-teambots-deploy` in `rg-teambots`. Each run gets a short-lived OIDC token, so there is no password or secret in DevOps that can leak or expire. The identity has Contributor on `rg-teambots` only, so it cannot hand out roles.

A branch policy on `main` requires the same tests on every pull request (build validation, without the deploy): a PR can only be completed when they pass. That also blocks direct pushes to `main`, except for accounts with "Bypass policies when pushing" on the repo (today: ralf.van.meer@ict.nl). Bots push with the token of the person who asked them, so they have that person's rights.

A change in `infra/` stops the pipeline's deploy: run `./scripts/deploy.sh` locally as an Owner first. That run records the deployed `infra/` in the tag `teambots-infra-tree` on the resource group; the pipeline compares against it.

Logs, traces and metrics go to stdout until the observability infra is deployed, then to Application Insights `appi-teambots` (see [docs/operations/observability.md](docs/operations/observability.md)).

Manage the VM with `az vm run-command invoke -g rg-teambots -n vm-teambots --command-id RunShellScript --scripts "..."`. SSH is closed in the NSG. For real SSH, temporarily add a rule for your own IP; the key is in `.deploy/`.

## Configuration (environment)

| Variable | Meaning |
| --- | --- |
| `TB_PUBLIC_URL` | Public address; the redirect URI is `{TB_PUBLIC_URL}/auth/callback` |
| `TB_TENANT_ID`, `TB_CLIENT_ID` | Entra app registration |
| `TB_KEYVAULT_URL` | Key Vault holding `teambots-admins`, `teambots-secret-key`, `teambots-entra-client-secret`, `teambots-mcp-key-pepper` (MCP server; without it `/mcp` is off), optionally `teambots-voice-key` and `teambots-github-*` |
| `TB_MCP_ALLOWED_ORIGINS`, `TB_MCP_RATE_PER_MINUTE`, `TB_MCP_AUTH_FAILURES_PER_MINUTE`, `TB_MCP_WRITES_PER_MINUTE`, `TB_OAUTH_REDIRECT_ALLOWLIST` | MCP server: browser origins besides the app's own, calls per key per minute (60), calls without a valid key per IP per minute (10), chat_post calls per key or grant per minute (10), hosts OAuth clients may redirect to (`grok.com,x.ai,localhost`) |
| `TB_FOUNDRY_ENDPOINT`, `TB_FOUNDRY_RESOURCE_ID` | AI Foundry for chat and for the list of deployments |
| `TB_ROUTER_MODEL` | Microsoft-Decision deployment in the same Foundry resource for the automatic @mention (deploy default `router-decision`; empty: off). Per project an owner switches it on |
| `TB_ROUTER_THRESHOLD_HUMAN`, `TB_ROUTER_THRESHOLD_BOT`, `TB_ROUTER_MARGIN`, `TB_ROUTER_TIMEOUT` | When a guess becomes a mention: 0.75 for a person, 0.85 for a bot, at least 0.2 ahead of number two, within 3 s. Calibrate with `python -m app.eval_router` |
| `TB_SANDBOX` | `docker` (production, via sandboxd) or `local` (development) |
| `TB_ACR_ID`, `TB_ACR_SERVER` | ACR for project computers built from a repo's devcontainer.json (set by `deploy.sh`; empty: the setting is not offered). See [decision 034](docs/decisions/034-devcontainer-projectcomputer.md) |
| `TB_DEVCONTAINER_FEATURE_REGISTRIES` | Registries devcontainer features may come from (default `ghcr.io,mcr.microsoft.com`) |
| `TB_IDLE_MINUTES` | Stop a project computer after this long without use (default 120) |
| `TB_APPROVALS` | `1`: bots ask for approval before commands, file writes, DevOps writes and pushes (rules in `app/tools.py`). Off by default (every action allowed), also on the VM via `deploy.sh` (since 30-11-2026); pass `TB_APPROVALS=1` to turn them on |
| `TB_DEVOPS_ORG` | Default DevOps organisation (`ictnv`) |
| `TB_DEV_LOGIN` | `1` enables the development login. Never on a server |
| `TB_BRIDGE`, `TB_BRIDGE_PORT` | `1` starts the bridge for coding agents (default port 8091) |
| `TB_BRIDGE_URL` | How a project container reaches the bridge (default `http://172.30.0.1:8091`) |
| `TB_SANDBOXD_URL`, `TB_SANDBOXD_TOKEN`, `TB_SANDBOXD_CA` | sandboxd on another host (`https://<private ip>:8443`, see `docker-compose.sandbox-host.yml`). Wins over `TB_SANDBOXD_SOCKET`; token required, same value as on the sandbox host |
| `TB_BRIDGE_PRIVATE_IP` | Compose: the web VM's private IP (VNet or WireGuard) where sandbox hosts elsewhere reach the bridge; unset: loopback only |
| secret `teambots-compute-targets` | JSON with the extra sandbox hosts (Azure, Hetzner, other) a TeamBots admin can choose per project; see `app/sandbox/targets.py` and `docs/plans/compute-targets.md` |
| `APPLICATIONINSIGHTS_CONNECTION_STRING` | Sends traces, metrics and logs to Application Insights (set by `deploy.sh`); unset: stdout only |
| `TB_LOG_LEVEL` | Level of the `app.*` loggers (default `INFO`) |
| `TB_VERSION` | Shown as `service.version` in telemetry (the image tag, set by `deploy.sh`) |
| `OTEL_TRACES_SAMPLER`, `OTEL_TRACES_SAMPLER_ARG` | Trace sampling, e.g. `microsoft.fixed_percentage` and `0.25` |

## Roadmap

The roadmap lives in one place: Azure DevOps, Epic [333053 "TeamBots roadmap"](https://dev.azure.com/ictnv/Center%20of%20Innovation/_workitems/edit/333053) with its Features and backlog items (tag `TeamBots`; [all of them with their state](https://dev.azure.com/ictnv/Center%20of%20Innovation/_queries/query/?wiql=SELECT%20%5BSystem.Id%5D%2C%5BSystem.WorkItemType%5D%2C%5BSystem.Title%5D%2C%5BSystem.State%5D%2C%5BSystem.ChangedDate%5D%20FROM%20WorkItems%20WHERE%20%5BSystem.TeamProject%5D%20%3D%20%40project%20AND%20%5BSystem.Tags%5D%20CONTAINS%20%27TeamBots%27%20AND%20%5BSystem.State%5D%20%3C%3E%20%27Removed%27%20ORDER%20BY%20%5BSystem.State%5D%2C%5BSystem.ChangedDate%5D%20DESC)). It is not copied here, so it cannot run behind.

A chat about a roadmap item is linked to it (chat menu ⋯ → Instellingen… → Werkitems), and the item's state follows the pull requests: Committed while a PR that mentions `AB#<id>` is open, Done after the merge. See [docs/specs/werkitems.md](docs/specs/werkitems.md).
