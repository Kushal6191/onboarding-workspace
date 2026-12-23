"""Account-review time: a documented COST MODEL, not a measurement.

Nobody has timed a reviewer. Every number below is an assumption I chose, with a plausible range,
so the output says what the target needs to be true about the assumptions, not how long a real
review takes. Use docs/usability_test_protocol.md to measure the real thing.

Definitions (seconds of reviewer time per review cycle over all accounts)

Baseline (manual scan): for every account, open it, scan every task row, and investigate every
account that has an issue.
    B = sum over accounts of [ open_s + n_tasks * scan_s + n_issues * investigate_s ]

Workspace (prioritised queue): load the queue once, triage each flagged account from its summary, spend a
fraction of the baseline investigation time on each issue because the cause is already summarised, glance
at each unflagged account, and spot-check a share of unflagged accounts the baseline way (trust).
    W = queue_load_s
        + sum over flagged accounts   [ triage_s + n_issues * investigate_s * investigate_factor ]
        + sum over unflagged accounts [ glance_s + spot_check * (open_s + n_tasks * scan_s) ]

Modelled reduction = 1 - W / B. Target: at least 25%.
Both conditions find the same issues. The model ignores detection errors, so it cannot show that
faster review is also accurate. The accuracy check belongs in the human test.
"""

from __future__ import annotations

import random
from dataclasses import dataclass, replace
from typing import Callable, Sequence

from .review import QueueItem, Tier

TARGET_REDUCTION = 0.25


@dataclass(frozen=True)
class Params:
    open_s: float = 20.0  # open an account from the list
    scan_s: float = 4.0  # read one task row
    investigate_s: float = 90.0  # open a flagged task and work out what is wrong (baseline)
    queue_load_s: float = 10.0  # load and read the top of the queue
    triage_s: float = 30.0  # read a flagged account's queue row and issue summary
    investigate_factor: float = 0.6  # share of investigate_s still needed with the summary in hand
    glance_s: float = 2.0  # read an unflagged row
    spot_check: float = 0.10  # share of unflagged accounts re-checked the baseline way


# (low, mode, high) for the Monte Carlo draw and the one-at-a-time sensitivity.
RANGES: dict[str, tuple[float, float, float]] = {
    "open_s": (10, 20, 40),
    "scan_s": (2, 4, 8),
    "investigate_s": (45, 90, 180),
    "queue_load_s": (5, 10, 30),
    "triage_s": (15, 30, 90),
    "investigate_factor": (0.3, 0.6, 1.0),
    "glance_s": (1, 2, 5),
    "spot_check": (0.0, 0.10, 0.5),
}


@dataclass(frozen=True)
class AccountFeatures:
    account_id: str
    n_tasks: int
    n_issues: int  # root-cause issues
    flagged: bool


def features_from_queue(items: Sequence[QueueItem]) -> list[AccountFeatures]:
    return sorted(
        (
            AccountFeatures(i.review.account.account_id, i.review.n_tasks, len(i.review.issues), i.review.tier is not Tier.OK)
            for i in items
        ),
        key=lambda f: f.account_id,
    )


def baseline_seconds(feats: Sequence[AccountFeatures], p: Params) -> float:
    return sum(p.open_s + f.n_tasks * p.scan_s + f.n_issues * p.investigate_s for f in feats)


def workspace_seconds(feats: Sequence[AccountFeatures], p: Params) -> float:
    total = p.queue_load_s
    for f in feats:
        if f.flagged:
            total += p.triage_s + f.n_issues * p.investigate_s * p.investigate_factor
        else:
            total += p.glance_s + p.spot_check * (p.open_s + f.n_tasks * p.scan_s)
    return total


def reduction(feats: Sequence[AccountFeatures], p: Params) -> float:
    b = baseline_seconds(feats, p)
    return 1.0 - workspace_seconds(feats, p) / b if b > 0 else 0.0


def tri(rng: random.Random, low: float, mode: float, high: float) -> float:
    """Triangular draw using one uniform number (inverse CDF), so it needs only random()."""
    if high == low:
        return low
    u, c = rng.random(), (mode - low) / (high - low)
    if u < c:
        return low + ((high - low) * (mode - low) * u) ** 0.5
    return high - ((high - low) * (high - mode) * (1 - u)) ** 0.5


def draw_params(rng: random.Random) -> Params:
    return Params(**{k: tri(rng, *RANGES[k]) for k in RANGES})


def percentile(sorted_values: Sequence[float], q: float) -> float:
    """Linear-interpolation percentile (q in 0..100) of an already sorted list."""
    if not sorted_values:
        raise ValueError("empty")
    pos = (len(sorted_values) - 1) * q / 100
    lo = int(pos)
    hi = min(lo + 1, len(sorted_values) - 1)
    return sorted_values[lo] + (sorted_values[hi] - sorted_values[lo]) * (pos - lo)


