import random
from dataclasses import replace

import pytest

from onboardws import timemodel as tm
from onboardws.hardset import generate_portfolio
from onboardws.review import review_queue

SEEDS = (1, 2, 3, 4, 5, 6)


@pytest.fixture(scope="module")
def views():
    out = []
    for s in SEEDS:
        p = generate_portfolio(s)
        out.append(tm.views_from_portfolio(p, review_queue(p.dataset.accounts, p.dataset.as_of)))
    return out


def test_every_declared_range_brackets_its_nominal_value_and_params_are_inside():
    tm.validate_ranges()
    d = tm.Params()
    for k, (lo, mode, hi) in tm.RANGES.items():
        assert lo <= getattr(d, k) <= hi and lo <= mode <= hi


def test_l3_invalid_parameters_are_rejected():
    for bad in ({"open_s": -1}, {"scan_s": -0.1}, {"spot_check": 1.5}, {"spot_check": -0.1}, {"investigate_factor": -1}, {"p_hidden": 2}, {"benign_share": -0.2}, {"triage_s": -5}):
        with pytest.raises(ValueError):
            tm.Params(**bad)
    with pytest.raises(ValueError):
        tm.validate_ranges({"spot_check": (0.5, 0.1, 1.0)})


def test_conditions_are_ordered_on_a_real_portfolio(views):
    res = tm.evaluate(views, tm.Params())
    assert res["A"]["reduction_vs_A"] == 0.0
    assert res["B"]["total_s"] == pytest.approx(res["C"]["total_s"])  # rank does not change the total
    assert res["D"]["total_s"] < res["C"]["total_s"] < res["A"]["total_s"]


def test_c2_c3_rank_changes_time_to_the_first_critical_account(views):
    """The first version's model gave identical times for a shuffled queue. Here rank must matter."""
    res = tm.evaluate(views, tm.Params())
    assert res["C"]["first_critical_s"] < res["B"]["first_critical_s"]
    assert res["C"]["found_10min"] > res["B"]["found_10min"]
    shuffled = tm.evaluate([tm.shuffled_rank_views(v, random.Random(5)) for v in views], tm.Params())
    assert shuffled["C"]["first_critical_s"] > res["C"]["first_critical_s"]
    assert shuffled["C"]["found_10min"] < res["C"]["found_10min"]
    assert shuffled["C"]["total_s"] == pytest.approx(res["C"]["total_s"])


def test_c2_c3_reviewer_distrust_case_is_inside_the_ranges_and_defeats_the_target(views):
    """spot-check 50%, factor 1.0, triage 70 s: the first version's model gave a 24.17% reduction, just under target; the rank-aware model gives a much lower figure."""
    p = tm.Params(spot_check=0.5, investigate_factor=1.0, triage_s=70)
    for k in ("spot_check", "investigate_factor", "triage_s"):
        assert tm.RANGES[k][0] <= getattr(p, k) <= tm.RANGES[k][2]
    res = tm.evaluate(views, p)
    assert res["D"]["reduction_vs_A"] < tm.TARGET_REDUCTION and not tm.target_met(res)


def test_c2_c3_ranges_reach_investigate_factor_above_one_and_full_spot_checking():
    assert tm.RANGES["investigate_factor"][2] > 1.0 and tm.RANGES["spot_check"][2] == 1.0


def test_break_evens_exist_where_the_target_flips_and_not_elsewhere(views):
    be = tm.break_even(views, "triage_s")
    assert be is not None and tm.RANGES["triage_s"][0] < be < tm.RANGES["triage_s"][2]
    at = tm.evaluate(views, replace(tm.Params(), triage_s=be))["D"]["reduction_vs_A"]
    assert at == pytest.approx(tm.TARGET_REDUCTION, abs=1e-6)
    bf = tm.break_even(views, "investigate_factor")
    assert bf is not None and bf > 1.0  # a summary that costs more than a manual look still passes up to here


def test_trust_sweep_is_monotone_and_has_a_break_even(views):
    rows = tm.trust_sweep(views, [0, 0.25, 0.5, 0.75, 1.0])
    reds = [r["reduction_D"] for r in rows]
    assert reds == sorted(reds, reverse=True)
    tau = tm.trust_break_even(views)
    assert tau is not None and 0 < tau < 1
    assert tm.evaluate(views, tm.trust_params(tau))["D"]["reduction_vs_A"] == pytest.approx(tm.TARGET_REDUCTION, abs=1e-6)
    with pytest.raises(ValueError):
        tm.trust_params(1.5)


def test_failure_grid_has_both_passing_and_failing_cells(views):
    grid = tm.failure_grid(views, [0.0, 0.5, 1.0], [0.3, 1.0, 1.5])
    assert len(grid) == 9
    assert any(r["target_met"] for r in grid) and any(not r["target_met"] for r in grid)


def test_missed_detections_lower_the_share_of_critical_accounts_found(views):
    clean = tm.evaluate(views, tm.Params())["D"]["found_all"]
    rng = random.Random(1)
    degraded = tm.evaluate([tm.degrade_flags(v, rng, 0.5, 0.0) for v in views], tm.Params())["D"]["found_all"]
    assert degraded < clean


def test_detection_error_table_shape_and_determinism(views):
    a = tm.detection_error_table(views, [0.0, 0.25], [0.0, 0.25], draws=4)
    assert len(a) == 4 and a == tm.detection_error_table(views, [0.0, 0.25], [0.0, 0.25], draws=4)


def test_monte_carlo_is_deterministic_and_wide(views):
    a, b = tm.monte_carlo(views, 60, seed=1), tm.monte_carlo(views, 60, seed=1)
    assert a == b
    red = a["reductions"]
    assert red == sorted(red) and red[0] < tm.TARGET_REDUCTION < red[-1]
    assert 0.0 < a["share_target_met"] < 1.0


def test_percentile_and_triangular_draws():
    assert tm.percentile([1, 2, 3, 4, 5], 50) == 3 and tm.percentile([0, 10], 25) == 2.5
    rng = random.Random(0)
    xs = [tm.tri(rng, 1, 2, 5) for _ in range(500)]
    assert all(1 <= x <= 5 for x in xs)
    with pytest.raises(ValueError):
        tm.percentile([], 50)


def test_tornado_covers_every_parameter(views):
    rows = tm.tornado(views)
    assert {r["parameter"] for r in rows} == set(tm.RANGES) and rows == sorted(rows, key=lambda r: (-r["swing"], r["parameter"]))
