"""
PulseWatch AI - Deterministic Log Pattern Detection
======================================================
Regex-based, deterministic classification of error-like log messages
into known pattern categories, plus grouping of repeated/identical
errors. No AI involved here - this is pure pattern matching so results
are reproducible and explainable.
"""
from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from logs.parser import ParsedLogLine

_PATTERN_RULES: list[tuple[str, re.Pattern]] = [
    ("timeout", re.compile(r"\btimeout\b|\btimed out\b", re.IGNORECASE)),
    ("database_error", re.compile(r"\b(database|db|sql|postgres|mysql|sqlite)\b.*\b(error|fail|exception|refused|deadlock)\b", re.IGNORECASE)),
    ("authentication_error", re.compile(r"\b(auth|unauthorized|401|403|forbidden|invalid token|invalid credentials)\b", re.IGNORECASE)),
    ("connection_error", re.compile(r"\bconnection (refused|reset|closed|error)\b|\beconnrefused\b|\benotfound\b", re.IGNORECASE)),
    ("http_error", re.compile(r"\b(5\d{2}|4\d{2})\b.*\b(error|status)\b|\bhttp error\b", re.IGNORECASE)),
    ("null_reference", re.compile(r"\bnull(pointer)?( ?reference)?\b|\bnonetype\b|\bundefined is not\b", re.IGNORECASE)),
]


def _normalise_signature(message: str) -> str:
    """Strip volatile bits (numbers, UUIDs, quoted strings) so that
    functionally-identical errors group together even if a request id
    or timestamp differs between occurrences."""
    sig = re.sub(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", "<uuid>", message)
    sig = re.sub(r"\d+", "<n>", sig)
    sig = re.sub(r"'[^']*'|\"[^\"]*\"", "<str>", sig)
    return sig.strip()[:300]


@dataclass
class DetectedPattern:
    pattern_type: str
    pattern_key: str
    occurrences: int
    first_seen: datetime
    last_seen: datetime
    example_message: str


def classify_message(message: str) -> list[str]:
    types = [name for name, rx in _PATTERN_RULES if rx.search(message)]
    return types


def detect_patterns(entries: list[ParsedLogLine]) -> list[DetectedPattern]:
    error_like = [e for e in entries if e.level in ("ERROR", "CRITICAL", "WARNING")]

    groups: dict[tuple[str, str], list[ParsedLogLine]] = defaultdict(list)
    for e in error_like:
        sig = _normalise_signature(e.message)
        for ptype in (classify_message(e.message) or ["repeated_error"]):
            groups[(ptype, sig)].append(e)

    # Also catch exact repeated messages regardless of category.
    exact_groups: dict[str, list[ParsedLogLine]] = defaultdict(list)
    for e in error_like:
        exact_groups[_normalise_signature(e.message)].append(e)
    for sig, items in exact_groups.items():
        if len(items) >= 3:
            groups[("repeated_error", sig)].extend(items)

    results = []
    for (ptype, sig), items in groups.items():
        if not items:
            continue
        timestamps = [i.timestamp for i in items if i.timestamp] or None
        now = datetime.utcnow()
        first_seen = min(timestamps) if timestamps else now
        last_seen = max(timestamps) if timestamps else now
        results.append(DetectedPattern(
            pattern_type=ptype,
            pattern_key=sig,
            occurrences=len(items),
            first_seen=first_seen,
            last_seen=last_seen,
            example_message=items[0].message[:500],
        ))

    results.sort(key=lambda r: r.occurrences, reverse=True)
    return results


def select_relevant_excerpts(entries: list[ParsedLogLine], max_lines: int = 40) -> list[str]:
    """Chooses a small, relevant subset of log lines to send to the AI -
    errors/criticals first, then warnings, most recent first - rather
    than dumping the entire log (spec #37: don't send thousands of
    lines unnecessarily)."""
    priority = {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3, "DEBUG": 4, "UNKNOWN": 5}
    ordered = sorted(entries, key=lambda e: (priority.get(e.level, 5), -(e.timestamp.timestamp() if e.timestamp else 0)))
    chosen = ordered[:max_lines]
    lines = []
    for e in chosen:
        ts = e.timestamp.isoformat() if e.timestamp else "unknown-time"
        lines.append(f"[{ts}] {e.level} {('(' + e.source + ') ') if e.source else ''}{e.message}")
    return lines
