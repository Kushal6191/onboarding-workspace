"""Account-review time: a rank-aware COST MODEL evaluated on the hard portfolios. It is not a measurement.

Nobody has timed a reviewer. Every cost below is an assumption I chose, with a range. The analysis is a
conditional feasibility study: under which assumptions would each queue design beat a manual scan by 25%,
and where does it fail. Break-even points and failure boundaries are the primary result; the nominal figure
is one point inside them.

Four review conditions, applied to the same portfolio of 25 accounts:

  A  Manual scan. Open accounts in id order, read every task row, investigate what looks wrong.
  B  Unranked flagged list. The engine's flags are shown in id order (filter only). Unflagged accounts get a glance
     and, with probability spot_check, a manual re-check.
  C  Ranked flagged list. As B, in queue-rank order.
  D  Ranked list with summaries. As C, and each investigation costs investigate_factor of the manual cost
     because the cause is already summarised.

Per-account costs (seconds):
  manual(account)   = open_s + n_tasks * scan_s
                      + investigate_s * (visible + p_hidden * hidden + benign_share * lookalikes)
  flagged account   = triage_s + n_engine_issues * investigate_s * f      (f = 1 for B and C, investigate_factor for D)
  unflagged account = glance_s + spot_check * manual(account)
  A reviewer pays queue_load_s once in B, C and D.

Detection errors are not assumed away: flags come from the real engine on portfolios with benign look-alikes,
subtle stalls and a missed go-live with fresh tasks. A critical account the engine leaves unflagged is found only
by a spot-check. In the manual scan, an issue not visible in a status and due-date list (a stalled task, a missed
go-live) is noticed with probability p_hidden, and benign look-alikes (a task inside an approved extension,
slight slippage) cost benign_share of an investigation.

Outputs per condition: total review time, expected time to the first critical account found (counting an
account never found as the full review time), and the expected share of critical accounts found within 10 and
20 minutes and overall. The target is "25% faster": total time of D at least 25% below A, with critical accounts
found overall no lower than in A.
"""

from __future__ import annotations

import math

import random
from dataclasses import dataclass, replace
from typing import Sequence

from .hardset import Portfolio
from .review import QueueItem, Tier

TARGET_REDUCTION = 0.25
BUDGETS_S = (600, 1200)


@dataclass(frozen=True)
class Params:
    open_s: float = 20.0  # open an account from the list
    scan_s: float = 4.0  # read one task row
    investigate_s: float = 90.0  # open a flagged task and work out what is wrong
    queue_load_s: float = 10.0  # load and read the top of the queue
    triage_s: float = 30.0  # read a flagged account's row and issue summary
    investigate_factor: float = 0.6  # share of investigate_s still needed with the summary (may exceed 1)
    glance_s: float = 2.0  # read an unflagged row
    spot_check: float = 0.10  # share of unflagged accounts re-checked the manual way (up to 1)
    p_hidden: float = 0.3  # chance a manual reviewer notices an issue that status and due dates do not show
    benign_share: float = 0.5  # share of benign look-alikes a manual reviewer investigates

    def __post_init__(self) -> None:
        for name in ("open_s", "scan_s", "investigate_s", "queue_load_s", "triage_s", "investigate_factor", "glance_s"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} must not be negative")
        for name in ("spot_check", "p_hidden", "benign_share"):
            if not 0.0 <= getattr(self, name) <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1")


# (low, mode, high). The mode is the nominal value. Ranges deliberately reach the cases that hurt the workspace:
# summaries that cost MORE than a manual look (factor 1.5) and reviewers who re-check everything (spot_check 1).
RANGES: dict[str, tuple[float, float, float]] = {
    "open_s": (10, 20, 40),
    "scan_s": (2, 4, 8),
    "investigate_s": (45, 90, 180),
    "queue_load_s": (5, 10, 30),
    "triage_s": (15, 30, 90),
    "investigate_factor": (0.3, 0.6, 1.5),
    "glance_s": (1, 2, 5),
    "spot_check": (0.0, 0.10, 1.0),
    "p_hidden": (0.0, 0.3, 1.0),
    "benign_share": (0.0, 0.5, 1.0),
}


