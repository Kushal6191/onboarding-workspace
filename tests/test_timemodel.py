import random

import pytest

from onboardws import timemodel as tm
from onboardws.generate import generate_dataset
from onboardws.views import workspace_queue

F = [
    tm.AccountFeatures("A", n_tasks=10, n_issues=1, flagged=True),
    tm.AccountFeatures("B", n_tasks=10, n_issues=0, flagged=False),
]
P = tm.Params(open_s=10, scan_s=2, investigate_s=100, queue_load_s=5, triage_s=20, investigate_factor=0.5, glance_s=1, spot_check=0.5)


def test_baseline_and_workspace_hand_computed():
    # A: 10 + 20 + 100 = 130; B: 10 + 20 = 30
    assert tm.baseline_seconds(F, P) == 160
    # 5 + A: 20 + 1*100*0.5 = 70 + B: 1 + 0.5*(10+20) = 16
    assert tm.workspace_seconds(F, P) == 91
    assert tm.reduction(F, P) == pytest.approx(1 - 91 / 160)


def test_reduction_can_be_negative_when_workspace_costs_dominate():
    bad = tm.Params(queue_load_s=600, triage_s=300, spot_check=1.0)
    assert tm.reduction(F, bad) < 0


def test_empty_feature_list_gives_zero_reduction():
    assert tm.reduction([], P) == 0.0


def test_triangular_draw_stays_in_range_and_is_seeded():
    rng = random.Random(3)
    xs = [tm.tri(rng, 1, 2, 10) for _ in range(2000)]
    assert min(xs) >= 1 and max(xs) <= 10
    assert tm.tri(random.Random(5), 4, 4, 4) == 4
    assert [tm.tri(random.Random(9), 1, 2, 3)] == [tm.tri(random.Random(9), 1, 2, 3)]


def test_percentile_interpolates_and_validates():
    v = [0.0, 1.0, 2.0, 3.0]
    assert tm.percentile(v, 0) == 0 and tm.percentile(v, 100) == 3 and tm.percentile(v, 50) == 1.5
    with pytest.raises(ValueError):
        tm.percentile([], 50)


def test_monte_carlo_is_deterministic_and_seed_sensitive():
    a = tm.monte_carlo(F, 200, seed=1)
    assert a == tm.monte_carlo(F, 200, seed=1) and a != tm.monte_carlo(F, 200, seed=2)
    assert len(a) == 200


def test_ranges_contain_the_nominal_values():
    nominal = tm.Params()
    for k, (lo, mode, hi) in tm.RANGES.items():
        assert lo <= getattr(nominal, k) <= hi and mode == getattr(nominal, k)


def test_tornado_sorted_by_swing_and_covers_every_parameter():
    rows = tm.tornado(F)
    assert {r["parameter"] for r in rows} == set(tm.RANGES)
    swings = [r["swing"] for r in rows]
    assert swings == sorted(swings, reverse=True)


def test_break_even_hits_the_target_or_reports_none():
    ds = generate_dataset()
    feats = tm.features_from_queue(workspace_queue(ds))
    x = tm.break_even(feats, "spot_check", 0.0, 1.0)
    assert x is not None and tm.reduction(feats, tm.Params(spot_check=x)) == pytest.approx(tm.TARGET_REDUCTION, abs=1e-6)
    assert tm.break_even(feats, "glance_s", 0.0, 5.0) is None  # never reaches the target in this range


def test_flagged_share_sweep_matches_direct_calculation_at_dataset_share():
    ds = generate_dataset()
    feats = tm.features_from_queue(workspace_queue(ds))
    share = sum(f.flagged for f in feats) / len(feats)
    (row,) = tm.flagged_share_sweep(feats, [share])
    assert row["modelled_reduction"] == pytest.approx(tm.reduction(feats, tm.Params()), abs=1e-9)
    more = tm.flagged_share_sweep(feats, [0.2, 1.0])
    assert more[0]["modelled_reduction"] > more[1]["modelled_reduction"]
    with pytest.raises(ValueError):
        tm.flagged_share_sweep(F[:1], [0.5])


def test_scenarios_include_a_losing_case_and_leave_inputs_alone():
    ds = generate_dataset()
    feats = tm.features_from_queue(workspace_queue(ds))
    rows = {r["scenario"]: r["reduction"] for r in tm.scenarios(feats)}
    assert min(rows.values()) < 0 < max(rows.values())
    assert tm.Params().spot_check == 0.10


def test_features_reflect_the_dataset():
    ds = generate_dataset()
    feats = tm.features_from_queue(workspace_queue(ds))
    assert len(feats) == 25 and sum(f.flagged for f in feats) == 7 and sum(f.n_tasks for f in feats) == 305
