"""
PulseWatch AI - Pydantic Schemas
===================================
Request/response schemas for the REST API, plus the structured-output
schemas AI providers must return. Structured AI output is validated
through Pydantic so a malformed or hallucinated response is rejected
rather than silently trusted.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional, List, Any

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Services
# ---------------------------------------------------------------------------

class ServiceCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=200)
    url: str = Field(..., min_length=1, max_length=2048)
    description: str = ""
    service_type: str = "website"
    expected_status_code: int = 200
    check_interval_seconds: int = 60
    timeout_seconds: int = 10
    enabled: bool = True
    tags: str = ""
    importance: str = "normal"
    latency_warning_ms: Optional[int] = None
    latency_critical_ms: Optional[int] = None
    auth_header_name: Optional[str] = None
    auth_header_value: Optional[str] = None  # write-only; never returned

    @field_validator("url")
    @classmethod
    def strip_url(cls, v: str) -> str:
        return v.strip()


class ServiceUpdate(BaseModel):
    name: Optional[str] = None
    url: Optional[str] = None
    description: Optional[str] = None
    service_type: Optional[str] = None
    expected_status_code: Optional[int] = None
    check_interval_seconds: Optional[int] = None
    timeout_seconds: Optional[int] = None
    enabled: Optional[bool] = None
    tags: Optional[str] = None
    importance: Optional[str] = None
    latency_warning_ms: Optional[int] = None
    latency_critical_ms: Optional[int] = None
    auth_header_name: Optional[str] = None
    auth_header_value: Optional[str] = None


class ServiceOut(BaseModel):
    id: int
    name: str
    url: str
    description: str
    service_type: str
    expected_status_code: int
    check_interval_seconds: int
    timeout_seconds: int
    enabled: bool
    tags: str
    importance: str
    latency_warning_ms: Optional[int]
    latency_critical_ms: Optional[int]
    has_auth_header: bool = False
    status: str
    consecutive_failures: int
    last_check_at: Optional[datetime]
    last_status_code: Optional[int]
    last_latency_ms: Optional[float]
    last_error_type: Optional[str]
    last_error_message: Optional[str]
    is_demo: bool
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class CheckOut(BaseModel):
    id: int
    service_id: int
    timestamp: datetime
    status_code: Optional[int]
    response_time_ms: Optional[float]
    success: bool
    error_type: Optional[str]
    error_message: Optional[str]
    content_type: Optional[str]
    is_demo: bool

    model_config = {"from_attributes": True}


class MetricsOut(BaseModel):
    period: str
    total_checks: int
    successful_checks: int
    uptime_percent: float
    current_latency_ms: Optional[float]
    avg_latency_ms: Optional[float]
    min_latency_ms: Optional[float]
    max_latency_ms: Optional[float]
    median_latency_ms: Optional[float]
    p95_latency_ms: Optional[float]


# ---------------------------------------------------------------------------
# Alerts
# ---------------------------------------------------------------------------

class AlertOut(BaseModel):
    id: int
    service_id: int
    service_name: Optional[str] = None
    alert_type: str
    severity: str
    message: str
    status: str
    evidence: Optional[Any] = None
    created_at: datetime
    resolved_at: Optional[datetime]

    model_config = {"from_attributes": True}


class AlertUpdate(BaseModel):
    status: Optional[str] = None


# ---------------------------------------------------------------------------
# Incidents
# ---------------------------------------------------------------------------

class IncidentCreate(BaseModel):
    service_id: int
    title: str
    severity: str = "medium"
    description: Optional[str] = None


class IncidentUpdate(BaseModel):
    title: Optional[str] = None
    severity: Optional[str] = None
    status: Optional[str] = None
    description: Optional[str] = None
    root_cause: Optional[str] = None
    notes: Optional[str] = None


class IncidentEventOut(BaseModel):
    id: int
    timestamp: datetime
    event_type: str
    description: str

    model_config = {"from_attributes": True}


class IncidentOut(BaseModel):
    id: int
    service_id: int
    service_name: Optional[str] = None
    title: str
    severity: str
    status: str
    started_at: datetime
    resolved_at: Optional[datetime]
    duration_seconds: Optional[float] = None
    description: Optional[str]
    root_cause: Optional[str]
    notes: Optional[str]
    events: List[IncidentEventOut] = []

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Logs
# ---------------------------------------------------------------------------

class LogUploadText(BaseModel):
    content: str
    service_id: Optional[int] = None
    source: Optional[str] = None


class LogEntryOut(BaseModel):
    id: int
    timestamp: datetime
    log_timestamp: Optional[datetime]
    level: str
    source: Optional[str]
    message: str

    model_config = {"from_attributes": True}


class LogAnalyseRequest(BaseModel):
    batch_id: Optional[str] = None
    service_id: Optional[int] = None
    max_lines: int = 200


# ---------------------------------------------------------------------------
# Anomalies
# ---------------------------------------------------------------------------

class AnomalyOut(BaseModel):
    id: int
    service_id: int
    service_name: Optional[str] = None
    detected_at: datetime
    metric: str
    method: str
    baseline_value: Optional[float]
    observed_value: Optional[float]
    deviation_score: Optional[float]
    description: str

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# AI structured output contracts
# ---------------------------------------------------------------------------

class AIHypothesis(BaseModel):
    description: str
    confidence: float = Field(ge=0.0, le=1.0)
    supporting_evidence: List[str] = []


class AIIncidentAnalysis(BaseModel):
    summary: str
    observed_symptoms: List[str] = []
    severity_assessment: str = "unknown"
    hypotheses: List[AIHypothesis] = []
    investigation_priority: str = "unknown"
    recommended_investigation: List[str] = []
    recommended_mitigations: List[str] = []
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    unknowns: List[str] = []
    provider_used: Optional[str] = None
    fallback_used: bool = False


class AILogAnalysis(BaseModel):
    summary: str
    important_errors: List[str] = []
    likely_relationships: List[str] = []
    potential_causes: List[str] = []
    suggested_investigation: List[str] = []
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    provider_used: Optional[str] = None
    fallback_used: bool = False


class AIAnomalyExplanation(BaseModel):
    explanation: str
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    provider_used: Optional[str] = None
    fallback_used: bool = False


class AIReportOut(BaseModel):
    content: str
    provider_used: Optional[str] = None
    fallback_used: bool = False


class AIProviderStatus(BaseModel):
    provider: str
    configured: bool
    available: Optional[bool] = None
    latency_ms: Optional[float] = None
    model: Optional[str] = None
    last_error: Optional[str] = None
    last_tested_at: Optional[datetime] = None


# ---------------------------------------------------------------------------
# Reports
# ---------------------------------------------------------------------------

class ReportGenerateRequest(BaseModel):
    report_type: str  # health_summary, executive, technical_incident
    incident_id: Optional[int] = None
    format: str = "markdown"


class ReportOut(BaseModel):
    id: int
    report_type: str
    title: str
    format: str
    content: str
    generated_by_ai: bool
    ai_provider_used: Optional[str]
    created_at: datetime

    model_config = {"from_attributes": True}


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------

class NotificationOut(BaseModel):
    id: int
    notification_type: str
    title: str
    message: str
    service_id: Optional[int]
    incident_id: Optional[int]
    is_read: bool
    created_at: datetime

    model_config = {"from_attributes": True}
