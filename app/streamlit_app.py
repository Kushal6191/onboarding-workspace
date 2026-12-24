"""Onboarding workspace: role checklist, blocker escalation and review queue on synthetic data.

Run from the repository root:

    pip install -r requirements-app.txt -c constraints-app.txt
    streamlit run app/streamlit_app.py

Actions here only change what is shown in the session. Nothing is sent anywhere.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from onboardws.actions import ActionKind, apply_action  # noqa: E402
from onboardws.exports import jira_csv, sheets_csv  # noqa: E402
from onboardws.generate import SEED_A, SEED_B, generate_dataset  # noqa: E402
from onboardws.models import OWNER_ROLES, ROLE_LABELS, Role  # noqa: E402
from onboardws.views import escalation_rows, ladder_rows, queue_rows, workspace_issue_detail, workspace_queue, workspace_role_checklist  # noqa: E402

try:
    import streamlit as st
except ImportError:  # the tests and run.py do not need Streamlit
    st = None

SETS = {"Set A (seed 2026)": (SEED_A, 14), "Set B (seed 2027)": (SEED_B, 9)}


def checklist_rows(ds, role: Role, account_id: str | None) -> list[dict]:
    """Rows for the role checklist table."""
    items = workspace_role_checklist(ds, role, [account_id] if account_id else None)
    return [
        {
            "account": i.account_id,
            "task": i.title,
            "state": i.state.value,
            "due": i.due.isoformat(),
            "business days overdue": i.days_overdue,
            "action needed": "yes" if i.action_needed else "",
            "relationship": "requested from you" if i.relationship == "requested" else "owned",
            "note": i.note,
        }
        for i in items
    ]


def main() -> None:
    st.set_page_config(page_title="Onboarding workspace", layout="wide")
    st.title("Customer onboarding workspace")
    st.warning("Synthetic data: 25 fictional accounts. No real customers. No usability test has been run with this prototype.")

    set_name = st.sidebar.radio("Dataset", list(SETS))
    seed, bi = SETS[set_name]

    @st.cache_data
    def load(seed: int, bi: int):
        ds = generate_dataset(seed, blocker_index=bi)
        return ds, workspace_queue(ds)

    ds, items = load(seed, bi)
    st.sidebar.write(f"Review date: {ds.as_of.isoformat()}")

    tab1, tab2, tab3 = st.tabs(["Role checklist", "Blocker escalation", "Review queue"])

    with tab1:
        role = st.selectbox("Role", OWNER_ROLES, format_func=lambda r: ROLE_LABELS[r], key="role")
        acct = st.selectbox("Account", ["All accounts"] + [a.account_id for a in ds.accounts], key="acct")
        rows = checklist_rows(ds, role, None if acct == "All accounts" else acct)
        needs = sum(1 for r in rows if r["action needed"])
        st.metric("Open items needing action", needs)
        st.dataframe(rows, hide_index=True)

    with tab2:
        esc = escalation_rows(items)
        st.write(f"{len(esc)} issues at escalation level 1 or higher.")
        st.dataframe(esc, hide_index=True)
        options = [f"{e['account_id']}  {e['task']}  (level {e['level']})" for e in esc]
        if options:
            pick = st.selectbox("Open an issue", options, key="issue_pick")
            e = esc[options.index(pick)]
            item = next(i for i in items if i.review.account.account_id == e["account_id"])
            d = workspace_issue_detail(item)
            st.subheader(f"{d['title']} ({d['account_id']})")
            st.write(f"**Cause:** {d['blocker_reason'] or ', '.join(d['reasons'])}")
            st.write(f"**Age:** {d['age_bdays']} business days. **Level:** {d['escalation_level']} ({d['level_name']}). **SLA:** {d['sla_state']}.")
            st.write("**Notified at this level:** " + ", ".join(d["recipients"]))
            if d["impacted"]:
                st.write("**Held up downstream:** " + ", ".join(d["impacted"]))
            st.write("**Escalation ladder for this segment**")
            st.dataframe(ladder_rows(item.review.account.segment), hide_index=True)
            kind = st.radio("Action", [ActionKind.NUDGE_OWNER, ActionKind.ESCALATE], format_func=lambda k: k.value, horizontal=True, key="action_kind")
            if st.button("Record action", key="record"):
                top = item.review.issues[0]
                _acct, rec = apply_action(item.review.account, top.issue, top.escalation, kind, Role.CSM, ds.as_of)
                st.success(f"Recorded {rec.kind.value} on {rec.task_id}. Would notify: " + ", ".join(ROLE_LABELS[r] for r in rec.notified) + ". Nothing was sent.")

    with tab3:
        st.write("All 25 accounts, highest priority first. Accounts with no issues stay listed so coverage is visible.")
        st.dataframe(queue_rows(items), hide_index=True)
        c1, c2 = st.columns(2)
        c1.download_button("Download review queue (Sheets CSV)", sheets_csv(items), file_name="review_queue.csv", mime="text/csv")
        c2.download_button("Download escalations (Jira CSV)", jira_csv(items, ds.as_of), file_name="escalations_jira.csv", mime="text/csv")


if __name__ == "__main__" and st is not None:
    main()
