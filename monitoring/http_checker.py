"""
PulseWatch AI - HTTP Checker
==============================
Performs REAL outbound HTTP requests to monitored services using
httpx.AsyncClient and reports exactly what happened. This module never
invents or estimates a result - if the request did not complete, the
result says so with a specific error_type.

Redirects are followed manually (not via httpx's built-in
follow_redirects) so that every hop can be re-validated against the
SSRF policy - an attacker-controlled or compromised endpoint could
otherwise redirect the monitor to an internal address.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Optional

import httpx

from config import settings
from security.ssrf import validate_monitoring_url, SSRFValidationError

MAX_REDIRECTS = 5


@dataclass
class CheckResult:
    status_code: Optional[int]
    response_time_ms: Optional[float]
    network_ok: bool  # a well-formed HTTP response was received
    error_type: Optional[str]  # dns_error, connection_refused, timeout, tls_error, network_error, ssrf_blocked, unsupported_scheme, redirect_error
    error_message: Optional[str]
    content_type: Optional[str]
    response_bytes: Optional[int]
    final_url: Optional[str]


def _classify_httpx_error(exc: Exception) -> tuple[str, str]:
    if isinstance(exc, httpx.ConnectTimeout) or isinstance(exc, httpx.ReadTimeout) or isinstance(exc, httpx.TimeoutException):
        return "timeout", f"Request timed out: {exc}"
    if isinstance(exc, httpx.ConnectError):
        msg = str(exc)
        if "Name or service not known" in msg or "nodename nor servname" in msg or "getaddrinfo failed" in msg:
            return "dns_error", f"DNS resolution failed: {exc}"
        if "Connection refused" in msg:
            return "connection_refused", f"Connection refused: {exc}"
        return "connection_refused", f"Connection failed: {exc}"
    if isinstance(exc, httpx.ConnectError) is False and "SSL" in exc.__class__.__name__:
        return "tls_error", f"TLS error: {exc}"
    if isinstance(exc, httpx.RemoteProtocolError):
        return "network_error", f"Protocol error: {exc}"
    return "network_error", f"Network error: {exc.__class__.__name__}: {exc}"


async def _read_bounded(response: httpx.Response, max_bytes: int) -> int:
    """Reads up to max_bytes of the response body then stops, so
    monitoring never downloads an unbounded payload. Returns bytes read."""
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total >= max_bytes:
            break
    return total


async def perform_check(
    url: str,
    timeout_seconds: int,
    auth_header_name: Optional[str] = None,
    auth_header_value: Optional[str] = None,
    max_response_bytes: Optional[int] = None,
) -> CheckResult:
    """Performs one real HTTP(S) check against `url`. SSRF validation is
    re-run here (defense in depth) even if the URL was validated at
    service-creation time, and again on every redirect hop."""
    max_bytes = max_response_bytes or settings.MAX_MONITOR_RESPONSE_BYTES

    try:
        validated = validate_monitoring_url(url)
    except SSRFValidationError as exc:
        return CheckResult(
            status_code=None, response_time_ms=None, network_ok=False,
            error_type="ssrf_blocked", error_message=str(exc),
            content_type=None, response_bytes=None, final_url=None,
        )

    headers = {"User-Agent": "PulseWatch-AI-Monitor/1.0 (+https://github.com/)"}
    if auth_header_name and auth_header_value:
        headers[auth_header_name] = auth_header_value

    current_url = validated.url
    hops = 0
    start = time.perf_counter()

    try:
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(timeout_seconds),
            follow_redirects=False,
            headers=headers,
        ) as client:
            while True:
                async with client.stream("GET", current_url) as response:
                    if response.is_redirect and hops < MAX_REDIRECTS:
                        location = response.headers.get("location")
                        if not location:
                            break
                        next_url = str(httpx.URL(current_url).join(location))
                        try:
                            validated = validate_monitoring_url(next_url)
                        except SSRFValidationError as exc:
                            elapsed_ms = (time.perf_counter() - start) * 1000
                            return CheckResult(
                                status_code=response.status_code, response_time_ms=round(elapsed_ms, 2),
                                network_ok=False, error_type="ssrf_blocked",
                                error_message=f"Redirect to disallowed target: {exc}",
                                content_type=None, response_bytes=None, final_url=current_url,
                            )
                        current_url = validated.url
                        hops += 1
                        continue

                    if response.is_redirect and hops >= MAX_REDIRECTS:
                        elapsed_ms = (time.perf_counter() - start) * 1000
                        return CheckResult(
                            status_code=response.status_code, response_time_ms=round(elapsed_ms, 2),
                            network_ok=False, error_type="redirect_error",
                            error_message=f"Too many redirects (> {MAX_REDIRECTS}).",
                            content_type=None, response_bytes=None, final_url=current_url,
                        )

                    response_bytes = await _read_bounded(response, max_bytes)
                    elapsed_ms = (time.perf_counter() - start) * 1000
                    return CheckResult(
                        status_code=response.status_code,
                        response_time_ms=round(elapsed_ms, 2),
                        network_ok=True,
                        error_type=None,
                        error_message=None,
                        content_type=response.headers.get("content-type"),
                        response_bytes=response_bytes,
                        final_url=current_url,
                    )
    except Exception as exc:  # noqa: BLE001 - we classify below
        elapsed_ms = (time.perf_counter() - start) * 1000
        error_type, error_message = _classify_httpx_error(exc)
        return CheckResult(
            status_code=None, response_time_ms=round(elapsed_ms, 2), network_ok=False,
            error_type=error_type, error_message=error_message,
            content_type=None, response_bytes=None, final_url=current_url,
        )
