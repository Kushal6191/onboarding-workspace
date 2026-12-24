"""SIMULATED walkthroughs: scripted personas drive the real views and engine to find and address the planted blocker.

THIS IS NOT USER-TEST EVIDENCE. No human took part. The personas follow fixed scripts, so the output shows whether the
views carry what a person would need and how many screens the scripted paths take. It cannot show whether real people
would find the screens usable.

Design, fixed before the first run of this version:
  * Task for every persona: find the account that has been blocked longest on a security or SSO item, name its root-cause
    task, and take one action available to the persona's role. The right answer is computed from the raw data (the oldest
    blocked security or SSO task), not from the queue.
  * Interfaces: "baseline" (account list, one task list per account, task detail) and "workspace" (review queue, issue detail).
    Personas touch the data only through Session methods, which return what the screens show and count a screen per call.
  * Policies, applied identically in both interfaces: "exhaustive" (examine every item, pick the oldest candidate),
    "first_match" (stop at the first candidate) and "bounded" (examine at most 5 items, pick the oldest candidate).
    An item is an account in the baseline and a queue row in the workspace.
  * Personas differ only in the order they open accounts in the baseline (the workspace order is the queue's): by id, own
    book first, integration stage first, ARR descending, oldest contract first. Names are fixed, not chosen from the seeded case.
  * Customer admin is separate: authorised for a single account, so the search task does not apply; the task is to find and
    act on what blocks that account.
  * Step budget 40 screens (several budgets are reported). A persona that runs out gives up and fails.
Outcomes are reported separately: account identified, root cause identified, action initiated, blocker removed, dependent work resumed.
Only supplying the missing input removes a blocker, so internal personas can initiate an action but never remove it.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .actions import ActionError, ActionKind, ActionRecord, apply_action, blocker_addressed
from .checklist import TaskState, derive_states
from .detection import detect_issues
from .escalation import escalate
from .generate import AES, CSMS
from .models import Account, Dataset, Role, Status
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
BOUNDED_ITEMS = 5
GOAL_CATEGORIES = frozenset({"security", "sso"})
SIMULATION_LABEL = "SIMULATED: scripted personas, not human participants"
POLICIES = ("exhaustive", "first_match", "bounded")
INTERFACES = ("baseline", "workspace")


_QUEUE_CACHE: dict[int, tuple[Dataset, list[QueueItem]]] = {}


def _cached_queue(ds: Dataset) -> list[QueueItem]:
    """The queue is a pure function of the dataset, so one run per dataset is enough."""
    hit = _QUEUE_CACHE.get(id(ds))
    if hit is not None and hit[0] is ds:
        return hit[1]
    q = workspace_queue(ds)
    _QUEUE_CACHE[id(ds)] = (ds, q)
    return q


class AccessDenied(PermissionError):
    pass


class BudgetExceeded(Exception):
    pass


@dataclass(frozen=True)
class Persona:
    persona_id: str
    role: Role
    scan_order: str  # baseline account order: by_id, own_first, integration_first, arr_desc, oldest_first
    person: str = ""
    authorized_accounts: frozenset[str] | None = None  # None means every account


@dataclass
class Session:
    """One persona's run. Everything the persona sees comes from these methods; each screen costs one step."""

    ds: Dataset
    persona: Persona
    budget: int = STEP_BUDGET
    steps: list[tuple[str, str]] = field(default_factory=list)
    rows_read: int = 0
    records: list[ActionRecord] = field(default_factory=list)
    _accounts: dict[str, Account] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self._accounts = {a.account_id: a for a in self.ds.accounts}

    # -- access control and counting --
    def _auth(self, account_id: str) -> Account:
        if self.persona.authorized_accounts is not None and account_id not in self.persona.authorized_accounts:
            raise AccessDenied(f"{self.persona.persona_id} may not open {account_id}")
        if account_id not in self._accounts:
            raise KeyError(account_id)
        return self._accounts[account_id]

    def _visible_accounts(self) -> list[Account]:
        auth = self.persona.authorized_accounts
        return [a for a in self.ds.accounts if auth is None or a.account_id in auth]

    def _step(self, screen: str, target: str = "") -> None:
        if len(self.steps) >= self.budget:
            raise BudgetExceeded
        self.steps.append((screen, target))

    def read(self, n: int = 1) -> None:
        self.rows_read += n

    # -- baseline screens --
    def account_list(self) -> list[dict]:
        self._step("account_list")
        rows = baseline_account_list(self._visible_accounts())
        return rows

    def task_list(self, account_id: str) -> list[dict]:
        a = self._auth(account_id)
        self._step("task_list", account_id)
        rows = baseline_task_list(a)
        self.read(len(rows))
        return rows

    def task_detail(self, account_id: str, task_id: str) -> dict:
        a = self._auth(account_id)
        self._step("task_detail", task_id)
        return baseline_task_detail(a, task_id)

    # -- workspace screens --
    def queue(self) -> tuple[list[dict], list[QueueItem]]:
        self._step("review_queue")
        auth = self.persona.authorized_accounts
        items = [i for i in _cached_queue(self.ds) if auth is None or i.review.account.account_id in auth]
        return queue_rows(items), items

    def issue_detail(self, item: QueueItem) -> dict:
        self._auth(item.review.account.account_id)
        self._step("issue_detail", item.review.account.account_id)
        return workspace_issue_detail(item)

    def checklist(self) -> list:
        self._step("role_checklist", self.persona.role.value)
        return workspace_role_checklist(self.ds, self.persona.role, sorted(self.persona.authorized_accounts) if self.persona.authorized_accounts is not None else None)

    # -- action (both interfaces) --
    def act(self, account_id: str, task_id: str, kind: ActionKind) -> bool:
        """Apply an action to the discovered task. Scored from the engine's own issue for that task, not from the queue."""
        acct = self._auth(account_id)
        self._step("action", f"{kind.value}:{task_id}")
        issue = next((i for i in detect_issues(acct, self.ds.as_of) if i.task_id == task_id and i.root_cause), None)
        if issue is None:
            return False
        esc = escalate(issue, acct)
        try:
            new_acct, rec = apply_action(acct, issue, esc, kind, self.persona.role, self.ds.as_of)
        except ActionError:
            return False
        self._accounts[account_id] = new_acct
        self.records.append(rec)
        return True

    def account_state(self, account_id: str) -> Account:
        return self._accounts[account_id]


