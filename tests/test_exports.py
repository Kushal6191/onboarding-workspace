import csv
import io
import json

import pytest

from helpers import AS_OF, account, blocker, task
from onboardws.exports import JIRA_COLUMNS, SHEET_COLUMNS, escalation_issues, jira_csv, jira_json, safe_cell, sheets_csv
from onboardws.generate import generate_dataset
from onboardws.models import Status
from onboardws.review import review_queue
from onboardws.views import workspace_queue


@pytest.fixture(scope="module")
def items():
    ds = generate_dataset()
    return ds, workspace_queue(ds)


def rows(text):
    return list(csv.reader(io.StringIO(text)))


def test_sheets_csv_has_one_row_per_account_and_stable_columns(items):
    ds, q = items
    r = rows(sheets_csv(q))
    assert r[0] == SHEET_COLUMNS and len(r) == 26
    assert r[1][1] == ds.seeded.account_id and r[1][0] == "1"
    assert all(len(row) == len(SHEET_COLUMNS) for row in r)


def test_jira_csv_only_contains_escalated_issues_with_five_labels(items):
    ds, q = items
    r = rows(jira_csv(q, ds.as_of))
    assert r[0] == JIRA_COLUMNS and JIRA_COLUMNS.count("Labels") == 5
    esc = [i for it in q for i in it.review.issues if i.escalation.level >= 1]
    assert len(r) == 1 + len(esc) and len(esc) == 6  # the young SMB blocker is level 0 and is left out
    assert r[1][JIRA_COLUMNS.index("Priority")] == "Highest"
    labels = r[1][4:9]
    assert "onboarding-escalation" in labels and "level-4" in labels and all(" " not in x for x in labels)
    assert r[1][JIRA_COLUMNS.index("Due Date")] == "2026-11-03"  # one calendar day after the review date at level 4


def test_jira_json_matches_the_bulk_create_shape(items):
    ds, q = items
    body = json.loads(jira_json(q, ds.as_of))
    assert list(body) == ["issueUpdates"] and len(body["issueUpdates"]) == 6
    f = body["issueUpdates"][0]["fields"]
    assert f["project"] == {"key": "ONB"} and f["issuetype"] == {"name": "Task"} and f["priority"] == {"name": "Highest"}
    assert f["summary"].startswith("[ACC-014]") and "Synthetic data" in f["description"] and f["duedate"] == "2026-11-03"


def test_exports_are_byte_identical_on_repeat(items):
    ds, q = items
    assert sheets_csv(q) == sheets_csv(workspace_queue(ds)) and jira_csv(q, ds.as_of) == jira_csv(workspace_queue(ds), ds.as_of)


@pytest.mark.parametrize("text", ["=1+1", "+cmd", "-2", "@SUM(A1)", "\tx"])
def test_formula_injection_is_neutralised(text):
    assert safe_cell(text).startswith("'")


def test_safe_cell_leaves_normal_text_alone():
    assert safe_cell("Alder Labs") == "Alder Labs" and safe_cell(None) == "" and safe_cell(12) == "12"


def test_hostile_text_in_task_title_and_account_name_is_neutralised_in_both_exports():
    t = task("a", status=Status.BLOCKED, blocker=blocker(14), title="=HYPERLINK(\"http://x\")")
    acct = account([t])
    acct = type(acct)(**{**acct.__dict__, "name": "@evil"})
    q = review_queue([acct], AS_OF)
    j = rows(jira_csv(q, AS_OF))
    assert j[1][0].startswith("[ACC-T] =HYPERLINK")  # summary begins with the account tag, so it is not a formula
    assert "@evil" not in {c for c in j[1]} and "'@evil" in j[1]
    assert rows(sheets_csv(q))[1][2] == "'@evil"


def test_no_escalations_gives_header_only_and_empty_json():
    q = review_queue([account([task("a", status=Status.DONE)])], AS_OF)
    assert rows(jira_csv(q, AS_OF)) == [JIRA_COLUMNS] and json.loads(jira_json(q, AS_OF)) == {"issueUpdates": []}
    assert escalation_issues(q) == []
