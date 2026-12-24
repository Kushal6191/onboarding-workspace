"""Independent hard evaluation set for the review queue.

Forty portfolios of 25 synthetic accounts, each with competing critical accounts, an account with two
simultaneous blockers, subtle stalls, urgent small accounts, a missed go-live with every task fresh, ordinary
slippage, and benign look-alikes (customer-requested pause, approved extension, stale status after completion,
just-unblocked task).

Relevance labels come from the written rubric in docs/hard_set_rubric.md, applied to the planted scenario's own
parameters (business days stuck, whether the task is on the path to first value, business days past go-live).
The rubric never calls the detection, escalation or scoring code. It deliberately ignores segment and ARR, so
a long-blocked small account is as critical as a large one; the engine weights segments, which can cost it
rank, and that is part of what is being tested.

The scenario list, counts, rubric and the seed range 1 to 40 were designed before the 40-portfolio ranking numbers
existed. One labelling fix (grading natural go-live misses on every account) was made after exploratory output; it is
disclosed in section 5 of evaluation/report.md.
"""

from __future__ import annotations

import math

import random
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Callable, Sequence

from .calendar_utils import business_days_between
from .escalation import EscalationPolicy
from .generate import NAME_A, NAME_B, Override, _ri, _shuffle, build_accounts
from .models import Account, Dataset, Role, SeededCase, Segment, Status
from .review import QueueItem, review_queue

HARD_AS_OF = date(2026, 11, 2)
HARD_SEEDS = tuple(range(1, 41))
OFF_PATH_KEYS = frozenset({"exec_checkin"})  # happens after first value, so it does not delay it


@dataclass(frozen=True)
class Scenario:
    name: str
    segment: Segment
    key: str
    kind: str  # Override kind, or "golive"
    days: tuple[int, int]  # inclusive range of calendar days, drawn per portfolio
    waiting_on: Role | None = None
    second: tuple[str, str, tuple[int, int], Role | None] | None = None  # (key, kind, days, waiting_on) for a second planted task


A, S = Role.CUSTOMER_ADMIN, Role.SECURITY_REVIEWER
SCENARIOS: tuple[Scenario, ...] = (
    # Competing critical accounts, including a lower-segment one and a compounding two-blocker account.
    Scenario("crit_ent_security", Segment.ENTERPRISE, "sec_quest", "blocked", (14, 22), A),
    Scenario("crit_mm_data", Segment.MID_MARKET, "data_mapping", "blocked", (15, 22), A),
    Scenario("crit_smb_data", Segment.SMB, "data_mapping", "blocked", (16, 24), A),
    Scenario("crit_two_blockers", Segment.ENTERPRISE, "sec_quest", "blocked", (9, 12), A, ("data_mapping", "blocked", (9, 12), A)),
    Scenario("crit_golive", Segment.MID_MARKET, "first_value", "golive", (14, 21)),
    # Urgent.
    Scenario("urgent_mm_subtle_stall", Segment.MID_MARKET, "kickoff_call", "stalled", (8, 10)),
    Scenario("urgent_ent_stall", Segment.ENTERPRISE, "sso_config", "stalled", (8, 11)),
    Scenario("urgent_mm_blocked", Segment.MID_MARKET, "sec_review", "blocked", (8, 10), S),
    Scenario("urgent_smb_stall", Segment.SMB, "user_training", "stalled", (9, 12)),
    Scenario("urgent_smb_golive", Segment.SMB, "first_value", "golive", (7, 9)),
    # Watch: real but minor.
    Scenario("watch_smb_young_block", Segment.SMB, "data_mapping", "blocked", (2, 4), A),
    Scenario("watch_ent_late", Segment.ENTERPRISE, "sso_config", "late_active", (6, 9)),
    Scenario("watch_mm_exec_late", Segment.MID_MARKET, "exec_checkin", "late_active", (5, 8)),
    Scenario("watch_mm_young_block", Segment.MID_MARKET, "sec_quest", "blocked", (3, 5), A),
    # Benign look-alikes and ordinary slippage: should not be flagged.
    Scenario("benign_pause", Segment.MID_MARKET, "kickoff_call", "paused", (9, 14)),
    Scenario("benign_extension", Segment.ENTERPRISE, "sso_config", "extended", (8, 12)),
    Scenario("benign_stale_status", Segment.MID_MARKET, "kickoff_sched", "stale_done", (8, 12)),
    Scenario("benign_unblocked", Segment.SMB, "data_mapping", "unblocked", (1, 1)),
    Scenario("benign_slippage_a", Segment.SMB, "user_training", "late_active", (2, 4)),
    Scenario("benign_slippage_b", Segment.MID_MARKET, "success_plan", "late_active", (2, 4)),
)


# ---------------- The rubric (docs/hard_set_rubric.md). No engine code is called here. ----------------

