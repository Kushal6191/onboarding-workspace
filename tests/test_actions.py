import pytest

from helpers import AS_OF, account, blocker, task
from onboardws.actions import ActionError, ActionKind, ALLOWED_ACTIONS, apply_action, blocker_addressed
from onboardws.detection import detect_issues
from onboardws.escalation import escalate
from onboardws.models import Role, Segment, Status


def setup():
    ts = [task("q", status=Status.BLOCKED, role=Role.CUSTOMER_ADMIN, blocker=blocker(14, Role.CUSTOMER_ADMIN)), task("s", ["q"], role=Role.SECURITY_REVIEWER)]
    acct = account(ts, Segment.ENTERPRISE)
    (i,) = [x for x in detect_issues(acct, AS_OF) if x.root_cause]
    return acct, i, escalate(i, acct)


def test_provide_input_clears_blocker_without_mutating_input():
    acct, i, e = setup()
    new, rec = apply_action(acct, i, e, ActionKind.PROVIDE_INPUT, Role.CUSTOMER_ADMIN, AS_OF)
    t_old = next(t for t in acct.tasks if t.key == "q")
    t_new = next(t for t in new.tasks if t.key == "q")
    assert t_old.status is Status.BLOCKED and t_old.blocker is not None  # input untouched
    assert t_new.status is Status.IN_PROGRESS and t_new.blocker is None and t_new.last_update == AS_OF
    assert detect_issues(new, AS_OF) == []
    assert blocker_addressed(new, i, [rec])


def test_only_the_waited_on_role_can_provide_input():
    acct, i, e = setup()
    with pytest.raises(ActionError):
        apply_action(acct, i, e, ActionKind.PROVIDE_INPUT, Role.CSM, AS_OF)
    with pytest.raises(ActionError, match="cannot"):
        apply_action(acct, i, e, ActionKind.PROVIDE_INPUT, Role.SECURITY_REVIEWER, AS_OF)


def test_nudge_and_escalate_log_recipients_and_leave_state_unchanged():
    acct, i, e = setup()
    same, rec = apply_action(acct, i, e, ActionKind.NUDGE_OWNER, Role.CSM, AS_OF)
    assert same is acct and rec.notified == (Role.CUSTOMER_ADMIN,)
    _, rec2 = apply_action(acct, i, e, ActionKind.ESCALATE, Role.CSM, AS_OF)
    assert rec2.notified == e.recipients and Role.EXEC_SPONSOR in rec2.notified
    assert blocker_addressed(acct, i, [rec]) and blocker_addressed(acct, i, [rec2])


def test_blocker_not_addressed_without_a_record_or_for_the_wrong_task():
    acct, i, e = setup()
    assert not blocker_addressed(acct, i, [])
    _, rec = apply_action(acct, i, e, ActionKind.NUDGE_OWNER, Role.CSM, AS_OF)
    other = type(rec)(rec.account_id, "ACC-T/other", rec.kind, rec.actor_role, rec.on, rec.notified)
    assert not blocker_addressed(acct, i, [other])


def test_issue_from_another_account_is_rejected():
    acct, i, e = setup()
    other = account([task("q", account="ACC-X")], account_id="ACC-X")
    with pytest.raises(ActionError):
        apply_action(other, i, e, ActionKind.NUDGE_OWNER, Role.CSM, AS_OF)


def test_every_role_can_nudge_and_escalate():
    for role, allowed in ALLOWED_ACTIONS.items():
        assert {ActionKind.NUDGE_OWNER, ActionKind.ESCALATE} <= allowed


def test_h6_actions_are_rejected_outside_the_authorised_account_set():
    acct, i, e = setup()
    with pytest.raises(ActionError):
        apply_action(acct, i, e, ActionKind.NUDGE_OWNER, Role.CUSTOMER_ADMIN, AS_OF, authorized_accounts=frozenset({"ACC-OTHER"}))
    new, _ = apply_action(acct, i, e, ActionKind.PROVIDE_INPUT, Role.CUSTOMER_ADMIN, AS_OF, authorized_accounts=frozenset({acct.account_id}))
    assert next(t for t in new.tasks if t.key == "q").blocker is None
    apply_action(acct, i, e, ActionKind.ESCALATE, Role.CSM, AS_OF, authorized_accounts=None)  # None means unscoped