def truth_task(ds: Dataset) -> tuple[str, str]:
    """The right answer: the oldest blocked security or SSO task, from raw data. Ties break on task id."""
    best = None
    for a in ds.accounts:
        for t in a.tasks:
            if t.status is Status.BLOCKED and t.category in GOAL_CATEGORIES and t.blocker:
                k = (t.blocker.since, t.task_id)
                if best is None or k < best[0]:
                    best = (k, a.account_id, t.task_id)
    assert best is not None, "dataset has no blocked security or SSO task"
    return best[1], best[2]


def internal_personas() -> tuple[Persona, ...]:
    """Five internal personas with fixed names. Nothing here depends on the seeded case."""
    return (
        Persona("P1", Role.CSM, "own_first", CSMS[0]),
        Persona("P2", Role.IMPLEMENTATION, "integration_first"),
        Persona("P3", Role.ACCOUNT_EXEC, "arr_desc", AES[0]),
        Persona("P5", Role.SECURITY_REVIEWER, "by_id"),
        Persona("P6", Role.ONBOARDING_MANAGER, "oldest_first"),
    )


def customer_admin_persona(account_id: str) -> Persona:
    return Persona("P4", Role.CUSTOMER_ADMIN, "by_id", authorized_accounts=frozenset({account_id}))


