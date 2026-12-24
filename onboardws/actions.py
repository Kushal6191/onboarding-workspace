"""Actions a person can take on a blocked or stalled task, as pure state transitions."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from enum import Enum

from .detection import Issue
from .escalation import Escalation
from .models import Account, Role, Status


class ActionKind(str, Enum):
    NUDGE_OWNER = "nudge_owner"  # send a reminder to the role that has to act
    ESCALATE = "escalate"  # raise to the next escalation level
    PROVIDE_INPUT = "provide_input"  # the acting role supplies what the blocker waits for


ALLOWED_ACTIONS: dict[Role, frozenset[ActionKind]] = {
    Role.CSM: frozenset({ActionKind.NUDGE_OWNER, ActionKind.ESCALATE}),
    Role.IMPLEMENTATION: frozenset({ActionKind.NUDGE_OWNER, ActionKind.ESCALATE}),
    Role.ACCOUNT_EXEC: frozenset({ActionKind.NUDGE_OWNER, ActionKind.ESCALATE}),
    Role.SECURITY_REVIEWER: frozenset({ActionKind.NUDGE_OWNER, ActionKind.ESCALATE}),
    Role.ONBOARDING_MANAGER: frozenset({ActionKind.NUDGE_OWNER, ActionKind.ESCALATE}),
    Role.EXEC_SPONSOR: frozenset({ActionKind.NUDGE_OWNER, ActionKind.ESCALATE}),
    # The customer admin can both be nudged and supply the missing input.
    Role.CUSTOMER_ADMIN: frozenset({ActionKind.NUDGE_OWNER, ActionKind.ESCALATE, ActionKind.PROVIDE_INPUT}),
}


@dataclass(frozen=True)
class ActionRecord:
    account_id: str
    task_id: str
    kind: ActionKind
    actor_role: Role
    on: date
    notified: tuple[Role, ...]


class ActionError(ValueError):
    pass


def apply_action(
    account: Account,
    issue: Issue,
    escalation: Escalation,
    kind: ActionKind,
    actor_role: Role,
    on: date,
    authorized_accounts: frozenset[str] | None = None,
) -> tuple[Account, ActionRecord]:
    """Apply one action and return the new account (the input is not modified) and a log record.

    NUDGE_OWNER and ESCALATE leave task state unchanged and record who was notified. PROVIDE_INPUT is
    allowed only for the role the blocker is waiting on, and only on a blocked task: it clears the
    blocker and marks the task in progress with today's update date.
    """
    if authorized_accounts is not None and account.account_id not in authorized_accounts:
        raise ActionError(f"{actor_role.value} is not authorised for {account.account_id}")
    if kind not in ALLOWED_ACTIONS[actor_role]:
        raise ActionError(f"{actor_role.value} cannot {kind.value}")
    if issue.account_id != account.account_id:
        raise ActionError("issue belongs to another account")
    if kind is ActionKind.PROVIDE_INPUT:
        if actor_role is not issue.actor_role:
            raise ActionError("only the role the blocker waits on can provide the input")
        task = next(t for t in account.tasks if t.task_id == issue.task_id)
        if task.status is not Status.BLOCKED:
            raise ActionError("task is not blocked")
        new_tasks = tuple(
            replace(t, status=Status.IN_PROGRESS, blocker=None, last_update=on, started_on=t.started_on or on)
            if t.task_id == task.task_id
            else t
            for t in account.tasks
        )
        notified: tuple[Role, ...] = (Role.CSM,)
        return replace(account, tasks=new_tasks), ActionRecord(account.account_id, task.task_id, kind, actor_role, on, notified)
    if kind is ActionKind.NUDGE_OWNER:
        notified = (issue.actor_role,)
    else:  # ESCALATE: the current level's recipients, or the first level if none yet
        notified = escalation.recipients or (issue.actor_role,)
    return account, ActionRecord(account.account_id, issue.task_id, kind, actor_role, on, notified)


def blocker_addressed(account: Account, issue: Issue, records: list[ActionRecord]) -> bool:
    """True when the root task is no longer blocked or a nudge/escalation reached the acting role."""
    task = next(t for t in account.tasks if t.task_id == issue.task_id)
    if task.status is not Status.BLOCKED:
        return True
    return any(
        r.task_id == issue.task_id
        and r.kind in (ActionKind.NUDGE_OWNER, ActionKind.ESCALATE)
        and issue.actor_role in r.notified
        for r in records
    )
