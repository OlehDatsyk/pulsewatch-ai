"""
PulseWatch AI - Status Engine
================================
Deterministic rules that turn a raw CheckResult into a service status.
AI is never involved in this decision - availability is a fact derived
from the measured HTTP status code and latency, nothing else.

Rules:
  ONLINE   - expected HTTP status received AND latency below the
             warning threshold (or no threshold configured)
  DEGRADED - expected HTTP status received BUT latency at/above the
             warning threshold
  OFFLINE  - connection failure, timeout, TLS error, SSRF block, or an
             HTTP status that does not match what was expected AND is
             considered critical (5xx, or simply not the expected code)
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from config import settings
from monitoring.http_checker import CheckResult


@dataclass
class StatusEvaluation:
    status: str  # online, degraded, offline
    success: bool  # counts toward uptime / consecutive-failure tracking
    reason: str


def evaluate_check(
    result: CheckResult,
    expected_status_code: int,
    latency_warning_ms: Optional[int],
    latency_critical_ms: Optional[int],
) -> StatusEvaluation:
    warning_ms = latency_warning_ms if latency_warning_ms is not None else settings.LATENCY_WARNING_MS
    critical_ms = latency_critical_ms if latency_critical_ms is not None else settings.LATENCY_CRITICAL_MS

    if not result.network_ok or result.status_code is None:
        reason = result.error_message or "Request did not complete."
        return StatusEvaluation(status="offline", success=False, reason=reason)

    status_matches = result.status_code == expected_status_code

    if not status_matches:
        # 5xx or any mismatch against the expected status is treated as
        # a real availability failure - the operator told us what a
        # healthy response looks like and this was not it.
        reason = (
            f"Received HTTP {result.status_code}, expected {expected_status_code}."
        )
        return StatusEvaluation(status="offline", success=False, reason=reason)

    latency = result.response_time_ms or 0.0

    if latency >= critical_ms:
        reason = f"HTTP {result.status_code} OK but latency {latency:.0f}ms >= critical threshold {critical_ms}ms."
        return StatusEvaluation(status="offline", success=False, reason=reason)

    if latency >= warning_ms:
        reason = f"HTTP {result.status_code} OK but latency {latency:.0f}ms >= warning threshold {warning_ms}ms."
        return StatusEvaluation(status="degraded", success=True, reason=reason)

    reason = f"HTTP {result.status_code} OK, latency {latency:.0f}ms."
    return StatusEvaluation(status="online", success=True, reason=reason)