def task_grade(kind: str, stuck_bdays: int, on_path: bool) -> int:
    """Grade 0 to 3 for one planted task from how long it has been stuck, in business days."""
    if kind in ("paused", "extended", "stale_done", "unblocked"):
        return 0
    if kind == "blocked":
        if on_path:
            return 3 if stuck_bdays >= 10 else 2 if stuck_bdays >= 5 else 1 if stuck_bdays >= 1 else 0
        return 2 if stuck_bdays >= 10 else 1 if stuck_bdays >= 1 else 0
    if kind == "stalled":
        if on_path:
            return 3 if stuck_bdays >= 10 else 2 if stuck_bdays >= 5 else 0
        return 2 if stuck_bdays >= 10 else 1 if stuck_bdays >= 5 else 0
    if kind == "late_active":
        if on_path:
            return 2 if stuck_bdays >= 10 else 1 if stuck_bdays >= 3 else 0
        return 1 if stuck_bdays >= 3 else 0
    raise ValueError(kind)


def golive_grade(late_bdays: int) -> int:
    return 3 if late_bdays >= 10 else 2 if late_bdays >= 5 else 1 if late_bdays >= 1 else 0


def account_grade(task_grades: Sequence[int], golive: int = 0) -> int:
    """Highest grade on the account; two or more grade-2 issues compound to grade 3."""
    grades = list(task_grades) + ([golive] if golive else [])
    top = max(grades, default=0)
    if top < 3 and sum(g >= 2 for g in grades) >= 2:
        return 3
    return top


@dataclass(frozen=True)
class PlantedTask:
    task_id: str
    kind: str
    stuck_bdays: int
    grade: int

    @property
    def should_flag(self) -> bool:
        return self.grade >= 1


@dataclass(frozen=True)
class AccountLabel:
    account_id: str
    scenario: str
    grade: int
    planted: tuple[PlantedTask, ...]
    golive_late_bdays: int


@dataclass(frozen=True)
class Portfolio:
    seed: int
    dataset: Dataset
    labels: dict[str, AccountLabel]

    @property
    def critical_ids(self) -> list[str]:
        return sorted(a for a, l in self.labels.items() if l.grade == 3)


def generate_portfolio(seed: int, as_of: date = HARD_AS_OF) -> Portfolio:
    """One hard portfolio. Same seed, same portfolio."""
    rng = random.Random(f"hard-{seed}")
    segs = _shuffle(rng, [Segment.SMB] * 9 + [Segment.MID_MARKET] * 9 + [Segment.ENTERPRISE] * 7)
    used: set[int] = set()
    assigned: list[tuple[Scenario, int]] = []
    for sc in SCENARIOS:
        cands = [i for i, s in enumerate(segs) if s is sc.segment and i not in used]
        i = cands[int(rng.random() * len(cands))]
        used.add(i)
        assigned.append((sc, i))
    names = _shuffle(rng, [f"{a} {b}" for a in NAME_A for b in NAME_B])[:25]
    plans: dict[int, dict[str, Override]] = {}
    golive: dict[int, int] = {}
    ages: dict[int, int] = {}
    drawn: dict[int, list[tuple[str, str, int]]] = {}  # index -> [(key, kind, days)]
    for sc, i in assigned:
        d = _ri(rng, *sc.days)
        if sc.kind == "golive":
            golive[i] = d
            plans[i] = {"first_value": Override("unblocked", 0)}
            ages[i] = d + _ri(rng, 12, 22)
            drawn[i] = [("first_value", "golive", d)]
            continue
        ov = {sc.key: Override(sc.kind, d, f"Planted {sc.name}" if sc.kind == "blocked" else "", sc.waiting_on)}
        drawn[i] = [(sc.key, sc.kind, d)]
        if sc.second:
            k2, kind2, rng2, w2 = sc.second
            d2 = _ri(rng, *rng2)
            ov[k2] = Override(kind2, d2, f"Planted {sc.name}", w2)
            drawn[i].append((k2, kind2, d2))
        plans[i] = ov
    accounts = build_accounts(seed, as_of, segs, plans, names, golive, tag="hard-", ages=ages)
    labels: dict[str, AccountLabel] = {}
    scen_by_index = {i: sc for sc, i in assigned}
    for i, items in drawn.items():
        acct = accounts[i]
        planted: list[PlantedTask] = []
        tg: list[int] = []
        late = 0
        for key, kind, d in items:
            stuck = business_days_between(as_of - timedelta(days=d), as_of)
            if kind == "golive":
                late = stuck
                continue
            g = task_grade(kind, stuck, key not in OFF_PATH_KEYS)
            tg.append(g)
            planted.append(PlantedTask(f"{acct.account_id}/{key}", kind, stuck, g))
        labels[acct.account_id] = AccountLabel(acct.account_id, scen_by_index[i].name, account_grade(tg, golive_grade(late) if late else 0), tuple(planted), late)
    # Every account, planted or not, is also graded on go-live from its own dates (a rubric rule, computed here
    # from the account's facts, not by the review code).
    for a in accounts:
        fv = [t for t in a.tasks if t.key == "first_value"]
        natural = 0
        if fv and any(t.status is not Status.DONE for t in fv) and as_of > a.go_live_target:
            natural = business_days_between(a.go_live_target, as_of)
        old = labels.get(a.account_id)
        if old is None:
            labels[a.account_id] = AccountLabel(a.account_id, "clean" if natural == 0 else "natural_golive_miss", golive_grade(natural), (), natural)
        elif natural > old.golive_late_bdays:
            tg = [t.grade for t in old.planted]
            labels[a.account_id] = AccountLabel(old.account_id, old.scenario, account_grade(tg, golive_grade(natural)), old.planted, natural)
    crit = next(i for sc, i in assigned if sc.name == "crit_ent_security")
    seeded = SeededCase(accounts[crit].account_id, f"{accounts[crit].account_id}/sec_quest", "Hard-set portfolio: one of several competing critical accounts", ())
    return Portfolio(seed, Dataset(seed, as_of, tuple(accounts), seeded), labels)


