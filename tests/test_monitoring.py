"""PulseWatch AI - HTTP checker / status engine tests.
All HTTP responses are mocked with respx - no automated test depends on
a real external website."""
import httpx
import pytest
import respx

from monitoring.http_checker import perform_check
from monitoring.status_engine import evaluate_check

TARGET = "http://127.0.0.1:8123/health"


@pytest.mark.asyncio
@respx.mock
async def test_perform_check_200_success():
    respx.get(TARGET).mock(return_value=httpx.Response(200, text="ok", headers={"content-type": "text/plain"}))
    result = await perform_check(TARGET, timeout_seconds=5)
    assert result.network_ok is True
    assert result.status_code == 200
    assert result.response_time_ms is not None
    assert result.error_type is None


@pytest.mark.asyncio
@respx.mock
async def test_perform_check_500_still_network_ok():
    respx.get(TARGET).mock(return_value=httpx.Response(500, text="error"))
    result = await perform_check(TARGET, timeout_seconds=5)
    assert result.network_ok is True  # a response WAS received
    assert result.status_code == 500

    evaluation = evaluate_check(result, expected_status_code=200, latency_warning_ms=1000, latency_critical_ms=3000)
    assert evaluation.status == "offline"
    assert evaluation.success is False


@pytest.mark.asyncio
@respx.mock
async def test_perform_check_timeout():
    respx.get(TARGET).mock(side_effect=httpx.ConnectTimeout("connect timed out"))
    result = await perform_check(TARGET, timeout_seconds=1)
    assert result.network_ok is False
    assert result.error_type == "timeout"

    evaluation = evaluate_check(result, expected_status_code=200, latency_warning_ms=1000, latency_critical_ms=3000)
    assert evaluation.status == "offline"
    assert evaluation.success is False


@pytest.mark.asyncio
@respx.mock
async def test_perform_check_connection_failure():
    respx.get(TARGET).mock(side_effect=httpx.ConnectError("Connection refused"))
    result = await perform_check(TARGET, timeout_seconds=5)
    assert result.network_ok is False
    assert result.error_type == "connection_refused"


@pytest.mark.asyncio
@respx.mock
async def test_slow_response_measured_latency_triggers_degraded():
    respx.get(TARGET).mock(return_value=httpx.Response(200, text="ok"))
    result = await perform_check(TARGET, timeout_seconds=5)
    assert result.response_time_ms is not None
    # Force-evaluate as if latency were high, since a mocked response is
    # near-instant - the important thing under test is the STATUS ENGINE
    # rule, not actually sleeping in a unit test.
    result.response_time_ms = 1500.0
    evaluation = evaluate_check(result, expected_status_code=200, latency_warning_ms=1000, latency_critical_ms=3000)
    assert evaluation.status == "degraded"
    assert evaluation.success is True


@pytest.mark.asyncio
@respx.mock
async def test_recovery_sequence():
    route = respx.get(TARGET)
    route.side_effect = [httpx.Response(500), httpx.Response(200)]

    r1 = await perform_check(TARGET, timeout_seconds=5)
    e1 = evaluate_check(r1, expected_status_code=200, latency_warning_ms=1000, latency_critical_ms=3000)
    assert e1.status == "offline"

    r2 = await perform_check(TARGET, timeout_seconds=5)
    e2 = evaluate_check(r2, expected_status_code=200, latency_warning_ms=1000, latency_critical_ms=3000)
    assert e2.status == "online"


@pytest.mark.asyncio
@respx.mock
async def test_unexpected_status_code_is_offline():
    respx.get(TARGET).mock(return_value=httpx.Response(201))
    result = await perform_check(TARGET, timeout_seconds=5)
    evaluation = evaluate_check(result, expected_status_code=200, latency_warning_ms=1000, latency_critical_ms=3000)
    assert evaluation.status == "offline"
