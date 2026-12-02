# Uitrollen en CI/CD

![Van PR naar productie](../diagrams/uitrol.png)
[uitrol.drawio](../diagrams/uitrol.drawio) — zie ook [besluit 013](../decisions/013-infra-wijziging-stopt-pipeline.md) en [018](../decisions/018-deploy-overlay.md).

Zie ook [besluit 013](../decisions/013-infra-wijziging-stopt-pipeline.md).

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

## Deploying to Azure

```bash
./scripts/deploy.sh
```

The script runs these steps in order, and is safe to run again:

1. Creates `rg-teambots`.
2. Creates an SSH key in `.deploy/` (Bicep needs it) and deploys `infra/main.bicep`: VM, network, ACR, Key Vault, backup and roles on `tandi-openai` (Log Analytics and Application Insights come with `infra/observability`, see [observability.md](observability.md)). Skipped when `infra/` did not change, unless `TB_FORCE_INFRA=1`.
3. Creates the Entra app registration `TeamBots`.
4. Sets the Key Vault secrets that are missing: `teambots-entra-client-secret`, `teambots-secret-key`, `teambots-mcp-key-pepper`, and `teambots-admins` from `TB_FIRST_ADMINS`.
5. Builds the images in ACR; the sandbox image and sandboxd (own tag) only when their code changed.
6. Starts the VM when it is stopped (outside office hours, see [decision 039](../decisions/039-vm-alleen-tijdens-kantooruren.md)), waits for cloud-init, runs `sandbox-net.sh`, reloads Caddy and starts the app on the VM with `docker compose up -d`. A VM that was stopped is stopped again afterwards, unless it is already a weekday between 09:00 and 18:00.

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

A release restarts the app but not the turns: queued and running turns are resumed by the new app process, and coding bots take over the claude that kept running (decision [021](../decisions/021-beurten-overleven-een-herstart.md)). sandboxd has its own image tag and only restarts when its code changed; while it restarts, the app retries a call for up to 90 s (`CONNECT_RETRY_SECONDS`), so a bot does not stop with *Connection refused*. After a new sandbox image, project computers move to it once no bot is busy (see [sandbox-en-netwerk.md](../architecture/sandbox-en-netwerk.md)).

A change in `infra/` stops the pipeline's deploy: run `./scripts/deploy.sh` locally as an Owner first. That run records the deployed `infra/` in the tag `teambots-infra-tree` on the resource group; the pipeline compares against it.

Logs, traces and metrics go to Application Insights `appi-teambots` once the observability infra is deployed; until then only to stdout (see [observability.md](observability.md)).

Manage the VM with `az vm run-command invoke -g rg-teambots -n vm-teambots --command-id RunShellScript --scripts "..."`. SSH is closed in the NSG. For real SSH, temporarily add a rule for your own IP; the key is in `.deploy/`.

