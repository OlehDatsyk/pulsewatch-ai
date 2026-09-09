"""
PulseWatch AI - Database Models
=================================
SQLAlchemy ORM models for all persisted entities. Indexes are added on
columns that drive the most common queries (service_id + timestamp
lookups for time-series data, status filters for alerts/incidents).
"""
from __future__ import annotations

import enum
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text,
    Index, UniqueConstraint
)
from sqlalchemy.orm import relationship

from database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class ServiceType(str, enum.Enum):
    WEBSITE = "website"
    REST_API = "rest_api"
    HEALTH_ENDPOINT = "health_endpoint"
    CUSTOM = "custom"


class ServiceStatus(str, enum.Enum):
    ONLINE = "online"
    DEGRADED = "degraded"
    OFFLINE = "offline"
    UNKNOWN = "unknown"
    PAUSED = "paused"


class ServiceImportance(str, enum.Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    CRITICAL = "critical"


class Severity(str, enum.Enum):
    INFO = "informational"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class AlertStatus(str, enum.Enum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    RESOLVED = "resolved"


class IncidentStatus(str, enum.Enum):
    OPEN = "open"
    INVESTIGATING = "investigating"
    MONITORING = "monitoring"
    RESOLVED = "resolved"
    CLOSED = "closed"


class LogLevel(str, enum.Enum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"
    UNKNOWN = "UNKNOWN"


class Service(Base):
    __tablename__ = "services"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(200), nullable=False)
    url = Column(String(2048), nullable=False)
    description = Column(Text, default="")
    service_type = Column(String(50), default=ServiceType.WEBSITE.value)
    expected_status_code = Column(Integer, default=200)
    check_interval_seconds = Column(Integer, default=60)
    timeout_seconds = Column(Integer, default=10)
    enabled = Column(Boolean, default=True)
    tags = Column(String(500), default="")  # comma-separated
    importance = Column(String(50), default=ServiceImportance.NORMAL.value)

    latency_warning_ms = Column(Integer, nullable=True)
    latency_critical_ms = Column(Integer, nullable=True)

    auth_header_name = Column(String(200), nullable=True)
    auth_header_value_encrypted = Column(Text, nullable=True)  # see security/secrets.py

    status = Column(String(50), default=ServiceStatus.UNKNOWN.value)
    consecutive_failures = Column(Integer, default=0)
    last_check_at = Column(DateTime(timezone=True), nullable=True)
    last_status_code = Column(Integer, nullable=True)
    last_latency_ms = Column(Float, nullable=True)
    last_error_type = Column(String(100), nullable=True)
    last_error_message = Column(Text, nullable=True)

    is_demo = Column(Boolean, default=False)

    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    checks = relationship("MonitorCheck", back_populates="service", cascade="all, delete-orphan")
    status_events = relationship("StatusEvent", back_populates="service", cascade="all, delete-orphan")
    alerts = relationship("Alert", back_populates="service", cascade="all, delete-orphan")
    incidents = relationship("Incident", back_populates="service", cascade="all, delete-orphan")
    anomalies = relationship("Anomaly", back_populates="service", cascade="all, delete-orphan")


class MonitorCheck(Base):
    __tablename__ = "monitor_checks"

    id = Column(Integer, primary_key=True, index=True)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False)
    timestamp = Column(DateTime(timezone=True), default=utcnow)
    status_code = Column(Integer, nullable=True)
    response_time_ms = Column(Float, nullable=True)
    success = Column(Boolean, default=False)
    error_type = Column(String(100), nullable=True)
    error_message = Column(Text, nullable=True)
    content_type = Column(String(200), nullable=True)
    response_bytes = Column(Integer, nullable=True)
    is_demo = Column(Boolean, default=False)

    service = relationship("Service", back_populates="checks")

    __table_args__ = (
        Index("ix_checks_service_timestamp", "service_id", "timestamp"),
    )


class StatusEvent(Base):
    """Records a status transition, e.g. online -> offline."""
    __tablename__ = "status_events"

    id = Column(Integer, primary_key=True, index=True)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False)
    timestamp = Column(DateTime(timezone=True), default=utcnow)
    from_status = Column(String(50), nullable=True)
    to_status = Column(String(50), nullable=False)
    reason = Column(Text, nullable=True)

    service = relationship("Service", back_populates="status_events")

    __table_args__ = (
        Index("ix_status_events_service_timestamp", "service_id", "timestamp"),
    )


class Alert(Base):
    __tablename__ = "alerts"

    id = Column(Integer, primary_key=True, index=True)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False)
    alert_type = Column(String(100), nullable=False)  # e.g. service_offline, high_latency
    severity = Column(String(50), default=Severity.LOW.value)
    message = Column(Text, nullable=False)
    status = Column(String(50), default=AlertStatus.OPEN.value)
    evidence_json = Column(Text, nullable=True)  # JSON string of deterministic evidence
    created_at = Column(DateTime(timezone=True), default=utcnow)
    resolved_at = Column(DateTime(timezone=True), nullable=True)

    service = relationship("Service", back_populates="alerts")

    __table_args__ = (
        Index("ix_alerts_service_status", "service_id", "status"),
    )


