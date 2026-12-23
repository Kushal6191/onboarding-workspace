from collections import Counter

import pytest

from onboardws.checklist import validate_dependencies
from onboardws.dataio import dataset_from_dict, dataset_json, dataset_to_dict, tasks_csv
from onboardws.detection import IssueKind, detect_issues
from onboardws.generate import SEED_A, SEED_B, generate_dataset
from onboardws.models import OWNER_ROLES, Role, Segment, Status
import json


@pytest.fixture(scope="module")
def ds():
    return generate_dataset()


def test_25_accounts_with_unique_ids_and_names(ds):
    assert len(ds.accounts) == 25
    assert len({a.account_id for a in ds.accounts}) == 25 and len({a.name for a in ds.accounts}) == 25


def test_segment_mix(ds):
    c = Counter(a.segment for a in ds.accounts)
    assert c == {Segment.SMB: 9, Segment.MID_MARKET: 9, Segment.ENTERPRISE: 7}


def test_all_dependency_graphs_are_valid_and_task_ids_unique(ds):
    ids = set()
    for a in ds.accounts:
        validate_dependencies(a.tasks)
        ids |= {t.task_id for t in a.tasks}
    assert len(ids) == sum(len(a.tasks) for a in ds.accounts)


def test_all_five_owner_roles_own_tasks_and_enterprise_has_sso(ds):
    roles = {t.owner_role for a in ds.accounts for t in a.tasks}
    assert set(OWNER_ROLES) <= roles
    for a in ds.accounts:
        keys = {t.key for t in a.tasks}
        assert ("sso_config" in keys) == (a.segment is Segment.ENTERPRISE)
        assert ("sec_quest" in keys) == (a.segment is not Segment.SMB)


def test_generation_is_deterministic_and_seed_sensitive():
    assert generate_dataset() == generate_dataset()
    assert generate_dataset(SEED_A) != generate_dataset(SEED_B, blocker_index=9)


def test_no_task_is_done_before_its_dependencies(ds):
    for a in ds.accounts:
        by = {t.task_id: t for t in a.tasks}
        for t in a.tasks:
            if t.status is Status.DONE:
                assert all(by[d].status is Status.DONE and by[d].completed_on <= t.completed_on for d in t.depends_on)
            if t.status is not Status.TODO:
                assert all(by[d].status is Status.DONE for d in t.depends_on)
            assert t.last_update <= ds.as_of


def test_seeded_blocker_is_where_the_ground_truth_says(ds):
    acct = next(a for a in ds.accounts if a.account_id == ds.seeded.account_id)
    assert acct.segment is Segment.ENTERPRISE and acct.arr >= 500_000
    t = next(t for t in acct.tasks if t.task_id == ds.seeded.task_id)
    assert t.status is Status.BLOCKED and t.category == "security" and t.blocker.waiting_on is Role.CUSTOMER_ADMIN
    issues = detect_issues(acct, ds.as_of)
    root = issues[0]
    assert root.task_id == t.task_id and root.kind is IssueKind.BLOCKED and len(root.impacted_task_ids) >= 4


def test_every_planted_issue_is_detected_and_nothing_else(ds):
    planted = {ds.seeded.task_id} | {t for _a, t, _n in ds.seeded.distractors}
    assert len(ds.seeded.distractors) == 6
    found = {i.task_id for a in ds.accounts for i in detect_issues(a, ds.as_of) if i.root_cause}
    assert found == planted


def test_distractors_include_a_second_security_blocker_that_is_younger(ds):
    sec = [(a, t) for a, t, _n in ds.seeded.distractors if "sec_review" in t]
    assert len(sec) == 1
    acct = next(a for a in ds.accounts if a.account_id == sec[0][0])
    seeded = next(a for a in ds.accounts if a.account_id == ds.seeded.account_id)
    t = next(t for t in acct.tasks if t.task_id == sec[0][1])
    s = next(t for t in seeded.tasks if t.task_id == ds.seeded.task_id)
    assert t.status is Status.BLOCKED and t.blocker.since > s.blocker.since and acct.arr < seeded.arr


def test_second_dataset_moves_the_seeded_blocker():
    b = generate_dataset(SEED_B, blocker_index=9)
    assert b.seeded.account_id == "ACC-009"
    acct = next(a for a in b.accounts if a.account_id == "ACC-009")
    assert acct.segment is Segment.ENTERPRISE


def test_blocker_index_validated():
    for bad in (0, 26):
        with pytest.raises(ValueError):
            generate_dataset(blocker_index=bad)


def test_json_round_trip_and_csv(ds):
    d = json.loads(dataset_json(ds))
    assert dataset_from_dict(d) == ds
    assert dataset_to_dict(ds)["notice"].startswith("All data is synthetic")
    rows = tasks_csv(ds).strip().split("\n")
    assert len(rows) == 1 + sum(len(a.tasks) for a in ds.accounts)


def test_dates_are_consistent(ds):
    for a in ds.accounts:
        assert a.contract_date < ds.as_of and a.go_live_target > a.contract_date
        assert a.timezone in {"America/New_York", "America/Chicago", "America/Los_Angeles", "Europe/London", "Asia/Kolkata", "Australia/Sydney"}
