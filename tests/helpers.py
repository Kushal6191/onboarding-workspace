"""Small builders for hand-made accounts, so tests do not depend on the generator."""

from datetime import date, timedelta

from onboardws.models import Account, Blocker, Role, Segment, Stage, Status, Task

AS_OF = date(2026, 11, 2)  # a Monday


def task(
    key,
    deps=(),
    status=Status.TODO,
    role=Role.CSM,
    due=None,
    last_update=None,
    blocker=None,
    stage=Stage.KICKOFF,
    category="kickoff",
    account="ACC-T",
    title=None,
):
    return Task(
        task_id=f"{account}/{key}",
        account_id=account,
        key=key,
        title=title or key,
        stage=stage,
        category=category,
        owner_role=role,
        owner_name="Owner " + role.value,
        depends_on=tuple(f"{account}/{d}" for d in deps),
        status=status,
        due=due or AS_OF + timedelta(days=30),
        last_update=last_update or AS_OF,
        blocker=blocker,
    )


def blocker(days_ago, waiting_on=Role.CUSTOMER_ADMIN, reason="waiting"):
    return Blocker(reason, AS_OF - timedelta(days=days_ago), waiting_on)


def account(tasks, segment=Segment.ENTERPRISE, account_id="ACC-T", go_live=None, arr=100_000):
    return Account(
        account_id=account_id,
        name="Test Co",
        segment=segment,
        plan="enterprise",
        arr=arr,
        timezone="America/New_York",
        contract_date=AS_OF - timedelta(days=60),
        go_live_target=go_live or AS_OF + timedelta(days=60),
        team={Role.CSM: "C", Role.IMPLEMENTATION: "I", Role.ACCOUNT_EXEC: "A", Role.SECURITY_REVIEWER: "S"},
        tasks=tuple(tasks),
    )
