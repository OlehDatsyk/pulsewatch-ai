"""
PulseWatch AI - Configuration
==============================
Loads and validates environment variables with safe defaults.

Design principle: the application must NEVER crash because an optional
AI API key is missing. All AI-related configuration is optional. Core
monitoring configuration falls back to safe, documented defaults if a
value is missing or invalid.
"""
from __future__ import annotations

import os
import logging
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger("pulsewatch.config")


def _env_str(name: str, default: str) -> str:
    val = os.getenv(name)
    return val if val not in (None, "") else default


def _env_int(name: str, default: int, minimum: int | None = None) -> int:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    try:
        value = int(raw)
    except ValueError:
        logger.warning("Invalid integer for %s=%r, using default %s", name, raw, default)
        return default
    if minimum is not None and value < minimum:
        logger.warning("%s=%s below minimum %s, using minimum", name, value, minimum)
        return minimum
    return value


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw in (None, ""):
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


@dataclass
class Settings:
    # --- Application ---
    APP_NAME: str = "PulseWatch AI"
    APP_VERSION: str = "1.0.0"
    APP_SUBTITLE: str = "Real-Time AI Monitoring, Observability & Incident Intelligence Center"

    # --- Database ---
    DATABASE_URL: str = field(default_factory=lambda: _env_str(
        "DATABASE_URL", "sqlite:///./pulsewatch.db"
    ))

    # --- AI Providers ---
    OPENAI_API_KEY: str = field(default_factory=lambda: _env_str("OPENAI_API_KEY", ""))
    ANTHROPIC_API_KEY: str = field(default_factory=lambda: _env_str("ANTHROPIC_API_KEY", ""))
    GEMINI_API_KEY: str = field(default_factory=lambda: _env_str("GEMINI_API_KEY", ""))

    OPENAI_MODEL: str = field(default_factory=lambda: _env_str("OPENAI_MODEL", "gpt-4o-mini"))
    ANTHROPIC_MODEL: str = field(default_factory=lambda: _env_str("ANTHROPIC_MODEL", "claude-3-5-haiku-20241022"))
    GEMINI_MODEL: str = field(default_factory=lambda: _env_str("GEMINI_MODEL", "gemini-1.5-flash"))

    PRIMARY_AI_PROVIDER: str = field(default_factory=lambda: _env_str("PRIMARY_AI_PROVIDER", "openai"))
    FALLBACK_AI_PROVIDER: str = field(default_factory=lambda: _env_str("FALLBACK_AI_PROVIDER", "anthropic"))
    SECONDARY_FALLBACK_AI_PROVIDER: str = field(default_factory=lambda: _env_str("SECONDARY_FALLBACK_AI_PROVIDER", "gemini"))

    # --- Monitoring ---
    DEFAULT_CHECK_INTERVAL_SECONDS: int = field(default_factory=lambda: _env_int("DEFAULT_CHECK_INTERVAL_SECONDS", 60, minimum=10))
    MIN_CHECK_INTERVAL_SECONDS: int = field(default_factory=lambda: _env_int("MIN_CHECK_INTERVAL_SECONDS", 30, minimum=5))
    DEFAULT_MONITOR_TIMEOUT_SECONDS: int = field(default_factory=lambda: _env_int("DEFAULT_MONITOR_TIMEOUT_SECONDS", 10, minimum=1))
    MAX_CONCURRENT_CHECKS: int = field(default_factory=lambda: _env_int("MAX_CONCURRENT_CHECKS", 10, minimum=1))

    # --- Alerts / Incidents ---
    FAILURES_BEFORE_INCIDENT: int = field(default_factory=lambda: _env_int("FAILURES_BEFORE_INCIDENT", 3, minimum=1))
    LATENCY_WARNING_MS: int = field(default_factory=lambda: _env_int("LATENCY_WARNING_MS", 1000, minimum=1))
    LATENCY_CRITICAL_MS: int = field(default_factory=lambda: _env_int("LATENCY_CRITICAL_MS", 3000, minimum=1))

    # --- Anomalies ---
    ANOMALY_MIN_SAMPLES: int = field(default_factory=lambda: _env_int("ANOMALY_MIN_SAMPLES", 10, minimum=3))
    ANOMALY_ZSCORE_THRESHOLD: float = field(default_factory=lambda: float(_env_str("ANOMALY_ZSCORE_THRESHOLD", "3.0")))
    ANOMALY_PCT_CHANGE_THRESHOLD: float = field(default_factory=lambda: float(_env_str("ANOMALY_PCT_CHANGE_THRESHOLD", "100.0")))

    # --- Retention ---
    METRIC_RETENTION_DAYS: int = field(default_factory=lambda: _env_int("METRIC_RETENTION_DAYS", 30, minimum=1))

    # --- Security ---
    ALLOW_PRIVATE_MONITORING: bool = field(default_factory=lambda: _env_bool("ALLOW_PRIVATE_MONITORING", False))
    MAX_MONITOR_RESPONSE_BYTES: int = field(default_factory=lambda: _env_int("MAX_MONITOR_RESPONSE_BYTES", 1_048_576, minimum=1024))

    # --- Webhooks ---
    WEBHOOK_URL: str = field(default_factory=lambda: _env_str("WEBHOOK_URL", ""))

    # --- Server ---
    PORT: int = field(default_factory=lambda: _env_int("PORT", 8000, minimum=1))
    WEB_CONCURRENCY: int = field(default_factory=lambda: _env_int("WEB_CONCURRENCY", 1, minimum=1))


settings = Settings()

if settings.WEB_CONCURRENCY != 1:
    logger.warning(
        "WEB_CONCURRENCY=%s detected. PulseWatch AI's background scheduler is designed to run "
        "with exactly ONE worker process. Running multiple workers will duplicate monitoring "
        "checks and alerts. See README.md 'Multiple Workers Warning'.",
        settings.WEB_CONCURRENCY,
    )
