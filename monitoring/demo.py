"""
PulseWatch AI - Demo Data
============================
Generates an explicitly-labelled DEMO service with synthetic historical
check data so a new user can see what a populated dashboard looks like
without waiting for real monitoring history to accumulate.

Demo data is ALWAYS marked is_demo=True and is excluded from the real
dashboard overview, uptime/latency aggregates, and the background
monitoring scheduler (which only ever checks is_demo=False services).
This satisfies spec #102/#103: no random values are ever mixed into
real statistics, and demo data is clearly labelled.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone

from sqlalchemy.orm import Session

from models import MonitorCheck, Service, StatusEvent

DEMO_SERVICE_NAME = "Demo Service (Synthetic Data)"


def load_demo_data(db: Session) -> Service:
    existing = db.query(Service).filter(Service.is_demo == True, Service.name == DEMO_SERVICE_NAME).first()  # noqa: E712
    if existing:
        return existing

    service = Service(
        name=DEMO_SERVICE_NAME,
        url="https://example.com/demo-not-really-checked",
        description="Illustrative DEMO DATA - not a real monitored endpoint. Safe to delete at any time.",
        service_type="website",
        expected_status_code=200,
        check_interval_seconds=60,
        timeout_seconds=10,
        enabled=False,  # never picked up by the real scheduler
        tags="demo",
        importance="normal",
        status="online",
        is_demo=True,
    )
    db.add(service)
    db.flush()

    rng = random.Random(42)  # fixed seed: reproducible demo, not used for real metrics
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=24)
    t = start
    outage_start = start + timedelta(hours=10)
    outage_end = outage_start + timedelta(minutes=12)

    last_status = "online"
    while t < now:
        in_outage = outage_start <= t <= outage_end
        if in_outage:
            status_code = 503
            latency = None
            success = False
            status = "offline"
        else:
            status_code = 200
            latency = round(rng.gauss(190, 25), 1)
            latency = max(60.0, latency)
            success = True
            status = "online" if latency < 1000 else "degraded"

        db.add(MonitorCheck(
            service_id=service.id, timestamp=t, status_code=status_code,
            response_time_ms=latency, success=success,
            error_type=None if success else "connection_refused",
            error_message=None if success else "Simulated outage for demo purposes.",
            content_type="text/html" if success else None,
            is_demo=True,
        ))

        if status != last_status:
            db.add(StatusEvent(service_id=service.id, timestamp=t, from_status=last_status, to_status=status, reason="Synthetic demo transition."))
            last_status = status

        t += timedelta(minutes=2)

    service.status = "online"
    service.last_check_at = now
    service.last_status_code = 200
    service.last_latency_ms = 190.0
    db.flush()
    return service


def clear_demo_data(db: Session) -> int:
    demo_services = db.query(Service).filter(Service.is_demo == True).all()  # noqa: E712
    count = len(demo_services)
    for s in demo_services:
        db.delete(s)
    db.flush()
    return count
