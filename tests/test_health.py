"""PulseWatch AI - Health endpoint tests.
GET /api/health must be fast and must NOT call AI providers or any
monitored/external service."""


def test_health_endpoint_ok(client):
    resp = client.get("/api/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "healthy"
    assert data["application"] == "PulseWatch AI"
    assert "version" in data


def test_root_serves_html(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    assert "PulseWatch AI" in resp.text
