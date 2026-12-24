"""Small statistics helpers with no dependencies."""

from __future__ import annotations

import math
import random
from typing import Callable, Sequence


def _log_pmf(i: int, n: int, p: float) -> float:
    """log P(X = i) for X ~ Binomial(n, p), 0 < p < 1, computed in log space so large n cannot overflow."""
    return math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log1p(-p)


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p). Stable for large n."""
    if n < 0 or not 0.0 <= p <= 1.0:
        raise ValueError("need n >= 0 and 0 <= p <= 1")
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    if p == 0.0:
        return 1.0
    if p == 1.0:
        return 0.0
    # Sum the smaller tail for accuracy, using log-sum-exp.
    mean = n * p
    if k <= mean:
        terms = [_log_pmf(i, n, p) for i in range(k + 1)]
        m = max(terms)
        return min(1.0, math.exp(m) * math.fsum(math.exp(t - m) for t in terms))
    terms = [_log_pmf(i, n, p) for i in range(k + 1, n + 1)]
    m = max(terms)
    return max(0.0, 1.0 - math.exp(m) * math.fsum(math.exp(t - m) for t in terms))


def clopper_pearson(successes: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact two-sided confidence interval for a proportion, by bisection on the binomial tails."""
    if n <= 0 or not 0 <= successes <= n:
        raise ValueError("need 0 <= successes <= n and n > 0")
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be between 0 and 1")
    lower: float
    # Lower bound: the p at which P(X >= successes) = alpha/2. That tail rises with p.
    if successes == 0:
        lower = 0.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            if 1 - binom_cdf(successes - 1, n, mid) < alpha / 2:
                lo = mid
            else:
                hi = mid
        lower = (lo + hi) / 2
    # Upper bound: the p at which P(X <= successes) = alpha/2. That tail falls with p.
    if successes == n:
        upper = 1.0
    else:
        lo, hi = 0.0, 1.0
        for _ in range(100):
            mid = (lo + hi) / 2
            if binom_cdf(successes, n, mid) > alpha / 2:
                lo = mid
            else:
                hi = mid
        upper = (lo + hi) / 2
    return lower, upper


def median(values: Sequence[float]) -> float:
    if not values:
        raise ValueError("empty")
    v = sorted(values)
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def mean(values: Sequence[float]) -> float:
    if not values:
        raise ValueError("empty")
    return math.fsum(values) / len(values)


def bootstrap_ci(values: Sequence[float], stat: Callable[[Sequence[float]], float], n: int = 5000, seed: int = 1, alpha: float = 0.05) -> tuple[float, float]:
    """Percentile bootstrap interval for a statistic of one sample.

    Needs at least 2 values, n of at least 100 draws and 0 < alpha < 1. With very few values the interval
    only spans the observed range, so do not use it for samples of about five.
    """
    if len(values) < 2:
        raise ValueError("bootstrap needs at least 2 values")
    if n < 100:
        raise ValueError("use at least 100 bootstrap draws")
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must be between 0 and 1")
    rng = random.Random(seed)
    k = len(values)
    draws = sorted(stat([values[int(rng.random() * k)] for _ in range(k)]) for _ in range(n))
    lo = draws[int((alpha / 2) * (n - 1))]
    hi = draws[int((1 - alpha / 2) * (n - 1))]
    return lo, hi


def paired_bootstrap_diff(a: Sequence[float], b: Sequence[float], n: int = 5000, seed: int = 1, alpha: float = 0.05) -> tuple[float, float, float]:
    """Mean of (a - b) over paired items with a percentile bootstrap interval: (mean, low, high)."""
    if len(a) != len(b):
        raise ValueError("paired samples must have the same length")
    diffs = [x - y for x, y in zip(a, b)]
    lo, hi = bootstrap_ci(diffs, mean, n=n, seed=seed, alpha=alpha)
    return mean(diffs), lo, hi
