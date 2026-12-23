import copy

import pytest

from onboardws.stats import bootstrap_ci, clopper_pearson, median
from onboardws.usability import COLUMNS, ROLES, Truth, parse_csv, resolved, score, template_csv, template_rows

# Everything below is INVENTED to exercise the arithmetic. It is not data from any participant.
TRUTH = {"A": Truth("ACC-014", "ACC-014/sec_quest", frozenset({"ACC-001", "ACC-002", "ACC-003"})), "B": Truth("ACC-009", "ACC-009/sec_quest", frozenset({"ACC-004", "ACC-005", "ACC-006"}))}


def fake_rows(ws_ok=6, base_secs=1000, ws_secs=500, ws_recall_flags="ACC-001;ACC-002;ACC-003"):
    rows = template_rows()
    for i, r in enumerate(rows):
        for cond in ("baseline", "workspace"):
            t = TRUTH[r[f"{cond}_set"]]
            r[f"{cond}_found_account"], r[f"{cond}_root_cause_task"], r[f"{cond}_action_correct"] = t.account_id, t.task_id, "1"
            r[f"{cond}_seconds_to_resolve"] = "120"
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
    assert len(parsed) == 6 and list(parsed[0]) == COLUMNS and parsed[0]["workspace_seconds_to_resolve"] == ""


def test_five_of_six_meets_target_and_four_does_not():
    assert score(fake_rows(ws_ok=5), TRUTH)["criterion_1_met"] is True
    r = score(fake_rows(ws_ok=4), TRUTH)
    assert r["workspace_resolved"] == 4 and r["criterion_1_met"] is False


def test_interval_for_five_of_six_is_wide():
    lo, hi = score(fake_rows(ws_ok=5), TRUTH)["workspace_resolved_ci95"]
    assert lo == pytest.approx(0.359, abs=1e-3) and hi == pytest.approx(0.996, abs=1e-3)


def test_time_limit_boundary_is_inclusive_at_300_seconds():
    row = fake_rows()[0]
    row["workspace_seconds_to_resolve"] = "300"
    assert resolved(row, "workspace", TRUTH[row["workspace_set"]])
    row["workspace_seconds_to_resolve"] = "301"
    assert not resolved(row, "workspace", TRUTH[row["workspace_set"]])
    row["workspace_seconds_to_resolve"] = ""
    assert not resolved(row, "workspace", TRUTH[row["workspace_set"]])


def test_wrong_account_or_task_or_action_is_not_resolved():
    base = fake_rows()[0]
    for field, value in (("workspace_found_account", "ACC-001"), ("workspace_root_cause_task", "ACC-014/other"), ("workspace_action_correct", "0")):
        row = copy.deepcopy(base)
        row[field] = value
        assert not resolved(row, "workspace", TRUTH[row["workspace_set"]])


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
