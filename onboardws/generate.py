"""Synthetic dataset: 25 fictional accounts with role-owned task checklists and planted issues.

Randomness comes only from random.Random instances seeded from (seed, account index), and only
random() is used, so output is identical across Python versions and platforms.
Every company, person and number is invented. Any resemblance to a real organisation is accidental.
"""

from __future__ import annotations

import random
from typing import Any
from dataclasses import dataclass, replace
from datetime import date, timedelta

from .checklist import validate_dependencies
from .models import (
    Account,
    Blocker,
    Dataset,
    Role,
    SeededCase,
    Segment,
    Stage,
    Status,
    Task,
)

DEFAULT_AS_OF = date(2026, 11, 2)  # a Monday
SEED_A, SEED_B = 2026, 2027
N_ACCOUNTS = 25


@dataclass(frozen=True)
class Template:
    key: str
    title: str
    stage: Stage
    category: str
    role: Role
    deps: tuple[str, ...]
    nominal_days: int
    segments: tuple[Segment, ...]


ALL = (Segment.SMB, Segment.MID_MARKET, Segment.ENTERPRISE)
MID_UP = (Segment.MID_MARKET, Segment.ENTERPRISE)
ENT = (Segment.ENTERPRISE,)

# Listed in topological order. A dependency on a task that does not apply to a segment is dropped.
TEMPLATES: tuple[Template, ...] = (
    Template("handoff", "Complete deal handoff notes", Stage.CONTRACT_SIGNED, "commercial", Role.ACCOUNT_EXEC, (), 2, ALL),
    Template("admin_named", "Name customer admin and sponsor", Stage.CONTRACT_SIGNED, "commercial", Role.CUSTOMER_ADMIN, ("handoff",), 3, ALL),
    Template("kickoff_sched", "Schedule kickoff call", Stage.KICKOFF, "kickoff", Role.CSM, ("handoff",), 2, ALL),
    Template("kickoff_call", "Run kickoff call", Stage.KICKOFF, "kickoff", Role.CSM, ("kickoff_sched", "admin_named"), 3, ALL),
    Template("success_plan", "Agree success plan and first-value definition", Stage.KICKOFF, "kickoff", Role.CSM, ("kickoff_call",), 4, ALL),
    Template("sec_quest", "Complete security questionnaire", Stage.INTEGRATION, "security", Role.CUSTOMER_ADMIN, ("kickoff_call",), 7, MID_UP),
    Template("sec_review", "Review security questionnaire", Stage.INTEGRATION, "security", Role.SECURITY_REVIEWER, ("sec_quest",), 5, MID_UP),
    Template("sso_config", "Configure SSO", Stage.INTEGRATION, "sso", Role.IMPLEMENTATION, ("sec_review",), 4, ENT),
    Template("data_mapping", "Map and import customer data", Stage.INTEGRATION, "data", Role.IMPLEMENTATION, ("kickoff_call",), 6, ALL),
    Template("data_validate", "Validate imported data", Stage.INTEGRATION, "data", Role.CUSTOMER_ADMIN, ("data_mapping",), 3, ALL),
    Template("admin_training", "Deliver admin training", Stage.TRAINING, "training", Role.CSM, ("data_validate", "sec_review", "sso_config"), 3, ALL),
    Template("user_training", "Roll out end-user training", Stage.TRAINING, "training", Role.CUSTOMER_ADMIN, ("admin_training",), 5, ALL),
    Template("first_value", "Confirm first-value milestone", Stage.FIRST_VALUE, "value", Role.CSM, ("user_training", "success_plan"), 3, ALL),
    Template("exec_checkin", "Hold executive value check-in", Stage.FIRST_VALUE, "commercial", Role.ACCOUNT_EXEC, ("first_value",), 5, MID_UP),
)

PLAN = {Segment.SMB: "starter", Segment.MID_MARKET: "growth", Segment.ENTERPRISE: "enterprise"}
ARR_RANGE = {Segment.SMB: (12, 40), Segment.MID_MARKET: (60, 180), Segment.ENTERPRISE: (250, 900)}  # thousands
AGE_RANGE = {Segment.SMB: (5, 32), Segment.MID_MARKET: (8, 45), Segment.ENTERPRISE: (12, 60)}  # calendar days
GO_LIVE_DAYS = {Segment.SMB: 30, Segment.MID_MARKET: 45, Segment.ENTERPRISE: 70}
SEGMENT_COUNTS = ((Segment.SMB, 9), (Segment.MID_MARKET, 9), (Segment.ENTERPRISE, 7))

