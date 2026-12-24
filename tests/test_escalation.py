import pytest

from helpers import AS_OF, account, blocker, task
from onboardws.detection import DetectionRules, Issue, IssueKind, detect_issues
from onboardws.escalation import DEFAULT_THRESHOLDS, EscalationPolicy, SlaState, escalate, escalation_level, recipients_for
from onboardws.models import Role, Segment, Status


def issue(age, kind=IssueKind.BLOCKED, actor=Role.CUSTOMER_ADMIN, owner=Role.CUSTOMER_ADMIN, **clocks):
    """An issue whose primary clock matches its kind; extra clocks (blocked_bdays, idle_bdays, late_bdays) can be added."""
    own = {IssueKind.BLOCKED: "blocked_bdays", IssueKind.NO_PROGRESS: "idle_bdays", IssueKind.OVERDUE: "late_bdays"}.get(kind)
    clocks = {own: age, **clocks} if own else clocks
    return Issue("ACC-T", "ACC-T/a", kind, ("r",), age, owner, "n", actor, kind is not IssueKind.DEPENDENCY_BLOCKED, None, (), "d", **clocks)


@pytest.mark.parametrize("segment", list(Segment))
def test_levels_start_exactly_at_each_threshold(segment):
    th = DEFAULT_THRESHOLDS[segment]
    assert escalation_level(issue(th[0] - 1), segment) == 0
    for level, t in enumerate(th, start=1):
        assert escalation_level(issue(t), segment) == level
        assert escalation_level(issue(t - 1), segment) == level - 1


def test_enterprise_escalates_sooner_than_smb_at_the_same_age():
    assert escalation_level(issue(5), Segment.ENTERPRISE) > escalation_level(issue(5), Segment.SMB)


def test_overdue_escalates_at_half_speed_and_dependency_blocked_never():
    assert escalation_level(issue(6, IssueKind.OVERDUE), Segment.ENTERPRISE) == 2  # effective age 3
    assert escalation_level(issue(100, IssueKind.DEPENDENCY_BLOCKED), Segment.ENTERPRISE) == 0


def test_recipients_accumulate_and_are_unique():
    i = issue(10)
    r1, r2, r3, r4 = (recipients_for(n, i, Segment.ENTERPRISE) for n in (1, 2, 3, 4))
    assert recipients_for(0, i, Segment.ENTERPRISE) == ()
    assert r1 == (Role.CUSTOMER_ADMIN,)
    assert set(r1) < set(r2) < set(r3) < set(r4)
    assert Role.ONBOARDING_MANAGER not in r2 and Role.EXEC_SPONSOR not in r3
    assert len(r4) == len(set(r4))


def test_csm_owned_issue_does_not_duplicate_csm_and_smb_skips_account_exec():
    i = issue(10, IssueKind.NO_PROGRESS, actor=Role.CSM, owner=Role.CSM)
    r = recipients_for(2, i, Segment.SMB)
    assert r == (Role.CSM,)
    assert Role.ACCOUNT_EXEC in recipients_for(2, i, Segment.MID_MARKET)


def test_sla_states_by_level():
    a = account([task("a", status=Status.BLOCKED, blocker=blocker(0))], Segment.ENTERPRISE)
    expect = {0: SlaState.WITHIN, 1: SlaState.AT_RISK, 3: SlaState.BREACHED, 5: SlaState.BREACHED, 8: SlaState.CRITICAL}
    for age, state in expect.items():
        assert escalate(issue(age), a).sla_state is state


def test_next_level_countdown():
    a = account([], Segment.ENTERPRISE)
    e = escalate(issue(1), a)  # level 1, level 2 starts at 3
    assert e.level == 1 and e.next_level_in_bdays == 2
    assert escalate(issue(8), a).next_level_in_bdays is None
    half = escalate(issue(2, IssueKind.OVERDUE), a)  # effective age 1 => level 1; level 2 needs age 6
    assert half.level == 1 and half.next_level_in_bdays == 4
    assert escalate(issue(50, IssueKind.DEPENDENCY_BLOCKED), a).next_level_in_bdays is None


def test_policy_validation():
    with pytest.raises(ValueError):
        EscalationPolicy(thresholds={Segment.SMB: (3, 3, 5, 8)})
    with pytest.raises(ValueError):
        EscalationPolicy(thresholds={Segment.SMB: (0, 3, 5, 8)})


def test_custom_policy_changes_levels():
    p = EscalationPolicy(thresholds={**DEFAULT_THRESHOLDS, Segment.SMB: (1, 2, 3, 4)})
    assert escalation_level(issue(4), Segment.SMB, p) == 4
    assert escalation_level(issue(4), Segment.SMB) == 1


def test_end_to_end_from_detected_issue():
    ts = [task("a", status=Status.BLOCKED, blocker=blocker(14, Role.CUSTOMER_ADMIN))]
    acct = account(ts, Segment.ENTERPRISE)
    (i,) = detect_issues(acct, AS_OF, DetectionRules())
    e = escalate(i, acct)
    assert e.level == 4 and e.sla_state is SlaState.CRITICAL and Role.EXEC_SPONSOR in e.recipients


# ---- Regression tests for review findings H2 and L2 ----

def test_h2_level_never_falls_as_a_task_gets_older_even_when_its_primary_kind_changes():
    """Before the fix a task idle 16 days showed level 4 as overdue, then level 3 when the primary kind flipped to no_progress."""
    seg = Segment.ENTERPRISE
    for idle in range(0, 40):
        # An overdue task that is also idle: the primary kind flips from overdue to no_progress as idle grows.
        kind = IssueKind.OVERDUE if idle < 7 else IssueKind.NO_PROGRESS
        before = escalation_level(issue(16 if kind is IssueKind.OVERDUE else idle, kind, late_bdays=16 + idle, idle_bdays=idle), seg)
        after = escalation_level(issue(16 if kind is IssueKind.OVERDUE else idle + 1, kind, late_bdays=17 + idle, idle_bdays=idle + 1), seg)
        assert after >= before


def test_h2_level_is_monotone_in_every_clock():
    seg = Segment.MID_MARKET
    for kind in (IssueKind.BLOCKED, IssueKind.NO_PROGRESS, IssueKind.OVERDUE):
        levels = [escalation_level(issue(n, kind), seg) for n in range(0, 40)]
        assert levels == sorted(levels)


def test_l2_partial_kind_factor_merges_with_defaults_and_cannot_escalate_dependency_only_issues():
    p = EscalationPolicy(kind_factor={IssueKind.OVERDUE: 1.0})
    assert p.kind_factor[IssueKind.BLOCKED] == EscalationPolicy().kind_factor[IssueKind.BLOCKED]
    assert p.kind_factor[IssueKind.NO_PROGRESS] == EscalationPolicy().kind_factor[IssueKind.NO_PROGRESS]
    with pytest.raises(ValueError):
        EscalationPolicy(kind_factor={IssueKind.DEPENDENCY_BLOCKED: 1.0})
    assert escalation_level(issue(100, IssueKind.DEPENDENCY_BLOCKED), Segment.ENTERPRISE, p) == 0
