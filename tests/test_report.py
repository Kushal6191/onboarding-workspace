from pathlib import Path

import pytest

from onboardws.report import build

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    a, b = tmp_path_factory.mktemp("a"), tmp_path_factory.mktemp("b")
    build(a)
    build(b)
    return a, b


def _files(root: Path) -> list[Path]:
    return sorted(p.relative_to(root) for p in root.rglob("*") if p.is_file())


def test_two_builds_are_byte_identical(built):
    a, b = built
    files = _files(a)
    assert files and files == _files(b)
    for f in files:
        assert (a / f).read_bytes() == (b / f).read_bytes(), f


def test_committed_outputs_match_a_fresh_build(built):
    a, _ = built
    for f in _files(a):
        assert (ROOT / f).read_bytes() == (a / f).read_bytes(), f"{f} is stale: run python run.py"


def test_no_stale_files_remain_in_data_or_evaluation(built):
    a, _ = built
    expected = {str(f) for f in _files(a)}
    for folder in ("data", "evaluation"):
        present = {str(p.relative_to(ROOT)) for p in (ROOT / folder).rglob("*") if p.is_file()}
        assert present == {f for f in expected if f.startswith(folder + "/")}, folder


def test_report_carries_the_honesty_labels(built):
    text = (built[0] / "evaluation" / "report.md").read_text()
    for needle in ("No usability test has been run with any human", "SIMULATED", "conditional feasibility analysis", "Unmeasured", "Changes after seeing results", "not pre-registered", "formative"):
        assert needle in text.replace("Formative", "formative"), needle


def test_report_does_not_claim_a_resolved_outcome_or_the_withdrawn_headline_as_a_result(built):
    text = (built[0] / "evaluation" / "report.md").read_text().lower()
    assert "resolved" not in text
    assert "withdrawn" in text  # the old 67.8% is mentioned only to say it is withdrawn
    for line in text.splitlines():
        if "67.8%" in line:
            assert "withdrawn" in line


def test_report_states_where_the_engine_does_not_beat_a_baseline(built):
    text = (built[0] / "evaluation" / "report.md").read_text()
    assert "It is behind oldest_blocker_first" in text


def test_l6_report_states_account_task_and_rank_for_each_demonstration_set(built):
    text = (built[0] / "evaluation" / "report.md").read_text()
    assert "Set A: planted account ACC-014, task `ACC-014/sec_quest`, queue rank 1 of 25" in text
    assert "Set B: planted account ACC-009, task `ACC-009/sec_quest`, queue rank 1 of 25" in text


def test_walkthrough_csv_is_labelled_simulated(built):
    text = (built[0] / "evaluation" / "walkthrough_runs.csv").read_text()
    assert len(text.splitlines()) > 100 and all("SIMULATED" in line for line in text.splitlines()[1:])


def test_svgs_are_well_formed(built):
    import xml.dom.minidom as md

    for name in ("review_time_distribution.svg", "review_time_tornado.svg", "review_time_failure_boundary.svg"):
        md.parseString((built[0] / "evaluation" / name).read_text())
