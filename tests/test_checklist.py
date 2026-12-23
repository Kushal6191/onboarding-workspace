from copy import deepcopy
from datetime import timedelta

import pytest

from helpers import AS_OF, account, blocker, task
from onboardws.checklist import (
    DependencyCycleError,
    DependencyError,
    TaskState,
    current_stage,
    derive_states,
    downstream,
    role_checklist,
    stage_progress,
    validate_dependencies,
)
from onboardws.models import Role, Stage, Status


def chain():
    return [task("a", status=Status.DONE), task("b", ["a"]), task("c", ["b"]), task("d", ["a"])]


def test_topological_order_respects_dependencies_and_is_stable():
    order = validate_dependencies(chain())
    assert order.index("ACC-T/a") < order.index("ACC-T/b") < order.index("ACC-T/c")
    assert order == validate_dependencies(chain())
    assert order == ["ACC-T/a", "ACC-T/b", "ACC-T/c", "ACC-T/d"]  # ready tasks are taken in input order


def test_cycle_is_rejected_with_members():
    ts = [task("a", ["c"]), task("b", ["a"]), task("c", ["b"]), task("ok")]
    with pytest.raises(DependencyCycleError) as e:
        validate_dependencies(ts)
    assert set(e.value.members) == {"ACC-T/a", "ACC-T/b", "ACC-T/c"}


def test_self_dependency_unknown_dependency_and_duplicates():
    with pytest.raises(DependencyError, match="itself"):
        validate_dependencies([task("a", ["a"])])
    with pytest.raises(DependencyError, match="unknown"):
        validate_dependencies([task("a", ["zzz"])])
    with pytest.raises(DependencyError, match="duplicate"):
        validate_dependencies([task("a"), task("a")])


def test_empty_task_list_is_valid():
    assert validate_dependencies([]) == []
    assert derive_states([]) == {}


def test_states_waiting_ready_in_progress_done():
    ts = [task("a", status=Status.DONE), task("b", ["a"], status=Status.IN_PROGRESS), task("c", ["a"]), task("d", ["b"])]
    s = derive_states(ts)
    assert s["ACC-T/a"] is TaskState.DONE
    assert s["ACC-T/b"] is TaskState.IN_PROGRESS
    assert s["ACC-T/c"] is TaskState.READY
    assert s["ACC-T/d"] is TaskState.WAITING


def test_waiting_on_blocked_propagates_through_the_chain():
    ts = [task("a", status=Status.BLOCKED, blocker=blocker(3)), task("b", ["a"]), task("c", ["b"]), task("x")]
    s = derive_states(ts)
    assert s["ACC-T/a"] is TaskState.BLOCKED
    assert s["ACC-T/b"] is TaskState.WAITING_ON_BLOCKED
    assert s["ACC-T/c"] is TaskState.WAITING_ON_BLOCKED
    assert s["ACC-T/x"] is TaskState.READY


def test_done_task_with_blocked_history_does_not_taint():
    ts = [task("a", status=Status.DONE), task("b", ["a"], status=Status.BLOCKED, blocker=blocker(1)), task("c", ["a"])]
    assert derive_states(ts)["ACC-T/c"] is TaskState.READY


def test_downstream_lists_open_dependents_in_order_and_skips_done():
    ts = [task("a", status=Status.BLOCKED, blocker=blocker(1)), task("b", ["a"]), task("c", ["b"]), task("d", ["b"], status=Status.DONE), task("e")]
    assert downstream(ts, "ACC-T/a") == ["ACC-T/b", "ACC-T/c"]
    assert downstream(ts, "ACC-T/a", only_open=False) == ["ACC-T/b", "ACC-T/c", "ACC-T/d"]
    assert downstream(ts, "ACC-T/e") == []
    with pytest.raises(KeyError):
        downstream(ts, "nope")


def test_role_checklist_filters_orders_and_notes():
    ts = [
        task("a", role=Role.CSM, status=Status.DONE),
        task("b", ["a"], role=Role.CSM, status=Status.IN_PROGRESS, due=AS_OF - timedelta(days=7)),
        task("c", ["a"], role=Role.CUSTOMER_ADMIN, status=Status.BLOCKED, blocker=blocker(4, reason="no answer")),
        task("d", ["c"], role=Role.CSM),
        task("e", ["a"], role=Role.CSM),
    ]
    acct = account(ts)
    csm = role_checklist(acct, Role.CSM, AS_OF)
    assert [i.task_id for i in csm] == ["ACC-T/b", "ACC-T/e", "ACC-T/d"]  # in progress, ready, waiting on blocked
    assert csm[0].days_overdue == 5  # seven calendar days back is five business days and csm[0].action_needed
    assert not csm[2].action_needed and csm[2].note.startswith("Waiting for")
    admin = role_checklist(acct, Role.CUSTOMER_ADMIN, AS_OF)
    assert admin[0].state is TaskState.BLOCKED and "no answer" in admin[0].note
    assert [i.task_id for i in role_checklist(acct, Role.CSM, AS_OF, include_done=True)][-1] == "ACC-T/a"


def test_role_checklist_empty_account_and_role_without_tasks():
    assert role_checklist(account([]), Role.CSM, AS_OF) == []
    assert role_checklist(account([task("a", role=Role.CSM)]), Role.SECURITY_REVIEWER, AS_OF) == []


def test_functions_do_not_mutate_inputs():
    ts = chain()
    before = deepcopy(ts)
    validate_dependencies(ts)
    derive_states(ts)
    downstream(ts, "ACC-T/a")
    role_checklist(account(ts), Role.CSM, AS_OF)
    assert ts == before


def test_current_stage_and_progress():
    ts = [task("a", status=Status.DONE, stage=Stage.CONTRACT_SIGNED), task("b", ["a"], stage=Stage.INTEGRATION), task("c", ["b"], stage=Stage.TRAINING)]
    acct = account(ts)
    assert current_stage(acct) is Stage.INTEGRATION
    assert stage_progress(acct)[Stage.CONTRACT_SIGNED] == (1, 1)
    assert Stage.KICKOFF not in stage_progress(acct)
    done = account([task("a", status=Status.DONE)])
    assert current_stage(done) is None
    assert current_stage(account([])) is None
