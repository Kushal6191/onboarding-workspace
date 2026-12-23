"""Small statistics helpers with no dependencies."""

from __future__ import annotations

import math
import random
from typing import Callable, Sequence


def binom_cdf(k: int, n: int, p: float) -> float:
    """P(X <= k) for X ~ Binomial(n, p)."""
    if k < 0:
        return 0.0
    if k >= n:
        return 1.0
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))


def clopper_pearson(successes: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """Exact two-sided confidence interval for a proportion, by bisection on the binomial tails."""
    if n <= 0 or not 0 <= successes <= n:
        raise ValueError("need 0 <= successes <= n and n > 0")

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


def bootstrap_ci(values: Sequence[float], stat: Callable[[Sequence[float]], float], n: int = 5000, seed: int = 1, alpha: float = 0.05) -> tuple[float, float]:
    """Percentile bootstrap interval for a statistic of one sample."""
    rng = random.Random(seed)
    k = len(values)
    draws = sorted(stat([values[int(rng.random() * k)] for _ in range(k)]) for _ in range(n))
    lo = draws[int((alpha / 2) * (n - 1))]
    hi = draws[int((1 - alpha / 2) * (n - 1))]
    return lo, hi
