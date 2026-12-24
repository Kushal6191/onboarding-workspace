"""Regression tests: one per confirmed finding of the independent review of the first version.

Each test builds the situation that reproduced the problem and asserts the corrected behaviour.
"""

from datetime import timedelta

import pytest

from helpers import AS_OF, account, blocker, task
from onboardws.checklist import (
    DependencyCycleError,
    derive_states,
    downstream,
    impeded_downstream,
    ready_since,
    role_checklist,
    validate_dependencies,
)
from onboardws.detection import detect_issues
from onboardws.escalation import escalate
from onboardws.models import Role, Segment, Status
from onboardws.review import Tier, go_live_late_bdays, headline, next_action, review_account, review_queue

D = lambda n: AS_OF - timedelta(days=n)


def test_h1_primary_issue_is_the_most_escalated_and_act_never_says_no_action():
    """A young blocker with eight downstream tasks outscored an overdue level-4 task, so ACT showed an owner reminder."""
    ts = [task("a", status=Status.BLOCKED, blocker=blocker(1), role=Role.CUSTOMER_ADMIN)] + [task(f"d{i}", ["a"]) for i in range(8)]
    ts += [task("b", status=Status.IN_PROGRESS, due=D(30), last_update=D(0))]
    r = review_account(account(ts, Segment.ENTERPRISE), AS_OF)
    levels = [s.escalation.level for s in r.issues]
    assert r.tier is Tier.ACT and levels == sorted(levels, reverse=True)
    assert r.issues[0].issue.task_id.endswith("/b") and r.issues[0].escalation.level == max(levels)
    assert "no action" not in next_action(r).lower()
    assert r.issues[0].issue.task_id.split("/")[1] in headline(r) or "overdue" in headline(r).lower()


def test_h3_a_missed_go_live_with_fresh_tasks_is_not_green_and_has_an_action():
    ts = [task("first_value", status=Status.IN_PROGRESS, last_update=AS_OF)]
    r = review_account(account(ts, go_live=D(30)), AS_OF)
    assert r.go_live_missed and r.go_live_late_bdays >= 20
    assert r.tier is not Tier.OK and r.health_band != "green" and r.priority > 0
    assert "go-live" in headline(r).lower() and "no action" not in next_action(r).lower()
    assert go_live_late_bdays(account(ts, go_live=D(-30)), AS_OF) is None  # not late: no go-live risk


def test_h3_go_live_only_accounts_rank_above_clean_accounts():
    late = account([task("first_value", status=Status.IN_PROGRESS)], go_live=D(30), account_id="ACC-L")
    clean = account([task("first_value", status=Status.IN_PROGRESS)], account_id="ACC-C")
    q = review_queue([clean, late], AS_OF)
    assert q[0].review.account.account_id == "ACC-L" and q[0].review.tier is not Tier.OK and q[1].review.tier is Tier.OK


def test_h4_a_newly_actionable_task_is_not_aged_from_its_old_last_update():
    """b was last touched 30 days ago but only became actionable today, when its dependency completed."""
    ts = [task("a", status=Status.DONE, last_update=AS_OF), task("b", ["a"], status=Status.TODO, last_update=D(30))]
    a = account(ts)
    assert detect_issues(a, AS_OF) == []
    by_id = {t.task_id: t for t in a.tasks}
    assert ready_since(by_id["ACC-T/b"], by_id) == AS_OF


def test_h4_clock_starts_at_actionability_so_an_old_update_does_not_jump_to_level_4():
    ts = [task("a", status=Status.DONE, last_update=D(3)), task("b", ["a"], status=Status.TODO, last_update=D(40))]
    a = account(ts, Segment.ENTERPRISE)
    # a became done 3 days ago; counted from then, b has been idle 3 business days at most, below the 5-day rule.
    assert [i for i in detect_issues(a, AS_OF) if i.task_id.endswith("/b")] == []
    ts2 = [task("a", status=Status.DONE, last_update=D(8)), task("b", ["a"], status=Status.TODO, last_update=D(40))]
    (i,) = [i for i in detect_issues(account(ts2, Segment.ENTERPRISE), AS_OF) if i.task_id.endswith("/b")]
    assert i.idle_bdays < 8 and escalate(i, account(ts2, Segment.ENTERPRISE)).level < 4  # the old last_update gave 21 days, level 4


def test_m1_a_single_old_blocker_can_turn_the_account_red():
    for age in (30, 60, 200):
        r = review_account(account([task("a", status=Status.BLOCKED, blocker=blocker(age)), task("b", ["a"]), task("c", ["b"]), task("d", ["c"])]), AS_OF)
        assert r.health_band == "red"


