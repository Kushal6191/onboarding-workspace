"""The README quotes numbers. Check them against a fresh build so they cannot drift."""

from pathlib import Path

import pytest

from onboardws import timemodel as tm
from onboardws.report import INTERNAL, build

ROOT = Path(__file__).resolve().parent.parent
README = (ROOT / "README.md").read_text()


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return build(tmp_path_factory.mktemp("r"))


def test_headline_numbers_in_readme_match_the_run(built):
    s = {r["ranker"]: r for r in built["rank"]["summary"]}
    t = built["time"]
    nom = t["nominal"]
    mc = t["mc"]["reductions"]
    expected = [
        f"engine {s['engine_queue']['recall_at_3']:.3f}",
        f"oldest-blocker-first {s['oldest_blocker_first']['recall_at_3']:.3f}",
        f"escalation-level-first {s['escalation_level_first']['recall_at_3']:.3f}",
        f"earliest-due-first {s['earliest_due_first']['recall_at_3']:.3f}",
        f"random {s['random_expected']['recall_at_3']:.3f}",
        f"NDCG@5 {s['engine_queue']['ndcg_at_5']:.3f} vs {s['oldest_blocker_first']['ndcg_at_5']:.3f}",
        f"critical miss rate {s['engine_queue']['critical_miss_rate']:.3f} vs {s['oldest_blocker_first']['critical_miss_rate']:.3f}",
        f"{nom['D']['reduction_vs_A'] * 100:.1f}% less time",
        f"the manual scan finds {nom['A']['found_all'] * 100:.1f}%",
        f"{t['break_even']['triage_s']:.0f} s per flagged account",
        f"{t['break_even']['investigate_factor']:.2f} times",
        f"{t['trust_break_even']:.2f} on a 0 to 1 scale",
        f"it is {t['reviewer_case']['D']['reduction_vs_A'] * 100:.1f}%",
        f"{t['mc']['share_target_met'] * 100:.1f}% of draws",
        f"{tm.percentile(mc, 2.5) * 100:.1f}% to {tm.percentile(mc, 97.5) * 100:.1f}%",
        f"unranked {nom['B']['first_critical_s'] / 60:.1f} min, ranked {nom['C']['first_critical_s'] / 60:.1f} min, ranked with summaries {nom['D']['first_critical_s'] / 60:.1f} min, manual scan {nom['A']['first_critical_s'] / 60:.1f} min",
        f"puts the ranked list at {t['shuffled']['C']['first_critical_s'] / 60:.1f} min",
        f"{built['det_hard']['account']['fp']} false flags in {built['det_hard']['account']['n']} accounts",
        f"precision 0.{str(round(built['det_hard']['account']['precision'], 3))[2:]}",
        f"0 of {built['rank']['critical_total']} critical accounts left unflagged" if built["rank"]["unflagged"] == 0 else "UNFLAGGED",
    ]
    for e in expected:
        assert e in README, e


def test_readme_walkthrough_numbers_match_the_run(built):
    from onboardws.report import _wsum

    runs = built["wh"]["runs"]
    ex_b, ex_w = _wsum(runs, "baseline", "exhaustive"), _wsum(runs, "workspace", "exhaustive")
    fm_b, fm_w = _wsum(runs, "baseline", "first_match"), _wsum(runs, "workspace", "first_match")
    bd_b, bd_w = _wsum(runs, "baseline", "bounded"), _wsum(runs, "workspace", "bounded")
    runs_n = ex_b["runs"]
    assert f"baseline {ex_b['mean_screens']:.1f} screens on average, workspace {ex_w['mean_screens']:.1f}" in README
    assert f"in {ex_b['action_initiated']} of {runs_n} runs" in README and ex_b["action_initiated"] == ex_w["action_initiated"]
    assert f"{fm_b['action_initiated']} of {runs_n} (baseline) and {fm_w['action_initiated']} of {runs_n} (workspace)" in README
    assert f"{bd_b['action_initiated']} of {runs_n} and {bd_w['action_initiated']} of {runs_n}" in README
    assert f"{fm_w['action_initiated']} of {runs_n} against {fm_b['action_initiated']} of {runs_n}" in README
    assert all(r["blocker_removed"] == 0 for r in runs if r["persona_id"] in INTERNAL)


def test_l6_readme_states_account_task_and_rank_for_each_set(built):
    a, b = built["demo"]
    for s in (a, b):
        assert f"`{s['seeded_task']}` on {s['ds'].seeded.account_id} ranks {s['seeded_rank']} of 25" in README
    assert "ranks first in both sets" not in README.lower()


def test_readme_states_the_honesty_points():
    for needle in ("No usability test has been run with any human", "predefined targets", "not pre-registered", "Unmeasured", "I have not imported", "does not beat oldest-blocker-first", "withdrawn"):
        assert needle in README


def test_author_name_is_consistent():
    assert "Author: Kushal Swaraj Ankush" in README
    assert "Kushal Swaraj Ankush" in (ROOT / "LICENSE").read_text()
    assert "Kushal Swaraj Ankush" in (ROOT / "pyproject.toml").read_text()
    for f in (ROOT / "README.md", ROOT / "LICENSE", ROOT / "pyproject.toml"):
        assert "Ankush Swaraj" not in f.read_text()
