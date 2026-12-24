import copy

import pytest

from onboardws.stats import bootstrap_ci, clopper_pearson, median
from onboardws.usability import COLUMNS, ROLES, Truth, account_identified, action_initiated, blocker_removed, parse_csv, root_cause_identified, score, template_csv, template_rows

# Everything below is INVENTED to exercise the arithmetic. It is not data from any participant.
TRUTH = {"A": Truth("ACC-014", "ACC-014/sec_quest", frozenset({"ACC-001", "ACC-002", "ACC-003"})), "B": Truth("ACC-009", "ACC-009/sec_quest", frozenset({"ACC-004", "ACC-005", "ACC-006"}))}


def fake_rows(ws_ok=6, base_secs=1000, ws_secs=500, ws_recall_flags="ACC-001;ACC-002;ACC-003"):
    rows = template_rows()
    for i, r in enumerate(rows):
        for cond in ("baseline", "workspace"):
            t = TRUTH[r[f"{cond}_set"]]
            r[f"{cond}_found_account"], r[f"{cond}_root_cause_task"], r[f"{cond}_action_correct"] = t.account_id, t.task_id, "1"
            r[f"{cond}_seconds_to_action"] = "120"
            r[f"{cond}_review_seconds"] = str(base_secs if cond == "baseline" else ws_secs)
            flagged = ";".join(sorted(t.flagged_accounts))
            r[f"{cond}_review_flagged_accounts"] = flagged
        if i >= ws_ok:
            r["workspace_action_correct"] = "0"
    return rows


def test_template_is_counterbalanced_and_parses_back():
    rows = template_rows()
    assert [r["role"] for r in rows] == list(ROLES) and len(rows) == 6
    assert sum(r["first_condition"] == "baseline" for r in rows) == 3
    assert all({r["baseline_set"], r["workspace_set"]} == {"A", "B"} for r in rows)
    assert {(r["baseline_set"]) for r in rows} == {"A", "B"}
    parsed = parse_csv(template_csv())
    assert len(parsed) == 6 and list(parsed[0]) == COLUMNS and parsed[0]["workspace_seconds_to_action"] == ""


def test_five_of_six_meets_target_and_four_does_not():
    assert score(fake_rows(ws_ok=5), TRUTH)["criterion_1_met"] is True
    r = score(fake_rows(ws_ok=4), TRUTH)
    assert r["workspace_action_initiated"] == 4 and r["criterion_1_met"] is False


def test_interval_for_five_of_six_is_wide():
    lo, hi = score(fake_rows(ws_ok=5), TRUTH)["workspace_action_initiated_ci95"]
    assert lo == pytest.approx(0.359, abs=1e-3) and hi == pytest.approx(0.996, abs=1e-3)


def test_time_limit_boundary_is_inclusive_at_300_seconds():
    row = fake_rows()[0]
    row["workspace_seconds_to_action"] = "300"
    assert action_initiated(row, "workspace", TRUTH[row["workspace_set"]])
    row["workspace_seconds_to_action"] = "301"
    assert not action_initiated(row, "workspace", TRUTH[row["workspace_set"]])
    row["workspace_seconds_to_action"] = ""
    assert not action_initiated(row, "workspace", TRUTH[row["workspace_set"]])


def test_wrong_account_or_task_or_action_is_not_resolved():
    base = fake_rows()[0]
    for field, value in (("workspace_found_account", "ACC-001"), ("workspace_root_cause_task", "ACC-014/other"), ("workspace_action_correct", "0")):
        row = copy.deepcopy(base)
        row[field] = value
        assert not action_initiated(row, "workspace", TRUTH[row["workspace_set"]])


def test_review_reduction_is_median_based_and_excludes_customer_admin():
    r = score(fake_rows(base_secs=1000, ws_secs=700), TRUTH)
    assert r["review_n"] == 5 and r["median_reduction"] == pytest.approx(0.30) and r["criterion_2_met"] is True
    assert "P04" not in r["paired_reductions"]  # P04 is the customer admin
    assert score(fake_rows(base_secs=1000, ws_secs=800), TRUTH)["criterion_2_met"] is False  # 20% is short of 25%


