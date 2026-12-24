"""Plain data types shared by every module. Everything is immutable."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Mapping


class Role(str, Enum):
    CSM = "csm"
    IMPLEMENTATION = "implementation_engineer"
    ACCOUNT_EXEC = "account_exec"
    CUSTOMER_ADMIN = "customer_admin"
    SECURITY_REVIEWER = "security_reviewer"
    # Notification and review roles. They own no checklist tasks.
    ONBOARDING_MANAGER = "onboarding_manager"
    EXEC_SPONSOR = "vp_customer_success"


# The five roles that own checklist tasks.
OWNER_ROLES: tuple[Role, ...] = (
    Role.CSM,
    Role.IMPLEMENTATION,
    Role.ACCOUNT_EXEC,
    Role.CUSTOMER_ADMIN,
    Role.SECURITY_REVIEWER,
)

ROLE_LABELS: dict[Role, str] = {
    Role.CSM: "Customer success manager",
    Role.IMPLEMENTATION: "Implementation engineer",
    Role.ACCOUNT_EXEC: "Account executive",
    Role.CUSTOMER_ADMIN: "Customer admin",
    Role.SECURITY_REVIEWER: "Security reviewer",
    Role.ONBOARDING_MANAGER: "Onboarding manager",
    Role.EXEC_SPONSOR: "VP customer success",
}


class Stage(str, Enum):
    CONTRACT_SIGNED = "contract_signed"
    KICKOFF = "kickoff"
    INTEGRATION = "integration"
    TRAINING = "training"
    FIRST_VALUE = "first_value"


STAGE_ORDER: tuple[Stage, ...] = tuple(Stage)
STAGE_LABELS: dict[Stage, str] = {
    Stage.CONTRACT_SIGNED: "Contract signed",
    Stage.KICKOFF: "Kickoff",
    Stage.INTEGRATION: "Data and SSO integration",
    Stage.TRAINING: "Training",
    Stage.FIRST_VALUE: "First value",
}


class Status(str, Enum):
    """Status as stored on a task. Readiness (waiting on dependencies) is derived."""

    TODO = "todo"
    IN_PROGRESS = "in_progress"
    BLOCKED = "blocked"
    DONE = "done"


class Segment(str, Enum):
    SMB = "smb"
    MID_MARKET = "mid_market"
    ENTERPRISE = "enterprise"


@dataclass(frozen=True)
class Blocker:
    reason: str
    since: date
    waiting_on: Role


@dataclass(frozen=True)
class Task:
    task_id: str
    account_id: str
    key: str
    title: str
    stage: Stage
    category: str
    owner_role: Role
    owner_name: str
    depends_on: tuple[str, ...]
    status: Status
    due: date
    last_update: date
    started_on: date | None = None
    completed_on: date | None = None
    blocker: Blocker | None = None
    paused_until: date | None = None  # customer-requested pause: no follow-up expected before this date
    extended_due: date | None = None  # approved extension of the due date

    @property
    def effective_due(self) -> date:
        return max(self.due, self.extended_due) if self.extended_due else self.due


@dataclass(frozen=True)
class Account:
    account_id: str
    name: str
    segment: Segment
    plan: str
    arr: int
    timezone: str
    contract_date: date
    go_live_target: date
    team: Mapping[Role, str]
    tasks: tuple[Task, ...]


@dataclass(frozen=True)
class SeededCase:
    """Ground truth for the evaluation: which account and task hold the planted blocker."""

    account_id: str
    task_id: str
    description: str
    distractors: tuple[tuple[str, str, str], ...] = field(default_factory=tuple)  # (account_id, task_id, note)


@dataclass(frozen=True)
class Dataset:
    seed: int
    as_of: date
    accounts: tuple[Account, ...]
    seeded: SeededCase