def validate_ranges(ranges: dict[str, tuple[float, float, float]] = RANGES) -> None:
    """Every range must be ordered, contain the nominal value, and be legal for Params."""
    nominal = Params()
    for k, (lo, mode, hi) in ranges.items():
        if not lo <= mode <= hi:
            raise ValueError(f"range for {k} is not ordered")
        if getattr(nominal, k) != mode:
            raise ValueError(f"nominal value of {k} is not the range mode")
        replace(nominal, **{k: lo})
        replace(nominal, **{k: hi})


validate_ranges()


@dataclass(frozen=True)
class AccView:
    """What the model needs to know about one account. Labels come from the hard-set rubric, flags from the engine."""

    account_id: str
    n_tasks: int
    grade: int  # rubric grade 0 to 3
    visible: int  # true issues visible in a status and due-date list
    hidden: int  # true issues not visible there (stalls, missed go-live)
    lookalikes: int  # benign items that look like issues in that list
    critical_visible: bool  # for grade 3: a grade>=2 issue is visible to a manual scan
    flagged: bool
    engine_issues: int
    rank: int


def views_from_portfolio(p: Portfolio, queue: Sequence[QueueItem]) -> list[AccView]:
    rank = {i.review.account.account_id: i.rank for i in queue}
    rev = {i.review.account.account_id: i.review for i in queue}
    out = []
    for a in p.dataset.accounts:
        lab = p.labels[a.account_id]
        vis = hid = look = 0
        crit_vis = False
        for pt in lab.planted:
            if pt.should_flag:
                if pt.kind in ("blocked", "late_active"):
                    vis += 1
                    crit_vis = crit_vis or pt.grade >= 2
                else:
                    hid += 1
            elif pt.kind in ("late_active", "extended"):
                look += 1
        if lab.golive_late_bdays > 0:
            hid += 1
        r = rev[a.account_id]
        flagged = r.tier is not Tier.OK
        out.append(
            AccView(a.account_id, len(a.tasks), lab.grade, vis, hid, look, crit_vis, flagged, max(1, len(r.issues)) if flagged else 0, rank[a.account_id])
        )
    return sorted(out, key=lambda v: v.account_id)


def manual_cost(v: AccView, p: Params) -> float:
    return p.open_s + v.n_tasks * p.scan_s + p.investigate_s * (v.visible + p.p_hidden * v.hidden + p.benign_share * v.lookalikes)


def p_found_manually(v: AccView, p: Params) -> float:
    """Chance a manual look at a critical account notices its critical problem."""
    return 1.0 if v.critical_visible else p.p_hidden


@dataclass(frozen=True)
class Outcome:
    total_s: float
    first_critical_s: float  # expected; an account never found counts as total_s
    found_10min: float  # expected share of critical accounts found within 600 s
    found_20min: float
    found_all: float
    n_critical: int


def _summarise(events: list[tuple[float, float]], total: float, n_crit: int) -> Outcome:
    """events are (time, probability that a critical account is found at that time), in time order."""
    first, none = 0.0, 1.0
    for t, pr in events:
        first += t * pr * none
        none *= 1 - pr
    first += total * none
    if n_crit == 0:
        return Outcome(total, 0.0, 1.0, 1.0, 1.0, 0)
    within = lambda b: math.fsum(pr for t, pr in events if t <= b) / n_crit
    return Outcome(total, first, within(BUDGETS_S[0]), within(BUDGETS_S[1]), math.fsum(pr for _, pr in events) / n_crit, n_crit)


def condition_outcome(views: Sequence[AccView], p: Params, condition: str) -> Outcome:
    """Evaluate one condition ("A", "B", "C", "D") on one portfolio."""
    n_crit = sum(v.grade == 3 for v in views)
    events: list[tuple[float, float]] = []
    t = 0.0
    if condition == "A":
        for v in sorted(views, key=lambda v: v.account_id):
            t += manual_cost(v, p)
            if v.grade == 3:
                events.append((t, p_found_manually(v, p)))
        return _summarise(events, t, n_crit)
    if condition not in ("B", "C", "D"):
        raise ValueError(condition)
    f = p.investigate_factor if condition == "D" else 1.0
    t = p.queue_load_s
    flagged = [v for v in views if v.flagged]
    flagged.sort(key=(lambda v: v.account_id) if condition == "B" else (lambda v: v.rank))
    for v in flagged:
        t += p.triage_s + v.engine_issues * p.investigate_s * f
        if v.grade == 3:
            events.append((t, 1.0))
    for v in sorted((v for v in views if not v.flagged), key=lambda v: v.account_id):
        t += p.glance_s + p.spot_check * manual_cost(v, p)
        if v.grade == 3:
            events.append((t, p.spot_check * p_found_manually(v, p)))
    return _summarise(events, t, n_crit)


