"""
PulseWatch AI - Anomaly Detector
===================================
Deterministic statistical anomaly detection over latency history. No ML
frameworks, no AI, no randomness - just rolling-window statistics that
anyone can verify by hand.

Methods:
  - Z-score: how many standard deviations the latest sample is from the
    rolling mean of the preceding baseline window.
  - Percentage change: how much the latest sample differs from the
    baseline mean, as a percentage.

A service needs at least ANOMALY_MIN_SAMPLES prior checks before
anomaly detection runs, to avoid flagging noise from a small sample.
"""
from __future__ import annotations

import statistics
from dataclasses import dataclass
from typing import Optional

from config import settings


@dataclass
class AnomalyResult:
    is_anomaly: bool
    method: str
    baseline_value: float
    observed_value: float
    deviation_score: float
    description: str


def detect_latency_anomaly(
    baseline_latencies: list[float],
    observed_latency: float,
    min_samples: Optional[int] = None,
    zscore_threshold: Optional[float] = None,
    pct_change_threshold: Optional[float] = None,
) -> Optional[AnomalyResult]:
    """`baseline_latencies` should be the N most recent latencies BEFORE
    the observed sample (i.e. it excludes the value being tested)."""
    min_samples = min_samples if min_samples is not None else settings.ANOMALY_MIN_SAMPLES
    zscore_threshold = zscore_threshold if zscore_threshold is not None else settings.ANOMALY_ZSCORE_THRESHOLD
    pct_change_threshold = pct_change_threshold if pct_change_threshold is not None else settings.ANOMALY_PCT_CHANGE_THRESHOLD

    clean = [v for v in baseline_latencies if v is not None]
    if len(clean) < min_samples:
        return None

    mean = statistics.fmean(clean)
    try:
        stdev = statistics.stdev(clean)
    except statistics.StatisticsError:
        stdev = 0.0

    pct_change = ((observed_latency - mean) / mean * 100) if mean > 0 else 0.0

    if stdev > 0:
        z = (observed_latency - mean) / stdev
        if abs(z) >= zscore_threshold and observed_latency > mean:
            multiplier = (observed_latency / mean) if mean > 0 else float("inf")
            description = (
                f"Latency z-score {z:.2f} (threshold {zscore_threshold}). "
                f"Baseline mean {mean:.0f}ms (stdev {stdev:.0f}ms), observed {observed_latency:.0f}ms "
                f"(~{multiplier:.1f}x baseline)."
            )
            return AnomalyResult(
                is_anomaly=True, method="zscore", baseline_value=round(mean, 2),
                observed_value=round(observed_latency, 2), deviation_score=round(z, 3),
                description=description,
            )

    # Fall back to percentage-change detection when the baseline is too
    # uniform for stdev to be meaningful (e.g. a perfectly flat mock service).
    if abs(pct_change) >= pct_change_threshold and observed_latency > mean:
        multiplier = (observed_latency / mean) if mean > 0 else float("inf")
        description = (
            f"Latency increased {pct_change:.0f}% versus the recent baseline mean of {mean:.0f}ms "
            f"(observed {observed_latency:.0f}ms, ~{multiplier:.1f}x baseline)."
        )
        return AnomalyResult(
            is_anomaly=True, method="pct_change", baseline_value=round(mean, 2),
            observed_value=round(observed_latency, 2), deviation_score=round(pct_change, 2),
            description=description,
        )

    return None