class Incident(Base):
    __tablename__ = "incidents"

    id = Column(Integer, primary_key=True, index=True)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False)
    title = Column(String(300), nullable=False)
    severity = Column(String(50), default=Severity.MEDIUM.value)
    status = Column(String(50), default=IncidentStatus.OPEN.value)
    started_at = Column(DateTime(timezone=True), default=utcnow)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
    description = Column(Text, nullable=True)
    root_cause = Column(Text, nullable=True)  # human/AI hypothesis, always labelled
    notes = Column(Text, nullable=True)

    service = relationship("Service", back_populates="incidents")
    events = relationship("IncidentEvent", back_populates="incident", cascade="all, delete-orphan", order_by="IncidentEvent.timestamp")

    __table_args__ = (
        Index("ix_incidents_status", "status"),
        Index("ix_incidents_service_status", "service_id", "status"),
    )


class IncidentEvent(Base):
    __tablename__ = "incident_events"

    id = Column(Integer, primary_key=True, index=True)
    incident_id = Column(Integer, ForeignKey("incidents.id", ondelete="CASCADE"), nullable=False)
    timestamp = Column(DateTime(timezone=True), default=utcnow)
    event_type = Column(String(100), nullable=False)  # detected, created, ai_analysis, recovered, status_change, note
    description = Column(Text, nullable=False)

    incident = relationship("Incident", back_populates="events")


class LogEntry(Base):
    __tablename__ = "logs"

    id = Column(Integer, primary_key=True, index=True)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="SET NULL"), nullable=True)
    batch_id = Column(String(64), nullable=True, index=True)
    timestamp = Column(DateTime(timezone=True), default=utcnow)
    log_timestamp = Column(DateTime(timezone=True), nullable=True)  # parsed from the log line itself
    level = Column(String(20), default=LogLevel.UNKNOWN.value)
    source = Column(String(200), nullable=True)
    message = Column(Text, nullable=False)
    raw_line = Column(Text, nullable=True)

    __table_args__ = (
        Index("ix_logs_timestamp_level", "timestamp", "level"),
    )


class LogPattern(Base):
    __tablename__ = "log_patterns"

    id = Column(Integer, primary_key=True, index=True)
    batch_id = Column(String(64), nullable=True, index=True)
    pattern_type = Column(String(100), nullable=False)  # e.g. repeated_error, timeout, db_error
    pattern_key = Column(String(500), nullable=False)  # normalized signature
    occurrences = Column(Integer, default=1)
    first_seen = Column(DateTime(timezone=True), default=utcnow)
    last_seen = Column(DateTime(timezone=True), default=utcnow)
    example_message = Column(Text, nullable=True)


class Anomaly(Base):
    __tablename__ = "anomalies"

    id = Column(Integer, primary_key=True, index=True)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="CASCADE"), nullable=False)
    detected_at = Column(DateTime(timezone=True), default=utcnow)
    metric = Column(String(50), default="latency_ms")
    method = Column(String(50), nullable=False)  # zscore, pct_change, rolling_stddev
    baseline_value = Column(Float, nullable=True)
    observed_value = Column(Float, nullable=True)
    deviation_score = Column(Float, nullable=True)
    description = Column(Text, nullable=False)

    service = relationship("Service", back_populates="anomalies")


class AutomationLog(Base):
    __tablename__ = "automation_logs"

    id = Column(Integer, primary_key=True, index=True)
    automation_name = Column(String(200), nullable=False)
    trigger = Column(String(200), nullable=False)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="SET NULL"), nullable=True)
    timestamp = Column(DateTime(timezone=True), default=utcnow)
    result = Column(Text, nullable=True)
    duration_ms = Column(Float, nullable=True)
    status = Column(String(50), default="success")  # success, failed, skipped


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, index=True)
    notification_type = Column(String(100), nullable=False)
    title = Column(String(300), nullable=False)
    message = Column(Text, nullable=False)
    service_id = Column(Integer, ForeignKey("services.id", ondelete="SET NULL"), nullable=True)
    incident_id = Column(Integer, ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True)
    is_read = Column(Boolean, default=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class Report(Base):
    __tablename__ = "reports"

    id = Column(Integer, primary_key=True, index=True)
    report_type = Column(String(100), nullable=False)  # health_summary, executive, technical_incident
    title = Column(String(300), nullable=False)
    format = Column(String(20), default="markdown")
    content = Column(Text, nullable=False)
    generated_by_ai = Column(Boolean, default=False)
    ai_provider_used = Column(String(50), nullable=True)
    incident_id = Column(Integer, ForeignKey("incidents.id", ondelete="SET NULL"), nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)


class AILog(Base):
    __tablename__ = "ai_logs"

    id = Column(Integer, primary_key=True, index=True)
    provider = Column(String(50), nullable=False)
    model = Column(String(200), nullable=True)
    operation = Column(String(100), nullable=False)  # analyse_incident, analyse_logs, explain_anomaly, generate_report, health_check
    timestamp = Column(DateTime(timezone=True), default=utcnow)
    latency_ms = Column(Float, nullable=True)
    success = Column(Boolean, default=False)
    fallback_used = Column(Boolean, default=False)
    error_category = Column(String(100), nullable=True)


class SettingRecord(Base):
    __tablename__ = "settings"

    key = Column(String(200), primary_key=True)
    value = Column(Text, nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
