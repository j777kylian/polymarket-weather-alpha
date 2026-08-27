"""Deterministic stdlib linear-probability incremental models for Phase45.

Fit coefficients on TRAIN comparable rows only. No third-party solvers.
Controlled UNAVAILABLE when samples or numerics are inadequate.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, slots=True)
class LinearFitResult:
    status: str
    reason: str | None
    coefficients: tuple[float, ...] | None
    feature_names: tuple[str, ...]
    train_sample_count: int

    def as_dict(self) -> dict[str, Any]:
        return {
            "coefficients": list(self.coefficients) if self.coefficients is not None else None,
            "feature_names": list(self.feature_names),
            "reason": self.reason,
            "status": self.status,
            "train_sample_count": self.train_sample_count,
        }


def _dot(a: Sequence[float], b: Sequence[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))


def _mat_vec(matrix: list[list[float]], vector: Sequence[float]) -> list[float]:
    return [_dot(row, vector) for row in matrix]


def _solve_linear_system(matrix: list[list[float]], rhs: list[float]) -> list[float] | None:
    """Gaussian elimination with partial pivoting. Returns None if singular."""

    n = len(rhs)
    if n == 0 or any(len(row) != n for row in matrix):
        return None
    aug = [[*list(row), rhs[i]] for i, row in enumerate(matrix)]
    for col in range(n):
        pivot = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot][col]) < 1e-12:
            return None
        if pivot != col:
            aug[col], aug[pivot] = aug[pivot], aug[col]
        scale = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= scale
        for row in range(n):
            if row == col:
                continue
            factor = aug[row][col]
            if factor == 0.0:
                continue
            for j in range(col, n + 1):
                aug[row][j] -= factor * aug[col][j]
    return [aug[i][n] for i in range(n)]


def fit_linear_probability(
    *,
    features: Sequence[Sequence[float]],
    outcomes: Sequence[int],
    feature_names: Sequence[str],
    min_samples: int = 20,
) -> LinearFitResult:
    """Ordinary least squares for a linear probability model (with intercept).

    Design matrix columns are [1, ...features].
    """

    names = ("intercept", *tuple(feature_names))
    n = len(outcomes)
    if n != len(features):
        raise ValueError("features and outcomes length mismatch")
    if n < min_samples:
        return LinearFitResult(
            status="UNAVAILABLE",
            reason="insufficient_train_samples",
            coefficients=None,
            feature_names=names,
            train_sample_count=n,
        )
    k = len(names)
    for row in features:
        if len(row) != k - 1:
            raise ValueError("feature row width mismatch")
    xtx = [[0.0 for _ in range(k)] for _ in range(k)]
    xty = [0.0 for _ in range(k)]
    for x_row, y in zip(features, outcomes, strict=True):
        if y not in (0, 1):
            raise ValueError("outcomes must be binary 0/1")
        x = (1.0, *tuple(float(v) for v in x_row))
        for i in range(k):
            xty[i] += x[i] * float(y)
            for j in range(k):
                xtx[i][j] += x[i] * x[j]
    beta = _solve_linear_system(xtx, xty)
    if beta is None:
        return LinearFitResult(
            status="UNAVAILABLE",
            reason="singular_or_numerically_inadequate_design",
            coefficients=None,
            feature_names=names,
            train_sample_count=n,
        )
    return LinearFitResult(
        status="OK",
        reason=None,
        coefficients=tuple(beta),
        feature_names=names,
        train_sample_count=n,
    )


def predict_linear_probability(
    fit: LinearFitResult,
    features: Sequence[Sequence[float]],
) -> list[float] | None:
    if fit.status != "OK" or fit.coefficients is None:
        return None
    out: list[float] = []
    for x_row in features:
        x = (1.0, *tuple(float(v) for v in x_row))
        if len(x) != len(fit.coefficients):
            raise ValueError("predict feature width mismatch")
        raw = _dot(fit.coefficients, x)
        # Clip to probability bounds for proper scoring; keep deterministic.
        if raw < 0.0:
            out.append(0.0)
        elif raw > 1.0:
            out.append(1.0)
        else:
            out.append(float(raw))
    return out


def score_predictions(
    predicted: Sequence[float],
    outcomes: Sequence[int],
    *,
    brier_fn: Any,
    log_loss_fn: Any,
) -> dict[str, Any]:
    if not predicted:
        return {
            "heldout_brier": None,
            "heldout_log_loss": None,
            "reason": "empty_predictions",
            "sample_count": 0,
            "status": "UNAVAILABLE",
        }
    return {
        "heldout_brier": brier_fn(predicted, outcomes),
        "heldout_log_loss": log_loss_fn(predicted, outcomes),
        "reason": None,
        "sample_count": len(predicted),
        "status": "OK",
    }
