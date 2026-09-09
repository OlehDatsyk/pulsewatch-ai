"""PulseWatch AI - SSRF protection tests.
These run with ALLOW_PRIVATE_MONITORING left at its real (False) value
for the validator itself, independent of the test env override used for
monitoring tests, by monkeypatching config.settings directly."""
import pytest

from security.ssrf import SSRFValidationError, validate_monitoring_url
import config


@pytest.fixture(autouse=True)
def enforce_private_blocking(monkeypatch):
    monkeypatch.setattr(config.settings, "ALLOW_PRIVATE_MONITORING", False)
    yield


@pytest.mark.parametrize("url", [
    "http://127.0.0.1/",
    "http://localhost/",
    "http://localhost:8000/",
    "http://10.0.0.1/",
    "http://192.168.1.1/",
    "http://169.254.169.254/latest/meta-data/",
    "http://[::1]/",
    "http://0.0.0.0/",
])
def test_blocks_private_and_internal_addresses(url):
    with pytest.raises(SSRFValidationError):
        validate_monitoring_url(url)


@pytest.mark.parametrize("url", [
    "file:///etc/passwd",
    "ftp://example.com/file",
    "gopher://example.com/",
    "data:text/plain;base64,SGVsbG8=",
    "javascript:alert(1)",
])
def test_blocks_disallowed_schemes(url):
    with pytest.raises(SSRFValidationError):
        validate_monitoring_url(url)


def test_allows_public_ip_literal():
    # 93.184.216.34 was historically example.com's IP; used here purely as
    # a public, non-reserved IPv4 literal so no real DNS lookup is needed.
    validated = validate_monitoring_url("http://93.184.216.34/")
    assert validated.hostname == "93.184.216.34"
    assert validated.resolved_ips == ["93.184.216.34"]


def test_rejects_empty_url():
    with pytest.raises(SSRFValidationError):
        validate_monitoring_url("")


def test_local_dev_exception_allows_loopback(monkeypatch):
    monkeypatch.setattr(config.settings, "ALLOW_PRIVATE_MONITORING", True)
    validated = validate_monitoring_url("http://127.0.0.1:8123/health")
    assert "127.0.0.1" in validated.resolved_ips