TIMEZONES = (
    "America/New_York",
    "America/Chicago",
    "America/Los_Angeles",
    "Europe/London",
    "Asia/Kolkata",
    "Australia/Sydney",
)
NAME_A = ("Alder", "Birchwood", "Cedar", "Driftwood", "Elmstead", "Fernhill", "Granite", "Harbor", "Ironbark", "Juniper", "Kestrel", "Larkspur", "Meridian", "Northgate")
NAME_B = ("Logistics", "Analytics", "Foods", "Health", "Robotics", "Energy", "Finance", "Textiles", "Media", "Labs", "Supply", "Learning")
CSMS = ("Priya Raman", "Marcus Webb", "Elena Duarte", "Tomasz Nowak")
IMPLS = ("Hana Ito", "Dev Malhotra", "Sofia Lindqvist", "Ben Okafor")
AES = ("Carla Reyes", "Jonah Fields", "Mei Tan", "Omar Haddad")
SECS = ("Grace Whitfield", "Ivan Petrov", "Leila Nasser")
ADMIN_FIRST = ("Alex", "Blair", "Casey", "Drew", "Emery", "Finley", "Harper", "Jordan", "Kendall", "Logan", "Morgan", "Parker", "Quinn", "Riley", "Sage", "Taylor")
ADMIN_LAST = ("Abbott", "Bishop", "Carver", "Dalton", "Ellison", "Fowler", "Gentry", "Hobbs", "Irwin", "Jensen", "Keller", "Lowe")
MANAGER, EXEC = "Rachel Ames", "Daniel Cho"


@dataclass(frozen=True)
class Override:
    """Plants an issue (or a benign look-alike) on one task. Ages are calendar days before the as-of date.

    Kinds: "blocked", "stalled" (no update), "late_active" (past due but updated yesterday),
    and the benign ones "paused" (customer-requested pause, no update), "extended" (late against the original
    due date, inside an approved extension), "stale_done" (work finished but the status was never updated),
    and "unblocked" (blocker cleared yesterday).
    """

    kind: str
    days: int
    reason: str = ""
    waiting_on: Role | None = None


def _ri(rng: random.Random, lo: int, hi: int) -> int:
    return lo + int(rng.random() * (hi - lo + 1))


def _pick(rng: random.Random, seq):
    return seq[int(rng.random() * len(seq))]


def _shuffle(rng: random.Random, seq: list) -> list:
    out = list(seq)
    for i in range(len(out) - 1, 0, -1):
        j = int(rng.random() * (i + 1))
        out[i], out[j] = out[j], out[i]
    return out


def _scenarios() -> dict[str, tuple[Segment, str, Override, str]]:
    """name -> (segment, task key, override, note). The first entry is the seeded blocker."""
    return {
        "seeded": (
            Segment.ENTERPRISE,
            "sec_quest",
            Override(
                "blocked",
                20,
                "Questionnaire returned incomplete: data residency section and SOC 2 bridge letter unanswered",
                Role.CUSTOMER_ADMIN,
            ),
            "Seeded blocker: security questionnaire stalled before SSO, enterprise account",
        ),
        "kickoff_stall": (Segment.MID_MARKET, "kickoff_sched", Override("stalled", 9), "Distractor: kickoff not scheduled, no update for 9 calendar days"),
        "young_data_block": (
            Segment.SMB,
            "data_mapping",
            Override("blocked", 3, "Customer export is a scanned PDF, not a CSV", Role.CUSTOMER_ADMIN),
            "Distractor: young data blocker, still inside SLA",
        ),
        "sso_late": (Segment.ENTERPRISE, "sso_config", Override("late_active", 9), "Distractor: SSO configuration late but actively worked"),
        "sec_capacity": (
            Segment.MID_MARKET,
            "sec_review",
            Override("blocked", 11, "No reviewer assigned: security review queue is full", Role.SECURITY_REVIEWER),
            "Distractor: second security blocker, internal capacity, younger and smaller account",
        ),
        "training_stall": (Segment.SMB, "user_training", Override("stalled", 8), "Distractor: end-user training stalled on a small account"),
        "exec_late": (Segment.MID_MARKET, "exec_checkin", Override("late_active", 8), "Distractor: executive check-in late"),
    }


def _applicable(segment: Segment) -> list[Template]:
    return [t for t in TEMPLATES if segment in t.segments]