_ROLE_ACTION = {
    Role.CSM: ActionKind.ESCALATE,
    Role.IMPLEMENTATION: ActionKind.NUDGE_OWNER,
    Role.ACCOUNT_EXEC: ActionKind.ESCALATE,
    Role.SECURITY_REVIEWER: ActionKind.NUDGE_OWNER,
    Role.ONBOARDING_MANAGER: ActionKind.ESCALATE,
    Role.CUSTOMER_ADMIN: ActionKind.PROVIDE_INPUT,
}


def _order_accounts(p: Persona, rows: list[dict]) -> list[str]:
    """Baseline order, from fields shown on the account list only."""
    if p.scan_order == "by_id":
        key = lambda r: r["account_id"]
    elif p.scan_order == "own_first":
        key = lambda r: (r["csm"] != p.person, r["account_id"])
    elif p.scan_order == "integration_first":
        key = lambda r: (r["stage"] != "Data and SSO integration", r["account_id"])
    elif p.scan_order == "arr_desc":
        key = lambda r: (-r["arr"], r["account_id"])
    elif p.scan_order == "oldest_first":
        key = lambda r: (r["contract_date"], r["account_id"])
    else:
        raise ValueError(p.scan_order)
    return [r["account_id"] for r in sorted(rows, key=key)]


@dataclass(frozen=True)
class WalkResult:
    persona_id: str
    role: str
    interface: str
    policy: str
    screens: int
    rows_read: int
    first_correct_identification_step: int | None
    found_account: str
    found_task: str
    account_identified: bool
    root_cause_identified: bool
    action_initiated: bool
    blocker_removed: bool
    dependent_work_resumed: bool
    gave_up: bool
    note: str


def _select(policy: str, candidates: list[tuple[str, str, str]]) -> tuple[str, str] | None:
    """candidates are (since_iso, account_id, task_id). Oldest wins; ties break on task id."""
    if not candidates:
        return None
    _s, a, t = min(candidates, key=lambda c: (c[0], c[2]))
    return a, t


def _search(s: Session, interface: str, policy: str) -> tuple[tuple[str, str] | None, str]:
    """One search loop for both interfaces. Only how an item is opened and read differs."""
    p = s.persona
    candidates: list[tuple[str, str, str]] = []
    limit = BOUNDED_ITEMS if policy == "bounded" else None
    examined = 0
    if interface == "baseline":
        rows = s.account_list()
        for acct_id in _order_accounts(p, rows):
            if limit is not None and examined >= limit:
                break
            examined += 1
            for r in s.task_list(acct_id):
                if r["status"] == "blocked" and r["category"] in GOAL_CATEGORIES:
                    d = s.task_detail(acct_id, r["task_id"])
                    candidates.append((d["blocked_since"], acct_id, r["task_id"]))
            if policy == "first_match" and candidates:
                break
    else:
        rows, items = s.queue()
        by_acct = {i.review.account.account_id: i for i in items}
        for r in rows:
            if limit is not None and examined >= limit:
                break
            examined += 1
            s.read(1)
            if r["category"] in GOAL_CATEGORIES and r["issue_kind"] == "blocked":
                d = s.issue_detail(by_acct[r["account_id"]])
                candidates.append((d["blocked_since"], r["account_id"], d["task_id"]))
                if policy == "first_match":
                    break
    return _select(policy, candidates), f"examined {examined} item(s), {len(candidates)} candidate(s)"


def _first_identification(s: Session, truth: tuple[str, str]) -> int | None:
    for n, (screen, target) in enumerate(s.steps, start=1):
        if screen == "task_detail" and target == truth[1]:
            return n
        if screen == "issue_detail" and target == truth[0]:
            return n
    return None


