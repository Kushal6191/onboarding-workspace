import pytest

from onboardws import walkthrough as wt
from onboardws.actions import ActionKind
from onboardws.generate import SEED_B, generate_dataset
from onboardws.models import Role
from onboardws.walkthrough import (
    BOUNDED_ITEMS,
    INTERFACES,
    POLICIES,
    SIMULATION_LABEL,
    STEP_BUDGET,
    AccessDenied,
    Persona,
    Session,
    customer_admin_persona,
    internal_personas,
    run_walkthroughs,
    truth_task,
    walk,
    walk_customer_admin,
)


@pytest.fixture(scope="module")
def ds():
    return generate_dataset()


@pytest.fixture(scope="module")
def ds_b():
    return generate_dataset(SEED_B, blocker_index=9)


def test_label_and_budget_are_fixed_constants():
    assert "SIMULATED" in SIMULATION_LABEL and STEP_BUDGET == 40 and BOUNDED_ITEMS == 5
    assert POLICIES == ("exhaustive", "first_match", "bounded") and INTERFACES == ("baseline", "workspace")


def test_five_internal_personas_cover_five_distinct_roles():
    ps = internal_personas()
    assert len(ps) == 5 and len({p.role for p in ps}) == 5 and Role.CUSTOMER_ADMIN not in {p.role for p in ps}


def test_h7_personas_do_not_depend_on_the_dataset_or_the_planted_case(ds, ds_b):
    """Personas are fixed objects: nothing about them is derived from the planted account or its team."""
    assert internal_personas() == internal_personas()
    assert truth_task(ds)[0] != truth_task(ds_b)[0]
    for p in internal_personas():
        assert p.authorized_accounts is None


def test_h7_both_interfaces_run_the_same_policies_for_every_persona(ds):
    out = run_walkthroughs(ds)
    internal = [r for r in out if r.persona_id != "P4"]
    assert len(internal) == 5 * len(POLICIES) * len(INTERFACES)
    for p in internal_personas():
        for pol in POLICIES:
            assert {r.interface for r in internal if r.persona_id == p.persona_id and r.policy == pol} == set(INTERFACES)


def test_h7_baseline_search_never_reads_the_workspace_queue(ds, monkeypatch):
    def boom(_ds):
        raise AssertionError("baseline used the workspace queue")

    monkeypatch.setattr(wt, "_cached_queue", boom)
    for p in internal_personas():
        r = walk(ds, p, "baseline", "exhaustive")
        assert r.action_initiated and r.account_identified


def test_exhaustive_search_finds_the_answer_in_both_interfaces_and_the_workspace_needs_fewer_screens(ds):
    for p in internal_personas():
        b, w = walk(ds, p, "baseline", "exhaustive"), walk(ds, p, "workspace", "exhaustive")
        assert b.root_cause_identified and w.root_cause_identified
        assert w.screens < b.screens
        assert b.rows_read > w.rows_read  # rows are counted separately from screens


def test_m7_budget_binds_for_the_baseline_but_not_the_workspace(ds):
    p = internal_personas()[3]  # security reviewer, by_id
    b10, w10 = walk(ds, p, "baseline", "exhaustive", budget=10), walk(ds, p, "workspace", "exhaustive", budget=10)
    assert b10.gave_up and not b10.action_initiated and b10.screens == 10 and b10.found_account == ""
    assert w10.action_initiated
    assert walk(ds, p, "baseline", "exhaustive", budget=60).action_initiated


def test_m7_time_to_first_correct_identification_is_reported(ds):
    for p in internal_personas():
        w = walk(ds, p, "workspace", "exhaustive")
        b = walk(ds, p, "baseline", "exhaustive")
        assert w.first_correct_identification_step is not None and 1 <= w.first_correct_identification_step <= w.screens
        assert b.first_correct_identification_step is not None and w.first_correct_identification_step < b.first_correct_identification_step


def test_h5_a_wrong_discovery_is_scored_as_wrong_not_as_the_queue_top(ds_b):
    """On set B a first-match baseline persona can act on a different account's blocker. That is not a success."""
    res = [walk(ds_b, p, "baseline", "first_match") for p in internal_personas()]
    wrong = [r for r in res if r.found_account and not r.root_cause_identified]
    assert wrong
    for r in wrong:
        assert r.found_account != truth_task(ds_b)[0] and not r.action_initiated and not r.account_identified


def test_h5_action_is_scored_from_the_discovered_task_and_rejects_a_task_with_no_issue(ds):
    acct, task = truth_task(ds)
    s = Session(ds, Persona("PX", Role.CSM, "by_id"))
    assert s.act(acct, "ACC-000/does_not_exist", ActionKind.ESCALATE) is False
    assert s.act(acct, task, ActionKind.ESCALATE) is True


def test_m8_internal_roles_initiate_an_action_but_cannot_remove_the_blocker(ds):
    for p in internal_personas():
        r = walk(ds, p, "workspace", "exhaustive")
        assert r.action_initiated and not r.blocker_removed and not r.dependent_work_resumed


def test_m8_customer_admin_removes_the_blocker_but_dependent_work_is_not_resumed(ds):
    for iface in INTERFACES:
        r = walk_customer_admin(ds, iface)
        assert r.action_initiated and r.blocker_removed
        assert not r.dependent_work_resumed  # downstream tasks wait until the root task completes


def test_h6_a_scoped_persona_cannot_open_act_on_or_list_other_accounts(ds):
    acct, task = truth_task(ds)
    other = next(a.account_id for a in ds.accounts if a.account_id != acct)
    p = customer_admin_persona(acct)
    s = Session(ds, p)
    assert [r["account_id"] for r in s.account_list()] == [acct]
    with pytest.raises(AccessDenied):
        s.task_list(other)
    with pytest.raises(AccessDenied):
        s.task_detail(other, f"{other}/kickoff_call")
    with pytest.raises(AccessDenied):
        s.act(other, f"{other}/kickoff_call", ActionKind.PROVIDE_INPUT)
    rows, items = s.queue()
    assert {i.review.account.account_id for i in items} <= {acct}
    assert {it.account_id for it in s.checklist()} <= {acct}


def test_h6_the_customer_admin_checklist_is_never_unscoped(ds):
    acct, _ = truth_task(ds)
    ids = {it.account_id for it in Session(ds, customer_admin_persona(acct)).checklist()}
    assert ids == {acct}


def test_results_are_deterministic_and_do_not_modify_the_dataset(ds):
    snapshot = generate_dataset()
    assert run_walkthroughs(ds) == run_walkthroughs(ds)
    assert ds == snapshot


def test_run_returns_every_persona_policy_and_interface(ds):
    out = run_walkthroughs(ds)
    assert len(out) == 5 * 3 * 2 + 2
    assert {(r.interface, r.policy) for r in out if r.persona_id == "P4"} == {("baseline", "own_account"), ("workspace", "own_account")}