def _simulate_account(
    acct_id: str,
    segment: Segment,
    contract: date,
    as_of: date,
    seed_text: str,
    team: dict[Role, str],
    admin_name: str,
    overrides: dict[str, Override],
) -> tuple[list[Task], timedelta | None]:
    """Build one account's tasks. Returns (tasks, days to move the contract date earlier, or None).

    The second value is set when a planted task cannot start on its required date with this contract
    date; the caller then shifts the contract date earlier and calls again.
    Overrides must not sit downstream of another override on the same account.
    """
    rng = random.Random(seed_text)
    templates = _applicable(segment)
    keys = {t.key for t in templates}
    planned_done: dict[str, date] = {}
    actual_done: dict[str, date | None] = {}
    tasks: list[Task] = []
    need_shift: timedelta | None = None

    def want(shift: timedelta) -> None:
        nonlocal need_shift
        if need_shift is None or shift > need_shift:
            need_shift = shift

    def owner(role: Role) -> str:
        return admin_name if role is Role.CUSTOMER_ADMIN else team[role]

    for t in templates:
        deps = tuple(d for d in t.deps if d in keys)
        p_start = max([planned_done[d] + timedelta(days=1) for d in deps] + [contract])
        due = p_start + timedelta(days=t.nominal_days)
        planned_done[t.key] = due
        dep_done = [actual_done[d] for d in deps]
        lag = 0 if rng.random() < 0.6 else (1 if rng.random() < 0.6 else 2)
        factor = 0.6 + 0.7 * rng.random()  # 0.6 to 1.3 of nominal
        dur = max(1, round(t.nominal_days * factor))
        tid = f"{acct_id}/{t.key}"
        dep_ids = tuple(f"{acct_id}/{d}" for d in deps)
        common: dict[str, Any] = dict(
            task_id=tid, account_id=acct_id, key=t.key, title=t.title, stage=t.stage, category=t.category,
            owner_role=t.role, owner_name=owner(t.role), depends_on=dep_ids,
        )
        override = overrides.get(t.key)
        if any(d is None for d in dep_done):
            if override is not None:
                want(timedelta(days=5))  # upstream work is not finished yet: start earlier and retry
            tasks.append(Task(**common, status=Status.TODO, due=due, last_update=contract))
            actual_done[t.key] = None
            continue
        ready_at = max([d for d in dep_done if d is not None] + [contract])
        start = ready_at + timedelta(days=lag)

        if override is not None:
            k, n = override.kind, override.days
            if k == "blocked":
                since = as_of - timedelta(days=n)
                if ready_at > since:
                    want(ready_at - since)
                waiting = override.waiting_on or Role.CUSTOMER_ADMIN
                tasks.append(Task(**common, status=Status.BLOCKED, due=due, last_update=since, blocker=Blocker(override.reason, since, waiting)))
                actual_done[t.key] = None
            elif k in ("stalled", "paused"):
                last = as_of - timedelta(days=n)
                if start > last:
                    want(start - last)
                extra: dict[str, Any] = {"paused_until": as_of + timedelta(days=5)} if k == "paused" else {}
                tasks.append(Task(**common, status=Status.IN_PROGRESS, due=due, last_update=last, started_on=min(start, last), **extra))
                actual_done[t.key] = None
            elif k in ("late_active", "extended"):
                late_due = as_of - timedelta(days=n)
                if ready_at > late_due:  # the task must have been actionable before it fell due
                    want(ready_at - late_due)
                if start > as_of - timedelta(days=2):
                    want(start - (as_of - timedelta(days=2)))
                extra = {"extended_due": as_of + timedelta(days=7)} if k == "extended" else {}
                tasks.append(
                    Task(**common, status=Status.IN_PROGRESS, due=late_due, last_update=as_of - timedelta(days=1), started_on=min(start, as_of - timedelta(days=2)), **extra)
                )
                actual_done[t.key] = None
            elif k == "stale_done":
                last = as_of - timedelta(days=n)
                if start > last:
                    want(start - last)
                # The work finished on the last update date, but the status was never changed. Dependents proceed.
                tasks.append(Task(**common, status=Status.IN_PROGRESS, due=due, last_update=last, started_on=min(start, last)))
                actual_done[t.key] = last
            elif k == "unblocked":
                if start > as_of - timedelta(days=2):
                    want(start - (as_of - timedelta(days=2)))
                tasks.append(Task(**common, status=Status.IN_PROGRESS, due=as_of + timedelta(days=3), last_update=as_of - timedelta(days=1), started_on=min(start, as_of - timedelta(days=2))))
                actual_done[t.key] = None
            else:
                raise ValueError(f"unknown override kind {k}")
            continue

        finish = start + timedelta(days=dur)
        if start > as_of:
            tasks.append(Task(**common, status=Status.TODO, due=due, last_update=ready_at))
            actual_done[t.key] = None
        elif finish <= as_of:
            tasks.append(Task(**common, status=Status.DONE, due=due, last_update=finish, started_on=start, completed_on=finish))
            actual_done[t.key] = finish
        else:
            last = max(start, as_of - timedelta(days=_ri(rng, 0, 3)))
            tasks.append(Task(**common, status=Status.IN_PROGRESS, due=due, last_update=last, started_on=start))
            actual_done[t.key] = None
    return tasks, need_shift


