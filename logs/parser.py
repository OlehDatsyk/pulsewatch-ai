"""
PulseWatch AI - Log Parsing
=============================
Deterministic parsing of pasted/uploaded log text into structured
entries. Recognizes several common log line shapes; anything that
doesn't match a known pattern is still stored with level UNKNOWN and
the full raw line preserved as the message, so nothing is lost.

Recognized examples:
  2026-09-02 14:31:07 ERROR [payments-api] Database connection timeout
  2026-09-02T14:31:07Z WARNING db.pool - Connection pool exhausted
  [2026-09-02 14:31:07] [ERROR] Something failed
  ERROR: Something failed
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

LEVELS = ("CRITICAL", "ERROR", "WARNING", "WARN", "INFO", "DEBUG")
_LEVEL_NORMALISE = {"WARN": "WARNING"}

_TIMESTAMP_PATTERNS = [
    (re.compile(r"^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?"), None),
]

_LINE_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2}(?:\.\d+)?Z?)?\s*"
    r"[\[\(]?(?P<level>CRITICAL|ERROR|WARNING|WARN|INFO|DEBUG)[\]\)]?\s*"
    r"[:\-]?\s*"
    r"(?:[\[\(](?P<source>[\w\-\. /]+)[\]\)])?\s*"
    r"[:\-]?\s*(?P<message>.*)$",
    re.IGNORECASE,
)

_BRACKET_TS_RE = re.compile(r"^\[(?P<ts>[^\]]+)\]\s*(?P<rest>.*)$")


@dataclass
class ParsedLogLine:
    timestamp: Optional[datetime]
    level: str
    source: Optional[str]
    message: str
    raw_line: str


def _try_parse_timestamp(raw: str) -> Optional[datetime]:
    raw = raw.strip().rstrip("Z")
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    return None


def parse_line(line: str) -> Optional[ParsedLogLine]:
    stripped = line.strip()
    if not stripped:
        return None

    working = stripped
    bracket_ts = None
    m_bracket = _BRACKET_TS_RE.match(working)
    if m_bracket and _try_parse_timestamp(m_bracket.group("ts")):
        bracket_ts = _try_parse_timestamp(m_bracket.group("ts"))
        working = m_bracket.group("rest")

    m = _LINE_RE.match(working)
    if m:
        level_raw = (m.group("level") or "UNKNOWN").upper()
        level = _LEVEL_NORMALISE.get(level_raw, level_raw)
        ts = bracket_ts or (_try_parse_timestamp(m.group("ts")) if m.group("ts") else None)
        message = (m.group("message") or "").strip() or working
        source = m.group("source")
        return ParsedLogLine(timestamp=ts, level=level, source=source, message=message, raw_line=stripped)

    # No recognizable level/timestamp - store the raw line verbatim.
    return ParsedLogLine(timestamp=bracket_ts, level="UNKNOWN", source=None, message=working, raw_line=stripped)


def parse_log_text(text: str, max_lines: int = 5000) -> list[ParsedLogLine]:
    lines = text.splitlines()[:max_lines]
    parsed = []
    for line in lines:
        p = parse_line(line)
        if p is not None:
            parsed.append(p)
    return parsed


def level_counts(entries: list[ParsedLogLine]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for e in entries:
        counts[e.level] = counts.get(e.level, 0) + 1
    return counts
