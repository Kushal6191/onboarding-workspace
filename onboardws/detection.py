"""Stall and blocker detection. Pure rules over one account at one review date."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum

from .calendar_utils import business_days_between
from .checklist import TaskState, derive_states, impeded_downstream, index_tasks, ready_since
from .models import Account, Role, Status, Task


class IssueKind(str, Enum):
    BLOCKED = "blocked"  # task marked blocked, with a reason
    NO_PROGRESS = "no_progress"  # actionable task with no update for N business days
    OVERDUE = "overdue"  # actionable task past its due date by the grace period, still moving
    DEPENDENCY_BLOCKED = "dependency_blocked"  # waiting task past due because an upstream task has an issue


KIND_RANK = {IssueKind.BLOCKED: 0, IssueKind.NO_PROGRESS: 1, IssueKind.OVERDUE: 2, IssueKind.DEPENDENCY_BLOCKED: 3}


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
    kind: IssueKind  # primary kind, for display
    reasons: tuple[str, ...]
    age_bdays: int  # age of the primary clock, for display
    owner_role: Role
    owner_name: str
    actor_role: Role  # the role that has to act next (the blocker's waiting_on role, else the owner)
    root_cause: bool  # False for DEPENDENCY_BLOCKED, which is reported under its roots
    upstream_task_id: str | None  # for DEPENDENCY_BLOCKED, the primary upstream root
    impacted_task_ids: tuple[str, ...]  # open tasks held up by this one (root issues only)
    detail: str
    # Every clock that is running, in business days. Escalation uses the worst of them, so an issue
    # cannot de-escalate because its primary kind changed.
    blocked_bdays: int = 0
    idle_bdays: int = 0
    late_bdays: int = 0
    upstream_task_ids: tuple[str, ...] = ()  # all nearest upstream roots, primary first


def _bd(n: int) -> str:
    return f"{n} business day{'' if n == 1 else 's'}"


def _stale_status(task: Task, by_id: dict[str, Task], dependents_of: dict[str, list[Task]]) -> bool:
    """A task still shown as open although work that depends on it has started or finished."""
    return any(c.status in (Status.DONE, Status.IN_PROGRESS) for c in dependents_of.get(task.task_id, []))


def detect_issues(account: Account, as_of: date, rules: DetectionRules = DetectionRules()) -> list[Issue]:
    """All issues on an account, root causes first by severity.

    Rules:
      1. BLOCKED: status is blocked. Age counts from the blocker's start date.
      2. NO_PROGRESS: the task is ready or in progress and has had no update for at least no_progress_days
         since the later of its last update and the day it became actionable (its dependencies completed).
      3. OVERDUE: the task is ready or in progress and at least overdue_grace_days past its (extended) due date,
         counted from the later of that date and the day it became actionable. When it is also stalled, one
         NO_PROGRESS issue carries both reasons.
      4. DEPENDENCY_BLOCKED: the task is waiting, at least overdue_grace_days past due, and an open ancestor has a
         root issue. It is reported under those roots rather than escalated separately.
    Benign exceptions produce no issue: a customer-requested pause that has not ended, and a status that is stale
    because work depending on the task has already started or finished.
    A task produces at most one issue.
    """
    by_id = index_tasks(account.tasks)
    states = derive_states(account.tasks)
    dependents_of: dict[str, list[Task]] = {t.task_id: [] for t in account.tasks}
    for t in account.tasks:
        for d in t.depends_on:
            dependents_of[d].append(t)
    roots: dict[str, Issue] = {}

    for t in account.tasks:
        st = states[t.task_id]
        if st is TaskState.DONE:
            continue
        if t.paused_until is not None and as_of <= t.paused_until:
            continue
        if _stale_status(t, by_id, dependents_of):
            continue
        blocked = idle = late = 0
        reasons: tuple[str, ...]
        if st is TaskState.BLOCKED:
            since = t.blocker.since if t.blocker else t.last_update
            blocked = business_days_between(since, as_of)
            actor = t.blocker.waiting_on if t.blocker else t.owner_role
            reason = t.blocker.reason if t.blocker else "marked blocked without a reason"
            kind, reasons, detail, age = IssueKind.BLOCKED, (f"blocked for {_bd(blocked)}",), reason, blocked
        elif st in (TaskState.READY, TaskState.IN_PROGRESS):
            rs = ready_since(t, by_id)
            idle_from = max(t.last_update, rs) if rs else t.last_update
            late_from = max(t.effective_due, rs) if rs else t.effective_due
            idle = business_days_between(idle_from, as_of)
            late = business_days_between(late_from, as_of)
            rl: list[str] = []
            if idle >= rules.no_progress_days:
                rl.append(f"no update for {_bd(idle)}")
            if late >= rules.overdue_grace_days:
                rl.append(f"{_bd(late)} past due")
            if not rl:
                continue
            stalled = idle >= rules.no_progress_days
            kind = IssueKind.NO_PROGRESS if stalled else IssueKind.OVERDUE
            age = idle if stalled else late
            reasons, actor = tuple(rl), t.owner_role
            detail = f"{t.title}: " + ", ".join(rl)
            if not stalled:
                idle = 0  # below threshold: not a running clock
            if late < rules.overdue_grace_days:
                late = 0
        else:
            continue
        roots[t.task_id] = Issue(
            account_id=account.account_id,
            task_id=t.task_id,
            kind=kind,
            reasons=reasons,
            age_bdays=age,
            owner_role=t.owner_role,
            owner_name=t.owner_name,
            actor_role=actor,
            root_cause=True,
            upstream_task_id=None,
            impacted_task_ids=tuple(impeded_downstream(account.tasks, t.task_id)),
            detail=detail,
            blocked_bdays=blocked,
            idle_bdays=idle,
            late_bdays=late,
        )

    issues = list(roots.values())
    for t in account.tasks:
        if states[t.task_id] not in (TaskState.WAITING, TaskState.WAITING_ON_BLOCKED):
            continue
        late = business_days_between(t.effective_due, as_of)
        if late < rules.overdue_grace_days:
            continue
        ups = _root_ancestors(t.task_id, by_id, roots)
        if not ups:
            continue
        primary = ups[0]
        issues.append(
            Issue(
                account_id=account.account_id,
                task_id=t.task_id,
                kind=IssueKind.DEPENDENCY_BLOCKED,
                reasons=(f"{_bd(late)} past due, waiting on {by_id[primary].title}",),
                age_bdays=roots[primary].age_bdays,
                owner_role=t.owner_role,
                owner_name=t.owner_name,
                actor_role=roots[primary].actor_role,
                root_cause=False,
                upstream_task_id=primary,
                impacted_task_ids=(),
                detail=f"{t.title} is waiting on {by_id[primary].title}",
                upstream_task_ids=tuple(ups),
            )
        )
    issues.sort(key=lambda i: (not i.root_cause, KIND_RANK[i.kind], -i.age_bdays, i.task_id))
    return issues


def _root_ancestors(task_id: str, by_id: dict[str, Task], roots: dict[str, Issue]) -> list[str]:
    """Every nearest upstream task that has a root issue, most severe first.

    The walk goes upstream through open tasks and stops at the first root on each path. Severity order is
    blocked before stalled before overdue, then older first, then task id.
    """
    found: set[str] = set()
    seen: set[str] = set()
    stack = list(by_id[task_id].depends_on)
    while stack:
        d = stack.pop()
        if d in seen:
            continue
        seen.add(d)
        if d in roots:
            found.add(d)
            continue
        if by_id[d].status is not Status.DONE:
            stack.extend(by_id[d].depends_on)
    return sorted(found, key=lambda r: (KIND_RANK[roots[r].kind], -roots[r].age_bdays, r))
