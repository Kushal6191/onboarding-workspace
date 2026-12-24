"""Detection evaluation against independent labels.

Two label sources, neither produced by the detection code:
  1. HAND_CASES: small hand-written accounts. Each task is labelled by me, from the written policy in
     docs/hard_set_rubric.md, as "should be flagged" or "should not". They include threshold edges and benign
     exceptions (customer-requested pause, approved extension, recently unblocked, stale status after completion,
     newly actionable task, weekend boundary).
  2. The hard set (onboardws/hardset.py): planted tasks labelled by the rubric from their scenario parameters.

Reported at task level (a task is flagged when it has a root-cause issue) and at account level (an account is
flagged when its review tier is not ok). The 7 planted issues of the two demonstration datasets stay as
regression fixtures in tests/test_generate.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Sequence

from .detection import DetectionRules, detect_issues
from .models import Account, Blocker, Role, Segment, Stage, Status, Task
from .review import Tier, review_account

AS_OF = date(2026, 11, 2)  # a Monday


def D(n: int) -> date:
    return AS_OF - timedelta(days=n)


def T(key, deps=(), status=Status.TODO, due=None, last=None, blocked_days=None, paused_until=None, extended_due=None, completed=None, role=Role.CSM):
    acct = "ACC-H"
    return Task(
        task_id=f"{acct}/{key}", account_id=acct, key=key, title=key, stage=Stage.KICKOFF, category="kickoff", owner_role=role,
        owner_name="Owner", depends_on=tuple(f"{acct}/{d}" for d in deps), status=status,
        due=due or AS_OF + timedelta(days=30), last_update=last or AS_OF, completed_on=completed,
        blocker=Blocker("waiting", D(blocked_days), Role.CUSTOMER_ADMIN) if blocked_days is not None else None,
        paused_until=paused_until, extended_due=extended_due,
    )


def ACC(tasks, segment=Segment.MID_MARKET) -> Account:
    return Account("ACC-H", "Hand Co", segment, "growth", 100_000, "America/New_York", D(90), AS_OF + timedelta(days=30), {Role.CSM: "C"}, tuple(tasks))


IP, DONE, BL = Status.IN_PROGRESS, Status.DONE, Status.BLOCKED


@dataclass(frozen=True)
class Case:
    name: str
    tasks: tuple[Task, ...]
    flagged: frozenset[str]  # task keys that SHOULD be flagged as root issues
    note: str


def _c(name, tasks, flagged, note=""):
    return Case(name, tuple(tasks), frozenset(flagged), note)


HAND_CASES: tuple[Case, ...] = (
    # Clear positives
    _c("blocked_long", [T("a", status=BL, blocked_days=21)], {"a"}),
    _c("blocked_one_day_old", [T("a", status=BL, blocked_days=1)], {"a"}, "a blocked mark is always worth a look"),
    _c("stalled_in_progress", [T("a", status=IP, last=D(14))], {"a"}),
    _c("ready_not_started_for_weeks", [T("a", last=D(21))], {"a"}),
    _c("overdue_and_stalled", [T("a", status=IP, due=D(21), last=D(21))], {"a"}),
    _c("overdue_but_active", [T("a", status=IP, due=D(7), last=D(1))], {"a"}, "five business days past due"),
    # Threshold edges (Monday review; D(7) is the Monday a week back, 5 business days)
    _c("stalled_exactly_5_bdays", [T("a", status=IP, last=D(7))], {"a"}),
    _c("stalled_4_bdays", [T("a", status=IP, last=D(6))], set()),
    _c("overdue_exactly_3_bdays", [T("a", status=IP, due=D(5), last=D(0))], {"a"}),
    _c("overdue_2_bdays", [T("a", status=IP, due=D(4), last=D(0))], set()),
    # Weekend and date edges
    _c("updated_friday_reviewed_monday", [T("a", status=IP, last=D(3))], set(), "one business day"),
    _c("future_dated_update", [T("a", status=IP, last=AS_OF + timedelta(days=4))], set()),
    # Benign exceptions
    _c("customer_requested_pause", [T("a", status=IP, last=D(20), paused_until=AS_OF + timedelta(days=3))], set()),
    _c("pause_ended_yesterday", [T("a", status=IP, last=D(20), paused_until=D(1))], {"a"}),
    _c("approved_extension", [T("a", status=IP, due=D(14), last=D(0), extended_due=AS_OF + timedelta(days=5))], set()),
    _c("extension_expired", [T("a", status=IP, due=D(30), last=D(0), extended_due=D(14))], {"a"}),
    _c("recently_unblocked", [T("a", status=IP, last=D(1))], set(), "blocker cleared yesterday, task moving"),
    _c("stale_status_after_completion", [T("a", status=IP, last=D(20)), T("b", ["a"], status=DONE, last=D(10), completed=D(10))], set(), "dependent already finished"),
    _c("stale_status_dependent_started", [T("a", status=IP, last=D(20)), T("b", ["a"], status=IP, last=D(1))], set(), "dependent already started"),
    _c("newly_actionable_old_timestamp", [T("a", status=DONE, last=D(1), completed=D(1)), T("b", ["a"], last=D(40), due=D(30))], set(), "became actionable yesterday"),
    _c("actionable_since_long_ago", [T("a", status=DONE, last=D(20), completed=D(20)), T("b", ["a"], last=D(20))], {"b"}),
    _c("done_task_old", [T("a", status=DONE, last=D(90), due=D(90), completed=D(90))], set()),
    _c("waiting_task_no_upstream_issue", [T("a", status=IP, last=D(0)), T("b", ["a"], due=D(30))], set()),
    # Chains and multiple issues
    _c("blocked_root_downstream_waits", [T("a", status=BL, blocked_days=14), T("b", ["a"], due=D(20))], {"a"}, "the waiting task is reported under the root, not as its own root"),
    _c("two_independent_blockers", [T("a", status=BL, blocked_days=10), T("b", status=BL, blocked_days=9)], {"a", "b"}),
    _c("fine_account", [T("a", status=DONE, last=D(5), completed=D(5)), T("b", ["a"], status=IP, last=D(0))], set()),
)


def _confusion(pred: Sequence[bool], truth: Sequence[bool]) -> dict[str, float]:
    tp = sum(p and t for p, t in zip(pred, truth))
    fp = sum(p and not t for p, t in zip(pred, truth))
    fn = sum((not p) and t for p, t in zip(pred, truth))
    tn = len(pred) - tp - fp - fn
    return {
        "n": len(pred), "tp": tp, "fp": fp, "fn": fn, "tn": tn,
        "precision": tp / (tp + fp) if tp + fp else 1.0,
        "recall": tp / (tp + fn) if tp + fn else 1.0,
    }


def evaluate_hand_cases(rules: DetectionRules = DetectionRules()) -> dict:
    """Task-level and account-level precision and recall on HAND_CASES, plus the list of disagreements."""
    t_pred: list[bool] = []
    t_true: list[bool] = []
    a_pred: list[bool] = []
    a_true: list[bool] = []
    misses: list[str] = []
    for c in HAND_CASES:
        acct = ACC(c.tasks)
        got = {i.task_id.split("/")[1] for i in detect_issues(acct, AS_OF, rules) if i.root_cause}
        for t in acct.tasks:
            key = t.task_id.split("/")[1]
            p, y = key in got, key in c.flagged
            t_pred.append(p)
            t_true.append(y)
            if p != y:
                misses.append(f"{c.name}:{key} ({'flagged' if p else 'missed'})")
        r = review_account(acct, AS_OF, rules)
        a_pred.append(r.tier is not Tier.OK)
        a_true.append(bool(c.flagged))
    return {"task": _confusion(t_pred, t_true), "account": _confusion(a_pred, a_true), "disagreements": misses, "cases": len(HAND_CASES)}


def evaluate_portfolios(portfolios: Sequence, rules: DetectionRules = DetectionRules()) -> dict:
    """Account-level and planted-task-level precision and recall over the hard set."""
    from .review import review_account as ra

    a_pred, a_true, t_pred, t_true = [], [], [], []
    by_scenario: dict[str, list[bool]] = {}
    for p in portfolios:
        for a in p.dataset.accounts:
            lab = p.labels[a.account_id]
            r = ra(a, p.dataset.as_of, rules)
            flagged = r.tier is not Tier.OK
            a_pred.append(flagged)
            a_true.append(lab.grade >= 1)
            by_scenario.setdefault(lab.scenario, []).append(flagged)
            roots = {s.issue.task_id for s in r.issues}
            for pt in lab.planted:
                t_pred.append(pt.task_id in roots)
                t_true.append(pt.should_flag)
    return {
        "account": _confusion(a_pred, a_true),
        "planted_task": _confusion(t_pred, t_true),
        "flag_rate_by_scenario": {k: sum(v) / len(v) for k, v in sorted(by_scenario.items())},
    }
