from datetime import timedelta

import pytest

from helpers import AS_OF, account, blocker, task
from onboardws.detection import DetectionRules, IssueKind, detect_issues
from onboardws.models import Role, Status


def days(n):
    return AS_OF - timedelta(days=n)


def test_clean_account_has_no_issues():
    ts = [task("a", status=Status.DONE), task("b", ["a"], status=Status.IN_PROGRESS, last_update=AS_OF)]
    assert detect_issues(account(ts), AS_OF) == []


def test_empty_account_has_no_issues():
    assert detect_issues(account([]), AS_OF) == []


def test_blocked_task_age_counts_business_days_from_blocker_start():
    ts = [task("a", status=Status.BLOCKED, blocker=blocker(14, Role.CUSTOMER_ADMIN, "no answer"))]
    (i,) = detect_issues(account(ts), AS_OF)
    assert i.kind is IssueKind.BLOCKED and i.age_bdays == 10  # 14 calendar days from a Monday back to a Monday
    assert i.actor_role is Role.CUSTOMER_ADMIN and i.detail == "no answer" and i.root_cause


def test_no_progress_boundary_is_inclusive_at_n_business_days():
    # Monday review: Monday a week ago is 5 business days back; the Tuesday after is 4.
    ts_hit = [task("a", status=Status.IN_PROGRESS, last_update=days(7))]
    ts_miss = [task("a", status=Status.IN_PROGRESS, last_update=days(6))]
    assert [i.kind for i in detect_issues(account(ts_hit), AS_OF)] == [IssueKind.NO_PROGRESS]
    assert detect_issues(account(ts_miss), AS_OF) == []


def test_rules_are_configurable():
    ts = [task("a", status=Status.IN_PROGRESS, last_update=days(3))]  # Friday: 1 business day
    assert detect_issues(account(ts), AS_OF) == []
    assert len(detect_issues(account(ts), AS_OF, DetectionRules(no_progress_days=1))) == 1
    with pytest.raises(ValueError):
        DetectionRules(no_progress_days=0)


def test_overdue_needs_grace_period_and_is_separate_from_stall():
    on_time = [task("a", status=Status.IN_PROGRESS, due=days(4), last_update=AS_OF)]  # Thursday: 2 bdays
    late = [task("a", status=Status.IN_PROGRESS, due=days(5), last_update=AS_OF)]  # Wednesday: 3 bdays
    assert detect_issues(account(on_time), AS_OF) == []
    (i,) = detect_issues(account(late), AS_OF)
    assert i.kind is IssueKind.OVERDUE and i.age_bdays == 3


def test_stalled_and_overdue_task_yields_one_issue_with_both_reasons():
    ts = [task("a", status=Status.IN_PROGRESS, due=days(14), last_update=days(14))]
    issues = detect_issues(account(ts), AS_OF)
    assert len(issues) == 1
    assert issues[0].kind is IssueKind.NO_PROGRESS and len(issues[0].reasons) == 2


def test_ready_but_not_started_task_can_stall():
    ts = [task("a", status=Status.TODO, last_update=days(14))]
    assert detect_issues(account(ts), AS_OF)[0].kind is IssueKind.NO_PROGRESS


def test_done_tasks_are_never_flagged_even_if_old():
    ts = [task("a", status=Status.DONE, due=days(90), last_update=days(90))]
    assert detect_issues(account(ts), AS_OF) == []


def test_downstream_impact_and_dependency_blocked_secondary_issue():
    ts = [
        task("a", status=Status.BLOCKED, blocker=blocker(14)),
        task("b", ["a"], due=days(10)),
        task("c", ["b"], due=days(1)),
    ]
    issues = detect_issues(account(ts), AS_OF)
    roots = [i for i in issues if i.root_cause]
    secondary = [i for i in issues if not i.root_cause]
    assert [r.task_id for r in roots] == ["ACC-T/a"]
    assert roots[0].impacted_task_ids == ("ACC-T/b", "ACC-T/c")
    assert [s.task_id for s in secondary] == ["ACC-T/b"]  # c is not yet past due by the grace period
    assert secondary[0].kind is IssueKind.DEPENDENCY_BLOCKED and secondary[0].upstream_task_id == "ACC-T/a"
    assert secondary[0].age_bdays == roots[0].age_bdays


def test_waiting_task_without_an_upstream_issue_is_not_flagged():
    ts = [task("a", status=Status.IN_PROGRESS, last_update=AS_OF), task("b", ["a"], due=days(20))]
    assert detect_issues(account(ts), AS_OF) == []


def test_future_dated_update_is_not_an_issue():
    ts = [task("a", status=Status.IN_PROGRESS, last_update=AS_OF + timedelta(days=3))]
    assert detect_issues(account(ts), AS_OF) == []


def test_blocked_without_blocker_record_falls_back_to_last_update():
    ts = [task("a", status=Status.BLOCKED, last_update=days(7))]
    (i,) = detect_issues(account(ts), AS_OF)
    assert i.age_bdays == 5 and "without a reason" in i.detail and i.actor_role is Role.CSM


def test_issues_sorted_roots_first_then_oldest():
    ts = [
        task("x", status=Status.IN_PROGRESS, last_update=days(8)),
        task("y", status=Status.BLOCKED, blocker=blocker(30)),
        task("z", ["y"], due=days(10)),
    ]
    out = detect_issues(account(ts), AS_OF)
    assert [i.task_id for i in out] == ["ACC-T/y", "ACC-T/x", "ACC-T/z"]
