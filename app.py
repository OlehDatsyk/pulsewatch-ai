"""
PulseWatch AI
================
Real-Time AI Monitoring, Observability & Incident Intelligence Center

Entry point: exposes `app = FastAPI(...)`. Run locally with:
    uvicorn app:app --host 127.0.0.1 --port 8000 --reload
Render start command:
    uvicorn app:app --host 0.0.0.0 --port $PORT

Built by Oleh Datsyk.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.orm import Session

from ai import router as ai_router
from alerts import alert_service
from anomalies.detector import detect_latency_anomaly
from config import settings
from database import get_db, init_db, session_scope
from incidents import incident_service
from logs.analyser import detect_patterns, select_relevant_excerpts
from logs.parser import parse_log_text
from models import (
    AILog, Alert, AlertStatus, Anomaly, Incident, IncidentStatus, LogEntry, LogPattern,
    MonitorCheck, Notification, Report, Service, StatusEvent,
)
from monitoring import demo as demo_module
from monitoring.metrics import compute_metrics, compute_overview
from monitoring.scheduler import scheduler
from realtime.websocket_manager import manager
from reports import report_service
from schemas import (
    AlertOut, AlertUpdate, AnomalyOut, CheckOut, IncidentCreate, IncidentEventOut,
    IncidentOut, IncidentUpdate, LogAnalyseRequest, LogEntryOut, LogUploadText,
    MetricsOut, NotificationOut, ReportGenerateRequest, ReportOut, ServiceCreate,
    ServiceOut, ServiceUpdate,
)
from security.secrets import encrypt_value
from security.ssrf import SSRFValidationError, validate_monitoring_url

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("pulsewatch.app")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    logger.info("%s v%s starting up.", settings.APP_NAME, settings.APP_VERSION)
    if not ai_router.any_provider_configured():
        logger.warning("No AI provider is configured. Core monitoring will run normally; AI features will report 'No AI provider configured.'")
    # Startup recovery: enabled services are re-discovered automatically
    # by the scheduler's own due-check query - no manual re-enable needed.
    # (Tests set PULSEWATCH_DISABLE_SCHEDULER=true so test HTTP calls are
    # never raced by the real background loop, which would otherwise try
    # real outbound requests on its own schedule.)
    if os.getenv("PULSEWATCH_DISABLE_SCHEDULER", "").lower() != "true":
        scheduler.start()
    yield
    await scheduler.stop()


app = FastAPI(
    title=settings.APP_NAME,
    description=settings.APP_SUBTITLE,
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def service_out(s: Service) -> ServiceOut:
    return ServiceOut(
        id=s.id, name=s.name, url=s.url, description=s.description or "",
        service_type=s.service_type, expected_status_code=s.expected_status_code,
        check_interval_seconds=s.check_interval_seconds, timeout_seconds=s.timeout_seconds,
        enabled=s.enabled, tags=s.tags or "", importance=s.importance,
        latency_warning_ms=s.latency_warning_ms, latency_critical_ms=s.latency_critical_ms,
        has_auth_header=bool(s.auth_header_value_encrypted), status=s.status,
        consecutive_failures=s.consecutive_failures or 0, last_check_at=s.last_check_at,
        last_status_code=s.last_status_code, last_latency_ms=s.last_latency_ms,
        last_error_type=s.last_error_type, last_error_message=s.last_error_message,
        is_demo=s.is_demo, created_at=s.created_at, updated_at=s.updated_at,
    )


def alert_out(a: Alert, service_name: Optional[str] = None) -> AlertOut:
    evidence = None
    if a.evidence_json:
        try:
            evidence = json.loads(a.evidence_json)
        except json.JSONDecodeError:
            evidence = None
    return AlertOut(
        id=a.id, service_id=a.service_id, service_name=service_name,
        alert_type=a.alert_type, severity=a.severity, message=a.message,
        status=a.status, evidence=evidence, created_at=a.created_at, resolved_at=a.resolved_at,
    )


def incident_out(i: Incident, service_name: Optional[str] = None) -> IncidentOut:
    return IncidentOut(
        id=i.id, service_id=i.service_id, service_name=service_name, title=i.title,
        severity=i.severity, status=i.status, started_at=i.started_at, resolved_at=i.resolved_at,
        duration_seconds=incident_service.compute_duration_seconds(i),
        description=i.description, root_cause=i.root_cause, notes=i.notes,
        events=[IncidentEventOut.model_validate(e) for e in i.events],
    )


def get_service_or_404(db: Session, service_id: int) -> Service:
    s = db.query(Service).filter(Service.id == service_id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Service not found.")
    return s


# ---------------------------------------------------------------------------
# Root / Health
# ---------------------------------------------------------------------------

@app.get("/", response_class=HTMLResponse)
async def root(request: Request):
    return templates.TemplateResponse(request, "index.html", {"app_name": settings.APP_NAME, "app_subtitle": settings.APP_SUBTITLE})


@app.get("/api/health")
async def health():
    """Fast liveness check for PulseWatch AI itself. Never calls AI
    providers or monitored services - see spec #78/#79."""
    return {
        "status": "healthy",
        "application": settings.APP_NAME,
        "version": settings.APP_VERSION,
        "scheduler_running": scheduler._task is not None,
        "websocket_clients": manager.connection_count,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


# ---------------------------------------------------------------------------
# Services CRUD
# ---------------------------------------------------------------------------

@app.get("/api/services", response_model=list[ServiceOut])
async def list_services(include_demo: bool = True, db: Session = Depends(get_db)):
    q = db.query(Service)
    if not include_demo:
        q = q.filter(Service.is_demo == False)  # noqa: E712
    return [service_out(s) for s in q.order_by(Service.created_at.asc()).all()]


@app.post("/api/services", response_model=ServiceOut, status_code=201)
async def create_service(payload: ServiceCreate, db: Session = Depends(get_db)):
    try:
        validate_monitoring_url(payload.url)
    except SSRFValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    interval = max(payload.check_interval_seconds, settings.MIN_CHECK_INTERVAL_SECONDS)

    service = Service(
        name=payload.name, url=payload.url, description=payload.description,
        service_type=payload.service_type, expected_status_code=payload.expected_status_code,
        check_interval_seconds=interval, timeout_seconds=payload.timeout_seconds,
        enabled=payload.enabled, tags=payload.tags, importance=payload.importance,
        latency_warning_ms=payload.latency_warning_ms, latency_critical_ms=payload.latency_critical_ms,
        auth_header_name=payload.auth_header_name, status="unknown",
    )
    if payload.auth_header_value:
        try:
            service.auth_header_value_encrypted = encrypt_value(payload.auth_header_value)
        except RuntimeError as exc:
            raise HTTPException(status_code=501, detail=str(exc))

    db.add(service)
    db.commit()
    db.refresh(service)
    return service_out(service)


@app.get("/api/services/{service_id}", response_model=ServiceOut)
async def get_service(service_id: int, db: Session = Depends(get_db)):
    return service_out(get_service_or_404(db, service_id))


@app.put("/api/services/{service_id}", response_model=ServiceOut)
async def update_service(service_id: int, payload: ServiceUpdate, db: Session = Depends(get_db)):
    service = get_service_or_404(db, service_id)
    data = payload.model_dump(exclude_unset=True)

    if "url" in data and data["url"]:
        try:
            validate_monitoring_url(data["url"])
        except SSRFValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    if "check_interval_seconds" in data and data["check_interval_seconds"] is not None:
        data["check_interval_seconds"] = max(data["check_interval_seconds"], settings.MIN_CHECK_INTERVAL_SECONDS)

    auth_value = data.pop("auth_header_value", None)
    if auth_value:
        try:
            service.auth_header_value_encrypted = encrypt_value(auth_value)
        except RuntimeError as exc:
            raise HTTPException(status_code=501, detail=str(exc))

    for field, value in data.items():
        setattr(service, field, value)

    db.commit()
    db.refresh(service)
    return service_out(service)


@app.delete("/api/services/{service_id}", status_code=204)
async def delete_service(service_id: int, db: Session = Depends(get_db)):
    service = get_service_or_404(db, service_id)
    db.delete(service)
    db.commit()
    return Response(status_code=204)


@app.post("/api/services/{service_id}/check")
async def run_check_now(service_id: int, db: Session = Depends(get_db)):
    service = get_service_or_404(db, service_id)
    if service.is_demo:
        raise HTTPException(status_code=400, detail="Cannot run a live check against a demo service.")
    result = await scheduler.run_check(service_id)
    if result is None:
        raise HTTPException(status_code=400, detail="Service is disabled or was not found.")
    db.refresh(service)
    return service_out(service)


@app.post("/api/services/{service_id}/enable", response_model=ServiceOut)
async def enable_service(service_id: int, db: Session = Depends(get_db)):
    service = get_service_or_404(db, service_id)
    service.enabled = True
    db.commit()
    db.refresh(service)
    return service_out(service)


@app.post("/api/services/{service_id}/disable", response_model=ServiceOut)
async def disable_service(service_id: int, db: Session = Depends(get_db)):
    service = get_service_or_404(db, service_id)
    service.enabled = False
    service.status = "paused"
    db.commit()
    db.refresh(service)
    return service_out(service)


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------

@app.get("/api/services/{service_id}/metrics", response_model=MetricsOut)
async def service_metrics(service_id: int, period: str = "24h", db: Session = Depends(get_db)):
    get_service_or_404(db, service_id)
    return compute_metrics(db, service_id, period)


@app.get("/api/services/{service_id}/checks", response_model=list[CheckOut])
async def service_checks(
    service_id: int, limit: int = 100, status: Optional[str] = None,
    since: Optional[datetime] = None, until: Optional[datetime] = None,
    db: Session = Depends(get_db),
):
    get_service_or_404(db, service_id)
    q = db.query(MonitorCheck).filter(MonitorCheck.service_id == service_id)
    if status == "success":
        q = q.filter(MonitorCheck.success == True)  # noqa: E712
    elif status == "failed":
        q = q.filter(MonitorCheck.success == False)  # noqa: E712
    if since:
        q = q.filter(MonitorCheck.timestamp >= since)
    if until:
        q = q.filter(MonitorCheck.timestamp <= until)
    rows = q.order_by(MonitorCheck.timestamp.desc()).limit(min(limit, 1000)).all()
    return [CheckOut.model_validate(r) for r in rows]


@app.get("/api/metrics/overview")
async def metrics_overview(db: Session = Depends(get_db)):
    return compute_overview(db)


@app.get("/api/status-history")
async def status_history(
    service_id: Optional[int] = None, status: Optional[str] = None,
    since: Optional[datetime] = None, until: Optional[datetime] = None,
    limit: int = 200, db: Session = Depends(get_db),
):
    q = db.query(StatusEvent)
    if service_id:
        q = q.filter(StatusEvent.service_id == service_id)
    if status:
        q = q.filter(StatusEvent.to_status == status)
    if since:
        q = q.filter(StatusEvent.timestamp >= since)
    if until:
        q = q.filter(StatusEvent.timestamp <= until)
    rows = q.order_by(StatusEvent.timestamp.desc()).limit(min(limit, 1000)).all()
    return [
        {"id": r.id, "service_id": r.service_id, "timestamp": r.timestamp, "from_status": r.from_status, "to_status": r.to_status, "reason": r.reason}
        for r in rows
    ]


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

@app.get("/api/alerts", response_model=list[AlertOut])
async def list_alerts(status: Optional[str] = None, severity: Optional[str] = None, service_id: Optional[int] = None, limit: int = 100, db: Session = Depends(get_db)):
    q = db.query(Alert)
    if status:
        q = q.filter(Alert.status == status)
    if severity:
        q = q.filter(Alert.severity == severity)
    if service_id:
        q = q.filter(Alert.service_id == service_id)
    rows = q.order_by(Alert.created_at.desc()).limit(min(limit, 500)).all()
    names = {s.id: s.name for s in db.query(Service.id, Service.name).all()}
    return [alert_out(a, names.get(a.service_id)) for a in rows]


@app.get("/api/alerts/{alert_id}", response_model=AlertOut)
async def get_alert(alert_id: int, db: Session = Depends(get_db)):
    a = db.query(Alert).filter(Alert.id == alert_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Alert not found.")
    service = db.query(Service).filter(Service.id == a.service_id).first()
    return alert_out(a, service.name if service else None)


@app.put("/api/alerts/{alert_id}", response_model=AlertOut)
async def update_alert(alert_id: int, payload: AlertUpdate, db: Session = Depends(get_db)):
    a = db.query(Alert).filter(Alert.id == alert_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Alert not found.")
    if payload.status:
        a.status = payload.status
        if payload.status == AlertStatus.RESOLVED.value:
            a.resolved_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(a)
    service = db.query(Service).filter(Service.id == a.service_id).first()
    return alert_out(a, service.name if service else None)


# ---------------------------------------------------------------------------
# Incidents
# ---------------------------------------------------------------------------

@app.get("/api/incidents", response_model=list[IncidentOut])
async def list_incidents(status: Optional[str] = None, severity: Optional[str] = None, service_id: Optional[int] = None, limit: int = 100, db: Session = Depends(get_db)):
    q = db.query(Incident)
    if status:
        q = q.filter(Incident.status == status)
    if severity:
        q = q.filter(Incident.severity == severity)
    if service_id:
        q = q.filter(Incident.service_id == service_id)
    rows = q.order_by(Incident.started_at.desc()).limit(min(limit, 500)).all()
    names = {s.id: s.name for s in db.query(Service.id, Service.name).all()}
    return [incident_out(i, names.get(i.service_id)) for i in rows]


@app.post("/api/incidents", response_model=IncidentOut, status_code=201)
async def create_incident(payload: IncidentCreate, db: Session = Depends(get_db)):
    service = get_service_or_404(db, payload.service_id)
    incident = Incident(
        service_id=service.id, title=payload.title, severity=payload.severity,
        status=IncidentStatus.OPEN.value, description=payload.description,
    )
    db.add(incident)
    db.flush()
    incident_service.add_event(db, incident, "created", "Incident created manually via API.")
    db.commit()
    db.refresh(incident)
    return incident_out(incident, service.name)


@app.get("/api/incidents/{incident_id}", response_model=IncidentOut)
async def get_incident(incident_id: int, db: Session = Depends(get_db)):
    i = db.query(Incident).filter(Incident.id == incident_id).first()
    if not i:
        raise HTTPException(status_code=404, detail="Incident not found.")
    service = db.query(Service).filter(Service.id == i.service_id).first()
    return incident_out(i, service.name if service else None)


@app.put("/api/incidents/{incident_id}", response_model=IncidentOut)
async def update_incident(incident_id: int, payload: IncidentUpdate, db: Session = Depends(get_db)):
    i = db.query(Incident).filter(Incident.id == incident_id).first()
    if not i:
        raise HTTPException(status_code=404, detail="Incident not found.")
    data = payload.model_dump(exclude_unset=True)
    old_status = i.status
    for field, value in data.items():
        setattr(i, field, value)
    if "status" in data and data["status"] != old_status:
        incident_service.add_event(db, i, "status_change", f"Status changed from {old_status} to {data['status']}.")
        if data["status"] in (IncidentStatus.RESOLVED.value, IncidentStatus.CLOSED.value) and not i.resolved_at:
            i.resolved_at = datetime.now(timezone.utc)
    if "notes" in data:
        incident_service.add_event(db, i, "note", f"Note updated: {data['notes'][:300]}")
    db.commit()
    db.refresh(i)
    service = db.query(Service).filter(Service.id == i.service_id).first()
    return incident_out(i, service.name if service else None)


@app.post("/api/incidents/{incident_id}/resolve", response_model=IncidentOut)
async def resolve_incident_endpoint(incident_id: int, db: Session = Depends(get_db)):
    i = db.query(Incident).filter(Incident.id == incident_id).first()
    if not i:
        raise HTTPException(status_code=404, detail="Incident not found.")
    incident_service.resolve_incident(db, i)
    db.commit()
    db.refresh(i)
    service = db.query(Service).filter(Service.id == i.service_id).first()
    await manager.broadcast("incident_updated", {"incident_id": i.id, "service_id": i.service_id, "status": i.status})
    return incident_out(i, service.name if service else None)


@app.post("/api/incidents/{incident_id}/analyse")
async def analyse_incident_endpoint(incident_id: int, provider: Optional[str] = None, db: Session = Depends(get_db)):
    i = db.query(Incident).filter(Incident.id == incident_id).first()
    if not i:
        raise HTTPException(status_code=404, detail="Incident not found.")
    service = db.query(Service).filter(Service.id == i.service_id).first()

    recent_checks = (
        db.query(MonitorCheck)
        .filter(MonitorCheck.service_id == i.service_id)
        .order_by(MonitorCheck.timestamp.desc()).limit(20).all()
    )
    status_events = (
        db.query(StatusEvent)
        .filter(StatusEvent.service_id == i.service_id)
        .order_by(StatusEvent.timestamp.desc()).limit(10).all()
    )
    anomalies = (
        db.query(Anomaly)
        .filter(Anomaly.service_id == i.service_id, Anomaly.detected_at >= i.started_at)
        .order_by(Anomaly.detected_at.desc()).limit(10).all()
    )
    log_rows = (
        db.query(LogEntry)
        .filter(LogEntry.service_id == i.service_id)
        .order_by(LogEntry.timestamp.desc()).limit(30).all()
    )

    context = {
        "service": {"name": service.name, "url": service.url, "type": service.service_type, "importance": service.importance, "expected_status_code": service.expected_status_code} if service else {},
        "incident": {"id": i.id, "title": i.title, "severity": i.severity, "status": i.status, "started_at": i.started_at.isoformat()},
        "timeline": [{"timestamp": e.timestamp.isoformat(), "type": e.event_type, "description": e.description} for e in i.events],
        "recent_checks": [{"timestamp": c.timestamp.isoformat(), "status_code": c.status_code, "latency_ms": c.response_time_ms, "success": c.success, "error_type": c.error_type} for c in reversed(recent_checks)],
        "status_events": [{"timestamp": e.timestamp.isoformat(), "from": e.from_status, "to": e.to_status} for e in status_events],
        "anomalies": [{"detected_at": a.detected_at.isoformat(), "description": a.description} for a in anomalies],
        "log_lines": [f"[{l.level}] {l.message}" for l in log_rows],
        "existing_notes": i.notes,
    }

    try:
        analysis = await ai_router.analyse_incident(db, context, requested_provider=provider)
    except ai_router.NoAIProviderAvailable as exc:
        raise HTTPException(status_code=503, detail="No AI provider configured or all configured providers failed. Core monitoring data above is still real and available.")

    incident_service.add_event(db, i, "ai_analysis", f"AI analysis generated ({analysis.provider_used}, fallback_used={analysis.fallback_used}): {analysis.summary}")
    db.add(Notification(notification_type="ai_analysis_completed", title=f"AI analysis ready: {i.title}", message=analysis.summary[:300], service_id=i.service_id, incident_id=i.id))
    db.commit()
    await manager.broadcast("incident_updated", {"incident_id": i.id, "service_id": i.service_id, "status": i.status})
    return analysis


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------

@app.post("/api/logs/upload")
async def upload_logs(
    content: Optional[str] = Form(None),
    service_id: Optional[int] = Form(None),
    source: Optional[str] = Form(None),
    file: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    """Accepts either pasted text (`content` form/query field) or a
    small uploaded .log/.txt/.json file. Uploaded files are only ever
    READ as text and parsed - never executed."""
    text = content or ""
    if file is not None:
        if file.filename and not file.filename.lower().endswith((".log", ".txt", ".json")):
            raise HTTPException(status_code=400, detail="Only .log, .txt, or .json files are accepted.")
        raw = await file.read()
        if len(raw) > 2_000_000:
            raise HTTPException(status_code=400, detail="Log file too large (max 2MB).")
        text = raw.decode("utf-8", errors="replace")

    if not text.strip():
        raise HTTPException(status_code=400, detail="No log content provided.")

    batch_id = uuid.uuid4().hex[:16]
    entries = parse_log_text(text)
    for e in entries:
        db.add(LogEntry(
            service_id=service_id, batch_id=batch_id, log_timestamp=e.timestamp,
            level=e.level, source=e.source or source, message=e.message[:5000], raw_line=e.raw_line[:5000],
        ))

    patterns = detect_patterns(entries)
    for p in patterns:
        db.add(LogPattern(
            batch_id=batch_id, pattern_type=p.pattern_type, pattern_key=p.pattern_key,
            occurrences=p.occurrences, first_seen=p.first_seen, last_seen=p.last_seen,
            example_message=p.example_message,
        ))

    db.commit()
    from logs.parser import level_counts
    return {
        "batch_id": batch_id,
        "entries_ingested": len(entries),
        "level_counts": level_counts(entries),
        "patterns_detected": len(patterns),
    }


@app.get("/api/logs", response_model=list[LogEntryOut])
async def list_logs(
    batch_id: Optional[str] = None, service_id: Optional[int] = None, level: Optional[str] = None,
    search: Optional[str] = None, source: Optional[str] = None,
    since: Optional[datetime] = None, until: Optional[datetime] = None,
    limit: int = 200, db: Session = Depends(get_db),
):
    q = db.query(LogEntry)
    if batch_id:
        q = q.filter(LogEntry.batch_id == batch_id)
    if service_id:
        q = q.filter(LogEntry.service_id == service_id)
    if level:
        q = q.filter(LogEntry.level == level.upper())
    if source:
        q = q.filter(LogEntry.source == source)
    if search:
        q = q.filter(LogEntry.message.ilike(f"%{search}%"))
    if since:
        q = q.filter(LogEntry.timestamp >= since)
    if until:
        q = q.filter(LogEntry.timestamp <= until)
    rows = q.order_by(LogEntry.timestamp.desc()).limit(min(limit, 1000)).all()
    return [LogEntryOut.model_validate(r) for r in rows]


@app.get("/api/logs/patterns")
async def list_log_patterns(batch_id: Optional[str] = None, limit: int = 100, db: Session = Depends(get_db)):
    q = db.query(LogPattern)
    if batch_id:
        q = q.filter(LogPattern.batch_id == batch_id)
    rows = q.order_by(LogPattern.occurrences.desc()).limit(min(limit, 500)).all()
    return [
        {"id": p.id, "pattern_type": p.pattern_type, "pattern_key": p.pattern_key, "occurrences": p.occurrences,
         "first_seen": p.first_seen, "last_seen": p.last_seen, "example_message": p.example_message}
        for p in rows
    ]


@app.post("/api/logs/analyse")
async def analyse_logs_endpoint(payload: LogAnalyseRequest, provider: Optional[str] = None, db: Session = Depends(get_db)):
    q = db.query(LogEntry)
    if payload.batch_id:
        q = q.filter(LogEntry.batch_id == payload.batch_id)
    if payload.service_id:
        q = q.filter(LogEntry.service_id == payload.service_id)
    rows = q.order_by(LogEntry.timestamp.desc()).limit(2000).all()
    if not rows:
        raise HTTPException(status_code=404, detail="No matching log entries found. Upload logs first.")

    from logs.parser import ParsedLogLine
    parsed = [ParsedLogLine(timestamp=r.log_timestamp, level=r.level, source=r.source, message=r.message, raw_line=r.raw_line or r.message) for r in rows]
    patterns = detect_patterns(parsed)
    excerpts = select_relevant_excerpts(parsed, max_lines=min(payload.max_lines, 100))

    pattern_dicts = [{"type": p.pattern_type, "occurrences": p.occurrences, "example": p.example_message} for p in patterns[:15]]

    try:
        analysis = await ai_router.analyse_logs(db, excerpts, pattern_dicts, requested_provider=provider)
    except ai_router.NoAIProviderAvailable:
        raise HTTPException(status_code=503, detail="No AI provider configured or all configured providers failed. Deterministic pattern detection (GET /api/logs/patterns) is still available.")

    db.commit()
    return analysis


# ---------------------------------------------------------------------------
# Anomalies
# ---------------------------------------------------------------------------

@app.get("/api/anomalies", response_model=list[AnomalyOut])
async def list_anomalies(service_id: Optional[int] = None, limit: int = 100, db: Session = Depends(get_db)):
    q = db.query(Anomaly)
    if service_id:
        q = q.filter(Anomaly.service_id == service_id)
    rows = q.order_by(Anomaly.detected_at.desc()).limit(min(limit, 500)).all()
    names = {s.id: s.name for s in db.query(Service.id, Service.name).all()}
    return [
        AnomalyOut(id=a.id, service_id=a.service_id, service_name=names.get(a.service_id), detected_at=a.detected_at,
                    metric=a.metric, method=a.method, baseline_value=a.baseline_value, observed_value=a.observed_value,
                    deviation_score=a.deviation_score, description=a.description)
        for a in rows
    ]


@app.post("/api/anomalies/{anomaly_id}/explain")
async def explain_anomaly_endpoint(anomaly_id: int, provider: Optional[str] = None, db: Session = Depends(get_db)):
    a = db.query(Anomaly).filter(Anomaly.id == anomaly_id).first()
    if not a:
        raise HTTPException(status_code=404, detail="Anomaly not found.")
    context = {
        "metric": a.metric, "method": a.method, "baseline_value": a.baseline_value,
        "observed_value": a.observed_value, "deviation_score": a.deviation_score,
        "deterministic_description": a.description,
    }
    try:
        explanation = await ai_router.explain_anomaly(db, context, requested_provider=provider)
    except ai_router.NoAIProviderAvailable:
        raise HTTPException(status_code=503, detail="No AI provider configured. Deterministic description: " + a.description)
    db.commit()
    return explanation


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

@app.post("/api/reports/generate", response_model=ReportOut)
async def generate_report_endpoint(payload: ReportGenerateRequest, provider: Optional[str] = None, db: Session = Depends(get_db)):
    if payload.report_type == "health_summary":
        content, used_ai, provider_used = await report_service.generate_health_summary(db, provider)
        title = "Daily Health Summary"
    elif payload.report_type == "executive":
        content, used_ai, provider_used = await report_service.generate_executive_report(db, provider)
        title = "Executive Status Report"
    elif payload.report_type == "technical_incident":
        if not payload.incident_id:
            raise HTTPException(status_code=400, detail="incident_id is required for a technical_incident report.")
        incident = db.query(Incident).filter(Incident.id == payload.incident_id).first()
        if not incident:
            raise HTTPException(status_code=404, detail="Incident not found.")
        content, used_ai, provider_used = await report_service.generate_technical_incident_report(db, incident, provider)
        title = f"Technical Incident Report - #{incident.id}"
    else:
        raise HTTPException(status_code=400, detail="report_type must be one of: health_summary, executive, technical_incident.")

    report = Report(
        report_type=payload.report_type, title=title, format="markdown", content=content,
        generated_by_ai=used_ai, ai_provider_used=provider_used, incident_id=payload.incident_id,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return ReportOut.model_validate(report)


@app.get("/api/reports", response_model=list[ReportOut])
async def list_reports(limit: int = 50, db: Session = Depends(get_db)):
    rows = db.query(Report).order_by(Report.created_at.desc()).limit(min(limit, 200)).all()
    return [ReportOut.model_validate(r) for r in rows]


@app.get("/api/reports/{report_id}/export")
async def export_report(report_id: int, format: str = "markdown", db: Session = Depends(get_db)):
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Report not found.")
    fmt = format.lower()
    if fmt == "markdown" or fmt == "md":
        return PlainTextResponse(r.content, media_type="text/markdown")
    if fmt == "txt":
        return PlainTextResponse(report_service.to_plain_text(r.content), media_type="text/plain")
    if fmt == "json":
        return JSONResponse({"id": r.id, "title": r.title, "report_type": r.report_type, "created_at": r.created_at.isoformat(), "content": r.content})
    if fmt == "html":
        return HTMLResponse(report_service.to_html(r.content, title=r.title))
    raise HTTPException(status_code=400, detail="format must be one of: markdown, txt, json, html.")


# ---------------------------------------------------------------------------
# AI Providers
# ---------------------------------------------------------------------------

@app.get("/api/ai/providers")
async def ai_providers_status():
    return ai_router.get_provider_status()


@app.post("/api/ai/test/{provider}")
async def ai_test_provider(provider: str):
    if provider not in ("openai", "anthropic", "gemini"):
        raise HTTPException(status_code=400, detail="provider must be one of: openai, anthropic, gemini.")
    result = await ai_router.test_provider(provider)
    return result


@app.post("/api/ai/test-all")
async def ai_test_all():
    return await ai_router.test_all_providers()


# ---------------------------------------------------------------------------
# Analytics
# ---------------------------------------------------------------------------

@app.get("/api/analytics")
async def analytics(db: Session = Depends(get_db)):
    since_24h = datetime.now(timezone.utc) - timedelta(hours=24)

    # Demo data (is_demo=True) is excluded from every real analytics
    # aggregate below - it must never be mixed into real statistics
    # (spec #102/#103).
    checks_by_status = {
        "success": db.query(MonitorCheck).filter(MonitorCheck.timestamp >= since_24h, MonitorCheck.success == True, MonitorCheck.is_demo == False).count(),  # noqa: E712
        "failed": db.query(MonitorCheck).filter(MonitorCheck.timestamp >= since_24h, MonitorCheck.success == False, MonitorCheck.is_demo == False).count(),  # noqa: E712
    }

    incidents_by_severity = {}
    for sev in ("informational", "low", "medium", "high", "critical"):
        incidents_by_severity[sev] = (
            db.query(Incident).join(Service, Incident.service_id == Service.id)
            .filter(Incident.severity == sev, Service.is_demo == False).count()  # noqa: E712
        )

    alerts_by_type = {}
    for row in db.query(Alert.alert_type, Alert.id).join(Service, Alert.service_id == Service.id).filter(Service.is_demo == False).all():  # noqa: E712
        alerts_by_type[row[0]] = alerts_by_type.get(row[0], 0) + 1

    provider_usage = {}
    for row in db.query(AILog.provider, AILog.id).filter(AILog.timestamp >= since_24h).all():
        provider_usage[row[0]] = provider_usage.get(row[0], 0) + 1

    checks_over_time = []
    for i in range(24, 0, -1):
        bucket_start = since_24h + timedelta(hours=24 - i)
        bucket_end = bucket_start + timedelta(hours=1)
        cnt = db.query(MonitorCheck).filter(MonitorCheck.timestamp >= bucket_start, MonitorCheck.timestamp < bucket_end, MonitorCheck.is_demo == False).count()  # noqa: E712
        checks_over_time.append({"hour": bucket_start.strftime("%H:00"), "count": cnt})

    anomalies_count = (
        db.query(Anomaly).join(Service, Anomaly.service_id == Service.id)
        .filter(Anomaly.detected_at >= since_24h, Service.is_demo == False).count()  # noqa: E712
    )

    return {
        "checks_by_status": checks_by_status,
        "incidents_by_severity": incidents_by_severity,
        "alerts_by_type": alerts_by_type,
        "provider_usage_24h": provider_usage,
        "checks_over_time_24h": checks_over_time,
        "anomalies_24h": anomalies_count,
    }


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

@app.get("/api/notifications", response_model=list[NotificationOut])
async def list_notifications(unread_only: bool = False, limit: int = 50, db: Session = Depends(get_db)):
    q = db.query(Notification)
    if unread_only:
        q = q.filter(Notification.is_read == False)  # noqa: E712
    rows = q.order_by(Notification.created_at.desc()).limit(min(limit, 200)).all()
    return [NotificationOut.model_validate(r) for r in rows]


@app.post("/api/notifications/{notification_id}/read", response_model=NotificationOut)
async def mark_notification_read(notification_id: int, db: Session = Depends(get_db)):
    n = db.query(Notification).filter(Notification.id == notification_id).first()
    if not n:
        raise HTTPException(status_code=404, detail="Notification not found.")
    n.is_read = True
    db.commit()
    db.refresh(n)
    return NotificationOut.model_validate(n)


@app.post("/api/notifications/read-all")
async def mark_all_notifications_read(db: Session = Depends(get_db)):
    updated = db.query(Notification).filter(Notification.is_read == False).update({"is_read": True})  # noqa: E712
    db.commit()
    return {"updated": updated}


# ---------------------------------------------------------------------------
# Demo mode
# ---------------------------------------------------------------------------

@app.post("/api/demo/load")
async def load_demo(db: Session = Depends(get_db)):
    service = demo_module.load_demo_data(db)
    db.commit()
    return {"message": "Demo data loaded.", "service_id": service.id, "label": "DEMO DATA"}


@app.delete("/api/demo/clear")
async def clear_demo(db: Session = Depends(get_db)):
    count = demo_module.clear_demo_data(db)
    db.commit()
    return {"message": f"Removed {count} demo service(s) and their synthetic history."}


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------

@app.websocket("/ws/monitoring")
async def ws_monitoring(websocket: WebSocket):
    await manager.connect(websocket)
    try:
        await websocket.send_json({"type": "connected", "message": "PulseWatch AI live monitoring feed connected."})
        while True:
            # Clients don't need to send anything; this just detects disconnects.
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        await manager.disconnect(websocket)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("app:app", host="127.0.0.1", port=settings.PORT, reload=True)