# ---------------- Rankers ----------------

Ranker = Callable[[Portfolio, Sequence[QueueItem]], list[str]]


def rank_engine(p: Portfolio, q: Sequence[QueueItem]) -> list[str]:
    return [i.review.account.account_id for i in q]


def rank_oldest_blocker(p: Portfolio, q: Sequence[QueueItem]) -> list[str]:
    """Oldest blocked task first, using only the blocker start dates. Accounts without a blocker follow by id."""
    def key(a: Account):
        ages = [business_days_between(t.blocker.since, p.dataset.as_of) for t in a.tasks if t.status is Status.BLOCKED and t.blocker]
        return (-max(ages), a.account_id) if ages else (1, a.account_id)

    return [a.account_id for a in sorted(p.dataset.accounts, key=key)]


def rank_earliest_due(p: Portfolio, q: Sequence[QueueItem]) -> list[str]:
    """Earliest unfinished due date first, using only the due dates on open tasks."""
    def key(a: Account):
        dues = [t.due for t in a.tasks if t.status is not Status.DONE]
        return (min(dues) if dues else date.max, a.account_id)

    return [a.account_id for a in sorted(p.dataset.accounts, key=key)]


def rank_escalation_level(p: Portfolio, q: Sequence[QueueItem]) -> list[str]:
    """Highest escalation level first (the engine's detection and ladder, without the priority score)."""
    def key(i: QueueItem):
        lvl = max((s.escalation.level for s in i.review.issues), default=0)
        return (-lvl, i.review.account.account_id)

    return [i.review.account.account_id for i in sorted(q, key=key)]


RANKERS: dict[str, Ranker] = {
    "engine_queue": rank_engine,
    "oldest_blocker_first": rank_oldest_blocker,
    "earliest_due_first": rank_earliest_due,
    "escalation_level_first": rank_escalation_level,
}
RANDOM_DRAWS = 200


def ndcg_at_k(grades_in_order: Sequence[int], all_grades: Sequence[int], k: int = 5) -> float:
    def dcg(gs: Sequence[int]) -> float:
        return math.fsum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(gs[:k]))

    ideal = dcg(sorted(all_grades, reverse=True))
    return dcg(grades_in_order) / ideal if ideal > 0 else 1.0


def metrics_for_order(order: Sequence[str], labels: dict[str, AccountLabel], k_recall: int = 3, k_ndcg: int = 5, k_miss: int = 5) -> dict[str, float]:
    grades = [labels[a].grade for a in order]
    crit_total = sum(g == 3 for g in grades)
    in3 = sum(g == 3 for g in grades[:k_recall])
    in_miss = sum(g == 3 for g in grades[:k_miss])
    return {
        "recall_at_3": in3 / min(k_recall, crit_total) if crit_total else 1.0,
        "ndcg_at_5": ndcg_at_k(grades, grades, k_ndcg),
        "critical_miss_rate": 1 - in_miss / crit_total if crit_total else 0.0,
    }


def evaluate_portfolio(p: Portfolio, policy: EscalationPolicy = EscalationPolicy()) -> dict[str, dict[str, float]]:
    q = review_queue(p.dataset.accounts, p.dataset.as_of, policy=policy)
    out = {name: metrics_for_order(fn(p, q), p.labels) for name, fn in RANKERS.items()}
    rng = random.Random(f"random-{p.seed}")
    ids = [a.account_id for a in p.dataset.accounts]
    acc: dict[str, float] = {}
    for _ in range(RANDOM_DRAWS):
        m = metrics_for_order(_shuffle(rng, ids), p.labels)
        for k, v in m.items():
            acc[k] = acc.get(k, 0.0) + v / RANDOM_DRAWS
    out["random_expected"] = acc
    return out


def unflagged_critical(p: Portfolio, q: Sequence[QueueItem]) -> list[str]:
    """Critical accounts the queue leaves at tier ok (never shown as needing a look)."""
    tier = {i.review.account.account_id: i.review.tier.value for i in q}
    return [a for a in p.critical_ids if tier[a] == "ok"]
