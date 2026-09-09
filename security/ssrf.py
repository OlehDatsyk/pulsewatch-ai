"""
PulseWatch AI - SSRF Protection
==================================
Users supply arbitrary URLs to be monitored by server-side HTTP requests.
Without protection, this is a classic Server-Side Request Forgery vector:
an attacker could point the monitor at internal services, cloud metadata
endpoints, or localhost.

This module validates:
  1. URL scheme (http/https only)
  2. Hostname is not an internal/reserved/link-local hostname
  3. Resolved IP addresses (all of them - a hostname can resolve to
     several) are not private, loopback, link-local, multicast, or
     reserved
  4. Each redirect hop is re-validated (redirects can point anywhere)

ALLOW_PRIVATE_MONITORING=true disables the private-IP checks for local
development only. It defaults to false and MUST remain false for any
public deployment (e.g. Render).
"""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

from config import settings

ALLOWED_SCHEMES = {"http", "https"}

# Hostnames that always resolve internally regardless of DNS tricks.
BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "ip6-localhost",
    "ip6-loopback",
    "metadata",
    "metadata.google.internal",
}

# Cloud metadata service addresses (AWS/GCP/Azure/OpenStack/DigitalOcean all
# use one of these well-known link-local addresses).
METADATA_ADDRESSES = {
    "169.254.169.254",
    "fd00:ec2::254",
}


class SSRFValidationError(ValueError):
    """Raised when a URL fails SSRF / scheme / format validation."""


@dataclass
class ValidatedURL:
    url: str
    hostname: str
    resolved_ips: list[str]


def validate_scheme(url: str) -> str:
    parts = urlsplit(url)
    scheme = (parts.scheme or "").lower()
    if scheme not in ALLOWED_SCHEMES:
        raise SSRFValidationError(
            f"URL scheme '{scheme or 'missing'}' is not allowed. Only http and https are permitted."
        )
    if not parts.hostname:
        raise SSRFValidationError("URL must include a hostname.")
    return parts.hostname.lower()


def _is_blocked_ip(ip_str: str) -> bool:
    if ip_str in METADATA_ADDRESSES:
        return True
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        # Unparsable address -> treat as unsafe.
        return True

    if ip.is_loopback:
        return True
    if ip.is_private:
        return True
    if ip.is_link_local:
        return True
    if ip.is_multicast:
        return True
    if ip.is_reserved:
        return True
    if ip.is_unspecified:
        return True
    # IPv4-mapped IPv6 addresses (::ffff:127.0.0.1 etc.) must be unwrapped
    # and checked against the same rules.
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return _is_blocked_ip(str(ip.ipv4_mapped))
    return False


def resolve_and_validate_host(hostname: str) -> list[str]:
    """Resolves a hostname and validates every returned address.
    Raises SSRFValidationError if the hostname is blocked outright, if
    DNS resolution fails, or if ANY resolved address is private/internal
    (an attacker-controlled DNS server could otherwise return a mix of a
    "safe-looking" record for review and a private record for actual use)."""
    if hostname in BLOCKED_HOSTNAMES:
        raise SSRFValidationError(f"Hostname '{hostname}' is blocked.")

    if settings.ALLOW_PRIVATE_MONITORING:
        # Local development escape hatch: still resolve for correctness,
        # but skip the private-IP rejection.
        try:
            infos = socket.getaddrinfo(hostname, None)
        except socket.gaierror as exc:
            raise SSRFValidationError(f"DNS resolution failed for '{hostname}': {exc}") from exc
        return sorted({info[4][0] for info in infos})

    try:
        infos = socket.getaddrinfo(hostname, None)
    except socket.gaierror as exc:
        raise SSRFValidationError(f"DNS resolution failed for '{hostname}': {exc}") from exc

    resolved_ips = sorted({info[4][0] for info in infos})
    if not resolved_ips:
        raise SSRFValidationError(f"No addresses resolved for '{hostname}'.")

    for ip_str in resolved_ips:
        if _is_blocked_ip(ip_str):
            raise SSRFValidationError(
                f"Resolved address {ip_str} for '{hostname}' is in a private, loopback, "
                f"link-local, or reserved range and cannot be monitored."
            )
    return resolved_ips


def validate_monitoring_url(url: str) -> ValidatedURL:
    """Full validation pipeline for a URL a user wants monitored.
    Call this at service-creation time AND before every outbound
    monitoring request (defense in depth) AND for every redirect hop."""
    url = (url or "").strip()
    if not url:
        raise SSRFValidationError("URL is required.")
    if len(url) > 2048:
        raise SSRFValidationError("URL is too long.")

    hostname = validate_scheme(url)
    resolved_ips = resolve_and_validate_host(hostname)
    return ValidatedURL(url=url, hostname=hostname, resolved_ips=resolved_ips)
