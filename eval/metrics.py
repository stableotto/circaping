"""Metric primitives: value comparison, calibration, confusion matrices."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel


def _norm(v: Any) -> Any:
    """Canonical form for exact-match comparison.

    Money is int cents and dates are dates, so they compare exactly. Strings are
    compared case-insensitively with whitespace collapsed. Lists compare as
    multisets (order on the page is not meaningful for perils or deductibles).
    """
    if isinstance(v, BaseModel):
        return _norm(v.model_dump(mode="json"))
    if isinstance(v, str):
        return " ".join(v.split()).casefold()
    if isinstance(v, dict):
        return tuple(sorted((k, _norm(x)) for k, x in v.items()))
    if isinstance(v, (list, tuple)):
        return tuple(sorted((_norm(x) for x in v), key=repr))
    return v


def values_match(predicted: Any, truth: Any) -> bool:
    return _norm(predicted) == _norm(truth)


@dataclass
class ReliabilityBin:
    lo: float
    hi: float
    count: int
    mean_confidence: float
    accuracy: float


def expected_calibration_error(confidences: list[float], correct: list[bool],
                               n_bins: int = 10) -> tuple[float, list[ReliabilityBin]]:
    """ECE with equal-width bins over [0, 1]. Returns (ece, reliability table)."""
    if len(confidences) != len(correct):
        raise ValueError("confidences and correct must be the same length")
    n = len(confidences)
    if n == 0:
        return 0.0, []
    bins: list[list[int]] = [[] for _ in range(n_bins)]
    for i, c in enumerate(confidences):
        if not 0.0 <= c <= 1.0:
            raise ValueError(f"confidence out of range: {c}")
        bins[min(int(c * n_bins), n_bins - 1)].append(i)
    ece = 0.0
    table = []
    for b, idx in enumerate(bins):
        if not idx:
            continue
        conf = sum(confidences[i] for i in idx) / len(idx)
        acc = sum(correct[i] for i in idx) / len(idx)
        ece += len(idx) / n * abs(conf - acc)
        table.append(ReliabilityBin(b / n_bins, (b + 1) / n_bins, len(idx), conf, acc))
    return ece, table


def confusion(pairs: list[tuple[str, str]]) -> dict[str, dict[str, int]]:
    """{truth: {predicted: count}}."""
    out: dict[str, Counter] = {}
    for truth, pred in pairs:
        out.setdefault(truth, Counter())[pred] += 1
    return {t: dict(c) for t, c in sorted(out.items())}
