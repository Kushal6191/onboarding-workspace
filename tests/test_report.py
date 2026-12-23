from pathlib import Path

import pytest

from onboardws.report import build


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    a, b = tmp_path_factory.mktemp("a"), tmp_path_factory.mktemp("b")
    build(a)
    build(b)
    return a, b


def test_two_builds_are_byte_identical(built):
    a, b = built
    files = sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file())
    assert files and files == sorted(p.relative_to(b) for p in b.rglob("*") if p.is_file())
    for f in files:
        assert (a / f).read_bytes() == (b / f).read_bytes(), f


def test_committed_outputs_match_a_fresh_build(built):
    a, _ = built
    root = Path(__file__).resolve().parent.parent
    for f in sorted(p.relative_to(a) for p in a.rglob("*") if p.is_file()):
        assert (root / f).read_bytes() == (a / f).read_bytes(), f"{f} is stale: run python run.py"


def test_report_carries_the_honesty_labels(built):
    text = (built[0] / "evaluation" / "report.md").read_text()
    for needle in ("No usability test has been run with any human", "SIMULATED", "modelled", "Not measured with humans", "Changes after seeing results"):
        assert needle in text


def test_walkthrough_csv_is_labelled_simulated(built):
    text = (built[0] / "evaluation" / "walkthrough_steps.csv").read_text()
    assert all("SIMULATED" in line for line in text.splitlines()[1:])


def test_svgs_are_well_formed(built):
    import xml.dom.minidom as md

    for name in ("review_time_distribution.svg", "review_time_tornado.svg"):
        md.parseString((built[0] / "evaluation" / name).read_text())
