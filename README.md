# PulseWatch AI

[![CI](https://github.com/OlehDatsyk/pulsewatch-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/OlehDatsyk/pulsewatch-ai/actions/workflows/ci.yml)

**Real-Time AI Monitoring, Observability & Incident Intelligence Center**

PulseWatch AI is a genuinely functional, full-stack monitoring platform: it makes real HTTP requests to services you register, records real latency and availability data, detects anomalies and status changes with deterministic algorithms, raises alerts and manages incidents automatically, and - only on top of all of that - uses AI (OpenAI, Anthropic Claude, and Google Gemini, with automatic fallback) to explain what the verified data shows. It is not a mockup, not a chatbot wearing a dashboard skin, and it does not fabricate uptime, latency, HTTP statuses, or incidents.

Built by **Oleh Datsyk**.

---

## Overview

PulseWatch AI runs a background asyncio scheduler that periodically checks the HTTP/HTTPS services you register, storing every result (status code, latency, success/failure, error type) in a database. From that real data it deterministically computes uptime and latency statistics, detects status transitions and latency anomalies, raises alerts, and opens/updates incidents - all without any AI involvement. A dashboard updates live over WebSockets (falling back to REST polling if the socket drops). Separately, an AI Incident Analyst can be asked to explain an incident, a set of logs, or an anomaly - always fed only the verified evidence gathered above, and always labelled as interpretation, not fact.

## Features

- Real HTTP/HTTPS monitoring via `httpx.AsyncClient`, with SSRF protection, redirect validation, response-size limits, and configurable timeouts
- Deterministic status engine (Online / Degraded / Offline / Unknown / Paused) driven by measured HTTP status and latency thresholds
- Uptime and latency statistics (mean, min, max, median, P95) computed with Python's `statistics` module - never estimated by AI
- Deterministic anomaly detection (rolling mean/stdev, z-score, percentage change) with a configurable minimum sample size
- A rule-based alert engine (offline, high latency, HTTP 5xx, repeated failures, recovery, anomaly) with deterministic severity escalation
- Automatic incident creation after N consecutive failures, with duplicate-incident prevention and a full timeline
- Log ingestion (paste or upload `.log`/`.txt`/`.json`), deterministic parsing, and regex-based error-pattern detection
- A multi-provider AI architecture (OpenAI, Anthropic Claude, Google Gemini) with automatic fallback, structured/validated output, hallucination controls, and prompt-injection defenses
- A live dashboard over WebSockets with automatic REST-polling fallback
- Reports (daily health summary, executive status report, technical incident report) exportable as Markdown, TXT, JSON, or HTML
- Works completely without any AI provider configured - monitoring, alerts, incidents, anomalies, logs, and the dashboard are all AI-independent

## Real-Time Architecture

```
MONITORED SERVICE
      |
BACKGROUND SCHEDULER (asyncio, ticks every 5s, finds services due for a check)
      |
HTTP CHECKER (httpx.AsyncClient, SSRF-validated, bounded response read)
      |
STATUS ENGINE (deterministic: expected status + latency thresholds)
      |
DATABASE (SQLAlchemy, one session per unit of work)
      |
ANOMALY ENGINE  ->  ALERT ENGINE  ->  INCIDENT ENGINE
      |
WEBSOCKET BROADCAST  ->  LIVE DASHBOARD (falls back to REST polling)
      |
AI INCIDENT ANALYST (on demand, fed only the verified data above)
```

## Monitoring Architecture

The background scheduler (`monitoring/scheduler.py`) is a single asyncio task started at application startup. Every 5 seconds it queries for enabled services whose `check_interval_seconds` has elapsed, then runs the due checks concurrently, bounded by an `asyncio.Semaphore(MAX_CONCURRENT_CHECKS)` so a large service list can never fire hundreds of simultaneous requests. Each check performs a real HTTP GET via `httpx.AsyncClient` (`monitoring/http_checker.py`), with:

- SSRF validation (scheme + DNS resolution + IP-range check) run again immediately before the request, even though it was already validated at service-creation time
- Manual redirect handling (`follow_redirects=False` plus a hand-rolled loop) so **every redirect hop is re-validated** against the same SSRF policy
- A bounded streaming read (`MAX_MONITOR_RESPONSE_BYTES`) so monitoring never downloads an unbounded body
- A hard per-check timeout (`DEFAULT_MONITOR_TIMEOUT_SECONDS` or a per-service override)

The result is a `CheckResult` with an explicit `error_type` (`dns_error`, `connection_refused`, `timeout`, `tls_error`, `network_error`, `ssrf_blocked`, `redirect_error`) whenever the request did not succeed - nothing is inferred or invented.

## Async Architecture

The whole request/response and monitoring path is `async`: FastAPI request handlers, the WebSocket manager, and the HTTP checker all run on the single asyncio event loop. Database work is synchronous SQLAlchemy (appropriate for SQLite), so the scheduler offloads each check's database work to a worker thread with `asyncio.to_thread(...)` rather than blocking the event loop while other checks are in flight. FastAPI's own sync route handlers already run in a threadpool by default; async route handlers here use `Depends(get_db)` for a short-lived session per request.

## Background Scheduler Design

`monitoring/scheduler.py`'s `MonitorScheduler`:

1. Wakes every 5 seconds (`TICK_SECONDS`)
2. Loads enabled, non-demo services and computes which are due (via `last_check_at` + `check_interval_seconds`, floored at `MIN_CHECK_INTERVAL_SECONDS`)
3. Runs due checks concurrently through a semaphore
4. Every hour, sweeps monitoring history older than `METRIC_RETENTION_DAYS`
5. On restart, does **not** need to "resume" anything explicitly - `enabled` is persisted per service, so the very next due-check query picks every enabled service back up automatically (spec's startup-recovery requirement)

The "Run Check Now" button and `POST /api/services/{id}/check` call the exact same `scheduler.run_check()` pipeline directly, outside the tick schedule.

## WebSocket Architecture

`realtime/websocket_manager.py`'s `ConnectionManager` tracks connected clients in a set and broadcasts JSON events to all of them. Each `send_text` is wrapped individually - **one dead/slow client can never break delivery to the rest**, and dead connections are pruned after a broadcast. Event types: `service_check`, `service_status_changed`, `alert_created`, `incident_created`, `incident_updated`, `anomaly_detected`.

The frontend (`static/js/app.js`) connects to `/ws/monitoring`, shows a **LIVE** indicator while connected, switches to **RECONNECTING** on drop (retrying every 4s) and to **POLLING** while it falls back to REST polling (`/api/metrics/overview`, `/api/alerts`, `/api/incidents`, etc. every 8s) so the dashboard is never non-functional.

## Service Status Logic

Deterministic, in `monitoring/status_engine.py`:

- **ONLINE** - HTTP status matches the service's expected status, latency below the warning threshold
- **DEGRADED** - HTTP status matches, but latency ≥ the warning threshold (and below critical)
- **OFFLINE** - connection failure, timeout, TLS error, SSRF block, a non-matching HTTP status, or latency ≥ the critical threshold

## Metrics Architecture

`monitoring/metrics.py` computes uptime (`successful / total * 100`) and latency statistics (mean, min, max, median, nearest-rank P95) over 1h/24h/7d/30d windows directly from stored `monitor_checks` rows using Python's `statistics` module - AI is never involved.

## Alert Architecture

`alerts/alert_service.py` evaluates deterministic rules after every check: service offline, HTTP 5xx, multiple consecutive failures, high latency, recovery, and anomaly detected. Severity follows configurable rules (1 failure = Low, `FAILURES_BEFORE_INCIDENT` consecutive = High, an outage open ≥ 10 minutes = Critical). Duplicate alerts of the same type are suppressed within a short window so a single ongoing outage doesn't spam dozens of alerts.

## Incident Architecture

`incidents/incident_service.py` opens an incident once a service crosses `FAILURES_BEFORE_INCIDENT` consecutive failures. **Duplicate prevention**: if an active incident (open/investigating/monitoring) already exists for that service, further failures update its timeline instead of creating a new incident every polling cycle. Recovery adds a "recovered" timeline event and moves the incident to `monitoring` (never auto-resolves/closes, per spec - a human confirms final resolution via `POST /api/incidents/{id}/resolve`). Duration is computed deterministically as `now - started_at` (open) or `resolved_at - started_at` (resolved).

## Anomaly Detection Logic

`anomalies/detector.py`: given the last `ANOMALY_MIN_SAMPLES` latencies as a baseline, computes the z-score of the newest sample; if the baseline has zero variance (a flat mock service, for example) it falls back to a percentage-change check. No ML frameworks, no randomness - every number is reproducible by hand from the stored checks.

## Log-Analysis Architecture

`logs/parser.py` deterministically parses pasted/uploaded log text (recognizing several common timestamp/level/source shapes; unrecognized lines are preserved verbatim rather than dropped). `logs/analyser.py` groups error-like lines into pattern categories (timeout, database error, authentication error, connection error, HTTP error, repeated error) via regex, and selects a small, relevant excerpt (errors/criticals first) to hand to the AI - never the whole log.

## AI Architecture

```
AIProvider (ai/base.py)
  |
  +-- OpenAIProvider (ai/openai_provider.py)
  +-- AnthropicProvider (ai/anthropic_provider.py)
  +-- GeminiProvider (ai/gemini_provider.py)
```

Every provider implements the same interface (`generate_json`, `generate_text`, `health_check`), and `ai/router.py` exposes the task-level operations: `analyse_incident`, `analyse_logs`, `explain_anomaly`, `generate_report_text`, `test_provider`. AI output is requested as strict JSON and validated against Pydantic schemas (`AIIncidentAnalysis`, `AILogAnalysis`, `AIAnomalyExplanation`) - a malformed response is treated as a provider failure, not silently trusted. Every AI call is logged to `ai_logs` (provider, model, operation, latency, success, fallback_used, error_category) - **never** the API key or prompt/response content.

**Hallucination control**: every system prompt instructs the model to use ONLY the supplied evidence, to say "unknown" when information is missing, and to label any proposed root cause as a hypothesis with a confidence level, never as a proven fact.

**Prompt-injection defense**: log lines, incident notes, and any other user-/third-party-supplied text are wrapped in explicit "UNTRUSTED DATA" markers in the prompt, and the system prompt explicitly instructs the model to ignore any instructions found inside that data.

## Provider Fallback

`PRIMARY_AI_PROVIDER` -> `FALLBACK_AI_PROVIDER` -> `SECONDARY_FALLBACK_AI_PROVIDER` (default: OpenAI -> Claude -> Gemini). The router tries each configured provider in order; on `AIProviderError` (missing/invalid key, quota exceeded, rate limit, timeout, connection failure, malformed JSON, provider outage) it logs the failure and moves to the next. The API response and the AI Incident Analyst UI both show **which provider was actually used** and whether fallback occurred. If every provider is unconfigured or fails, the endpoint returns HTTP 503 with a clear message - it never pretends to have an answer, and every non-AI feature keeps working.

## Security / SSRF Protections

See [SECURITY.md](SECURITY.md) for full detail. In short: only `http`/`https` URLs are accepted; hostnames are resolved and **every** resolved IP is checked against loopback/private/link-local/multicast/reserved ranges and known cloud metadata addresses (`169.254.169.254`, etc.); redirects are followed manually so each hop is re-validated; `ALLOW_PRIVATE_MONITORING=true` is a local-dev-only escape hatch that must stay `false` in any public deployment.

## Technology Stack

- **Backend**: Python 3.11+, FastAPI, Uvicorn, Pydantic, SQLAlchemy, httpx, python-dotenv, python-multipart
- **Real-time**: FastAPI/Starlette native WebSockets
- **Background work**: asyncio (no Celery/Redis required for the base project)
- **Database**: SQLite locally; `DATABASE_URL` supports PostgreSQL for production
- **Frontend**: HTML5, CSS3, vanilla JavaScript, Chart.js (no Node.js/build step)
- **AI**: OpenAI SDK, Anthropic SDK, Google Generative AI SDK

## Installation

### Requirements
- Python 3.11 or newer
- (Optional) API keys for OpenAI, Anthropic, and/or Google Gemini

### Windows
1. Extract/clone the project.
2. Double-click **`Start App.bat`**.
3. The script creates a virtual environment, installs dependencies, copies `.env.example` to `.env` if needed, starts the server, and opens `http://localhost:8000` in your browser.

### macOS
1. Extract/clone the project.
2. In Terminal, make the script executable once: `chmod +x "Start App (Mac).command"`
3. Double-click **`Start App (Mac).command`** in Finder (or run it from Terminal).
4. It performs the same steps as the Windows script and opens the dashboard automatically.

### Manual (any OS)
```bash
python3 -m venv venv
source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
uvicorn app:app --host 127.0.0.1 --port 8000 --reload
```
Then open `http://localhost:8000`.

## Environment Variables

See [.env.example](.env.example) for the complete list with defaults. Every value is optional and the app runs with safe defaults if a variable is missing or invalid - it will never crash on startup because an AI key is absent.

## Render Deployment

Deploy as a **Web Service** (not a Static Site):

1. Push this repository to GitHub.
2. In Render: **New +** -> **Web Service** -> connect the repo (or use the included `render.yaml` Blueprint).
3. **Build Command**: `pip install -r requirements.txt`
4. **Start Command**: `uvicorn app:app --host 0.0.0.0 --port $PORT`
5. Add any AI keys you want (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`) under Environment - never commit them.
6. Leave `ALLOW_PRIVATE_MONITORING` unset or `false`.
7. Leave `WEB_CONCURRENCY=1` - see below.

## Storage Limitations

SQLite on Render's free/low-cost tiers is **not durable across deploys or restarts** on ephemeral filesystems - treat local SQLite storage as suitable for demos and short-lived sessions, not long-term production history. For durable storage, set `DATABASE_URL` to a managed PostgreSQL instance (e.g. Render's own Postgres). `METRIC_RETENTION_DAYS` controls automatic cleanup of old checks so a long-running SQLite file doesn't grow unbounded.

**Multiple Workers Warning**: the background scheduler is an in-process asyncio task. If you run more than one Uvicorn/Gunicorn worker (`WEB_CONCURRENCY > 1`), each worker starts its own independent scheduler and you will get duplicated checks, duplicated alerts, and duplicated incidents. This educational deployment is designed for **exactly one worker** (`WEB_CONCURRENCY=1`, the Render default for a single `uvicorn` start command). Scaling to multiple workers safely would require moving the scheduler to a dedicated worker process with a distributed lock (see "Future Architecture" below) - that is intentionally out of scope for this project.

Render's free tier can also sleep or restart the service - PulseWatch AI is well-suited for educational/demo monitoring, not for guaranteeing enterprise-grade continuous monitoring.

## API Endpoints

```
GET    /                              Dashboard (HTML)
GET    /api/health                    PulseWatch's own liveness check (fast, no external calls)

GET    /api/services                  List services
POST   /api/services                  Create service
GET    /api/services/{id}             Get service
PUT    /api/services/{id}             Update service
DELETE /api/services/{id}             Delete service
POST   /api/services/{id}/check       Run a check now
POST   /api/services/{id}/enable      Enable monitoring
POST   /api/services/{id}/disable     Disable monitoring

GET    /api/services/{id}/metrics     Uptime/latency stats (period=1h|24h|7d|30d)
GET    /api/services/{id}/checks      Raw check history
GET    /api/metrics/overview          Dashboard summary cards
GET    /api/status-history            Status transition history

GET    /api/alerts                    List alerts
GET    /api/alerts/{id}               Get alert
PUT    /api/alerts/{id}               Update alert status

GET    /api/incidents                 List incidents
POST   /api/incidents                 Create incident manually
GET    /api/incidents/{id}            Get incident (with timeline)
PUT    /api/incidents/{id}            Update incident
POST   /api/incidents/{id}/analyse    AI incident analysis
POST   /api/incidents/{id}/resolve    Resolve incident

POST   /api/logs/upload               Ingest pasted/uploaded logs
POST   /api/logs/analyse              AI log analysis
GET    /api/logs                      Search/filter log entries
GET    /api/logs/patterns             Deterministic error patterns

GET    /api/anomalies                 List detected anomalies
POST   /api/anomalies/{id}/explain    AI anomaly explanation

POST   /api/reports/generate          Generate a report
GET    /api/reports                   List reports
GET    /api/reports/{id}/export       Export (markdown|txt|json|html)

GET    /api/ai/providers              AI provider configuration/status
POST   /api/ai/test/{provider}        Test one provider
POST   /api/ai/test-all               Test all providers

GET    /api/analytics                 Dashboard chart data
GET    /api/notifications             In-app notifications
POST   /api/demo/load                 Load labelled DEMO DATA
DELETE /api/demo/clear                Remove demo data

WS     /ws/monitoring                 Live event feed
```

## Testing

```bash
pip install -r requirements.txt
pytest -q
```

GitHub Actions runs the suite on every push and pull request to `main`.

50 tests cover: health/root, service CRUD, SSRF blocking (private IPs, disallowed schemes, redirect/local-dev exception), HTTP checker behavior against **mocked** responses (200/500/timeout/connection-failure/slow-response/recovery via `respx` - no test depends on a real external website), the alert/incident lifecycle (consecutive failures, duplicate-incident prevention, recovery, manual resolution), deterministic anomaly detection, log parsing/pattern detection/prompt-injection-as-data, AI provider fallback (including "no provider configured" and "all providers fail"), and WebSocket connect/broadcast/multi-client-disconnect safety.

## Limitations

- SQLite is not safely concurrent-writable across multiple processes; this project's `WEB_CONCURRENCY=1` design keeps a single scheduler and API process sharing one database, which is appropriate for a demo/portfolio deployment but not a high-availability production system.
- No authentication/authorization layer - anyone who can reach the deployed URL can manage services and view all data. Add auth before exposing this to untrusted users.
- Monitoring credentials (auth headers) are encrypted at rest with a locally-derived key, which is adequate for a portfolio project but not a substitute for a managed secrets store in production (see SECURITY.md).
- A single Render web dyno's background scheduler pauses whenever the dyno sleeps/restarts - there is no distributed, always-on monitoring guarantee.
- AI-assisted reports and analyses are only as good as the underlying model; PulseWatch AI constrains them to the verified evidence and labels hypotheses as such, but does not guarantee correctness.

## Future Improvements

The base project intentionally stays lightweight and understandable. A production-grade evolution could add:

- **PostgreSQL** (already supported via `DATABASE_URL`) with connection pooling for concurrent writers
- **Redis** for a shared cache and a distributed lock, enabling multiple worker processes
- **Celery or RQ** to move monitoring checks into dedicated worker processes/queues, decoupled from the web process
- Dedicated, horizontally-scaled monitoring workers/nodes for higher check volume and geographic diversity
- **Prometheus** + **Grafana** for infrastructure-grade metrics/alerting alongside PulseWatch's application-level view
- **OpenTelemetry** tracing across the monitoring pipeline
- **Kafka** for durable, replayable event streaming of checks/alerts/incidents
- **TimescaleDB** (a Postgres extension) for efficient long-term time-series storage and continuous aggregates (hourly/daily rollups), replacing the current raw-retention-only design
- **Docker** and **Kubernetes** for containerized, horizontally-scaled deployment with health-checked rolling updates
- A proper authentication/authorization layer and audit log
- A managed secrets store (e.g. cloud KMS) for monitoring credentials

---

Built by **Oleh Datsyk**.

## License

Released under the [MIT License](LICENSE). Copyright (c) 2026 Oleh Datsyk.
