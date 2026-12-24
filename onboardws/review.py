"""Account health and the prioritised review queue."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime
from enum import Enum
from typing import Sequence

from .calendar_utils import business_days_between, local_date
from .detection import DetectionRules, Issue, IssueKind, detect_issues
from .escalation import Escalation, EscalationPolicy, escalate
from .models import ROLE_LABELS, Account, Role, Segment, Status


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
    issues: tuple[ScoredIssue, ...]  # root-cause issues, most severe first (escalation level, then score)
    secondary: tuple[Issue, ...]  # dependency-blocked tasks reported under a root
    health_score: int
    health_band: str
    tier: Tier
    priority: float
    go_live_missed: bool
    go_live_late_bdays: int
    n_tasks: int
    n_done: int
    impacted_task_ids: tuple[str, ...]  # tasks held up by any issue, each counted once


@dataclass(frozen=True)
class QueueItem:
    rank: int
    review: AccountReview
    headline: str
    next_action: str


HEALTH_PENALTY = {IssueKind.BLOCKED: 14, IssueKind.NO_PROGRESS: 10, IssueKind.OVERDUE: 5}
GO_LIVE_ACT_BDAYS = 5  # a missed go-live this many business days late is an SLA-level problem
GO_LIVE_RED_BDAYS = 10


def issue_score(issue: Issue, esc: Escalation, weights: QueueWeights) -> float:
    impact = 1.0 + weights.impact_per_task * min(len(issue.impacted_task_ids), weights.impact_cap)
    return weights.kind_weight(issue.kind) * (1 + esc.level) * impact


def go_live_late_bdays(account: Account, as_of: date) -> int | None:
    """Business days past the go-live target while first value is not done. None when there is no miss.

    Independent of task issues: an account can miss go-live with every task recently updated.
    """
    first_value = [t for t in account.tasks if t.key == "first_value"]
    if not first_value or all(t.status is Status.DONE for t in first_value):
        return None
    if as_of <= account.go_live_target:
        return None
    return business_days_between(account.go_live_target, as_of)


def go_live_missed(account: Account, as_of: date) -> bool:
    return go_live_late_bdays(account, as_of) is not None


def band_from_score(score: int) -> str:
    return "green" if score >= 80 else "amber" if score >= 50 else "red"


health_band = band_from_score  # kept for callers of the earlier name


def band_with_severity(score: int, max_level: int, late_bdays: int | None) -> str:
    """Health band: the score band, raised by severity so the band never contradicts the tier.

    Level 4 (executive sponsor) is always red. A missed go-live 10 or more business days late is red.
    Level 2 or 3, or any missed go-live, is at least amber. Otherwise the score decides.
    """
    base = band_from_score(score)
    if max_level >= 4 or (late_bdays is not None and late_bdays >= GO_LIVE_RED_BDAYS):
        return "red"
    if (max_level >= 2 or late_bdays is not None) and base == "green":
        return "amber"
    return base


def review_account(
    account: Account,
    as_of: date,
    rules: DetectionRules = DetectionRules(),
    policy: EscalationPolicy = EscalationPolicy(),
    weights: QueueWeights = QueueWeights(),
) -> AccountReview:
    all_issues = detect_issues(account, as_of, rules)
    scored: list[ScoredIssue] = []
    for i in (x for x in all_issues if x.root_cause):
        esc = escalate(i, account, policy)
        scored.append(ScoredIssue(i, esc, issue_score(i, esc, weights)))
    # Most severe first: the escalation level decides what to act on, the score breaks ties.
    scored.sort(key=lambda s: (-s.escalation.level, -s.score, s.issue.task_id))
    late = go_live_late_bdays(account, as_of)
    missed = late is not None
    max_level = max((s.escalation.level for s in scored), default=0)
    penalty = sum(HEALTH_PENALTY[s.issue.kind] + 4 * s.escalation.level + 2 * min(len(s.issue.impacted_task_ids), 5) for s in scored)
    if late is not None:
        penalty += 10 + min(late, 10)
    health = max(0, 100 - penalty)
    if max_level >= 2 or (late is not None and late >= GO_LIVE_ACT_BDAYS):
        tier = Tier.ACT
    elif scored or missed:
        tier = Tier.WATCH
    else:
        tier = Tier.OK
    priority = weights.segment_weight(account.segment) * math.fsum(s.score for s in scored)
    if late is not None:
        priority += weights.segment_weight(account.segment) * weights.go_live_missed_bonus * (1 + min(late, 10) / 10)
    order = {t.task_id: n for n, t in enumerate(account.tasks)}
    impacted = sorted({t for s in scored for t in s.issue.impacted_task_ids}, key=order.__getitem__)
    return AccountReview(
        account=account,
        issues=tuple(scored),
        secondary=tuple(i for i in all_issues if not i.root_cause),
        health_score=health,
        health_band=band_with_severity(health, max_level, late),
        tier=tier,
        priority=round(priority, 6),
        go_live_missed=missed,
        go_live_late_bdays=late or 0,
        n_tasks=len(account.tasks),
        n_done=sum(t.status is Status.DONE for t in account.tasks),
        impacted_task_ids=tuple(impacted),
    )


def headline(r: AccountReview) -> str:
    late = f"go-live target missed by {_bd(r.go_live_late_bdays)}" if r.go_live_missed else ""
    if not r.issues:
        return late[0].upper() + late[1:] + "; first-value milestone not complete" if late else "No issues"
    top = r.issues[0]
    t = next(t for t in r.account.tasks if t.task_id == top.issue.task_id)
    n = len(top.issue.impacted_task_ids)
    base = f"{t.title}: {top.issue.reasons[0]}"
    if t.blocker is not None and top.issue.kind is IssueKind.BLOCKED:
        base += f", waiting on {ROLE_LABELS[t.blocker.waiting_on].lower()}"
    if n:
        base += f"; {n} downstream task{'s' if n != 1 else ''} held up"
    if len(r.issues) > 1:
        base += f"; {len(r.issues) - 1} more issue{'s' if len(r.issues) > 2 else ''}"
    if late:
        base += f"; {late}"
    return base


def next_action(r: AccountReview) -> str:
    """The recommended action. A tier of ACT never reads as no action."""
    if r.issues:
        e = r.issues[0].escalation
        if e.level == 0:
            if r.tier is not Tier.OK and r.go_live_missed:
                return "Account team: confirm the go-live plan (notify Customer success manager)"
            return "Watch; no action yet"
        names = ", ".join(ROLE_LABELS[x] for x in e.recipients)
        return f"{e.level_name}: notify {names}"
    if r.go_live_missed:
        roles = [Role.CSM] + ([] if r.account.segment is Segment.SMB else [Role.ACCOUNT_EXEC])
        if r.go_live_late_bdays >= GO_LIVE_RED_BDAYS:
            roles.append(Role.ONBOARDING_MANAGER)
        return "Account team: confirm the go-live plan (notify " + ", ".join(ROLE_LABELS[x] for x in roles) + ")"
    return "None"


def _bd(n: int) -> str:
    return f"{n} business day{'' if n == 1 else 's'}"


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
