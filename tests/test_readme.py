"""The README quotes numbers. Check them against a fresh build so they cannot drift."""

from pathlib import Path

import pytest

from onboardws import timemodel as tm
from onboardws.report import build

README = (Path(__file__).resolve().parent.parent / "README.md").read_text()


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return build(tmp_path_factory.mktemp("r"))


def test_headline_numbers_in_readme_match_the_run(built):
    a, b = built["sets"]
    mc = a["mc"]
    scen = {s["scenario"]: s["reduction"] for s in a["scenarios"]}
    expected = [
        f"{built['nominal'] * 100:.1f}%",
        f"{tm.percentile(mc, 2.5) * 100:.1f}% to {tm.percentile(mc, 97.5) * 100:.1f}%",
        f"{a['breakeven']['spot_check'] * 100:.1f}% of unflagged",
        f"{scen['Reviewer re-checks every unflagged account the baseline way (spot_check 1.0)'] * 100:.1f}%",
        f"{scen['Adversarial corner: baseline costs at low, workspace costs at high'] * 100:.1f}%",
        f"{a['robust']['rank_1']} of {a['robust']['draws']}",
        f"{a['detect']['detected']} of {a['detect']['planted']}",
    ]
    for e in expected:
        assert e in README, e
    for s in (a, b):
        res = {c: sum(w.success for w in s["walks"] if w.condition == c) for c in ("baseline", "workspace")}
        assert f"Set {s['label']}: baseline {res['baseline']}/6, workspace {res['workspace']}/6" in README


def test_readme_states_the_honesty_points():
    for needle in ("No usability test has been run with any human", "pre-registered targets", "Unmeasured", "I have not imported"):
        assert needle in README
