"""SIMULATED walkthroughs: scripted personas drive the real views and engine to find and address the seeded blocker.

THIS IS NOT USER-TEST EVIDENCE. No human took part. The personas follow fixed scripts that I wrote, so
the output shows whether the views contain what a person would need and how many navigation steps
the scripted paths take. It cannot show whether real people would find the screens usable.

Pre-registered before the first run (not tuned afterwards):
  * Task given to every persona: find the account that has been blocked longest on a security or SSO
    item, name its root-cause task, and take one action available to the persona's role.
  * Step budget: 40 steps. A persona that has not finished by then gives up and counts as a failure.
  * A step is one screen opened or one action taken. Reading what is already on screen is free.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .actions import ActionKind, apply_action, blocker_addressed
from .models import Account, Dataset, Role
from .review import QueueItem
from .views import (
    baseline_account_list,
    baseline_task_detail,
    baseline_task_list,
    queue_rows,
    workspace_issue_detail,
    workspace_queue,
    workspace_role_checklist,
)

STEP_BUDGET = 40
GOAL_CATEGORIES = frozenset({"security", "sso"})
SIMULATION_LABEL = "SIMULATED: scripted personas, not human participants"


@dataclass(frozen=True)
class Persona:
    persona_id: str
    role: Role
    scan_order: str  # baseline account order: by_id, own_first, integration_first, arr_desc, oldest_first
    satisfice: bool  # baseline: stop at the first security or SSO blocker found
    queue_depth: int  # workspace: how many queue rows are read before deciding
    opens_checklist_first: bool
    scope: str  # "all" or "own_account"
    action: ActionKind
    person: str = ""


@dataclass
class Session:
    """Counts steps and logs each screen opened. The persona only ever sees what the views return."""

    budget: int = STEP_BUDGET
    steps: list[tuple[str, str]] = field(default_factory=list)

    def step(self, screen: str, target: str = "") -> None:
        if len(self.steps) >= self.budget:
            raise BudgetExceeded
        self.steps.append((screen, target))


class BudgetExceeded(Exception):
    pass


@dataclass(frozen=True)
class WalkResult:
    persona_id: str
    role: str
    condition: str  # "baseline" or "workspace"
    steps: int
    found_account: str
    found_task: str
    root_cause_correct: bool
    action_taken: str
    addressed: bool
    success: bool
    gave_up: bool
    note: str


def default_personas(ds: Dataset) -> tuple[Persona, ...]:
    """Six personas, one per role. Internal personas are staff who are not on the seeded account's team."""
    seeded = next(a for a in ds.accounts if a.account_id == ds.seeded.account_id)

    def outsider(role: Role, pool: tuple[str, ...]) -> str:
        return next(p for p in pool if p != seeded.team[role])

    from .generate import AES, CSMS, IMPLS, SECS, MANAGER

    return (
        Persona("P1", Role.CSM, "own_first", False, 5, True, "all", ActionKind.ESCALATE, outsider(Role.CSM, CSMS)),
        Persona("P2", Role.IMPLEMENTATION, "integration_first", True, 3, True, "all", ActionKind.NUDGE_OWNER, outsider(Role.IMPLEMENTATION, IMPLS)),
        Persona("P3", Role.ACCOUNT_EXEC, "arr_desc", True, 5, False, "all", ActionKind.ESCALATE, outsider(Role.ACCOUNT_EXEC, AES)),
        Persona("P4", Role.CUSTOMER_ADMIN, "by_id", False, 1, True, "own_account", ActionKind.PROVIDE_INPUT, seeded.name + " admin"),
        Persona("P5", Role.SECURITY_REVIEWER, "by_id", False, 10, False, "all", ActionKind.NUDGE_OWNER, outsider(Role.SECURITY_REVIEWER, SECS)),
        Persona("P6", Role.ONBOARDING_MANAGER, "oldest_first", True, 5, False, "all", ActionKind.ESCALATE, MANAGER),
    )


def _scan_order(p: Persona, accounts: list[Account]) -> list[Account]:
    if p.scan_order == "by_id":
        return sorted(accounts, key=lambda a: a.account_id)
    if p.scan_order == "own_first":
        own = [a for a in accounts if p.person in a.team.values()]
        rest = [a for a in accounts if a not in own]
        return sorted(own, key=lambda a: a.account_id) + sorted(rest, key=lambda a: a.account_id)
    if p.scan_order == "integration_first":
        from .models import Stage
        from .checklist import current_stage

        first = [a for a in accounts if current_stage(a) is Stage.INTEGRATION]
        rest = [a for a in accounts if a not in first]
        return sorted(first, key=lambda a: a.account_id) + sorted(rest, key=lambda a: a.account_id)
    if p.scan_order == "arr_desc":
        return sorted(accounts, key=lambda a: (-a.arr, a.account_id))
    if p.scan_order == "oldest_first":
        return sorted(accounts, key=lambda a: (a.contract_date, a.account_id))
    raise ValueError(p.scan_order)


