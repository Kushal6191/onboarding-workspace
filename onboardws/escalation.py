"""Escalation policy: who is told what, at which age, with SLA breach levels."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Mapping

from .detection import Issue, IssueKind
from .models import Account, Role, Segment

LEVEL_NAMES = {
    0: "None",
    1: "Owner reminder",
    2: "Account team (SLA breach)",
    3: "Onboarding manager",
    4: "Executive sponsor",
}


class SlaState(str, Enum):
    WITHIN = "within_sla"
    AT_RISK = "at_risk"  # level 1: past the reminder age, not yet an SLA breach
    BREACHED = "breached"  # level 2 or 3
    CRITICAL = "critical"  # level 4


# Business days of age at which each level starts, per segment. Enterprise accounts escalate sooner.
DEFAULT_THRESHOLDS: dict[Segment, tuple[int, int, int, int]] = {
    Segment.ENTERPRISE: (1, 3, 5, 8),
    Segment.MID_MARKET: (2, 5, 8, 12),
    Segment.SMB: (3, 7, 10, 15),
}

# An overdue-but-moving task escalates at half speed; blocked and stalled tasks at full speed.
DEFAULT_KIND_FACTOR: dict[IssueKind, float] = {
    IssueKind.BLOCKED: 1.0,
    IssueKind.NO_PROGRESS: 1.0,
    IssueKind.OVERDUE: 0.5,
    IssueKind.DEPENDENCY_BLOCKED: 0.0,  # never escalated on its own
}


@dataclass(frozen=True)
class EscalationPolicy:
    """Thresholds per segment and the speed of each clock.

    kind_factor is merged over the defaults, so a partial mapping cannot make a missing kind escalate at full
    speed. DEPENDENCY_BLOCKED must stay at zero: a task that only waits on another is never escalated by itself.
    """

    thresholds: Mapping[Segment, tuple[int, int, int, int]] = field(default_factory=lambda: dict(DEFAULT_THRESHOLDS))
    kind_factor: Mapping[IssueKind, float] = field(default_factory=lambda: dict(DEFAULT_KIND_FACTOR))

    def __post_init__(self) -> None:
        th = {**DEFAULT_THRESHOLDS, **dict(self.thresholds)}
        kf = {**DEFAULT_KIND_FACTOR, **dict(self.kind_factor)}
        for seg, t in th.items():
            if len(t) != 4 or any(a >= b for a, b in zip(t, t[1:])) or t[0] < 1:
                raise ValueError(f"thresholds for {seg} must be four strictly increasing days, starting at 1 or more")
        if any(v < 0 for v in kf.values()):
            raise ValueError("kind factors must not be negative")
        if kf[IssueKind.DEPENDENCY_BLOCKED] != 0:
            raise ValueError("a dependency-only issue must not escalate on its own (factor must be 0)")
        object.__setattr__(self, "thresholds", th)
        object.__setattr__(self, "kind_factor", kf)


@dataclass(frozen=True)
class Escalation:
    account_id: str
    task_id: str
    level: int
    level_name: str
    sla_state: SlaState
    recipients: tuple[Role, ...]
    next_level_in_bdays: int | None  # None at level 4, or when the issue never escalates
    effective_age: float


def _clocks(issue: Issue, policy: EscalationPolicy) -> list[tuple[float, float]]:
    """(effective age, speed) for every running clock. Empty for an issue that never escalates."""
    if not issue.root_cause or issue.kind is IssueKind.DEPENDENCY_BLOCKED:
        return []
    kf = policy.kind_factor
    raw_clocks = [
        (issue.blocked_bdays, IssueKind.BLOCKED),
        (issue.idle_bdays, IssueKind.NO_PROGRESS),
        (issue.late_bdays, IssueKind.OVERDUE),
    ]
    # A clock that is not running (zero days, and not the issue's own kind) cannot bring the next level any closer.
    clocks = [(raw * kf[k], kf[k]) for raw, k in raw_clocks if raw > 0 or k is issue.kind]
    return [(e, f) for e, f in clocks if f > 0]


def _clock_speed(issue: Issue, policy: EscalationPolicy) -> tuple[float, float]:
    """(effective age, speed of the clock that sets it). The effective age is the worst running clock."""
    clocks = _clocks(issue, policy)
    return max(clocks) if clocks else (0.0, 0.0)


def escalation_level(issue: Issue, segment: Segment, policy: EscalationPolicy = EscalationPolicy()) -> int:
    """Level 0 to 4 from the worst running clock, so it never falls while the issue keeps getting older."""
    eff, factor = _clock_speed(issue, policy)
    if factor <= 0:
        return 0
    return sum(eff >= x for x in policy.thresholds[segment])


def recipients_for(level: int, issue: Issue, segment: Segment) -> tuple[Role, ...]:
    """Roles notified at a level. Each level adds to the previous one. Order is stable."""
    if level <= 0:
        return ()
    out: list[Role] = [issue.actor_role]
    if issue.owner_role not in out:
        out.append(issue.owner_role)
    if level >= 2:
        out.append(Role.CSM)
        if segment is not Segment.SMB:
            out.append(Role.ACCOUNT_EXEC)
    if level >= 3:
        out.append(Role.ONBOARDING_MANAGER)
    if level >= 4:
        out.append(Role.EXEC_SPONSOR)
    seen: list[Role] = []
    for r in out:
        if r not in seen:
            seen.append(r)
    return tuple(seen)


def escalate(issue: Issue, account: Account, policy: EscalationPolicy = EscalationPolicy()) -> Escalation:
    level = escalation_level(issue, account.segment, policy)
    th = policy.thresholds[account.segment]
    eff, factor = _clock_speed(issue, policy)
    if level == 0:
        state = SlaState.WITHIN
    elif level == 1:
        state = SlaState.AT_RISK
    elif level < 4:
        state = SlaState.BREACHED
    else:
        state = SlaState.CRITICAL
    nxt: int | None = None
    if factor > 0 and level < 4:
        # Business days until the first running clock reaches the next threshold.
        nxt = max(1, min(math.ceil((th[level] - e) / f - 1e-9) for e, f in _clocks(issue, policy)))
    return Escalation(
        account_id=issue.account_id,
        task_id=issue.task_id,
        level=level,
        level_name=LEVEL_NAMES[level],
        sla_state=state,
        recipients=recipients_for(level, issue, account.segment),
        next_level_in_bdays=nxt,
        effective_age=eff,
    )
