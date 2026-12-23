from datetime import timedelta

from helpers import AS_OF, account, blocker, task
from onboardws.detection import DetectionRules
from onboardws.models import Segment, Status
from onboardws.review import QueueWeights, Tier, health_band, review_account, review_queue


def blocked_account(aid, days_ago, segment=Segment.ENTERPRISE):
    ts = [task("a", account=aid, status=Status.BLOCKED, blocker=blocker(days_ago)), task("b", ["a"], account=aid)]
    return account(ts, segment, account_id=aid)


def test_queue_orders_by_priority_and_includes_clean_accounts():
    clean = account([task("a", account="ACC-1", status=Status.IN_PROGRESS)], account_id="ACC-1")
    q = review_queue([clean, blocked_account("ACC-2", 7), blocked_account("ACC-3", 28)], AS_OF)
    assert [i.review.account.account_id for i in q] == ["ACC-3", "ACC-2", "ACC-1"]
    assert [i.rank for i in q] == [1, 2, 3]
    assert q[-1].review.tier is Tier.OK and q[-1].headline == "No issues" and q[-1].next_action == "None"


def test_ties_break_on_account_id_regardless_of_input_order():
    a, b = blocked_account("ACC-9", 14), blocked_account("ACC-2", 14)
    assert [i.review.account.account_id for i in review_queue([a, b], AS_OF)] == ["ACC-2", "ACC-9"]
    assert [i.review.account.account_id for i in review_queue([b, a], AS_OF)] == ["ACC-2", "ACC-9"]


def test_priority_rises_with_age_and_segment_weight():
    young, old = review_account(blocked_account("A", 7), AS_OF), review_account(blocked_account("A", 21), AS_OF)
    assert old.priority > young.priority
    ent, smb = review_account(blocked_account("A", 14), AS_OF), review_account(blocked_account("A", 14, Segment.SMB), AS_OF)
    assert ent.priority > smb.priority


def test_tiers_watch_vs_act():
    watch = review_account(blocked_account("A", 3, Segment.SMB), AS_OF)  # 1 business day, below SMB level 1
    act = review_account(blocked_account("A", 14), AS_OF)
    assert watch.tier is Tier.WATCH and act.tier is Tier.ACT


def test_health_decreases_with_issue_severity_and_is_bounded():
    clean = review_account(account([task("a", status=Status.DONE)]), AS_OF)
    bad = review_account(blocked_account("A", 60), AS_OF)
    assert clean.health_score == 100 and clean.health_band == "green"
    mild = review_account(blocked_account("A", 3, Segment.SMB), AS_OF)
    assert bad.health_score < mild.health_score < clean.health_score
    many = account([task(f"t{i}", status=Status.BLOCKED, blocker=blocker(60)) for i in range(6)])
    assert review_account(many, AS_OF).health_score == 0 and review_account(many, AS_OF).health_band == "red"
    assert health_band(80) == "green" and health_band(79) == "amber" and health_band(49) == "red"


def test_empty_account_is_ok():
    r = review_account(account([]), AS_OF)
    assert r.tier is Tier.OK and r.n_tasks == 0 and r.health_score == 100 and not r.go_live_missed


def test_go_live_missed_adds_priority_only_when_first_value_not_done():
    late = account([task("a", status=Status.BLOCKED, blocker=blocker(14)), task("first_value", ["a"])], go_live=AS_OF - timedelta(days=1))
    on_time = account([task("a", status=Status.BLOCKED, blocker=blocker(14)), task("first_value", ["a"])])
    assert review_account(late, AS_OF).go_live_missed and not review_account(on_time, AS_OF).go_live_missed
    assert review_account(late, AS_OF).priority > review_account(on_time, AS_OF).priority
    done = account([task("first_value", status=Status.DONE)], go_live=AS_OF - timedelta(days=30))
    assert not review_account(done, AS_OF).go_live_missed


def test_weights_change_the_ranking():
    stalled = account([task("a", account="S", status=Status.IN_PROGRESS, last_update=AS_OF - timedelta(days=28))], Segment.ENTERPRISE, account_id="S")
    blocked = blocked_account("B", 7, Segment.ENTERPRISE)
    default = review_queue([stalled, blocked], AS_OF)
    heavy = review_queue([stalled, blocked], AS_OF, weights=QueueWeights(kind=((QueueWeights().kind[0][0], 0.1), (QueueWeights().kind[1][0], 20.0), (QueueWeights().kind[2][0], 1.0))))
    assert default[0].review.account.account_id == "B"
    assert heavy[0].review.account.account_id == "S"


def test_headline_names_cause_and_downstream_count():
    r = review_queue([blocked_account("A", 14)], AS_OF)[0]
    assert "blocked for 10 business days" in r.headline and "1 downstream task held up" in r.headline and "waiting on customer admin" in r.headline


def test_review_does_not_mutate_accounts():
    from copy import deepcopy

    accts = [blocked_account("ACC-1", 14), blocked_account("ACC-2", 7, Segment.SMB)]
    before = deepcopy(accts)
    review_queue(accts, AS_OF)
    assert accts == before


def test_queue_at_an_instant_uses_each_accounts_local_date():
    from datetime import datetime, timezone

    stale = lambda tz, aid: account(
        [task("a", account=aid, status=Status.IN_PROGRESS, last_update=AS_OF - timedelta(days=3))],  # last updated Friday
        Segment.ENTERPRISE,
        account_id=aid,
    )
    ny, kol = stale("America/New_York", "ACC-NY"), stale("Asia/Kolkata", "ACC-KO")
    ny = type(ny)(**{**ny.__dict__, "timezone": "America/New_York"})
    kol = type(kol)(**{**kol.__dict__, "timezone": "Asia/Kolkata"})
    # Sunday 23:30 UTC is still Sunday in New York and already Monday in Kolkata.
    instant = datetime(2026, 11, 1, 23, 30, tzinfo=timezone.utc)
    q = {i.review.account.account_id: i for i in review_queue([ny, kol], instant, rules=DetectionRules(no_progress_days=1))}
    assert q["ACC-NY"].review.tier is Tier.OK  # Friday to Sunday is zero business days
    assert q["ACC-KO"].review.tier is not Tier.OK  # Friday to Monday is one


def test_account_without_a_first_value_task_never_counts_as_missing_go_live():
    late = account([task("a", status=Status.IN_PROGRESS)], go_live=AS_OF - timedelta(days=30))
    assert not review_account(late, AS_OF).go_live_missed
