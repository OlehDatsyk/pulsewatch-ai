"""PulseWatch AI - AI provider fallback tests.
Verifies: (1) the app works with zero AI keys configured (AI endpoints
degrade gracefully rather than crashing), and (2) when providers ARE
configured, automatic mode falls back from a failing provider to the
next one and reports which provider was actually used."""
import pytest

import ai.router as router_module
from ai.base import AIProviderError
from database import SessionLocal
from schemas import AIIncidentAnalysis


class _FakeProvider:
    def __init__(self, name, model, configured, behavior):
        self.name = name
        self.model = model
        self.configured = configured
        self._behavior = behavior  # "fail" | "succeed"

    async def generate_json(self, schema, prompt, **kwargs):
        if self._behavior == "fail":
            raise AIProviderError(self.name, "invalid_key", "simulated invalid API key")
        return schema.model_validate({
            "summary": f"Simulated analysis from {self.name}.",
            "observed_symptoms": ["HTTP 503 observed"],
            "severity_assessment": "high",
            "hypotheses": [{"description": "Simulated hypothesis", "confidence": 0.5, "supporting_evidence": []}],
            "investigation_priority": "high",
            "recommended_investigation": ["Check logs"],
            "recommended_mitigations": [],
            "confidence": 0.6,
            "unknowns": [],
        })

    async def health_check(self):
        from ai.base import ProviderTestResult
        if self._behavior == "fail":
            return ProviderTestResult(provider=self.name, available=False, latency_ms=5.0, model=self.model, error="simulated failure")
        return ProviderTestResult(provider=self.name, available=True, latency_ms=5.0, model=self.model)


def test_no_ai_provider_configured_returns_clear_error(client):
    resp = client.post("/api/services", json={
        "name": "AI Test Service", "url": "http://127.0.0.1:8123/health", "service_type": "website",
        "expected_status_code": 200, "check_interval_seconds": 60, "timeout_seconds": 5, "enabled": True,
    })
    sid = resp.json()["id"]
    incident = client.post("/api/incidents", json={"service_id": sid, "title": "Test incident", "severity": "high"}).json()

    analyse = client.post(f"/api/incidents/{incident['id']}/analyse")
    assert analyse.status_code == 503
    assert "No AI provider" in analyse.json()["detail"]


@pytest.mark.asyncio
async def test_automatic_fallback_from_openai_to_anthropic(monkeypatch):
    fakes = {
        "openai": _FakeProvider("openai", "gpt-4o-mini", configured=True, behavior="fail"),
        "anthropic": _FakeProvider("anthropic", "claude-3-5-haiku", configured=True, behavior="succeed"),
        "gemini": _FakeProvider("gemini", "gemini-1.5-flash", configured=True, behavior="fail"),
    }
    monkeypatch.setattr(router_module, "_build_providers", lambda: fakes)
    monkeypatch.setattr(router_module.settings, "PRIMARY_AI_PROVIDER", "openai")
    monkeypatch.setattr(router_module.settings, "FALLBACK_AI_PROVIDER", "anthropic")
    monkeypatch.setattr(router_module.settings, "SECONDARY_FALLBACK_AI_PROVIDER", "gemini")

    db = SessionLocal()
    try:
        result: AIIncidentAnalysis = await router_module.analyse_incident(db, {"service": {}, "incident": {}, "timeline": [], "recent_checks": []})
        assert result.provider_used == "anthropic"
        assert result.fallback_used is True
    finally:
        db.close()


@pytest.mark.asyncio
async def test_all_providers_fail_raises_no_provider_available(monkeypatch):
    fakes = {
        "openai": _FakeProvider("openai", "gpt-4o-mini", configured=True, behavior="fail"),
        "anthropic": _FakeProvider("anthropic", "claude-3-5-haiku", configured=False, behavior="fail"),
        "gemini": _FakeProvider("gemini", "gemini-1.5-flash", configured=True, behavior="fail"),
    }
    monkeypatch.setattr(router_module, "_build_providers", lambda: fakes)

    db = SessionLocal()
    try:
        with pytest.raises(router_module.NoAIProviderAvailable):
            await router_module.analyse_incident(db, {"service": {}, "incident": {}, "timeline": [], "recent_checks": []})
    finally:
        db.close()