def _outcomes(s: Session, found: tuple[str, str] | None, truth: tuple[str, str], gave_up: bool, interface: str, policy: str, note: str, ident_step: int | None = None) -> WalkResult:
    acct_ok = found is not None and found[0] == truth[0]
    task_ok = found is not None and found == truth
    action_ok = removed = resumed = False
    if found and task_ok and not gave_up:
        acct = next(a for a in s.ds.accounts if a.account_id == found[0])
        impeded = [t for t, v in derive_states(acct.tasks).items() if v in (TaskState.WAITING, TaskState.WAITING_ON_BLOCKED)]
        action_ok = s.act(found[0], found[1], _ROLE_ACTION[s.persona.role])
        after_acct = s.account_state(found[0])
        issue = next((i for i in detect_issues(acct, s.ds.as_of) if i.task_id == found[1] and i.root_cause), None)
        action_ok = action_ok and issue is not None and blocker_addressed(after_acct, issue, s.records)
        t = next(t for t in after_acct.tasks if t.task_id == found[1])
        removed = t.status is not Status.BLOCKED
        now = derive_states(after_acct.tasks)
        # Work resumes only when a previously waiting task becomes actionable. Supplying the input restarts the
        # blocked task itself; downstream tasks stay waiting until it completes, which this harness does not simulate.
        resumed = any(now[t] in (TaskState.READY, TaskState.IN_PROGRESS) for t in impeded)
    elif found and not gave_up:
        s.act(found[0], found[1], _ROLE_ACTION[s.persona.role])  # an action on the wrong target still costs a screen
    return WalkResult(
        persona_id=s.persona.persona_id, role=s.persona.role.value, interface=interface, policy=policy,
        screens=len(s.steps), rows_read=s.rows_read, first_correct_identification_step=ident_step if ident_step is not None else _first_identification(s, truth),
        found_account=found[0] if found else "", found_task=found[1] if found else "", account_identified=acct_ok,
        root_cause_identified=task_ok, action_initiated=action_ok, blocker_removed=removed, dependent_work_resumed=resumed,
        gave_up=gave_up, note=note,
    )


def walk(ds: Dataset, persona: Persona, interface: str, policy: str, budget: int = STEP_BUDGET) -> WalkResult:
    """One internal persona, one interface, one policy."""
    if interface not in INTERFACES or policy not in POLICIES:
        raise ValueError((interface, policy))
    s = Session(ds, persona, budget)
    truth = truth_task(ds)
    try:
        found, note = _search(s, interface, policy)
        if found is None:
            return _outcomes(s, None, truth, False, interface, policy, note + "; no candidate found")
        return _outcomes(s, found, truth, False, interface, policy, note)
    except BudgetExceeded:
        return _outcomes(s, None, truth, True, interface, policy, f"gave up after {budget} screens")


def walk_customer_admin(ds: Dataset, interface: str, budget: int = STEP_BUDGET) -> WalkResult:
    """The customer admin of the planted account: find what blocks the account and supply the missing input.

    The admin is authorised for one account only. The persona is the admin of the right account by the design of
    this role's task, so its numbers say nothing about finding a blocker among many accounts.
    """
    truth = truth_task(ds)
    p = customer_admin_persona(truth[0])
    s = Session(ds, p, budget)
    try:
        found: tuple[str, str] | None = None
        ident: int | None = None
        if interface == "baseline":
            for r in s.task_list(truth[0]):
                if r["status"] == "blocked" and r["category"] in GOAL_CATEGORIES:
                    s.task_detail(truth[0], r["task_id"])
                    found = (truth[0], r["task_id"])
                    break
        else:
            for it in s.checklist():
                s.read(1)
                if it.state is TaskState.BLOCKED and it.category in GOAL_CATEGORIES:
                    found = (it.account_id, it.task_id)
                    ident = len(s.steps)  # the checklist itself shows the item and its reason
                    break
        return _outcomes(s, found, truth, False, interface, "own_account", "scoped to one account", ident)
    except BudgetExceeded:
        return _outcomes(s, None, truth, True, interface, "own_account", f"gave up after {budget} screens")


def run_walkthroughs(ds: Dataset, budget: int = STEP_BUDGET) -> list[WalkResult]:
    out: list[WalkResult] = []
    for persona in internal_personas():
        for policy in POLICIES:
            for interface in INTERFACES:
                out.append(walk(ds, persona, interface, policy, budget))
    for interface in INTERFACES:
        out.append(walk_customer_admin(ds, interface, budget))
    return out
