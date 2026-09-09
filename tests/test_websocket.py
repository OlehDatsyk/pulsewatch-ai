"""PulseWatch AI - WebSocket tests.
Verifies clients can connect, receive a broadcast when a check
completes, and that disconnecting one client does not break the
server."""
import httpx
import pytest
import respx

from monitoring.scheduler import scheduler

TARGET = "http://127.0.0.1:8123/health"


def test_websocket_connect_receives_welcome(client):
    with client.websocket_connect("/ws/monitoring") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "connected"


def test_multiple_clients_and_disconnect_is_safe(client):
    with client.websocket_connect("/ws/monitoring") as ws1:
        ws1.receive_json()
        with client.websocket_connect("/ws/monitoring") as ws2:
            ws2.receive_json()
            # ws2 disconnects here (context exit) - ws1's connection and
            # the server must remain healthy afterward.
        health = client.get("/api/health")
        assert health.status_code == 200


@pytest.mark.asyncio
@respx.mock
async def test_broadcast_on_check(client):
    resp = client.post("/api/services", json={
        "name": "WS Test Service", "url": TARGET, "service_type": "website",
        "expected_status_code": 200, "check_interval_seconds": 60, "timeout_seconds": 5, "enabled": True,
    })
    sid = resp.json()["id"]
    respx.get(TARGET).mock(return_value=httpx.Response(200))

    with client.websocket_connect("/ws/monitoring") as ws:
        ws.receive_json()  # welcome
        await scheduler.run_check(sid)
        msg = ws.receive_json()
        assert msg["type"] == "service_check"
        assert msg["service_id"] == sid
        assert msg["status"] == "online"
