"""PulseWatch AI - Alert / incident lifecycle tests.
Verifies: consecutive-failure counting, incident auto-creation at the
configured threshold, duplicate-incident prevention across further
failed checks, and recovery moving the incident to 'monitoring'."""
import httpx
import pytest
import respx

from database import SessionLocal
from models import Incident, Service, Alert
from monitoring.scheduler import scheduler

TARGET = "http://127.0.0.1:8123/health"


def _create_service(client):
    payload = {
        "name": "Flaky Service", "url": TARGET, "service_type": "health_endpoint",
        "expected_status_code": 200, "check_interval_seconds": 30, "timeout_seconds": 5,
        "enabled": True, "importance": "high",
    }
    return client.post("/api/services", json=payload).json()


@pytest.mark.asyncio
@respx.mock
async def test_consecutive_failures_create_single_incident(client):
    service = _create_service(client)
    sid = service["id"]

    route = respx.get(TARGET)
    route.side_effect = [httpx.Response(500), httpx.Response(500), httpx.Response(500), httpx.Response(500)]

    for _ in range(4):
        await scheduler.run_check(sid)

    db = SessionLocal()
    try:
        svc = db.query(Service).filter(Service.id == sid).first()
        assert svc.consecutive_failures == 4
        assert svc.status == "offline"

        incidents = db.query(Incident).filter(Incident.service_id == sid).all()
        # Exactly ONE incident should exist despite 4 failed checks
        # (duplicate prevention - spec #99).
        assert len(incidents) == 1
        assert incidents[0].status == "open"
        assert len(incidents[0].events) >= 2  # created + at least one extra evidence/status_change event

        alerts = db.query(Alert).filter(Alert.service_id == sid).all()
        assert len(alerts) >= 1
    finally:
        db.close()


@pytest.mark.asyncio
@respx.mock
async def test_recovery_moves_incident_to_monitoring(client):
    service = _create_service(client)
    sid = service["id"]

    route = respx.get(TARGET)
    route.side_effect = [httpx.Response(500), httpx.Response(500), httpx.Response(500), httpx.Response(200)]

    for _ in range(4):
        await scheduler.run_check(sid)

    db = SessionLocal()
    try:
        svc = db.query(Service).filter(Service.id == sid).first()
        assert svc.status == "online"
        assert svc.consecutive_failures == 0

        incident = db.query(Incident).filter(Incident.service_id == sid).first()
        assert incident.status == "monitoring"
        event_types = [e.event_type for e in incident.events]
        assert "recovered" in event_types
    finally:
        db.close()


@pytest.mark.asyncio
@respx.mock
async def test_single_failure_does_not_create_incident(client):
    service = _create_service(client)
    sid = service["id"]
    respx.get(TARGET).mock(return_value=httpx.Response(500))

    await scheduler.run_check(sid)

    db = SessionLocal()
    try:
        incidents = db.query(Incident).filter(Incident.service_id == sid).all()
        assert len(incidents) == 0  # below FAILURES_BEFORE_INCIDENT threshold
    finally:
        db.close()


def test_incident_manual_resolve(client):
    resp = client.post("/api/services", json={
        "name": "Manual Incident Service", "url": TARGET, "service_type": "website",
        "expected_status_code": 200, "check_interval_seconds": 60, "timeout_seconds": 5, "enabled": True,
    })
    sid = resp.json()["id"]
    created = client.post("/api/incidents", json={"service_id": sid, "title": "Manually created incident", "severity": "high"})
    assert created.status_code == 201
    incident_id = created.json()["id"]

    resolved = client.post(f"/api/incidents/{incident_id}/resolve")
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_at"] is not None
