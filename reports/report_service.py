"""
PulseWatch AI - Report Generation
====================================
Reports are built from deterministic data gathered from the database.
When an AI provider is configured, the gathered facts are handed to the
AI to produce readable narrative prose; when no provider is configured
(or all fail), a deterministic, still-useful report is generated
without AI. Either way the underlying facts come only from the
database - AI never supplies its own numbers.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy.orm import Session

from ai.router import NoAIProviderAvailable, any_provider_configured, generate_report_text
from incidents.incident_service import compute_duration_seconds
from models import Alert, Anomaly, Incident, LogEntry, MonitorCheck, Service
from monitoring.metrics import compute_metrics, compute_overview


def _gather_health_summary_data(db: Session) -> dict:
    overview = compute_overview(db)
    services = db.query(Service).filter(Service.is_demo == False).all()  # noqa: E712
    offline = [{"name": s.name, "id": s.id, "last_error": s.last_error_message} for s in services if s.status == "offline"]
    degraded = [{"name": s.name, "id": s.id, "latency_ms": s.last_latency_ms} for s in services if s.status == "degraded"]

    since = datetime.now(timezone.utc) - timedelta(hours=24)
    major_alerts = (
        db.query(Alert)
        .filter(Alert.created_at >= since, Alert.severity.in_(["high", "critical"]))
        .order_by(Alert.created_at.desc()).limit(20).all()
    )
    incidents = (
        db.query(Incident)
        .filter(Incident.started_at >= since)
        .order_by(Incident.started_at.desc()).limit(20).all()
    )
    anomalies = (
        db.query(Anomaly)
        .filter(Anomaly.detected_at >= since)
        .order_by(Anomaly.detected_at.desc()).limit(20).all()
    )
    error_logs = (
        db.query(LogEntry)
        .filter(LogEntry.timestamp >= since, LogEntry.level.in_(["ERROR", "CRITICAL"]))
        .order_by(LogEntry.timestamp.desc()).limit(15).all()
    )

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overview": overview,
        "offline_services": offline,
        "degraded_services": degraded,
        "major_alerts": [{"service_id": a.service_id, "type": a.alert_type, "severity": a.severity, "message": a.message, "created_at": a.created_at.isoformat()} for a in major_alerts],
        "incidents_24h": [{"id": i.id, "title": i.title, "severity": i.severity, "status": i.status, "started_at": i.started_at.isoformat()} for i in incidents],
        "anomalies_24h": [{"service_id": a.service_id, "description": a.description} for a in anomalies],
        "important_log_errors": [{"level": l.level, "source": l.source, "message": l.message} for l in error_logs],
    }


def _deterministic_health_summary_markdown(data: dict) -> str:
    ov = data["overview"]
    lines = [
        "# PulseWatch AI - Daily Health Summary",
        f"_Generated {data['generated_at']} (deterministic data; no AI provider was used for this report)_",
        "",
        "## Overall System Health",
        f"- Total services monitored: **{ov['total_services']}**",
        f"- Online: **{ov['online']}** | Degraded: **{ov['degraded']}** | Offline: **{ov['offline']}** | Unknown: **{ov['unknown']}**",
        f"- Open alerts: **{ov['open_alerts']}** | Open incidents: **{ov['open_incidents']}**",
        f"- Average response time today: **{ov['avg_response_time_ms']} ms**" if ov["avg_response_time_ms"] is not None else "- Average response time today: no data yet",
        f"- Checks performed today: **{ov['checks_today']}**",
        "",
        "## Offline Services",
    ]
    if data["offline_services"]:
        for s in data["offline_services"]:
            lines.append(f"- **{s['name']}** - {s['last_error'] or 'no error message recorded'}")
    else:
        lines.append("- None")

    lines += ["", "## Degraded Services"]
    if data["degraded_services"]:
        for s in data["degraded_services"]:
            lines.append(f"- **{s['name']}** - latency {s['latency_ms']} ms")
    else:
        lines.append("- None")

    lines += ["", "## Major Alerts (last 24h)"]
    if data["major_alerts"]:
        for a in data["major_alerts"]:
            lines.append(f"- [{a['severity'].upper()}] {a['message']} ({a['created_at']})")
    else:
        lines.append("- None")

    lines += ["", "## Incidents (last 24h)"]
    if data["incidents_24h"]:
        for i in data["incidents_24h"]:
            lines.append(f"- #{i['id']} {i['title']} - {i['severity']} - {i['status']}")
    else:
        lines.append("- None")

    lines += ["", "## Anomalies (last 24h)"]
    if data["anomalies_24h"]:
        for a in data["anomalies_24h"]:
            lines.append(f"- Service #{a['service_id']}: {a['description']}")
    else:
        lines.append("- None")

    lines += ["", "## Important Log Errors (last 24h)"]
    if data["important_log_errors"]:
        for l in data["important_log_errors"]:
            lines.append(f"- [{l['level']}] {(l['source'] + ': ') if l['source'] else ''}{l['message'][:200]}")
    else:
        lines.append("- None")

    lines += ["", "## Recommended Priorities", "- Review any offline or degraded services above first, especially those marked High or Critical importance.", "- Investigate open incidents and unresolved high/critical alerts."]
    return "\n".join(lines)


async def generate_health_summary(db: Session, requested_provider: Optional[str] = None) -> tuple[str, bool, Optional[str]]:
    data = _gather_health_summary_data(db)
    if not any_provider_configured():
        return _deterministic_health_summary_markdown(data), False, None
    try:
        context_text = "VERIFIED MONITORING DATA (JSON):\n" + json.dumps(data, indent=2, default=str)
        content, provider_used, fallback_used = await generate_report_text(db, "daily health summary", context_text, requested_provider)
        return content, True, provider_used
    except NoAIProviderAvailable:
        return _deterministic_health_summary_markdown(data), False, None


async def generate_executive_report(db: Session, requested_provider: Optional[str] = None) -> tuple[str, bool, Optional[str]]:
    data = _gather_health_summary_data(db)
    resolved_recent = (
        db.query(Incident)
        .filter(Incident.status.in_(["resolved", "closed"]), Incident.resolved_at.isnot(None))
        .order_by(Incident.resolved_at.desc()).limit(10).all()
    )
    data["recently_resolved_incidents"] = [
        {"id": i.id, "title": i.title, "duration_seconds": compute_duration_seconds(i)} for i in resolved_recent
    ]

    if not any_provider_configured():
        ov = data["overview"]
        md = [
            "# Executive Status Report",
            f"_Generated {data['generated_at']} (deterministic; no AI provider configured)_",
            "",
            "## System Status",
            f"{ov['online']} of {ov['total_services']} monitored services are currently online.",
            "",
            "## Major Issues",
        ]
        if data["offline_services"] or data["incidents_24h"]:
            for s in data["offline_services"]:
                md.append(f"- {s['name']} is currently offline.")
            for i in data["incidents_24h"]:
                md.append(f"- Incident #{i['id']}: {i['title']} ({i['status']})")
        else:
            md.append("- No major issues in the last 24 hours.")
        md += ["", "## Resolved Incidents"]
        if data["recently_resolved_incidents"]:
            for i in data["recently_resolved_incidents"]:
                dur = f"{(i['duration_seconds'] or 0)/60:.1f} min" if i["duration_seconds"] else "unknown duration"
                md.append(f"- {i['title']} (resolved, duration {dur})")
        else:
            md.append("- None recently.")
        md += ["", "## Current Risks", f"- {ov['open_alerts']} open alert(s), {ov['open_incidents']} open incident(s) requiring attention.",
               "", "## Recommended Next Actions", "- Prioritize any Critical/High severity open incidents and offline Critical-importance services."]
        return "\n".join(md), False, None

    try:
        context_text = "VERIFIED MONITORING DATA (JSON):\n" + json.dumps(data, indent=2, default=str)
        content, provider_used, fallback_used = await generate_report_text(
            db, "executive status report for a non-technical audience", context_text, requested_provider,
        )
        return content, True, provider_used
    except NoAIProviderAvailable:
        ov = data["overview"]
        md = [
            "# Executive Status Report",
            f"_Generated {data['generated_at']} (deterministic fallback; AI provider(s) were unavailable)_",
            "",
            "## System Status",
            f"{ov['online']} of {ov['total_services']} monitored services are currently online.",
            "",
            "## Major Issues",
        ]
        if data["offline_services"] or data["incidents_24h"]:
            for s in data["offline_services"]:
                md.append(f"- {s['name']} is currently offline.")
            for i in data["incidents_24h"]:
                md.append(f"- Incident #{i['id']}: {i['title']} ({i['status']})")
        else:
            md.append("- No major issues in the last 24 hours.")
        md += ["", "## Current Risks", f"- {ov['open_alerts']} open alert(s), {ov['open_incidents']} open incident(s) requiring attention."]
        return "\n".join(md), False, None


def _gather_incident_report_data(db: Session, incident: Incident) -> dict:
    service = db.query(Service).filter(Service.id == incident.service_id).first()
    checks = (
        db.query(MonitorCheck)
        .filter(MonitorCheck.service_id == incident.service_id)
        .filter(MonitorCheck.timestamp >= incident.started_at)
        .order_by(MonitorCheck.timestamp.asc()).limit(50).all()
    )
    logs = (
        db.query(LogEntry)
        .filter(LogEntry.service_id == incident.service_id, LogEntry.level.in_(["ERROR", "CRITICAL"]))
        .order_by(LogEntry.timestamp.desc()).limit(20).all()
    )
    return {
        "incident": {
            "id": incident.id, "title": incident.title, "severity": incident.severity,
            "status": incident.status, "started_at": incident.started_at.isoformat(),
            "resolved_at": incident.resolved_at.isoformat() if incident.resolved_at else None,
            "duration_seconds": compute_duration_seconds(incident),
            "description": incident.description, "root_cause": incident.root_cause, "notes": incident.notes,
        },
        "service": {"id": service.id, "name": service.name, "url": service.url, "importance": service.importance} if service else {},
        "timeline": [{"timestamp": e.timestamp.isoformat(), "type": e.event_type, "description": e.description} for e in incident.events],
        "monitoring_evidence": [{"timestamp": c.timestamp.isoformat(), "status_code": c.status_code, "latency_ms": c.response_time_ms, "success": c.success, "error": c.error_message} for c in checks],
        "relevant_logs": [{"level": l.level, "message": l.message, "timestamp": l.timestamp.isoformat()} for l in logs],
    }


def _deterministic_incident_report_markdown(data: dict) -> str:
    inc = data["incident"]
    svc = data["service"]
    dur = inc["duration_seconds"]
    dur_str = f"{dur/60:.1f} minutes" if dur is not None else "ongoing/unknown"
    lines = [
        f"# Technical Incident Report - Incident #{inc['id']}",
        "_Deterministic data only; no AI provider configured._",
        "",
        f"**Affected Service:** {svc.get('name', 'unknown')} ({svc.get('url', '')})",
        f"**Start:** {inc['started_at']}",
        f"**End:** {inc['resolved_at'] or 'not yet resolved'}",
        f"**Duration:** {dur_str}",
        f"**Severity:** {inc['severity']}  **Status:** {inc['status']}",
        "",
        "## Observed Symptoms",
        inc["description"] or "See monitoring evidence below.",
        "",
        "## Monitoring Evidence",
    ]
    for c in data["monitoring_evidence"][:20]:
        lines.append(f"- {c['timestamp']}: HTTP {c['status_code']} latency={c['latency_ms']}ms success={c['success']} {c['error'] or ''}")
    lines += ["", "## Relevant Logs"]
    for l in data["relevant_logs"][:15]:
        lines.append(f"- [{l['level']}] {l['message'][:200]}")
    lines += ["", "## Timeline"]
    for e in data["timeline"]:
        lines.append(f"- {e['timestamp']} - {e['type']}: {e['description']}")
    lines += ["", "## AI Hypotheses", "_No AI provider was configured/available when this report was generated._",
              "", "## Resolution", inc.get("root_cause") or "Not documented.",
              "", "## Follow-Up Recommendations", "- Review monitoring evidence and logs above; add a documented root cause and resolution notes to the incident."]
    return "\n".join(lines)


async def generate_technical_incident_report(db: Session, incident: Incident, requested_provider: Optional[str] = None) -> tuple[str, bool, Optional[str]]:
    data = _gather_incident_report_data(db, incident)
    if not any_provider_configured():
        return _deterministic_incident_report_markdown(data), False, None
    try:
        context_text = "VERIFIED INCIDENT DATA (JSON):\n" + json.dumps(data, indent=2, default=str)
        content, provider_used, fallback_used = await generate_report_text(
            db, "technical incident report", context_text, requested_provider,
        )
        return content, True, provider_used
    except NoAIProviderAvailable:
        return _deterministic_incident_report_markdown(data), False, None


def to_plain_text(markdown_content: str) -> str:
    import re
    text = re.sub(r"^#+\s*", "", markdown_content, flags=re.MULTILINE)
    text = re.sub(r"\*\*(.*?)\*\*", r"\1", text)
    text = re.sub(r"_(.*?)_", r"\1", text)
    return text


def to_html(markdown_content: str, title: str = "PulseWatch AI Report") -> str:
    try:
        import markdown as md_lib
        body = md_lib.markdown(markdown_content, extensions=["tables"])
    except ImportError:
        import html as html_lib
        body = f"<pre>{html_lib.escape(markdown_content)}</pre>"
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{title}</title>
<style>body{{font-family:-apple-system,Segoe UI,sans-serif;max-width:900px;margin:2rem auto;padding:0 1rem;line-height:1.6;color:#1a1a1a;background:#fff}}
h1,h2,h3{{color:#0f172a}}code{{background:#f1f5f9;padding:2px 4px;border-radius:4px}}
table{{border-collapse:collapse}}td,th{{border:1px solid #ddd;padding:6px}}</style></head><body>{body}</body></html>"""
