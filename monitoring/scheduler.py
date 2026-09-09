"""
PulseWatch AI - Background Monitoring Scheduler
===================================================
An asyncio-based background monitor that runs alongside FastAPI (no
Celery/Redis required). Every tick it finds services due for a check,
performs the checks concurrently (bounded by a semaphore), and pipes
each result through: status engine -> persistence -> status-transition
detection -> anomaly detection -> alert engine -> incident engine ->
WebSocket broadcast.

The HTTP request itself is async (httpx). The database work for each
result is synchronous SQLAlchemy, so it is offloaded to a worker thread
via asyncio.to_thread to avoid blocking the event loop while other
checks are in flight.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from alerts import alert_service
from anomalies.detector import detect_latency_anomaly
from config import settings
from database import session_scope
from incidents import incident_service
from models import Anomaly, MonitorCheck, Service, StatusEvent
from monitoring.http_checker import perform_check, CheckResult
from monitoring.status_engine import evaluate_check
from realtime.websocket_manager import manager
from security.secrets import decrypt_value

logger = logging.getLogger("pulsewatch.scheduler")

TICK_SECONDS = 5
RETENTION_SWEEP_INTERVAL_SECONDS = 3600


class MonitorScheduler:
    def __init__(self) -> None:
        self._task: Optional[asyncio.Task] = None
        self._semaphore = asyncio.Semaphore(settings.MAX_CONCURRENT_CHECKS)
        self._running = False
        self._last_retention_sweep = 0.0
        self.stats = {"checks_run": 0, "started_at": None}

    def start(self) -> None:
        if self._task is not None:
            return
        self._running = True
        self._task = asyncio.create_task(self._run_loop(), name="pulsewatch-scheduler")
        self.stats["started_at"] = datetime.now(timezone.utc).isoformat()
        logger.info("Monitoring scheduler started (tick=%ss, max_concurrent=%s)", TICK_SECONDS, settings.MAX_CONCURRENT_CHECKS)

    async def stop(self) -> None:
        self._running = False
        if self._task:
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None
        logger.info("Monitoring scheduler stopped.")

    async def _run_loop(self) -> None:
        try:
            while self._running:
                try:
                    await self._tick()
                except Exception:  # noqa: BLE001
                    logger.exception("Scheduler tick failed; will retry next tick.")
                await asyncio.sleep(TICK_SECONDS)
        except asyncio.CancelledError:
            raise

    async def _tick(self) -> None:
        due_service_ids = await asyncio.to_thread(self._find_due_service_ids)
        if due_service_ids:
            await asyncio.gather(*(self._check_with_limit(sid) for sid in due_service_ids))

        now = time.monotonic()
        if now - self._last_retention_sweep > RETENTION_SWEEP_INTERVAL_SECONDS:
            self._last_retention_sweep = now
            await asyncio.to_thread(self._retention_sweep)

    def _find_due_service_ids(self) -> list[int]:
        with session_scope() as db:
            services = db.query(Service).filter(Service.enabled == True, Service.is_demo == False).all()  # noqa: E712
            now = datetime.now(timezone.utc)
            due = []
            for s in services:
                interval = max(s.check_interval_seconds or settings.DEFAULT_CHECK_INTERVAL_SECONDS, settings.MIN_CHECK_INTERVAL_SECONDS)
                if s.last_check_at is None:
                    due.append(s.id)
                    continue
                last = s.last_check_at
                if last.tzinfo is None:
                    last = last.replace(tzinfo=timezone.utc)
                if now - last >= timedelta(seconds=interval):
                    due.append(s.id)
            return due

    async def _check_with_limit(self, service_id: int) -> None:
        async with self._semaphore:
            await self.run_check(service_id)

    def _retention_sweep(self) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=settings.METRIC_RETENTION_DAYS)
        with session_scope() as db:
            deleted = db.query(MonitorCheck).filter(MonitorCheck.timestamp < cutoff, MonitorCheck.is_demo == False).delete(synchronize_session=False)  # noqa: E712
            if deleted:
                logger.info("Retention sweep: deleted %d monitor_checks older than %s days", deleted, settings.METRIC_RETENTION_DAYS)

    async def run_check(self, service_id: int) -> Optional[dict]:
        """Runs one real check for a service and processes the full
        pipeline. Safe to call directly for the manual 'Run Check Now'
        action, outside of the scheduling tick."""
        service_snapshot = await asyncio.to_thread(self._load_service_for_check, service_id)
        if service_snapshot is None:
            return None

        url, timeout_s, auth_name, auth_value = service_snapshot
        result = await perform_check(
            url=url,
            timeout_seconds=timeout_s,
            auth_header_name=auth_name,
            auth_header_value=auth_value,
        )

        events = await asyncio.to_thread(self._process_result, service_id, result)
        for event_type, payload in events:
            await manager.broadcast(event_type, payload)

        self.stats["checks_run"] += 1
        return {"service_id": service_id, "status_code": result.status_code, "success": result.network_ok}

    def _load_service_for_check(self, service_id: int):
        with session_scope() as db:
            service = db.query(Service).filter(Service.id == service_id).first()
            if service is None or not service.enabled:
                return None
            auth_value = None
            if service.auth_header_value_encrypted:
                auth_value = decrypt_value(service.auth_header_value_encrypted)
            return service.url, service.timeout_seconds or settings.DEFAULT_MONITOR_TIMEOUT_SECONDS, service.auth_header_name, auth_value

    def _process_result(self, service_id: int, result: CheckResult) -> list[tuple[str, dict]]:
        """All synchronous DB work for one check result. Runs in a worker
        thread. Returns a list of (event_type, payload) tuples to
        broadcast over WebSocket after the transaction commits."""
        broadcast_events: list[tuple[str, dict]] = []

        with session_scope() as db:
            service = db.query(Service).filter(Service.id == service_id).first()
            if service is None:
                return []

            evaluation = evaluate_check(
                result,
                expected_status_code=service.expected_status_code,
                latency_warning_ms=service.latency_warning_ms,
                latency_critical_ms=service.latency_critical_ms,
            )

            check = MonitorCheck(
                service_id=service.id,
                status_code=result.status_code,
                response_time_ms=result.response_time_ms,
                success=evaluation.success,
                error_type=result.error_type,
                error_message=result.error_message,
                content_type=result.content_type,
                response_bytes=result.response_bytes,
            )
            db.add(check)

            previous_status = service.status or "unknown"

            if evaluation.success:
                service.consecutive_failures = 0
            else:
                service.consecutive_failures = (service.consecutive_failures or 0) + 1

            service.status = evaluation.status
            service.last_check_at = datetime.now(timezone.utc)
            service.last_status_code = result.status_code
            service.last_latency_ms = result.response_time_ms
            service.last_error_type = result.error_type
            service.last_error_message = result.error_message
            db.flush()

            broadcast_events.append(("service_check", {
                "service_id": service.id,
                "service_name": service.name,
                "status": evaluation.status,
                "status_code": result.status_code,
                "latency_ms": result.response_time_ms,
                "success": evaluation.success,
                "error_type": result.error_type,
            }))

            if previous_status != evaluation.status:
                db.add(StatusEvent(
                    service_id=service.id,
                    from_status=previous_status,
                    to_status=evaluation.status,
                    reason=evaluation.reason,
                ))
                broadcast_events.append(("service_status_changed", {
                    "service_id": service.id,
                    "service_name": service.name,
                    "from_status": previous_status,
                    "to_status": evaluation.status,
                    "reason": evaluation.reason,
                }))

            # --- Anomaly detection (latency), only on successful checks
            # with a real measured latency.
            if result.response_time_ms is not None and evaluation.status != "offline":
                recent = (
                    db.query(MonitorCheck.response_time_ms)
                    .filter(
                        MonitorCheck.service_id == service.id,
                        MonitorCheck.id != check.id,
                        MonitorCheck.response_time_ms.isnot(None),
                    )
                    .order_by(MonitorCheck.timestamp.desc())
                    .limit(settings.ANOMALY_MIN_SAMPLES * 3)
                    .all()
                )
                baseline = [r[0] for r in recent]
                anomaly = detect_latency_anomaly(baseline, result.response_time_ms)
                if anomaly and anomaly.is_anomaly:
                    anomaly_row = Anomaly(
                        service_id=service.id,
                        metric="latency_ms",
                        method=anomaly.method,
                        baseline_value=anomaly.baseline_value,
                        observed_value=anomaly.observed_value,
                        deviation_score=anomaly.deviation_score,
                        description=anomaly.description,
                    )
                    db.add(anomaly_row)
                    db.flush()
                    alert_service.create_anomaly_alert(db, service, anomaly.description, {
                        "method": anomaly.method,
                        "baseline_value": anomaly.baseline_value,
                        "observed_value": anomaly.observed_value,
                        "deviation_score": anomaly.deviation_score,
                    })
                    broadcast_events.append(("anomaly_detected", {
                        "service_id": service.id,
                        "service_name": service.name,
                        "description": anomaly.description,
                        "method": anomaly.method,
                    }))

            # --- Alert engine
            new_alerts = alert_service.evaluate_alerts(
                db, service,
                evaluation_status=evaluation.status,
                evaluation_reason=evaluation.reason,
                status_code=result.status_code,
                latency_ms=result.response_time_ms,
                error_type=result.error_type,
                previous_status=previous_status,
            )
            for a in new_alerts:
                broadcast_events.append(("alert_created", {
                    "alert_id": a.id, "service_id": service.id, "service_name": service.name,
                    "alert_type": a.alert_type, "severity": a.severity, "message": a.message,
                }))

            # --- Incident engine
            if evaluation.status == "offline" and service.consecutive_failures >= settings.FAILURES_BEFORE_INCIDENT:
                evidence_lines = [
                    f"{datetime.now(timezone.utc).strftime('%H:%M:%S UTC')} - {evaluation.reason}",
                ]
                incident_severity = new_alerts[0].severity if new_alerts else "high"
                incident = incident_service.open_or_update_incident_for_outage(
                    db, service, evaluation.reason, incident_severity, evidence_lines,
                )
                broadcast_events.append(("incident_created" if incident.status == "open" and len(incident.events) <= 2 else "incident_updated", {
                    "incident_id": incident.id, "service_id": service.id, "service_name": service.name,
                    "title": incident.title, "severity": incident.severity, "status": incident.status,
                }))

            if previous_status in ("offline", "degraded") and evaluation.status == "online":
                alert_service.resolve_alerts_for_recovery(db, service)
                downtime_seconds = self._estimate_downtime_seconds(db, service.id)
                incident = incident_service.handle_recovery(db, service, downtime_seconds)
                if incident:
                    broadcast_events.append(("incident_updated", {
                        "incident_id": incident.id, "service_id": service.id, "service_name": service.name,
                        "title": incident.title, "severity": incident.severity, "status": incident.status,
                    }))

        return broadcast_events

    def _estimate_downtime_seconds(self, db: Session, service_id: int) -> Optional[float]:
        first_offline_event = (
            db.query(StatusEvent)
            .filter(StatusEvent.service_id == service_id, StatusEvent.to_status == "offline")
            .order_by(StatusEvent.timestamp.desc())
            .first()
        )
        if not first_offline_event:
            return None
        ts = first_offline_event.timestamp
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return (datetime.now(timezone.utc) - ts).total_seconds()


scheduler = MonitorScheduler()
