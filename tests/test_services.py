"""PulseWatch AI - Service CRUD tests."""


def _create_service(client, **overrides):
    payload = {
        "name": "Test Service",
        "url": "http://127.0.0.1:8123/health",
        "description": "A test service",
        "service_type": "health_endpoint",
        "expected_status_code": 200,
        "check_interval_seconds": 60,
        "timeout_seconds": 10,
        "enabled": True,
        "tags": "test",
        "importance": "normal",
    }
    payload.update(overrides)
    return client.post("/api/services", json=payload)


def test_create_and_list_service(client):
    resp = _create_service(client)
    assert resp.status_code == 201
    data = resp.json()
    assert data["name"] == "Test Service"
    assert data["status"] == "unknown"
    assert data["has_auth_header"] is False

    listing = client.get("/api/services")
    assert listing.status_code == 200
    assert len(listing.json()) == 1


def test_get_update_delete_service(client):
    created = _create_service(client).json()
    sid = created["id"]

    got = client.get(f"/api/services/{sid}")
    assert got.status_code == 200

    updated = client.put(f"/api/services/{sid}", json={"name": "Renamed Service", "check_interval_seconds": 15})
    assert updated.status_code == 200
    body = updated.json()
    assert body["name"] == "Renamed Service"
    # interval floored to MIN_CHECK_INTERVAL_SECONDS default (30) when below it
    assert body["check_interval_seconds"] >= 30

    deleted = client.delete(f"/api/services/{sid}")
    assert deleted.status_code == 204

    missing = client.get(f"/api/services/{sid}")
    assert missing.status_code == 404


def test_enable_disable_service(client):
    created = _create_service(client).json()
    sid = created["id"]

    disabled = client.post(f"/api/services/{sid}/disable")
    assert disabled.json()["enabled"] is False
    assert disabled.json()["status"] == "paused"

    enabled = client.post(f"/api/services/{sid}/enable")
    assert enabled.json()["enabled"] is True


def test_create_service_rejects_bad_scheme(client):
    resp = _create_service(client, url="ftp://127.0.0.1/file")
    assert resp.status_code == 400


def test_auth_header_never_returned(client):
    resp = _create_service(client, auth_header_name="Authorization", auth_header_value="Bearer super-secret-token")
    assert resp.status_code == 201
    data = resp.json()
    assert "auth_header_value" not in data
    assert data["has_auth_header"] is True
    assert "super-secret-token" not in resp.text