def monte_carlo(feats: Sequence[AccountFeatures], n: int = 5000, seed: int = 1, resample_accounts: bool = True) -> list[float]:
    """Reduction under joint draws of the assumptions, resampling accounts with replacement each draw.

    The spread has two sources: uncertainty about the cost assumptions and the particular mix of 25 accounts.
    """
    rng = random.Random(seed)
    out = []
    for _ in range(n):
        p = draw_params(rng)
        sample = [feats[int(rng.random() * len(feats))] for _ in feats] if resample_accounts else list(feats)
        out.append(reduction(sample, p))
    return out


def tornado(feats: Sequence[AccountFeatures], base: Params = Params()) -> list[dict]:
    """Move one assumption at a time to its low and high value, holding the rest at the nominal value."""
    rows: list[dict] = []
    for k, (lo, _mode, hi) in RANGES.items():
        r_lo = reduction(feats, replace(base, **{k: lo}))
        r_hi = reduction(feats, replace(base, **{k: hi}))
        rows.append({"parameter": k, "low": lo, "high": hi, "reduction_at_low": r_lo, "reduction_at_high": r_hi, "swing": abs(r_hi - r_lo)})
    rows.sort(key=lambda r: (-float(r["swing"]), str(r["parameter"])))
    return rows


def break_even(feats: Sequence[AccountFeatures], parameter: str, lo: float, hi: float, base: Params = Params(), target: float = TARGET_REDUCTION) -> float | None:
    """The value of one parameter at which the reduction equals the target, by bisection. None if no crossing in [lo, hi]."""
    f = lambda x: reduction(feats, replace(base, **{parameter: x})) - target
    a, b = lo, hi
    fa, fb = f(a), f(b)
    if fa == 0:
        return a
    if fa * fb > 0:
        return None
    for _ in range(80):
        m = (a + b) / 2
        fm = f(m)
        if fa * fm <= 0:
            b, fb = m, fm
        else:
            a, fa = m, fm
    return (a + b) / 2


def flagged_share_sweep(feats: Sequence[AccountFeatures], shares: Sequence[float], p: Params = Params()) -> list[dict]:
    """Reduction if a larger share of accounts carried issues than in this dataset.

    Rebuilds the account mix by scaling expected per-account cost: flagged accounts take the mean cost of the dataset's flagged accounts and unflagged accounts the mean cost
    of its unflagged ones. Needs at least one flagged and one unflagged account.
    """
    fl = [f for f in feats if f.flagged]
    ok = [f for f in feats if not f.flagged]
    if not fl or not ok:
        raise ValueError("need both flagged and unflagged accounts")
    n = len(feats)

    def avg(group: Sequence[AccountFeatures], fn: Callable[[Sequence[AccountFeatures], Params], float]) -> float:
        return fn(group, p) / len(group)

    # Per-account averages. The queue load is a fixed cost, so strip it before averaging.
    w_fixed = p.queue_load_s
    b_fl, b_ok = avg(fl, baseline_seconds), avg(ok, baseline_seconds)
    w_fl = (workspace_seconds(fl, p) - w_fixed) / len(fl)
    w_ok = (workspace_seconds(ok, p) - w_fixed) / len(ok)
    rows = []
    for s in shares:
        b = n * (s * b_fl + (1 - s) * b_ok)
        w = w_fixed + n * (s * w_fl + (1 - s) * w_ok)
        rows.append({"flagged_share": s, "modelled_reduction": 1 - w / b})
    return rows


def scenarios(feats: Sequence[AccountFeatures], base: Params = Params()) -> list[dict]:
    """Named stress scenarios, including ones where the workspace does badly."""
    low = {k: v[0] for k, v in RANGES.items()}
    high = {k: v[2] for k, v in RANGES.items()}
    # Baseline-side costs are cheapest and workspace-side costs dearest in the adversarial corner.
    baseline_keys = ("open_s", "scan_s", "investigate_s")
    adversarial = replace(base, **{k: (low[k] if k in baseline_keys else high[k]) for k in RANGES})
    favourable = replace(base, **{k: (high[k] if k in baseline_keys else low[k]) for k in RANGES})
    rows = [
        ("Nominal assumptions", base),
        ("Reviewer re-checks every unflagged account the baseline way (spot_check 1.0)", replace(base, spot_check=1.0)),
        ("Reviewer re-checks half of unflagged accounts (spot_check 0.5)", replace(base, spot_check=0.5)),
        ("Adversarial corner: baseline costs at low, workspace costs at high", adversarial),
        ("Favourable corner: baseline costs at high, workspace costs at low", favourable),
    ]
    return [{"scenario": n, "baseline_s": baseline_seconds(feats, p), "workspace_s": workspace_seconds(feats, p), "reduction": reduction(feats, p)} for n, p in rows]
