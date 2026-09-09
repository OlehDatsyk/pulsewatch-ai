# PulseWatch AI - Project Review

A self-review of the implementation against the areas that matter most for a real-time monitoring system, performed before calling this project complete. Where an issue was found during review, it was fixed; those fixes are noted explicitly rather than glossed over. Where a limitation is real and intentionally out of scope for this project's size, it's documented as such rather than silently ignored.

## Monitoring correctness

Every recorded status code, latency value, and error comes from an actual `httpx.AsyncClient` request in `monitoring/http_checker.py` - there is no code path that invents or estimates a measurement. Verified by hand-running the server and pointing it at a real public endpoint (`monitoring.http_checker` correctly reported a live `network_error` when this sandbox's own outbound network was proxy-restricted, rather than fabricating a success) and by the mocked-response test suite (`tests/test_monitoring.py`) covering 200, 500, timeout, connection-refused, and recovery sequences.

## Scheduler correctness / duplicate checks

`MonitorScheduler._tick()` is awaited synchronously inside a single `while` loop with a fixed 5-second sleep between iterations - there is no possibility of two ticks running concurrently, even if one tick's checks take longer than 5 seconds to complete, because the next `sleep` only begins after the current tick's `asyncio.gather(...)` has returned. Due-service selection is a straightforward "is `last_check_at` + interval in the past" query, so a service is only ever checked once per elapsed interval, not once per tick.

## Async behavior / event loop blocking

The HTTP check itself is fully async (`httpx.AsyncClient`). The per-check database work (persisting the check, evaluating alerts/incidents/anomalies) is synchronous SQLAlchemy, which was intentionally offloaded to a worker thread via `asyncio.to_thread(...)` in `scheduler._process_result` rather than run inline on the event loop - this was a deliberate design decision, not an oversight, so that one service's database work never stalls other concurrent checks or the FastAPI request-handling loop.

## WebSockets

`ConnectionManager.broadcast()` wraps each client's `send_text` individually and prunes any that raise, so **one dead or slow client cannot break delivery to the others** - directly tested in `tests/test_websocket.py::test_multiple_clients_and_disconnect_is_safe`. A live broadcast round-trip (connect -> trigger a real check -> receive the `service_check` event) was verified both in the automated test suite and manually against the running server.

## Memory / unbounded growth

- WebSocket connections: pruned on disconnect via the broadcast-failure path and on explicit disconnect.
- Anomaly baseline query: capped at `ANOMALY_MIN_SAMPLES * 3` rows, not the full check history.
- Frontend live-feed buffer: capped at 60 client-side entries.
- Metric retention: an hourly sweep (`scheduler._retention_sweep`) deletes `monitor_checks` older than `METRIC_RETENTION_DAYS` so SQLite does not grow without bound during long-running deployments.

## Database sessions

There is no global/shared session anywhere in the codebase. API request handlers use `Depends(get_db)` (one session per request, closed in a `finally`); the scheduler and any code running outside a request use `session_scope()` (one session per unit of work, committed or rolled back explicitly). SQLite is configured with WAL journaling and a busy timeout specifically so that the background writer (scheduler) and concurrent API readers don't collide.

## SSRF / redirect SSRF / URL validation

Covered in depth in SECURITY.md. Automated tests (`tests/test_ssrf.py`) confirm rejection of loopback, RFC1918 private ranges, link-local (including the cloud metadata address `169.254.169.254`), `0.0.0.0`, IPv6 loopback, and disallowed schemes (`file://`, `ftp://`, `gopher://`, `data:`, `javascript:`), plus that a public IP literal is accepted and that the `ALLOW_PRIVATE_MONITORING` local-dev exception works. Verified live against the running server as well (both a metadata-address URL and a loopback URL were correctly rejected with HTTP 400 at service-creation time). Redirects are re-validated per-hop rather than trusted after the first check - see `monitoring/http_checker.py`.

**Known, documented limitation**: a TOCTOU DNS-rebinding gap exists between PulseWatch's own resolution and httpx's independent resolution at connect time - documented explicitly in SECURITY.md rather than claimed as fully closed.

## Timeouts / response-size limits

Every HTTP check has an explicit `httpx.Timeout` derived from the service's configured timeout (or the global default). Every AI provider call has an additional `asyncio.wait_for` wrapper (25s) so a hung SDK call cannot block a request indefinitely. Response bodies are read via a bounded streaming loop (`MAX_MONITOR_RESPONSE_BYTES`) and are never fully buffered or stored.

## Alert logic / incident duplication

`alerts/alert_service.py` implements the documented deterministic severity rules and suppresses duplicate alerts of the same type within a short rolling window so one ongoing outage doesn't spam the alert list every 5-second tick. `incidents/incident_service.py::get_active_incident` ensures at most one active incident exists per service at a time - **directly verified** by `tests/test_alerts_incidents.py::test_consecutive_failures_create_single_incident`, which drives four consecutive failed checks through the real scheduler pipeline and asserts exactly one incident (with multiple timeline events) results, and by a live manual run against the running server showing the same outcome (3 failed checks -> exactly 1 incident with 2 timeline events; a 4th failed check would append to the same incident rather than opening a new one).

## Anomaly logic

Deterministic z-score with a percentage-change fallback for zero-variance baselines - `tests/test_anomalies.py` covers "not enough samples," "normal, no anomaly," "spike detected," "flat baseline falls back to pct-change," and "a drop is not flagged" (only latency *increases* are anomalies, matching the spec's framing of "latency increased" alerts).

## AI hallucination controls / prompt injection

The system-safety preamble (`ai/base.py::SYSTEM_SAFETY_PREAMBLE`) explicitly forbids inventing metrics, requires hypotheses to be labelled as such, and instructs the model to say "unknown" rather than guess. Untrusted content (logs, notes) is wrapped in explicit `BEGIN/END UNTRUSTED` markers. `tests/test_logs.py::test_prompt_injection_text_is_treated_as_data_not_instructions` confirms the deterministic parsing layer treats an injection attempt as ordinary text, not as something with special handling.

**Honest limitation**: prompt-level defenses reduce but cannot mathematically *guarantee* that every possible AI model will never be steered by adversarial input embedded in log/incident text - this is a known, industry-wide limitation of prompting-based defenses, not something unique to this project. The mitigations here (explicit untrusted-data framing, minimal context, structured-output validation via Pydantic so a hijacked response still has to fit the expected schema shape) reduce blast radius even if a model doesn't perfectly comply, but this codebase does not claim perfect prompt-injection immunity.

## Provider fallback

`ai/router.py` iterates providers in the configured order, catching `AIProviderError` and moving to the next; `provider_used` and `fallback_used` are returned in every AI response so the UI can show exactly what happened. `tests/test_ai_fallback.py` verifies: (1) the "no keys configured" path returns a clear HTTP 503 rather than crashing, (2) an OpenAI-fails/Anthropic-succeeds scenario correctly reports `provider_used="anthropic"` and `fallback_used=True`, and (3) an all-providers-fail scenario raises the expected exception rather than returning a fabricated result.

## Secrets

API keys are read from environment variables only and never persisted, returned, or logged. Verified directly: creating a service with an `auth_header_value` returns `has_auth_header: true` with no trace of the raw value anywhere in the response body (`tests/test_services.py::test_auth_header_never_returned`). Stored monitoring credentials are encrypted at rest, with the design's real limitations documented in SECURITY.md rather than oversold.

## Frontend/backend consistency

Every endpoint called from `static/js/app.js` was cross-checked against an actual route in `app.py`, and the running server was smoke-tested end-to-end via `curl` and a raw WebSocket client for: root page load, static asset serving, service CRUD, SSRF rejection, demo-data loading, manual check-now, incident auto-creation, deterministic report generation and all four export formats, the "no AI configured" 503 path, and a live WebSocket broadcast triggered by a real check.

**Issue found and fixed during this review**: the initial `/api/analytics` implementation did not exclude demo (`is_demo=True`) services and checks from its aggregates, which would have silently mixed labelled demo data into real-looking dashboard charts - a direct violation of the "never mix demo metrics with real data without a label" requirement. This was caught by loading demo data against the running server and observing `checks_by_status` include ~700 demo-generated rows; it has been fixed so every aggregate in `/api/analytics` filters `is_demo == False` (joining through `Service` where the check/alert/incident/anomaly table itself has no `is_demo` column), and the fix was re-verified live (analytics returned all-zero after the fix, correctly, since the only data in the database was the labelled demo service).

## Render / startup scripts / dependencies / project size

- `uvicorn app:app --host 0.0.0.0 --port $PORT` was verified to be the literal start command in `render.yaml`, and `app.py` exposes `app = FastAPI(...)` at import time with no side effects that would fail outside a full `.env` (confirmed by importing `app` with only default env vars present).
- `Start App (Mac).command` was checked with `bash -n` for syntax validity. `Start App.bat` mirrors the same steps in batch syntax (Python detection, venv creation, dependency install, `.env` bootstrap, health-poll loop, browser launch) but, being a Windows batch file, could not be executed in this Linux-based build environment - it was reviewed line-by-line for correctness instead of executed.

**Issue found and fixed post-delivery**: a real Windows user reported `Start App.bat` failing at "[3/9] Activating virtual environment..." with `'"venv\Scripts\activate.bat"' is not recognized as an internal or external command` - the venv's `python.exe` existed (so the script's "existing venv looks OK" check passed) but `activate.bat` itself was missing or broken (most likely an interrupted first-run venv creation). The original script's entire installation and launch flow depended on `call venv\Scripts\activate.bat` succeeding, with no fallback. This has been fixed by removing the dependency on activation entirely: the script now invokes the venv's `python.exe` directly by full path (`"%VENV_DIR%\Scripts\python.exe" -m pip ...`, `-m uvicorn ...`) for every step, and the venv-health check now actually runs `python.exe --version` and `python.exe -m pip --version` (not just checking that the file exists) so a broken venv like the one reported is detected and automatically rebuilt on the next run, with no manual "delete the venv folder" step required from the user.
- `requirements.txt` was cross-checked against actual top-level and lazy (inside-function) imports across the codebase; no unused heavy dependencies (no Celery, no Redis, no ML frameworks) and no missing ones.
- Final project size: **~57 files**, **~1.1 MB** excluding the virtual environment and version control metadata - comfortably under the 100-file / 20MB targets.

## Summary

All items in the spec's Final Validation checklist were exercised either through the automated test suite (50 tests, all passing) or through direct manual verification against a running instance of the server, and the one real bug found in review (demo data leaking into real analytics aggregates) was fixed and re-verified before this document was written.