def build_accounts(
    seed: int,
    as_of: date,
    segs: list[Segment],
    plans: dict[int, dict[str, Override]],
    names: list[str],
    go_live_miss_days: dict[int, int] | None = None,
    tag: str = "",
    ages: dict[int, int] | None = None,
) -> list[Account]:
    """Build one account per entry of segs. plans maps an account index to its planted overrides.

    go_live_miss_days maps an index to a number of calendar days by which the go-live target is moved before
    as_of. Accounts that already finished first value are left alone (the caller checks).
    """
    accounts: list[Account] = []
    for i, seg in enumerate(segs):
        acct_id = f"ACC-{i + 1:03d}"
        arng = random.Random(f"acct-{tag}{seed}-{i}")
        team = {Role.CSM: _pick(arng, CSMS), Role.IMPLEMENTATION: _pick(arng, IMPLS), Role.ACCOUNT_EXEC: _pick(arng, AES), Role.SECURITY_REVIEWER: _pick(arng, SECS)}
        admin = f"{_pick(arng, ADMIN_FIRST)} {_pick(arng, ADMIN_LAST)}"
        lo, hi = ARR_RANGE[seg]
        arr = _ri(arng, lo, hi) * 1000
        tz = _pick(arng, TIMEZONES)
        age = _ri(arng, *AGE_RANGE[seg])
        if ages and i in ages:
            age = ages[i]
        contract = as_of - timedelta(days=age)
        ovs = plans.get(i, {})
        seed_text = f"sim-{tag}{seed}-{i}"
        tasks, shift = _simulate_account(acct_id, seg, contract, as_of, seed_text, team, admin, ovs)
        for _ in range(30):  # move the contract date earlier until the planted tasks are reachable
            if shift is None:
                break
            contract = contract - timedelta(days=max(1, shift.days))
            tasks, shift = _simulate_account(acct_id, seg, contract, as_of, seed_text, team, admin, ovs)
        assert shift is None, "planted issue unreachable"
        validate_dependencies(tasks)
        go_live = contract + timedelta(days=GO_LIVE_DAYS[seg])
        if go_live_miss_days and i in go_live_miss_days:
            go_live = as_of - timedelta(days=go_live_miss_days[i])
        accounts.append(
            Account(
                account_id=acct_id, name=names[i], segment=seg, plan=PLAN[seg], arr=arr, timezone=tz,
                contract_date=contract, go_live_target=go_live, team=team, tasks=tuple(tasks),
            )
        )
    return accounts


def generate_dataset(seed: int = SEED_A, as_of: date = DEFAULT_AS_OF, blocker_index: int = 14) -> Dataset:
    """Generate 25 accounts. The seeded blocker is placed on the account with number blocker_index (1-based)."""
    if not 1 <= blocker_index <= N_ACCOUNTS:
        raise ValueError("blocker_index out of range")
    rng = random.Random(f"layout-{seed}")
    segs = [s for s, n in SEGMENT_COUNTS for _ in range(n)]
    segs = _shuffle(rng, segs)
    # Force the seeded account to be enterprise by swapping with the first enterprise account.
    if segs[blocker_index - 1] is not Segment.ENTERPRISE:
        j = next(i for i, s in enumerate(segs) if s is Segment.ENTERPRISE)
        segs[j], segs[blocker_index - 1] = segs[blocker_index - 1], segs[j]

    # Assign scenarios to accounts of the right segment, seeded blocker first.
    scenarios = _scenarios()
    assigned: dict[int, str] = {blocker_index - 1: "seeded"}
    for name, (seg, _k, _o, _n) in list(scenarios.items())[1:]:
        cands = [i for i, s in enumerate(segs) if s is seg and i not in assigned]
        assigned[cands[int(rng.random() * len(cands))]] = name

    names = [f"{a} {b}" for a in NAME_A for b in NAME_B]
    names = _shuffle(rng, names)[:N_ACCOUNTS]
    plans = {i: {scenarios[n][1]: scenarios[n][2]} for i, n in assigned.items()}
    accounts = build_accounts(seed, as_of, segs, plans, names)
    seeded_idx = blocker_index - 1
    a = accounts[seeded_idx]
    accounts[seeded_idx] = replace(a, arr=max(a.arr, 500_000))  # the seeded account is a large enterprise deal
    distractors: list[tuple[str, str, str]] = []
    for i, n in sorted(assigned.items()):
        if n != "seeded":
            distractors.append((f"ACC-{i + 1:03d}", f"ACC-{i + 1:03d}/{scenarios[n][1]}", scenarios[n][3]))
    seeded_acct = f"ACC-{blocker_index:03d}"
    seeded = SeededCase(seeded_acct, f"{seeded_acct}/{scenarios['seeded'][1]}", scenarios["seeded"][3], tuple(distractors))
    return Dataset(seed=seed, as_of=as_of, accounts=tuple(accounts), seeded=seeded)
