import pytest

from onboardws.actions import ActionKind
from onboardws.generate import SEED_B, generate_dataset
from onboardws.models import OWNER_ROLES, Role
from onboardws.walkthrough import SIMULATION_LABEL, STEP_BUDGET, default_personas, run_walkthroughs, walk_baseline, walk_workspace


@pytest.fixture(scope="module")
def ds():
    return generate_dataset()


def test_label_and_budget_are_fixed_constants():
    assert "SIMULATED" in SIMULATION_LABEL and STEP_BUDGET == 40


def test_six_personas_cover_six_distinct_roles(ds):
    ps = default_personas(ds)
    assert len(ps) == 6 and len({p.role for p in ps}) == 6
    assert set(OWNER_ROLES) <= {p.role for p in ps} and Role.ONBOARDING_MANAGER in {p.role for p in ps}


def test_internal_personas_are_not_on_the_seeded_accounts_team(ds):
    seeded = next(a for a in ds.accounts if a.account_id == ds.seeded.account_id)
    for p in default_personas(ds):
        if p.role in seeded.team:
            assert p.person != seeded.team[p.role]


def test_workspace_finds_seeded_blocker_in_few_steps(ds):
    res = [walk_workspace(ds, p) for p in default_personas(ds)]
    assert all(r.success and r.root_cause_correct and r.addressed for r in res)
    assert max(r.steps for r in res) <= 6


def test_baseline_thorough_scan_costs_about_one_step_per_account(ds):
    p = next(p for p in default_personas(ds) if not p.satisfice and p.scope == "all")
    r = walk_baseline(ds, p)
    assert r.success and 25 <= r.steps <= 35


def test_tight_budget_makes_the_baseline_give_up_but_not_the_workspace(ds):
    p = next(p for p in default_personas(ds) if not p.satisfice and p.scope == "all")
    b = walk_baseline(ds, p, budget=10)
    assert b.gave_up and not b.success and b.steps == 10 and b.found_account == ""
    assert walk_workspace(ds, p, budget=10).success


def test_customer_admin_resolves_by_providing_input(ds):
    p = next(p for p in default_personas(ds) if p.role is Role.CUSTOMER_ADMIN)
    assert p.action is ActionKind.PROVIDE_INPUT
    for fn in (walk_baseline, walk_workspace):
        r = fn(ds, p)
        assert r.success and r.action_taken == "provide_input"


def test_satisficing_baseline_persona_can_pick_the_wrong_blocker_on_set_b():
    b = generate_dataset(SEED_B, blocker_index=9)
    res = {r.persona_id: r for r in run_walkthroughs(b) if r.condition == "baseline"}
    wrong = [r for r in res.values() if not r.success]
    assert wrong and all(r.found_account != b.seeded.account_id for r in wrong)


def test_results_are_deterministic_and_do_not_modify_the_dataset(ds):
    snapshot = generate_dataset()
    assert run_walkthroughs(ds) == run_walkthroughs(ds)
    assert ds == snapshot


def test_run_returns_two_results_per_persona(ds):
    out = run_walkthroughs(ds)
    assert len(out) == 12 and {r.condition for r in out} == {"baseline", "workspace"}
