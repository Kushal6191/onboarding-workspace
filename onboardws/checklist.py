"""Role-based checklist engine: dependency graph, derived task state and per-role checklists.

Every function is pure. Inputs are never modified.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import Enum
from typing import Iterable, Sequence

from .calendar_utils import business_days_between
from .models import Account, Role, Stage, Status, Task, STAGE_ORDER


class DependencyError(ValueError):
    """Raised for an unknown task id, a self-dependency or a duplicate id."""


class DependencyCycleError(DependencyError):
    """Raised when tasks depend on each other in a loop."""

    def __init__(self, members: Sequence[str]):
        self.members = tuple(members)
        super().__init__("dependency cycle among: " + ", ".join(self.members))


class TaskState(str, Enum):
    """What a person sees. Derived from stored status and the state of dependencies."""

    DONE = "done"
    BLOCKED = "blocked"
    IN_PROGRESS = "in_progress"
    READY = "ready"  # all dependencies done, not started
    WAITING = "waiting"  # at least one dependency not done
    WAITING_ON_BLOCKED = "waiting_on_blocked"  # a dependency, direct or indirect, is blocked


def index_tasks(tasks: Iterable[Task]) -> dict[str, Task]:
    out: dict[str, Task] = {}
    for t in tasks:
        if t.task_id in out:
            raise DependencyError(f"duplicate task id {t.task_id}")
        out[t.task_id] = t
    return out


def validate_dependencies(tasks: Sequence[Task]) -> list[str]:
    """Check ids and acyclicity. Returns a topological order of task ids (Kahn's algorithm).

    Ties are broken by the order tasks appear in the input, so the order is deterministic.
    """
    by_id = index_tasks(tasks)
    for t in tasks:
        for d in t.depends_on:
            if d == t.task_id:
                raise DependencyError(f"{t.task_id} depends on itself")
            if d not in by_id:
                raise DependencyError(f"{t.task_id} depends on unknown task {d}")
    indegree = {t.task_id: len(set(t.depends_on)) for t in tasks}
    children: dict[str, list[str]] = {t.task_id: [] for t in tasks}
    for t in tasks:
        for d in set(t.depends_on):
            children[d].append(t.task_id)
    position = {t.task_id: i for i, t in enumerate(tasks)}
    pos = position.__getitem__
    ready = sorted((k for k, v in indegree.items() if v == 0), key=pos)
    order: list[str] = []
    while ready:
        tid = ready.pop(0)
        order.append(tid)
        for c in sorted(children[tid], key=pos):
            indegree[c] -= 1
            if indegree[c] == 0:
                ready.append(c)
        ready.sort(key=pos)
    if len(order) != len(tasks):
        remaining = {k for k, v in indegree.items() if v > 0}
        raise DependencyCycleError(sorted(_cycle_members(remaining, tasks)))
    return order


def _cycle_members(remaining: set[str], tasks: Sequence[Task]) -> set[str]:
    """Tasks that lie on a cycle: members of strongly connected components of size 2 or more.

    Kahn's algorithm leaves behind every task that is stuck behind a cycle, including tasks that merely
    depend on one. Tarjan's algorithm (iterative) keeps only the tasks that are on a loop themselves.
    """
    graph = {t.task_id: [d for d in t.depends_on if d in remaining] for t in tasks if t.task_id in remaining}
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    on_stack: set[str] = set()
    stack: list[str] = []
    members: set[str] = set()
    counter = 0
    for root in sorted(graph):
        if root in index:
            continue
        work = [(root, 0)]
        while work:
            node, i = work.pop()
            if i == 0:
                index[node] = low[node] = counter
                counter += 1
                stack.append(node)
                on_stack.add(node)
            nbrs = sorted(graph[node])
            recurse = False
            for j in range(i, len(nbrs)):
                w = nbrs[j]
                if w not in index:
                    work.append((node, j + 1))
                    work.append((w, 0))
                    recurse = True
                    break
                if w in on_stack:
                    low[node] = min(low[node], index[w])
            if recurse:
                continue
            if low[node] == index[node]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.discard(w)
                    comp.append(w)
                    if w == node:
                        break
                if len(comp) > 1:
                    members.update(comp)
            if work:
                parent = work[-1][0]
                low[parent] = min(low[parent], low[node])
    return members or remaining


def dependents(tasks: Sequence[Task]) -> dict[str, set[str]]:
    """Direct dependents of each task id."""
    out: dict[str, set[str]] = {t.task_id: set() for t in tasks}
    for t in tasks:
        for d in t.depends_on:
            if d in out:
                out[d].add(t.task_id)
    return out


def downstream(tasks: Sequence[Task], task_id: str, only_open: bool = True) -> list[str]:
    """Structural descendants of task_id, in topological order.

    With only_open (the default) the walk does not pass through completed tasks and completed tasks are not
    listed, so a task that is already done (or only reachable through done tasks) is never counted.
    Use impeded_downstream for the tasks that are actually held up right now.
    """
    order = validate_dependencies(tasks)
    by_id = index_tasks(tasks)
    if task_id not in by_id:
        raise KeyError(task_id)
    direct = dependents(tasks)
    seen: set[str] = set()
    stack = [task_id]
    while stack:
        for c in direct[stack.pop()]:
            if c in seen:
                continue
            if only_open and by_id[c].status is Status.DONE:
                continue
            seen.add(c)
            stack.append(c)
    return [t for t in order if t in seen]


def impeded_downstream(tasks: Sequence[Task], task_id: str) -> list[str]:
    """Open descendants that are waiting right now. Tasks already ready, started or blocked are excluded."""
    states = derive_states(tasks)
    held = (TaskState.WAITING, TaskState.WAITING_ON_BLOCKED)
    return [t for t in downstream(tasks, task_id) if states[t] in held]


def ready_since(task: Task, by_id: dict[str, Task]) -> date | None:
    """When the task became actionable: the latest completion among its dependencies.

    Uses completed_on where recorded, else the dependency's last update. None for a task with no dependencies.
    """
    if not task.depends_on:
        return None
    return max((by_id[d].completed_on or by_id[d].last_update) for d in task.depends_on)


def derive_states(tasks: Sequence[Task]) -> dict[str, TaskState]:
    """Derived state for every task. A task waits on a blocked task if any ancestor is blocked."""
    order = validate_dependencies(tasks)
    by_id = index_tasks(tasks)
    states: dict[str, TaskState] = {}
    tainted: dict[str, bool] = {}  # an open ancestor (or itself) is blocked
    for tid in order:
        t = by_id[tid]
        deps = [by_id[d] for d in t.depends_on]
        dep_blocked = any(tainted[d.task_id] for d in deps if d.status is not Status.DONE)
        tainted[tid] = (t.status is Status.BLOCKED) or (dep_blocked and t.status is not Status.DONE)
        if t.status is Status.DONE:
            states[tid] = TaskState.DONE
        elif t.status is Status.BLOCKED:
            states[tid] = TaskState.BLOCKED
        elif any(d.status is not Status.DONE for d in deps):
            states[tid] = TaskState.WAITING_ON_BLOCKED if dep_blocked else TaskState.WAITING
        elif t.status is Status.IN_PROGRESS:
            states[tid] = TaskState.IN_PROGRESS
        else:
            states[tid] = TaskState.READY
    return states


def current_stage(account: Account) -> Stage | None:
    """The earliest stage that still has an open task, or None when everything is done."""
    open_stages = {t.stage for t in account.tasks if t.status is not Status.DONE}
    for s in STAGE_ORDER:
        if s in open_stages:
            return s
    return None


def stage_progress(account: Account) -> dict[Stage, tuple[int, int]]:
    """(done, total) task counts per stage that has at least one task."""
    out: dict[Stage, tuple[int, int]] = {}
    for s in STAGE_ORDER:
        ts = [t for t in account.tasks if t.stage is s]
        if ts:
            out[s] = (sum(t.status is Status.DONE for t in ts), len(ts))
    return out


@dataclass(frozen=True)
class ChecklistItem:
    task_id: str
    account_id: str
    title: str
    stage: Stage
    category: str
    state: TaskState
    due: date
    days_overdue: int  # business days past due, 0 when not overdue or done
    action_needed: bool
    note: str
    relationship: str = "owned"  # "owned", or "requested" when another role's task waits on this role


STATE_RANK = {
    TaskState.BLOCKED: 0,
    TaskState.IN_PROGRESS: 1,
    TaskState.READY: 2,
    TaskState.WAITING_ON_BLOCKED: 3,
    TaskState.WAITING: 4,
    TaskState.DONE: 5,
}


def role_checklist(account: Account, role: Role, as_of: date, include_done: bool = False) -> list[ChecklistItem]:
    """Tasks a role owns, plus tasks of other roles that are blocked waiting on this role, most urgent first.

    Order: blocked, in progress, ready, waiting on a blocked task, waiting, then done. Within a group,
    earlier due dates come first and the task id breaks ties. A task needs action from this role when it is
    blocked, in progress or ready. Requested items (relationship "requested") are blocked tasks owned by
    someone else whose blocker names this role: the customer admin sees the questionnaire the CSM is waiting on.
    """
    states = derive_states(account.tasks)
    by_id = index_tasks(account.tasks)
    items: list[ChecklistItem] = []
    for t in account.tasks:
        owned = t.owner_role is role
        requested = (not owned) and t.blocker is not None and t.blocker.waiting_on is role and t.status is Status.BLOCKED
        if not (owned or requested):
            continue
        st = states[t.task_id]
        if st is TaskState.DONE and not include_done:
            continue
        overdue = business_days_between(t.effective_due, as_of) if st is not TaskState.DONE else 0
        note = ""
        if requested and t.blocker is not None:
            note = f"Requested from you by {t.owner_name}: {t.blocker.reason}"
        elif st is TaskState.BLOCKED and t.blocker is not None:
            note = f"Blocked: {t.blocker.reason} (waiting on {t.blocker.waiting_on.value})"
        elif st in (TaskState.WAITING, TaskState.WAITING_ON_BLOCKED):
            names = [by_id[d].title for d in t.depends_on if by_id[d].status is not Status.DONE]
            note = "Waiting for: " + "; ".join(names)
        items.append(
            ChecklistItem(
                task_id=t.task_id,
                account_id=t.account_id,
                title=t.title,
                stage=t.stage,
                category=t.category,
                state=st,
                due=t.effective_due,
                days_overdue=overdue,
                action_needed=requested or st in (TaskState.BLOCKED, TaskState.IN_PROGRESS, TaskState.READY),
                note=note,
                relationship="requested" if requested else "owned",
            )
        )
    items.sort(key=lambda i: (STATE_RANK[i.state], i.due, i.task_id))
    return items