def _finish(
    ds: Dataset, p: Persona, condition: str, session: Session, found: tuple[str, str] | None, gave_up: bool, note: str
) -> WalkResult:
    target = ds.seeded
    account_id, task_id = found if found else ("", "")
    correct = found == (target.account_id, target.task_id)
    taken, addressed = "none", False
    if found and not gave_up:
        acct = next(a for a in ds.accounts if a.account_id == account_id)
        item = _queue_item_for(ds, account_id)
        issue = item.review.issues[0].issue if item.review.issues else None
        if issue is not None and issue.task_id == task_id:
            # The baseline has no escalation ladder, so a persona there can only message the owner by hand
            # (or, for the customer admin, supply the input). The workspace persona uses its scripted action.
            kind = p.action if condition == "workspace" or p.action is ActionKind.PROVIDE_INPUT else ActionKind.NUDGE_OWNER
            new_acct, rec = apply_action(acct, issue, item.review.issues[0].escalation, kind, p.role, ds.as_of)
            taken = kind.value
            addressed = blocker_addressed(new_acct, issue, [rec])
    return WalkResult(
        persona_id=p.persona_id,
        role=p.role.value,
        condition=condition,
        steps=len(session.steps),
        found_account=account_id,
        found_task=task_id,
        root_cause_correct=correct,
        action_taken=taken,
        addressed=addressed,
        success=bool(correct and addressed and not gave_up),
        gave_up=gave_up,
        note=note,
    )


def _queue_item_for(ds: Dataset, account_id: str) -> QueueItem:
    return next(i for i in workspace_queue(ds) if i.review.account.account_id == account_id)


def walk_baseline(ds: Dataset, p: Persona, budget: int = STEP_BUDGET) -> WalkResult:
    """Manual workflow: open the account list, then each account's task list, then details of candidates."""
    s = Session(budget)
    candidates: list[tuple[str, str, str]] = []  # (since, account_id, task_id)
    try:
        if p.scope == "own_account":
            account = next(a for a in ds.accounts if a.account_id == ds.seeded.account_id)
            accounts = [account]
        else:
            s.step("account_list")
            rows = baseline_account_list(ds.accounts)
            by_id = {a.account_id: a for a in ds.accounts}
            accounts = _scan_order(p, [by_id[r["account_id"]] for r in rows])
        for a in accounts:
            s.step("task_list", a.account_id)
            stop = False
            for row in baseline_task_list(a):
                if row["status"] == "blocked" and row["category"] in GOAL_CATEGORIES:
                    s.step("task_detail", row["task_id"])
                    d = baseline_task_detail(a, row["task_id"])
                    candidates.append((d["blocked_since"], a.account_id, row["task_id"]))
                    stop = p.satisfice
            if stop:
                break
        if not candidates:
            return _finish(ds, p, "baseline", s, None, False, "no security or SSO blocker found")
        _since, acct_id, task_id = min(candidates)  # earliest start date = longest blocked
        s.step("action", p.role.value)
        note = "stopped at first match" if p.satisfice and len(candidates) >= 1 else f"compared {len(candidates)} candidate(s)"
        return _finish(ds, p, "baseline", s, (acct_id, task_id), False, note)
    except BudgetExceeded:
        return _finish(ds, p, "baseline", s, None, True, f"gave up after {budget} steps")


def walk_workspace(ds: Dataset, p: Persona, budget: int = STEP_BUDGET) -> WalkResult:
    """Workspace workflow: role checklist and/or review queue, then issue detail, then one action."""
    s = Session(budget)
    try:
        if p.scope == "own_account" or p.opens_checklist_first:
            s.step("role_checklist", p.role.value)
            scope = [ds.seeded.account_id] if p.scope == "own_account" else None
            items = workspace_role_checklist(ds, p.role, scope)
            own = [i for i in items if i.state.value == "blocked" and i.category in GOAL_CATEGORIES]
            if p.scope == "own_account" and own:
                s.step("action", p.role.value)
                return _finish(ds, p, "workspace", s, (own[0].account_id, own[0].task_id), False, "found on own checklist")
        s.step("review_queue")
        queue = workspace_queue(ds)
        rows = queue_rows(queue)[: p.queue_depth]
        cands = [r for r in rows if r["category"] in GOAL_CATEGORIES and r["issue_kind"] == "blocked"]
        if not cands:
            return _finish(ds, p, "workspace", s, None, False, f"no security or SSO blocker in top {p.queue_depth}")
        best: tuple[int, str, str] | None = None
        for r in cands:
            item = next(i for i in queue if i.review.account.account_id == r["account_id"])
            s.step("issue_detail", r["account_id"])
            d = workspace_issue_detail(item)
            if best is None or d["age_bdays"] > best[0]:
                best = (d["age_bdays"], r["account_id"], d["task_id"])
        assert best is not None
        s.step("action", p.role.value)
        return _finish(ds, p, "workspace", s, (best[1], best[2]), False, f"checked {len(cands)} candidate(s) in top {p.queue_depth}")
    except BudgetExceeded:
        return _finish(ds, p, "workspace", s, None, True, f"gave up after {budget} steps")


def run_walkthroughs(ds: Dataset, budget: int = STEP_BUDGET, personas: tuple[Persona, ...] | None = None) -> list[WalkResult]:
    ps = personas or default_personas(ds)
    out: list[WalkResult] = []
    for p in ps:
        out.append(walk_baseline(ds, p, budget))
        out.append(walk_workspace(ds, p, budget))
    return out
