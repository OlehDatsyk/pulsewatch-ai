"""
PulseWatch AI - Metrics Calculation
======================================
All uptime and latency statistics are calculated deterministically from
stored MonitorCheck rows using Python's statistics module. AI is never
asked to calculate or estimate these numbers.
"""
from __future__ import annotations

import statistics
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import select, func
from sqlalchemy.orm import Session

from models import MonitorCheck

PERIODS = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def _percentile(sorted_values: list[float], pct: float) -> float:
    """Nearest-rank percentile - simple, deterministic, no extra deps."""
    if not sorted_values:
        return 0.0
    k = max(0, min(len(sorted_values) - 1, int(round(pct / 100 * (len(sorted_values) - 1)))))
    return sorted_values[k]


def compute_metrics(db: Session, service_id: int, period: str = "24h") -> dict:
    delta = PERIODS.get(period, PERIODS["24h"])
    since = datetime.now(timezone.utc) - delta

    rows = (
        db.query(MonitorCheck)
        .filter(MonitorCheck.service_id == service_id, MonitorCheck.timestamp >= since)
        .filter(MonitorCheck.is_demo == False)  # noqa: E712
        .order_by(MonitorCheck.timestamp.asc())
        .all()
    )

    total = len(rows)
    successful = sum(1 for r in rows if r.success)
    uptime_percent = round((successful / total) * 100, 3) if total else 0.0

    latencies = sorted(r.response_time_ms for r in rows if r.response_time_ms is not None)

    current_latency = rows[-1].response_time_ms if rows else None
    avg_latency = round(statistics.fmean(latencies), 2) if latencies else None
    min_latency = round(min(latencies), 2) if latencies else None
    max_latency = round(max(latencies), 2) if latencies else None
    median_latency = round(statistics.median(latencies), 2) if latencies else None
    p95_latency = round(_percentile(latencies, 95), 2) if len(latencies) >= 2 else (latencies[0] if latencies else None)

    return {
        "period": period,
        "total_checks": total,
        "successful_checks": successful,
        "uptime_percent": uptime_percent,
        "current_latency_ms": current_latency,
        "avg_latency_ms": avg_latency,
        "min_latency_ms": min_latency,
        "max_latency_ms": max_latency,
        "median_latency_ms": median_latency,
        "p95_latency_ms": p95_latency,
    }


def compute_overview(db: Session) -> dict:
    """Deterministic aggregate metrics for the main dashboard cards."""
    from models import Service, Alert, Incident, MonitorCheck as MC

    services = db.query(Service).filter(Service.is_demo == False).all()  # noqa: E712
    total_services = len(services)
    online = sum(1 for s in services if s.status == "online")
    degraded = sum(1 for s in services if s.status == "degraded")
    offline = sum(1 for s in services if s.status == "offline")

    open_alerts = db.query(Alert).filter(Alert.status == "open").count()
    open_incidents = db.query(Incident).filter(Incident.status.in_(["open", "investigating", "monitoring"])).count()

    today_start = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    checks_today = db.query(MC).filter(MC.timestamp >= today_start, MC.is_demo == False).count()  # noqa: E712

    recent_latencies = [
        r.response_time_ms for r in
        db.query(MC.response_time_ms)
        .filter(MC.timestamp >= today_start, MC.response_time_ms.isnot(None), MC.is_demo == False)  # noqa: E712
        .all()
    ]
    avg_response_time = round(statistics.fmean(recent_latencies), 2) if recent_latencies else None

    return {
        "total_services": total_services,
        "online": online,
        "degraded": degraded,
        "offline": offline,
        "unknown": total_services - online - degraded - offline,
        "open_alerts": open_alerts,
        "open_incidents": open_incidents,
        "avg_response_time_ms": avg_response_time,
        "checks_today": checks_today,
    }