def evaluate(portfolios: Sequence[Sequence[AccView]], p: Params) -> dict[str, dict[str, float]]:
    """Mean outcome per condition across portfolios, plus the reduction of each condition against A."""
    out: dict[str, dict[str, float]] = {}
    for c in "ABCD":
        os_ = [condition_outcome(v, p, c) for v in portfolios]
        n = len(os_)
        out[c] = {
            "total_s": math.fsum(o.total_s for o in os_) / n,
            "first_critical_s": math.fsum(o.first_critical_s for o in os_) / n,
            "found_10min": math.fsum(o.found_10min for o in os_) / n,
            "found_20min": math.fsum(o.found_20min for o in os_) / n,
            "found_all": math.fsum(o.found_all for o in os_) / n,
        }
    for c in "BCD":
        out[c]["reduction_vs_A"] = 1 - out[c]["total_s"] / out["A"]["total_s"]
    out["A"]["reduction_vs_A"] = 0.0
    return out


def target_met(res: dict[str, dict[str, float]]) -> bool:
    """25% faster in total time AND critical accounts found overall no lower than the manual scan."""
    return res["D"]["reduction_vs_A"] >= TARGET_REDUCTION and res["D"]["found_all"] >= res["A"]["found_all"]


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


def monte_carlo(portfolios: Sequence[Sequence[AccView]], n: int = 2000, seed: int = 1) -> dict:
    """Joint draws of all ten assumptions, resampling portfolios with replacement each draw.

    Returns the reductions of D against A, whether the full target (speed and no loss of critical accounts) held,
    and the same for C and B. Independent triangular draws make every assumption equally likely to be bad at once
    only by chance; correlated distrust is covered separately by trust_sweep.
    """
    rng = random.Random(seed)
    red: list[float] = []
    met = 0
    for _ in range(n):
        p = draw_params(rng)
        sample = [portfolios[int(rng.random() * len(portfolios))] for _ in portfolios]
        res = evaluate(sample, p)
        red.append(res["D"]["reduction_vs_A"])
        met += target_met(res)
    red.sort()
    return {"reductions": red, "share_target_met": met / n, "n": n}


def trust_params(tau: float, base: Params = Params()) -> Params:
    """Correlated reviewer distrust: tau 0 is the nominal reviewer, tau 1 trusts nothing.

    Spot-checking, the cost of reading a summary and triage time all rise together.
    """
    if not 0.0 <= tau <= 1.0:
        raise ValueError("tau must be between 0 and 1")
    return replace(base, spot_check=base.spot_check + (1.0 - base.spot_check) * tau, investigate_factor=base.investigate_factor + (1.5 - base.investigate_factor) * tau, triage_s=base.triage_s + (90 - base.triage_s) * tau)


def trust_sweep(portfolios: Sequence[Sequence[AccView]], taus: Sequence[float]) -> list[dict]:
    rows = []
    for tau in taus:
        res = evaluate(portfolios, trust_params(tau))
        rows.append({"tau": tau, "reduction_D": res["D"]["reduction_vs_A"], "found_all_D": res["D"]["found_all"], "found_all_A": res["A"]["found_all"], "target_met": target_met(res)})
    return rows


def trust_break_even(portfolios: Sequence[Sequence[AccView]]) -> float | None:
    """The distrust level tau at which the reduction of D against A falls to 25%, by bisection."""
    f = lambda tau: evaluate(portfolios, trust_params(tau))["D"]["reduction_vs_A"] - TARGET_REDUCTION
    lo, hi = 0.0, 1.0
    if f(lo) < 0:
        return 0.0
    if f(hi) > 0:
        return None
    for _ in range(60):
        mid = (lo + hi) / 2
        if f(mid) > 0:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def tornado(portfolios: Sequence[Sequence[AccView]], base: Params = Params()) -> list[dict]:
    """Move one assumption at a time to its low and high value; reduction of D against A."""
    rows: list[dict] = []
    for k, (lo, _mode, hi) in RANGES.items():
        r_lo = evaluate(portfolios, replace(base, **{k: lo}))["D"]["reduction_vs_A"]
        r_hi = evaluate(portfolios, replace(base, **{k: hi}))["D"]["reduction_vs_A"]
        rows.append({"parameter": k, "low": lo, "high": hi, "reduction_at_low": r_lo, "reduction_at_high": r_hi, "swing": abs(r_hi - r_lo)})
    rows.sort(key=lambda r: (-float(r["swing"]), str(r["parameter"])))
    return rows


