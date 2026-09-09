"""
PulseWatch AI - Alert Engine
==============================
Deterministic alert rules evaluated after every monitoring check. AI is
never involved in deciding whether an alert fires - only in explaining
alerts/incidents after the fact.

Severity rules (configurable via config.py / environment):
  - 1 failed check                        -> Low
  - FAILURES_BEFORE_INCIDENT consecutive   -> High
  - Outage still open after 10 minutes     -> Critical
  - Latency >= warning threshold           -> Low (Medium if service is
                                               High/Critical importance)
  - Latency >= critical threshold          -> High
  - Recovery                               -> Informational
  - Anomaly detected                       -> Medium
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from config import settings
from models import Alert, AlertStatus, Notification, Service

logger = logging.getLogger("pulsewatch.alerts")

OUTAGE_CRITICAL_MINUTES = 10


def _create_alert(
    db: Session,
    service: Service,
    alert_type: str,
    severity: str,
    message: str,
    evidence: dict,
) -> Alert:
    alert = Alert(
        service_id=service.id,
        alert_type=alert_type,
        severity=severity,
        message=message,
        status=AlertStatus.OPEN.value,
        evidence_json=json.dumps(evidence, default=str),
    )
    db.add(alert)
    db.flush()

    db.add(Notification(
        notification_type="alert_created",
        title=f"{severity.upper()}: {service.name}",
        message=message,
        service_id=service.id,
    ))
    logger.info("Alert created: service=%s type=%s severity=%s", service.name, alert_type, severity)
    return alert


def _has_recent_open_alert(db: Session, service_id: int, alert_type: str, within_minutes: int = 30) -> bool:
    since = datetime.now(timezone.utc) - timedelta(minutes=within_minutes)
    return (
        db.query(Alert)
        .filter(
            Alert.service_id == service_id,
            Alert.alert_type == alert_type,
            Alert.status == AlertStatus.OPEN.value,
            Alert.created_at >= since,
        )
        .first()
        is not None
    )


def evaluate_alerts(
    db: Session,
    service: Service,
    evaluation_status: str,
    evaluation_reason: str,
    status_code: Optional[int],
    latency_ms: Optional[float],
    error_type: Optional[str],
    previous_status: str,
) -> list[Alert]:
    """Evaluate deterministic alert rules for one completed check. Returns
    newly created Alert rows (empty list if no rule fired)."""
    created: list[Alert] = []
    evidence_base = {
        "status_code": status_code,
        "latency_ms": latency_ms,
        "error_type": error_type,
        "consecutive_failures": service.consecutive_failures,
        "checked_at": datetime.now(timezone.utc).isoformat(),
    }

    # --- Recovery: informational, always useful, not spammy since it
    # only fires exactly on the transition edge.
    if previous_status in ("offline", "degraded") and evaluation_status == "online":
        if not _has_recent_open_alert(db, service.id, "recovery", within_minutes=5):
            created.append(_create_alert(
                db, service, "recovery", "informational",
                f"{service.name} recovered and is responding normally again.",
                evidence_base,
            ))

    # --- HTTP 5xx specifically (distinct signal from generic offline)
    if status_code is not None and 500 <= status_code < 600:
        if not _has_recent_open_alert(db, service.id, "http_5xx", within_minutes=10):
            created.append(_create_alert(
                db, service, "http_5xx", "medium",
                f"{service.name} returned HTTP {status_code}.",
                evidence_base,
            ))

    # --- Offline / consecutive failures
    if evaluation_status == "offline":
        failures = service.consecutive_failures
        if failures == 1:
            severity = "low"
        elif failures >= settings.FAILURES_BEFORE_INCIDENT and failures < settings.FAILURES_BEFORE_INCIDENT + 5:
            severity = "high"
        else:
            severity = "high"

        # Escalate to critical if the outage (tracked by open alerts of
        # this type) has lasted >= OUTAGE_CRITICAL_MINUTES.
        first_open = (
            db.query(Alert)
            .filter(Alert.service_id == service.id, Alert.alert_type == "service_offline", Alert.status == AlertStatus.OPEN.value)
            .order_by(Alert.created_at.asc())
            .first()
        )
        if first_open and (datetime.now(timezone.utc) - first_open.created_at.replace(tzinfo=timezone.utc)) >= timedelta(minutes=OUTAGE_CRITICAL_MINUTES):
            severity = "critical"

        if not _has_recent_open_alert(db, service.id, "service_offline", within_minutes=5):
            created.append(_create_alert(
                db, service, "service_offline", severity,
                f"{service.name} is offline. {evaluation_reason}",
                evidence_base,
            ))

        if failures >= settings.FAILURES_BEFORE_INCIDENT and failures % settings.FAILURES_BEFORE_INCIDENT == 0:
            if not _has_recent_open_alert(db, service.id, "multiple_consecutive_failures", within_minutes=10):
                created.append(_create_alert(
                    db, service, "multiple_consecutive_failures", "high",
                    f"{service.name} has failed {failures} consecutive checks.",
                    evidence_base,
                ))

    # --- Degraded (latency thresholds), only when not already failing
    if evaluation_status == "degraded":
        importance_boost = service.importance in ("high", "critical")
        severity = "medium" if importance_boost else "low"
        if not _has_recent_open_alert(db, service.id, "high_latency", within_minutes=15):
            created.append(_create_alert(
                db, service, "high_latency", severity,
                f"{service.name} latency is elevated. {evaluation_reason}",
                evidence_base,
            ))

    db.flush()
    return created


def create_anomaly_alert(db: Session, service: Service, description: str, evidence: dict) -> Alert:
    return _create_alert(db, service, "anomaly_detected", "medium", description, evidence)


def resolve_alerts_for_recovery(db: Session, service: Service) -> int:
    """Auto-resolve open service_offline / high_latency / http_5xx /
    multiple_consecutive_failures alerts once a service is confirmed
    online again. Returns count resolved."""
    open_alerts = (
        db.query(Alert)
        .filter(
            Alert.service_id == service.id,
            Alert.status == AlertStatus.OPEN.value,
            Alert.alert_type.in_(["service_offline", "high_latency", "http_5xx", "multiple_consecutive_failures"]),
        )
        .all()
    )
    for alert in open_alerts:
        alert.status = AlertStatus.RESOLVED.value
        alert.resolved_at = datetime.now(timezone.utc)
    if open_alerts:
        db.flush()
    return len(open_alerts)