def test_accuracy_guard_blocks_a_fast_but_less_accurate_review():
    rows = fake_rows(base_secs=1000, ws_secs=300)
    for r in rows:
        r["workspace_review_flagged_accounts"] = "ACC-001" if r["workspace_set"] == "A" else "ACC-004"
    out = score(rows, TRUTH)
    assert out["median_reduction"] == pytest.approx(0.7) and out["accuracy_guard_met"] is False and out["criterion_2_met"] is False


def test_sheet_must_have_six_distinct_participants():
    with pytest.raises(ValueError):
        score(fake_rows()[:5], TRUTH)
    rows = fake_rows()
    rows[1]["participant_id"] = rows[0]["participant_id"]
    with pytest.raises(ValueError):
        score(rows, TRUTH)


def test_blank_review_data_reports_not_computable():
    out = score(template_rows() and [dict(r) for r in template_rows()], TRUTH)
    assert out["criterion_1_met"] is False and out["criterion_2_met"] is None


def test_m8_four_outcomes_are_scored_separately():
    """Notification is not removal: an action can be initiated while the blocker is still there."""
    rows = fake_rows()
    out = score(rows, TRUTH)
    assert out["workspace_account_identified"] == 6 and out["workspace_root_cause_identified"] == 6 and out["workspace_action_initiated"] == 6
    assert out["workspace_blocker_removed"] == 0 and out["criterion_1_met"] is True  # endpoint is action initiated
    rows[0]["workspace_blocker_removed"] = "1"
    assert score(rows, TRUTH)["workspace_blocker_removed"] == 1
    row = rows[1]
    t = TRUTH[row["workspace_set"]]
    row["workspace_root_cause_task"] = "ACC-000/other"
    assert account_identified(row, "workspace", t) and not root_cause_identified(row, "workspace", t) and not action_initiated(row, "workspace", t)
    assert not blocker_removed(row, "workspace")


def test_m6_exact_intervals_and_no_bootstrap_interval_at_five_pairs():
    assert clopper_pearson(5, 6) == pytest.approx((0.3588, 0.9958), abs=1e-4)
    assert clopper_pearson(6, 6)[0] == pytest.approx(0.5407, abs=1e-4)
    out = score(fake_rows(base_secs=1000, ws_secs=700), TRUTH)
    assert "median_reduction_ci95" not in out
    lo, hi = out["paired_reduction_range"]
    assert lo == pytest.approx(0.30) and hi == pytest.approx(0.30)
    assert len(out["paired_reductions"]) == 5  # the individual values are reported


def test_clopper_pearson_known_values():
    assert clopper_pearson(5, 6) == pytest.approx((0.3588, 0.9958), abs=1e-4)
    assert clopper_pearson(6, 6)[1] == 1.0 and clopper_pearson(6, 6)[0] == pytest.approx(0.5407, abs=1e-4)
    assert clopper_pearson(0, 6)[0] == 0.0
    with pytest.raises(ValueError):
        clopper_pearson(7, 6)


def test_median_and_bootstrap_are_deterministic():
    assert median([3, 1, 2]) == 2 and median([1, 2, 3, 4]) == 2.5
    vals = [0.2, 0.3, 0.4, 0.5, 0.6]
    assert bootstrap_ci(vals, median, seed=1) == bootstrap_ci(vals, median, seed=1)
    lo, hi = bootstrap_ci(vals, median)
    assert 0.2 <= lo <= hi <= 0.6


# ---- Regression tests for statistics findings L4 and L5 ----

def test_l4_exact_binomial_interval_does_not_overflow_at_large_n():
    lo, hi = clopper_pearson(1000, 2000)
    assert lo == pytest.approx(0.4779, abs=1e-3) and hi == pytest.approx(0.5221, abs=1e-3)
    assert clopper_pearson(0, 5000)[0] == 0.0 and clopper_pearson(5000, 5000)[1] == 1.0


def test_l5_bootstrap_validates_inputs():
    with pytest.raises(ValueError):
        bootstrap_ci([], median)
    with pytest.raises(ValueError):
        bootstrap_ci([1.0], median)
    with pytest.raises(ValueError):
        bootstrap_ci([1.0, 2.0], median, alpha=2)
    with pytest.raises(ValueError):
        bootstrap_ci([1.0, 2.0], median, n=10)
    with pytest.raises(ValueError):
        clopper_pearson(3, 6, alpha=0)
