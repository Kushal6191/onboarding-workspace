import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from onboardws.generate import generate_dataset  # noqa: E402
from onboardws.models import Role  # noqa: E402
from onboardws.views import escalation_rows, ladder_rows, workspace_queue  # noqa: E402
from onboardws.models import Segment  # noqa: E402


def test_app_module_imports_without_streamlit_side_effects():
    import streamlit_app

    ds = generate_dataset()
    rows = streamlit_app.checklist_rows(ds, Role.CUSTOMER_ADMIN, ds.seeded.account_id)
    assert rows[0]["state"] == "blocked" and rows[0]["action needed"] == "yes"
    assert "Blocked:" in rows[0]["note"]
    assert len(streamlit_app.checklist_rows(ds, Role.CSM, None)) > len(streamlit_app.checklist_rows(ds, Role.CSM, ds.seeded.account_id))


def test_escalation_rows_and_ladder():
    ds = generate_dataset()
    rows = escalation_rows(workspace_queue(ds))
    assert rows[0]["account_id"] == ds.seeded.account_id and rows[0]["level"] == 4 and len(rows) == 6
    ladder = ladder_rows(Segment.ENTERPRISE)
    assert [r["starts_at_business_days"] for r in ladder] == [1, 3, 5, 8] and ladder[3]["name"] == "Executive sponsor"


def test_streamlit_app_runs_headless_and_records_an_action():
    pytest.importorskip("streamlit")
    from streamlit.testing.v1 import AppTest

    at = AppTest.from_file(str(ROOT / "app" / "streamlit_app.py"), default_timeout=60).run()
    assert not at.exception
    assert [t.label for t in at.tabs] == ["Role checklist", "Blocker escalation", "Review queue"]
    assert at.title[0].value == "Customer onboarding workspace"
    at.selectbox(key="role").select(Role.CUSTOMER_ADMIN).run()
    import streamlit_app

    expected = sum(1 for r in streamlit_app.checklist_rows(generate_dataset(), Role.CUSTOMER_ADMIN, None) if r["action needed"])
    assert not at.exception and at.metric[0].value == str(expected)
    at.button(key="record").click().run()
    assert not at.exception and any("Nothing was sent" in s.value for s in at.success)
    at.sidebar.radio[0].set_value("Set B (seed 2027)").run()
    assert not at.exception


def test_m4_customer_admin_checklist_shows_items_requested_from_them():
    import streamlit_app

    ds = generate_dataset()
    rows = streamlit_app.checklist_rows(ds, Role.CUSTOMER_ADMIN, None)
    requested = [r for r in rows if r["relationship"] == "requested from you"]
    assert len(requested) == 1 and requested[0]["action needed"] == "yes" and "requested from you" in requested[0]["note"].lower()
    assert all(r["relationship"] == "owned" for r in streamlit_app.checklist_rows(ds, Role.CSM, None))
