"""
PulseWatch AI - Incident Management
======================================
Automatic incident creation, duplicate prevention, timeline tracking,
and duration calculation. All deterministic - AI is only used later to
*explain* an incident, never to decide whether one should exist.

Duplicate prevention (spec #99): while a service already has an open
incident (status in open/investigating/monitoring), new failures update
that SAME incident's timeline instead of creating a new incident every
polling cycle.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy.orm import Session

from models import Incident, IncidentEvent, IncidentStatus, Notification, Service

logger = logging.getLogger("pulsewatch.incidents")

ACTIVE_STATUSES = (IncidentStatus.OPEN.value, IncidentStatus.INVESTIGATING.value, IncidentStatus.MONITORING.value)


def get_active_incident(db: Session, service_id: int) -> Optional[Incident]:
    return (
        db.query(Incident)
        .filter(Incident.service_id == service_id, Incident.status.in_(ACTIVE_STATUSES))
        .order_by(Incident.started_at.desc())
        .first()
    )


def add_event(db: Session, incident: Incident, event_type: str, description: str) -> IncidentEvent:
    event = IncidentEvent(incident_id=incident.id, event_type=event_type, description=description)
    db.add(event)
    db.flush()
    return event


def _severity_for_new_incident(service: Service, alert_severity: str) -> str:
    order = ["informational", "low", "medium", "high", "critical"]
    idx = order.index(alert_severity) if alert_severity in order else 2
    if service.importance == "critical":
        idx = max(idx, order.index("high"))
    elif service.importance == "high":
        idx = max(idx, order.index("medium"))
    return order[idx]


def open_or_update_incident_for_outage(
    db: Session,
    service: Service,
    reason: str,
    alert_severity: str,
    evidence_lines: list[str],
) -> Incident:
    """Called once a service crosses FAILURES_BEFORE_INCIDENT consecutive
    failures. Updates an existing active incident if one exists for this
    service (dedup), otherwise creates a new one."""
    existing = get_active_incident(db, service.id)

    if existing is not None:
        add_event(
            db, existing, "status_change",
            f"Additional failure observed (consecutive failures: {service.consecutive_failures}). {reason}",
        )
        for line in evidence_lines:
            add_event(db, existing, "evidence", line)
        db.flush()
        return existing

    incident = Incident(
        service_id=service.id,
        title=f"{service.name} is experiencing an outage",
        severity=_severity_for_new_incident(service, alert_severity),
        status=IncidentStatus.OPEN.value,
        description=reason,
    )
    db.add(incident)
    db.flush()

    for line in evidence_lines:
        add_event(db, incident, "evidence", line)
    add_event(db, incident, "created", f"Incident created after {service.consecutive_failures} consecutive failed checks.")

    db.add(Notification(
        notification_type="incident_created",
        title=f"New incident: {service.name}",
        message=incident.title,
        service_id=service.id,
        incident_id=incident.id,
    ))
    logger.info("Incident #%s created for service=%s", incident.id, service.name)
    return incident


def handle_recovery(db: Session, service: Service, downtime_seconds: Optional[float]) -> Optional[Incident]:
    """Called when a service transitions back to online. Does NOT
    auto-resolve/close the incident (per spec #25) - moves it to
    'monitoring' so a human (or a later automation rule) confirms
    resolution. Returns the incident if one was updated."""
    incident = get_active_incident(db, service.id)
    if incident is None:
        return None

    if downtime_seconds is not None:
        minutes = downtime_seconds / 60
        desc = f"Service recovered after approximately {minutes:.1f} minute(s) of measured downtime."
    else:
        desc = "Service recovered."

    add_event(db, incident, "recovered", desc)

    if incident.status == IncidentStatus.OPEN.value:
        incident.status = IncidentStatus.MONITORING.value
        add_event(db, incident, "status_change", "Incident moved to Monitoring after recovery was confirmed.")

    db.add(Notification(
        notification_type="service_recovered",
        title=f"Recovered: {service.name}",
        message=desc,
        service_id=service.id,
        incident_id=incident.id,
    ))
    db.flush()
    return incident


def resolve_incident(db: Session, incident: Incident, note: Optional[str] = None) -> Incident:
    incident.status = IncidentStatus.RESOLVED.value
    incident.resolved_at = datetime.now(timezone.utc)
    add_event(db, incident, "resolved", note or "Incident marked resolved.")
    db.flush()
    return incident


def compute_duration_seconds(incident: Incident) -> Optional[float]:
    started = incident.started_at
    if started is None:
        return None
    if started.tzinfo is None:
        started = started.replace(tzinfo=timezone.utc)
    end = incident.resolved_at
    if end is not None:
        if end.tzinfo is None:
            end = end.replace(tzinfo=timezone.utc)
        return (end - started).total_seconds()
    return (datetime.now(timezone.utc) - started).total_seconds()