def test_m1_a_young_blocker_alone_is_not_red():
    r = review_account(account([task("a", status=Status.BLOCKED, blocker=blocker(1))], Segment.SMB), AS_OF)
    assert r.health_band != "red"


def test_m2_downstream_does_not_pass_through_completed_tasks():
    ts = [task("r", status=Status.BLOCKED, blocker=blocker(5)), task("d", ["r"], status=Status.DONE), task("x", ["d"])]
    assert "ACC-T/x" not in downstream(ts, "ACC-T/r") and "ACC-T/d" not in downstream(ts, "ACC-T/r")
    assert "ACC-T/x" in downstream(ts, "ACC-T/r", only_open=False)
    assert impeded_downstream(ts, "ACC-T/r") == []


def test_m2_impeded_downstream_counts_only_waiting_tasks():
    ts = [task("r", status=Status.BLOCKED, blocker=blocker(5)), task("w", ["r"]), task("v", ["w"])]
    assert set(impeded_downstream(ts, "ACC-T/r")) == {"ACC-T/w", "ACC-T/v"}
    assert all(derive_states(ts)[t].value.startswith("waiting") for t in ("ACC-T/w", "ACC-T/v"))


def test_m3_all_equal_roots_are_kept_and_the_primary_is_chosen_by_severity_not_name():
    ts = [
        task("b", status=Status.BLOCKED, blocker=blocker(10)),
        task("a", status=Status.BLOCKED, blocker=blocker(2)),
        task("c", ["a", "b"], due=D(20)),
    ]
    (dep,) = [i for i in detect_issues(account(ts), AS_OF) if not i.root_cause]
    assert set(dep.upstream_task_ids) == {"ACC-T/a", "ACC-T/b"}
    assert dep.upstream_task_id == "ACC-T/b"  # the older blocker, not the alphabetically first
    r = review_account(account(ts), AS_OF)
    assert len(r.impacted_task_ids) == len(set(r.impacted_task_ids))  # an impacted task is counted once


def test_m4_customer_admin_sees_requests_waiting_on_them():
    ts = [task("q", role=Role.CSM, status=Status.BLOCKED, blocker=blocker(5, Role.CUSTOMER_ADMIN))]
    items = role_checklist(account(ts), Role.CUSTOMER_ADMIN, AS_OF)
    assert len(items) == 1 and items[0].relationship == "requested" and items[0].action_needed
    assert "requested from you" in items[0].note.lower()
    assert [i.relationship for i in role_checklist(account(ts), Role.CSM, AS_OF)] == ["owned"]


def test_l1_cycle_error_names_only_tasks_on_the_loop():
    with pytest.raises(DependencyCycleError) as e:
        validate_dependencies([task("a", ["b"]), task("b", ["a"]), task("c", ["b"])])
    msg = str(e.value)
    assert "ACC-T/a" in msg and "ACC-T/b" in msg and "ACC-T/c" not in msg


def test_benign_exceptions_are_not_flagged():
    """C4: a customer-requested pause, an approved extension and a stale status are not stalls or overdue tasks."""
    paused = task("p", status=Status.IN_PROGRESS, last_update=D(20))
    paused = paused.__class__(**{**paused.__dict__, "paused_until": AS_OF + timedelta(days=5)})
    assert detect_issues(account([paused]), AS_OF) == []
    late = task("e", status=Status.IN_PROGRESS, due=D(20), last_update=D(0))
    assert detect_issues(account([late]), AS_OF)
    extended = late.__class__(**{**late.__dict__, "extended_due": AS_OF + timedelta(days=10)})
    assert detect_issues(account([extended]), AS_OF) == []
    stale = [task("s", status=Status.TODO, last_update=D(20)), task("t", ["s"], status=Status.DONE, last_update=D(2))]
    assert [i for i in detect_issues(account(stale), AS_OF) if i.task_id.endswith("/s")] == []


def test_review_queue_accepts_a_timezone_aware_datetime():
    from datetime import datetime
    from zoneinfo import ZoneInfo

    a = account([task("a", status=Status.BLOCKED, blocker=blocker(5))])
    q1 = review_queue([a], AS_OF)
    q2 = review_queue([a], datetime(2026, 11, 2, 12, 0, tzinfo=ZoneInfo("America/New_York")))
    assert q1[0].review.issues[0].issue.age_bdays == q2[0].review.issues[0].issue.age_bdays
