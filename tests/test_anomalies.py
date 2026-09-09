"""PulseWatch AI - Deterministic anomaly detection tests."""
from anomalies.detector import detect_latency_anomaly


def test_no_anomaly_with_insufficient_samples():
    result = detect_latency_anomaly([100, 110, 105], 900, min_samples=10)
    assert result is None


def test_no_anomaly_when_latency_is_normal():
    baseline = [190, 200, 210, 195, 205, 198, 202, 199, 201, 197]
    result = detect_latency_anomaly(baseline, 205, min_samples=10)
    assert result is None


def test_zscore_anomaly_detected_on_spike():
    baseline = [190, 200, 210, 195, 205, 198, 202, 199, 201, 197]
    result = detect_latency_anomaly(baseline, 1800, min_samples=10)
    assert result is not None
    assert result.is_anomaly is True
    assert result.method in ("zscore", "pct_change")
    assert result.observed_value == 1800.0
    # multiplier must be derivable from the deterministic numbers only
    assert result.baseline_value > 0


def test_pct_change_fallback_when_baseline_is_flat():
    # A perfectly uniform baseline has stdev == 0, so the detector must
    # fall back to percentage-change detection rather than erroring.
    baseline = [200.0] * 10
    result = detect_latency_anomaly(baseline, 500, min_samples=10, pct_change_threshold=100.0)
    assert result is not None
    assert result.method == "pct_change"


def test_lower_latency_is_not_flagged_as_anomaly():
    baseline = [500, 510, 505, 495, 500, 505, 498, 502, 501, 499]
    result = detect_latency_anomaly(baseline, 120, min_samples=10)
    assert result is None
