"""Stall and blocker detection. Pure rules over one account at one review date."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from .calendar_utils import business_days_between
from .checklist import TaskState, derive_states, downstream, index_tasks
from .models import Account, Role, Status


class IssueKind(str, Enum):
    BLOCKED = "blocked"  # task marked blocked, with a reason
    NO_PROGRESS = "no_progress"  # actionable task with no update for N business days
    OVERDUE = "overdue"  # actionable task past its due date by the grace period, still moving
    DEPENDENCY_BLOCKED = "dependency_blocked"  # waiting task past due because an upstream task has an issue


@dataclass(frozen=True)
class DetectionRules:
    """Thresholds, in business days. Defaults are documented assumptions, not tuned values."""

    no_progress_days: int = 5
    overdue_grace_days: int = 3

    def __post_init__(self) -> None:
        if self.no_progress_days < 1 or self.overdue_grace_days < 1:
            raise ValueError("thresholds must be at least 1 business day")


@dataclass(frozen=True)
class Issue:
    account_id: str
    task_id: str
    kind: IssueKind
    reasons: tuple[str, ...]
    age_bdays: int
    owner_role: Role
    owner_name: str
    actor_role: Role  # the role that has to act next (the blocker's waiting_on role, else the owner)
    root_cause: bool  # False for DEPENDENCY_BLOCKED, which is reported under its root
    upstream_task_id: str | None  # for DEPENDENCY_BLOCKED, the nearest upstream issue task
    impacted_task_ids: tuple[str, ...]  # open tasks downstream of this one (root issues only)
    detail: str


def _bd(n: int) -> str:
    return f"{n} business day{'' if n == 1 else 's'}"


def detect_issues(account: Account, as_of: date, rules: DetectionRules = DetectionRules()) -> list[Issue]:
    """All issues on an account, root causes first by age.

    Rules:
      1. BLOCKED: status is blocked. Age counts from the blocker's start date.
      2. NO_PROGRESS: the task is ready or in progress and last_update is at least no_progress_days old.
      3. OVERDUE: the task is ready or in progress and at least overdue_grace_days past due. When it is
         also stalled, one NO_PROGRESS issue carries both reasons.
      4. DEPENDENCY_BLOCKED: the task is waiting, at least overdue_grace_days past due, and an open
         ancestor has a root issue. It is reported under that root rather than escalated separately.
    A task produces at most one issue.
    """
    by_id = index_tasks(account.tasks)
    states = derive_states(account.tasks)
    roots: dict[str, Issue] = {}

    for t in account.tasks:
        st = states[t.task_id]
        if st is TaskState.DONE:
            continue
        reasons: tuple[str, ...]
        if st is TaskState.BLOCKED:
            since = t.blocker.since if t.blocker else t.last_update
            age = business_days_between(since, as_of)
            actor = t.blocker.waiting_on if t.blocker else t.owner_role
            reason = t.blocker.reason if t.blocker else "marked blocked without a reason"
            kind, reasons, detail = IssueKind.BLOCKED, (f"blocked for {_bd(age)}",), reason
        elif st in (TaskState.READY, TaskState.IN_PROGRESS):
            idle = business_days_between(t.last_update, as_of)
            late = business_days_between(t.due, as_of)
            reasons_l: list[str] = []
            if idle >= rules.no_progress_days:
                reasons_l.append(f"no update for {_bd(idle)}")
            if late >= rules.overdue_grace_days:
                reasons_l.append(f"{_bd(late)} past due")
            if not reasons_l:
                continue
            kind = IssueKind.NO_PROGRESS if idle >= rules.no_progress_days else IssueKind.OVERDUE
            age = idle if kind is IssueKind.NO_PROGRESS else late
            reasons, actor = tuple(reasons_l), t.owner_role  # noqa: F841
            detail = f"{t.title}: " + ", ".join(reasons_l)
        else:
            continue
        impacted = tuple(downstream(account.tasks, t.task_id))
        roots[t.task_id] = Issue(
            account_id=account.account_id,
            task_id=t.task_id,
            kind=kind,
            reasons=tuple(reasons),
            age_bdays=age,
            owner_role=t.owner_role,
            owner_name=t.owner_name,
            actor_role=actor,
            root_cause=True,
            upstream_task_id=None,
            impacted_task_ids=impacted,
            detail=detail,
        )

    issues = list(roots.values())
    for t in account.tasks:
        if states[t.task_id] not in (TaskState.WAITING, TaskState.WAITING_ON_BLOCKED):
            continue
        late = business_days_between(t.due, as_of)
        if late < rules.overdue_grace_days:
            continue
        up = _nearest_root_ancestor(t.task_id, by_id, roots)
        if up is None:
            continue
        issues.append(
            Issue(
                account_id=account.account_id,
                task_id=t.task_id,
                kind=IssueKind.DEPENDENCY_BLOCKED,
                reasons=(f"{_bd(late)} past due, waiting on {by_id[up].title}",),
                age_bdays=roots[up].age_bdays,
                owner_role=t.owner_role,
                owner_name=t.owner_name,
                actor_role=roots[up].actor_role,
                root_cause=False,
                upstream_task_id=up,
                impacted_task_ids=(),
                detail=f"{t.title} is waiting on {by_id[up].title}",
            )
        )
    issues.sort(key=lambda i: (not i.root_cause, -i.age_bdays, i.task_id))
    return issues


def _nearest_root_ancestor(task_id: str, by_id: dict, roots: dict[str, Issue]) -> str | None:
    """Breadth-first search upstream for the closest task that has a root issue."""
    frontier = list(by_id[task_id].depends_on)
    seen: set[str] = set()
    while frontier:
        nxt: list[str] = []
        hits = sorted(d for d in frontier if d in roots)
        if hits:
            return hits[0]
        for d in frontier:
            if d in seen:
                continue
            seen.add(d)
            if by_id[d].status is not Status.DONE:
                nxt.extend(by_id[d].depends_on)
        frontier = nxt
    return None
