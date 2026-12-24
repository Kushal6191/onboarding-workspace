from onboardws.detection_eval import HAND_CASES, evaluate_hand_cases, evaluate_portfolios
from onboardws.hardset import generate_portfolio


def test_c4_hand_cases_cover_positive_negative_and_benign_exceptions():
    names = " ".join(c.name for c in HAND_CASES).lower()
    for needle in ("pause", "extension", "unblocked", "stale", "friday", "newly"):
        assert needle in names, needle
    assert any(c.flagged for c in HAND_CASES) and any(not c.flagged for c in HAND_CASES)
    assert len(HAND_CASES) >= 20


def test_c4_hand_case_results_agree_with_the_labels_and_report_both_levels():
    r = evaluate_hand_cases()
    assert r["disagreements"] == []
    for level in ("task", "account"):
        assert {"n", "tp", "fp", "fn", "tn", "precision", "recall"} <= set(r[level])
        assert r[level]["tp"] > 0 and r[level]["tn"] > 0  # both classes are present
    assert r["task"]["n"] > r["account"]["n"]


def test_c4_hard_set_reports_false_flags_honestly():
    ps = [generate_portfolio(s) for s in (1, 2, 3, 4)]
    r = evaluate_portfolios(ps)
    assert r["account"]["n"] == 100 and r["account"]["recall"] == 1.0
    assert r["account"]["fp"] > 0 and r["account"]["precision"] < 1.0  # stale statuses with no dependent started are false flags
    assert r["planted_task"]["fn"] == 0
    assert set(r["flag_rate_by_scenario"]) >= {"benign_pause", "benign_extension", "clean"}
    assert r["flag_rate_by_scenario"]["benign_pause"] == 0.0 and r["flag_rate_by_scenario"]["benign_extension"] == 0.0


def test_the_seven_planted_issues_of_each_demonstration_set_stay_regression_fixtures():
    from onboardws.generate import SEED_A, SEED_B, generate_dataset
    from onboardws.report import detection_check
    from onboardws.views import workspace_queue

    for seed, bi in ((SEED_A, 14), (SEED_B, 9)):
        ds = generate_dataset(seed, blocker_index=bi)
        d = detection_check(ds, workspace_queue(ds))
        assert d == {"planted": 7, "detected": 7, "missed": [], "extra": []}
