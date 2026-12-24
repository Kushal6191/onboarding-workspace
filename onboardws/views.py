"""What each screen shows, as plain data. The Streamlit app and the walkthrough harness both call these."""

from __future__ import annotations

from typing import Sequence

from .checklist import STATE_RANK, ChecklistItem, current_stage, index_tasks, role_checklist
from .detection import DetectionRules
from .escalation import EscalationPolicy
from .models import ROLE_LABELS, STAGE_LABELS, Account, Dataset, Role, Segment, Status
from .review import QueueItem, QueueWeights, review_queue


# ----- Baseline: the manual workflow. A list of accounts, then one task list per account. -----

def baseline_account_list(accounts: Sequence[Account]) -> list[dict]:
    """Account index: size, age, owners and progress counts, like a CRM list. No issue information: the reviewer has to open each account."""
    rows = []
    for a in accounts:
        stage = current_stage(a)
        rows.append(
            {
                "account_id": a.account_id,
                "name": a.name,
                "segment": a.segment.value,
                "stage": STAGE_LABELS[stage] if stage else "Complete",
                "arr": a.arr,
                "contract_date": a.contract_date.isoformat(),
                "csm": a.team[Role.CSM],
                "account_exec": a.team[Role.ACCOUNT_EXEC],
                "done": sum(t.status is Status.DONE for t in a.tasks),
                "total": len(a.tasks),
            }
        )
    return rows


def baseline_task_list(account: Account) -> list[dict]:
    """One row per task with stored status and due date. Blocker reasons and update dates are not shown."""
    return [
        {
            "task_id": t.task_id,
            "title": t.title,
            "category": t.category,
            "owner": t.owner_name,
            "status": t.status.value,
            "due": t.due.isoformat(),
        }
        for t in account.tasks
    ]


def baseline_task_detail(account: Account, task_id: str) -> dict:
    """The detail pane: adds last update and, for blocked tasks, the reason and start date."""
    t = index_tasks(account.tasks)[task_id]
    d = {
        "task_id": t.task_id,
        "title": t.title,
        "status": t.status.value,
        "owner": t.owner_name,
        "last_update": t.last_update.isoformat(),
        "blocked_since": None,
        "blocker_reason": None,
        "waiting_on": None,
    }
    if t.blocker is not None:
        d.update(blocked_since=t.blocker.since.isoformat(), blocker_reason=t.blocker.reason, waiting_on=t.blocker.waiting_on.value)
    return d


# ----- Workspace: review queue, issue detail and role checklists. -----

def workspace_queue(
    ds: Dataset,
    rules: DetectionRules = DetectionRules(),
    policy: EscalationPolicy = EscalationPolicy(),
    weights: QueueWeights = QueueWeights(),
) -> list[QueueItem]:
    return review_queue(ds.accounts, ds.as_of, rules, policy, weights)


def queue_rows(items: Sequence[QueueItem]) -> list[dict]:
    """Rows as shown in the queue table. The category and age let a reviewer filter without opening an item."""
    rows = []
    for it in items:
        r = it.review
        top = r.issues[0] if r.issues else None
        task = index_tasks(r.account.tasks)[top.issue.task_id] if top else None
        rows.append(
            {
                "rank": it.rank,
                "account_id": r.account.account_id,
                "name": r.account.name,
                "segment": r.account.segment.value,
                "tier": r.tier.value,
                "health": r.health_score,
                "band": r.health_band,
                "top_task_id": top.issue.task_id if top else "",
                "category": task.category if task else "",
                "issue_kind": top.issue.kind.value if top else "",
                "age_bdays": top.issue.age_bdays if top else 0,
                "level": top.escalation.level if top else 0,
                "sla": top.escalation.sla_state.value if top else "within_sla",
                "headline": it.headline,
                "next_action": it.next_action,
            }
        )
    return rows


def workspace_issue_detail(item: QueueItem) -> dict:
    """Everything needed to act on the top issue of one queue item."""
    r = item.review
    if not r.issues:
        return {"account_id": r.account.account_id, "has_issue": False}
    top = r.issues[0]
    by_id = index_tasks(r.account.tasks)
    t = by_id[top.issue.task_id]
    return {
        "account_id": r.account.account_id,
        "has_issue": True,
        "task_id": t.task_id,
        "title": t.title,
        "category": t.category,
        "kind": top.issue.kind.value,
        "reasons": list(top.issue.reasons),
        "age_bdays": top.issue.age_bdays,
        "blocker_reason": t.blocker.reason if t.blocker else None,
        "blocked_since": t.blocker.since.isoformat() if t.blocker else None,
        "owner": t.owner_name,
        "acting_role": top.issue.actor_role.value,
        "escalation_level": top.escalation.level,
        "level_name": top.escalation.level_name,
        "sla_state": top.escalation.sla_state.value,
        "recipients": [ROLE_LABELS[x] for x in top.escalation.recipients],
        "next_level_in_bdays": top.escalation.next_level_in_bdays,
        "impacted": [by_id[i].title for i in top.issue.impacted_task_ids],
        "recommended_action": item.next_action,
    }


def workspace_role_checklist(ds: Dataset, role: Role, account_ids: Sequence[str] | None = None) -> list[ChecklistItem]:
    """A role's open checklist items across accounts (or a subset), actionable items first."""
    items: list[ChecklistItem] = []
    for a in ds.accounts:
        if account_ids is not None and a.account_id not in account_ids:
            continue
        items.extend(role_checklist(a, role, ds.as_of))
    items.sort(key=lambda i: (STATE_RANK[i.state], i.due, i.task_id))
    return items


def escalation_rows(items: Sequence[QueueItem]) -> list[dict]:
    """Root issues at escalation level 1 or higher, in queue order, for the escalation screen."""
    rows = []
    for it in items:
        for s in it.review.issues:
            if s.escalation.level < 1:
                continue
            t = index_tasks(it.review.account.tasks)[s.issue.task_id]
            rows.append(
                {
                    "account_id": it.review.account.account_id,
                    "task_id": t.task_id,
                    "task": t.title,
                    "kind": s.issue.kind.value,
                    "age_bdays": s.issue.age_bdays,
                    "level": s.escalation.level,
                    "level_name": s.escalation.level_name,
                    "sla": s.escalation.sla_state.value,
                    "acting_role": s.issue.actor_role.value,
                }
            )
    return rows


def ladder_rows(segment: Segment, policy: EscalationPolicy = EscalationPolicy()) -> list[dict]:
    """The escalation ladder for a segment: business days at which each level starts and who is told."""
    from .escalation import LEVEL_NAMES

    th = policy.thresholds[segment]
    return [{"level": i + 1, "name": LEVEL_NAMES[i + 1], "starts_at_business_days": th[i]} for i in range(4)]