def break_even(portfolios: Sequence[Sequence[AccView]], parameter: str, base: Params = Params(), target: float = TARGET_REDUCTION) -> float | None:
    """Value of one parameter, within its declared range, at which D's reduction equals the target. None if it never crosses."""
    lo, _m, hi = RANGES[parameter]
    f = lambda x: evaluate(portfolios, replace(base, **{parameter: x}))["D"]["reduction_vs_A"] - target
    a, b = lo, hi
    fa, fb = f(a), f(b)
    if fa == 0:
        return a
    if fa * fb > 0:
        return None
    for _ in range(60):
        m = (a + b) / 2
        fm = f(m)
        if fa * fm <= 0:
            b, fb = m, fm
        else:
            a, fa = m, fm
    return (a + b) / 2


def failure_grid(portfolios: Sequence[Sequence[AccView]], spot_checks: Sequence[float], factors: Sequence[float], base: Params = Params()) -> list[dict]:
    """Reduction of D against A over a grid of spot_check x investigate_factor, other assumptions at base."""
    rows = []
    for f in factors:
        for s in spot_checks:
            res = evaluate(portfolios, replace(base, spot_check=s, investigate_factor=f))
            rows.append({"spot_check": s, "investigate_factor": f, "reduction_D": res["D"]["reduction_vs_A"], "found_all_D": res["D"]["found_all"], "target_met": target_met(res)})
    return rows


def degrade_flags(views: Sequence[AccView], rng: random.Random, miss_rate: float, false_rate: float) -> list[AccView]:
    """Simulate a worse detector: drop each correct flag with miss_rate, add a flag to each unflagged non-critical-looking
    account with false_rate. Ranks of flagged accounts are kept in order."""
    out = []
    for v in views:
        flagged = v.flagged
        if v.flagged and v.grade >= 1 and rng.random() < miss_rate:
            flagged = False
        elif (not v.flagged) and v.grade == 0 and rng.random() < false_rate:
            flagged = True
        out.append(replace(v, flagged=flagged, engine_issues=max(1, v.engine_issues) if flagged else 0, rank=v.rank if flagged else 99))
    return out


def detection_error_table(portfolios: Sequence[Sequence[AccView]], miss_rates: Sequence[float], false_rates: Sequence[float], draws: int = 20, seed: int = 3) -> list[dict]:
    rows = []
    for m in miss_rates:
        for fr in false_rates:
            rng = random.Random(f"{seed}-{m}-{fr}")
            reds, founds, mets = [], [], 0
            for _ in range(draws):
                degraded = [degrade_flags(v, rng, m, fr) for v in portfolios]
                res = evaluate(degraded, Params())
                reds.append(res["D"]["reduction_vs_A"])
                founds.append(res["D"]["found_all"] - res["A"]["found_all"])
                mets += target_met(res)
            rows.append({"miss_rate": m, "false_flag_rate": fr, "reduction_D": math.fsum(reds) / draws, "found_all_D_minus_A": math.fsum(founds) / draws, "share_draws_target_met": mets / draws})
    return rows


def shuffled_rank_views(views: Sequence[AccView], rng: random.Random) -> list[AccView]:
    """The same flags with the queue order scrambled. Used to show that rank affects time-to-critical."""
    flagged = [v for v in views if v.flagged]
    order = list(range(len(flagged)))
    for i in range(len(order) - 1, 0, -1):
        j = int(rng.random() * (i + 1))
        order[i], order[j] = order[j], order[i]
    new_rank = {flagged[k].account_id: order[k] + 1 for k in range(len(flagged))}
    return [replace(v, rank=new_rank.get(v.account_id, v.rank)) for v in views]
