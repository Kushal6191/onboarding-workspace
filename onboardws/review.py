"""Account health and the prioritised review queue."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Sequence

from .calendar_utils import local_date
from .detection import DetectionRules, Issue, IssueKind, detect_issues
from .escalation import Escalation, EscalationPolicy, escalate
from .models import ROLE_LABELS, Account, Segment, Status


class Tier(str, Enum):
    ACT = "act"  # an issue has reached SLA breach (level 2 or higher)
    WATCH = "watch"  # an issue exists but has not breached SLA
    OK = "ok"


@dataclass(frozen=True)
class QueueWeights:
    """Priority weights. Documented assumptions; the sensitivity tests perturb them."""

    kind: tuple[tuple[IssueKind, float], ...] = (
        (IssueKind.BLOCKED, 3.0),
        (IssueKind.NO_PROGRESS, 2.0),
        (IssueKind.OVERDUE, 1.0),
    )
    impact_per_task: float = 0.25
    impact_cap: int = 8
    segment: tuple[tuple[Segment, float], ...] = (
        (Segment.ENTERPRISE, 1.5),
        (Segment.MID_MARKET, 1.2),
        (Segment.SMB, 1.0),
    )
    go_live_missed_bonus: float = 5.0

    def kind_weight(self, k: IssueKind) -> float:
        return dict(self.kind).get(k, 0.0)

    def segment_weight(self, s: Segment) -> float:
        return dict(self.segment)[s]


@dataclass(frozen=True)
class ScoredIssue:
    issue: Issue
    escalation: Escalation
    score: float


@dataclass(frozen=True)
class AccountReview:
    account: Account
    issues: tuple[ScoredIssue, ...]  # root-cause issues, highest score first
    secondary: tuple[Issue, ...]  # dependency-blocked tasks reported under a root
    health_score: int
    health_band: str
    tier: Tier
    priority: float
    go_live_missed: bool
    n_tasks: int
    n_done: int


@dataclass(frozen=True)
class QueueItem:
    rank: int
    review: AccountReview
    headline: str
    next_action: str


HEALTH_PENALTY = {IssueKind.BLOCKED: 14, IssueKind.NO_PROGRESS: 10, IssueKind.OVERDUE: 5}


def issue_score(issue: Issue, esc: Escalation, weights: QueueWeights) -> float:
    impact = 1.0 + weights.impact_per_task * min(len(issue.impacted_task_ids), weights.impact_cap)
    return weights.kind_weight(issue.kind) * (1 + esc.level) * impact


def go_live_missed(account: Account, as_of: date) -> bool:
    first_value = [t for t in account.tasks if t.key == "first_value"]
    if not first_value:
        return False  # no first-value task to miss
    done = all(t.status is Status.DONE for t in first_value)
    return as_of > account.go_live_target and not done


def health_band(score: int) -> str:
    return "green" if score >= 80 else "amber" if score >= 50 else "red"


def review_account(
    account: Account,
    as_of: date,
    rules: DetectionRules = DetectionRules(),
    policy: EscalationPolicy = EscalationPolicy(),
    weights: QueueWeights = QueueWeights(),
) -> AccountReview:
    all_issues = detect_issues(account, as_of, rules)
    roots = [i for i in all_issues if i.root_cause]
    scored = []
    for i in roots:
        esc = escalate(i, account, policy)
        scored.append(ScoredIssue(i, esc, issue_score(i, esc, weights)))
    scored.sort(key=lambda s: (-s.score, s.issue.task_id))
    missed = go_live_missed(account, as_of)
    penalty = sum(HEALTH_PENALTY[s.issue.kind] + 4 * s.escalation.level + 2 * min(len(s.issue.impacted_task_ids), 5) for s in scored) + (10 if missed else 0)
    health = max(0, 100 - penalty)
    if not scored:
        tier = Tier.OK
    elif any(s.escalation.level >= 2 for s in scored):
        tier = Tier.ACT
    else:
        tier = Tier.WATCH
    priority = weights.segment_weight(account.segment) * sum(s.score for s in scored)
    if missed and scored:
        priority += weights.go_live_missed_bonus
    n_done = sum(t.status is Status.DONE for t in account.tasks)
    return AccountReview(
        account=account,
        issues=tuple(scored),
        secondary=tuple(i for i in all_issues if not i.root_cause),
        health_score=health,
        health_band=health_band(health),
        tier=tier,
        priority=round(priority, 6),
        go_live_missed=missed,
        n_tasks=len(account.tasks),
        n_done=n_done,
    )


def headline(r: AccountReview) -> str:
    if not r.issues:
        return "No issues"
    top = r.issues[0]
    t = next(t for t in r.account.tasks if t.task_id == top.issue.task_id)
    n = len(top.issue.impacted_task_ids)
    base = f"{t.title}: {top.issue.reasons[0]}"
    if t.blocker is not None and top.issue.kind is IssueKind.BLOCKED:
        base += f", waiting on {ROLE_LABELS[t.blocker.waiting_on].lower()}"
    if n:
        base += f"; {n} downstream task{'s' if n != 1 else ''} held up"
    return base


def next_action(r: AccountReview) -> str:
    if not r.issues:
        return "None"
    e = r.issues[0].escalation
    if e.level == 0:
        return "Watch; no action yet"
    names = ", ".join(ROLE_LABELS[x] for x in e.recipients)
    return f"{e.level_name}: notify {names}"


def _review_date(account: Account, as_of: date | datetime) -> date:
    if isinstance(as_of, datetime):
        return local_date(as_of, account.timezone)
    return as_of


def review_queue(
    accounts: Sequence[Account],
    as_of: date | datetime,
    rules: DetectionRules = DetectionRules(),
    policy: EscalationPolicy = EscalationPolicy(),
    weights: QueueWeights = QueueWeights(),
) -> list[QueueItem]:
    """All accounts, highest priority first. Ties break on account id so the order is stable.

    Accounts with no issues stay in the list (priority 0, tier ok) so a reviewer can see that
    they were covered, not skipped.

    as_of may be a date, used for every account, or a timezone-aware datetime. A datetime is turned into
    each account's own local date, so one run at 23:30 UTC can review a Kolkata account as Tuesday and a
    New York account as Monday.
    """
    reviews = [review_account(a, _review_date(a, as_of), rules, policy, weights) for a in accounts]
    reviews.sort(key=lambda r: (-r.priority, r.account.account_id))
    return [QueueItem(i, r, headline(r), next_action(r)) for i, r in enumerate(reviews, start=1)]
