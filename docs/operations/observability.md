# Observability

> **Stand 26-11:** de app-kant staat op `main`, maar de infra (Log Analytics, App Insights) is met PR 97708 even teruggedraaid zodat de app weer uitrolt. Er komt dus nog geen telemetrie binnen. Aanzetten: een Owner draait `./scripts/deploy.sh` en merget `infra/observability`. Zie [besluit 015](../decisions/015-observability-otel-app-insights.md).

TeamBots sends traces, metrics and logs with OpenTelemetry to Application Insights `appi-teambots`. The data is
stored in the Log Analytics workspace `log-teambots` (both in `rg-teambots`; 30 days, a daily cap of 1 GB). These
resources and the `logRetentionDays`/`logDailyCapGb` parameters come with the `infra/observability` branch; they are
not in `infra/main.bicep` on `main` (see the note above).

```
app (FastAPI + bridge) ──OTel SDK (azure-monitor-opentelemetry)──► Application Insights ──► Log Analytics
   auth: managed identity of the VM (DisableLocalAuth: no ingestion key works)
sandboxd (no network) ── not exported itself; the app's httpx spans time every call to it
```

`app/telemetry.py` sets it up at startup when `APPLICATIONINSIGHTS_CONNECTION_STRING` is set; `scripts/deploy.sh`
puts it in `/etc/teambots/app.env` from the Bicep output `appInsightsConnectionString`; while that output is missing
the variable stays empty. Without it (locally, in tests) nothing is exported and
logs only go to stdout, each line with its trace id.

## What is recorded

| Span | Kind (App Insights table) | Attributes |
|---|---|---|
| HTTP requests of the app and the bridge (not `/healthz` and the SSE stream `…/events`) | server (`requests`) | route, status; no query string |
| `turn` | consumer (`requests`) | `teambots.turn.id`, `.bot.id`, `.bot.handle`, `.bot.kind`, `.chat.id`, `.project.id`, `gen_ai.request.model`, `teambots.turn.status`, `teambots.coding.slot_wait_s`; coding runs also `teambots.coding.num_turns`, `.cost_usd`, `.duration_api_ms`, `.is_error`, `.resumed`, `.exit_code` and their token usage |
| `chat <model>` | client (`dependencies`) | `gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, `.output_tokens`, `.cache_read.input_tokens`, `.cache_creation.input_tokens` |
| `execute_tool <tool>` | internal (`dependencies`) | `gen_ai.tool.name`, `teambots.tool.outcome` (ok, error) |
| `approval <tool>` | internal (`dependencies`) | `gen_ai.tool.name`, `teambots.approval.id`, `teambots.approval.decision` (allow_once, allow_always, deny, expired, cancelled) |
| HTTP calls (httpx) | client (`dependencies`) | AI Foundry, Azure DevOps, ARM, sandboxd (`http://sandboxd/...`) |

A turn is its own trace, linked to the request that started it. Its model calls, tools, approvals and the HTTP
calls below them are its children.

Metrics (`customMetrics`), with `teambots.project.id`, `teambots.bot.handle`, `teambots.bot.kind` and
`gen_ai.request.model` as dimensions:

| Metric | Unit | Extra dimensions |
|---|---|---|
| `teambots.turns` | turns | `teambots.turn.status` |
| `teambots.turn.duration` | s | `teambots.turn.status` |
| `teambots.coding.slot_wait` | s | |
| `teambots.llm.tokens` | tokens | `gen_ai.token.type` (input, output, cache_read, cache_write) |
| `teambots.tool.calls` | calls | `gen_ai.tool.name`, `teambots.tool.outcome` |
| `teambots.approvals.open` | approvals | |
| `teambots.approval.wait` | s | `gen_ai.tool.name`, `teambots.approval.decision` |

Logs: the `app.*` loggers at `TB_LOG_LEVEL` (default INFO) go to `traces`, exceptions to `exceptions`, with the
trace id of the turn or request they belong to.

**Privacy.** Only ids, names, models, counts and durations. Never chat messages, prompts, tool arguments or tool
output; URL query strings are removed from every span (`RedactQuery`). `tests/test_telemetry.py` checks this.

## Queries (Application Insights → Logs)

Turns per bot and status, last 24 hours:

```kusto
requests
| where timestamp > ago(24h) and name == "turn"
| summarize turns = count(), p50_s = percentile(duration, 50) / 1000, p95_s = percentile(duration, 95) / 1000
    by bot = tostring(customDimensions["teambots.bot.handle"]), status = tostring(customDimensions["teambots.turn.status"])
```

Tokens per project and model, per day:

```kusto
customMetrics
| where name == "teambots.llm.tokens"
| summarize tokens = sum(valueSum) by bin(timestamp, 1d), project = tostring(customDimensions["teambots.project.id"]),
    model = tostring(customDimensions["gen_ai.request.model"]), type = tostring(customDimensions["gen_ai.token.type"])
```

Everything of one turn (from a turn id in the app):

```kusto
let op = toscalar(requests | where name == "turn" and customDimensions["teambots.turn.id"] == "123" | project operation_Id);
union requests, dependencies, traces, exceptions
| where operation_Id == op
| order by timestamp asc
```

Failed turns with their exception:

```kusto
requests
| where name == "turn" and success == false
| join kind=leftouter (exceptions | project operation_Id, outerMessage) on operation_Id
| project timestamp, bot = customDimensions["teambots.bot.handle"], turn = customDimensions["teambots.turn.id"], outerMessage
```

Slow or failing model calls:

```kusto
dependencies
| where name startswith "chat "
| summarize calls = count(), failed = countif(success == false), p95_s = percentile(duration, 95) / 1000 by name
```

## Sampling and cost

All traces are kept by default. Set `OTEL_TRACES_SAMPLER=microsoft.fixed_percentage` with
`OTEL_TRACES_SAMPLER_ARG=0.25` (or `microsoft.rate_limited` with traces per second) in `/etc/teambots/app.env` to
sample. Metrics are not sampled. The daily cap in Log Analytics stops ingestion for the rest of the day once reached.

## Next

- Alerts (failed turns, 5xx, availability of `/healthz`) and a workbook with cost, latency and errors per bot.
- OpenTelemetry of Claude Code itself in the project containers, through the bridge.
- VM and Docker logs with the Azure Monitor Agent.
