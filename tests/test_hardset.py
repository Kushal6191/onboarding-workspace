import ast
import inspect

import pytest

from onboardws import hardset
from onboardws.hardset import (
    HARD_SEEDS,
    RANKERS,
    SCENARIOS,
    account_grade,
    evaluate_portfolio,
    generate_portfolio,
    golive_grade,
    metrics_for_order,
    ndcg_at_k,
    task_grade,
    unflagged_critical,
)
from onboardws.review import review_queue


@pytest.fixture(scope="module")
def p1():
    return generate_portfolio(1)


def test_forty_portfolios_of_twenty_five_accounts_and_twenty_scenarios():
    assert HARD_SEEDS == tuple(range(1, 41)) and len(SCENARIOS) == 20
    assert len({s.name for s in SCENARIOS}) == 20


def test_c1_portfolios_are_deterministic_and_differ_by_seed(p1):
    assert generate_portfolio(1).dataset == p1.dataset and generate_portfolio(1).labels == p1.labels
    assert generate_portfolio(2).dataset != p1.dataset
    assert len(p1.dataset.accounts) == 25


def test_c1_portfolio_has_competing_critical_accounts_not_a_single_planted_one(p1):
    assert len(p1.critical_ids) >= 4
    scen = {p1.labels[a].scenario for a in p1.critical_ids}
    assert {"crit_ent_security", "crit_mm_data", "crit_smb_data", "crit_two_blockers"} <= scen


def test_c1_a_lower_segment_critical_account_exists_and_segment_is_ignored_by_the_rubric():
    assert task_grade("blocked", 12, True) == 3  # no segment argument at all
    assert "segment" not in inspect.signature(task_grade).parameters and "arr" not in inspect.signature(task_grade).parameters


def test_c1_rubric_functions_do_not_call_engine_code():
    """The relevance grades are defined by durations only. The rubric functions must not reach the engine."""
    engine_names = {"detect_issues", "escalate", "review_account", "review_queue", "issue_score", "escalation_level", "go_live_late_bdays"}
    for fn in (hardset.task_grade, hardset.golive_grade, hardset.account_grade):
        tree = ast.parse(inspect.getsource(fn).lstrip())
        called = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
        assert not (called & engine_names), (fn.__name__, called & engine_names)


def test_rubric_values_match_the_written_document():
    assert [task_grade("blocked", d, True) for d in (0, 1, 4, 5, 9, 10)] == [0, 1, 1, 2, 2, 3]
    assert [task_grade("stalled", d, True) for d in (4, 5, 10)] == [0, 2, 3]
    assert [task_grade("late_active", d, False) for d in (2, 3)] == [0, 1]
    assert all(task_grade(k, 30, True) == 0 for k in ("paused", "extended", "stale_done", "unblocked"))
    assert [golive_grade(d) for d in (0, 1, 5, 10)] == [0, 1, 2, 3]
    assert account_grade([2, 2]) == 3 and account_grade([2]) == 2 and account_grade([1, 1]) == 1 and account_grade([], 2) == 2


def test_c4_benign_look_alikes_are_graded_zero(p1):
    benign = [l for l in p1.labels.values() if l.scenario.startswith("benign")]
    assert len(benign) == 6
    assert all(l.grade == 0 or l.golive_late_bdays > 0 for l in benign)


def test_metrics_on_known_orders():
    from onboardws.hardset import AccountLabel

    labels = {k: AccountLabel(k, "x", g, (), 0) for k, g in {"a": 3, "b": 3, "c": 1, "d": 0, "e": 0, "f": 3}.items()}
    perfect = metrics_for_order(["a", "b", "f", "c", "d", "e"], labels)
    worst = metrics_for_order(["d", "e", "c", "a", "b", "f"], labels)
    assert perfect["recall_at_3"] == 1.0 and perfect["critical_miss_rate"] == 0.0 and perfect["ndcg_at_5"] == pytest.approx(1.0)
    assert worst["recall_at_3"] == 0.0 and worst["critical_miss_rate"] == pytest.approx(1 / 3) and worst["ndcg_at_5"] < 0.5
    assert ndcg_at_k([0, 0], [0, 0]) == 1.0


def test_c1_baselines_and_engine_are_evaluated_and_random_is_worst(p1):
    res = evaluate_portfolio(p1)
    assert set(res) == set(RANKERS) | {"random_expected"}
    assert res["engine_queue"]["recall_at_3"] > res["random_expected"]["recall_at_3"]
    assert res["engine_queue"]["ndcg_at_5"] > res["earliest_due_first"]["ndcg_at_5"]
    assert evaluate_portfolio(p1) == res  # deterministic


def test_no_critical_account_is_left_at_tier_ok(p1):
    q = review_queue(p1.dataset.accounts, p1.dataset.as_of)
    assert unflagged_critical(p1, q) == []
