"""Exports for the tools in the portfolio brief: Jira (issue import) and Sheets (CSV).

The Jira files follow the documented shapes of the Jira CSV importer and the REST bulk-create body,
but I have not imported them into a Jira instance. Project key and custom field names are placeholders.
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, timedelta
from typing import Sequence

from .checklist import index_tasks
from .models import ROLE_LABELS
from .review import QueueItem

JIRA_PROJECT_KEY = "ONB"  # placeholder
JIRA_PRIORITY = {4: "Highest", 3: "High", 2: "Medium", 1: "Low"}
ESCALATION_SLA_DAYS = {4: 1, 3: 2, 2: 3, 1: 5}  # calendar days to resolve, by escalation level

JIRA_COLUMNS = [
    "Summary", "Issue Type", "Priority", "Description", "Labels", "Labels", "Labels", "Labels", "Labels", "Components", "Due Date",
    "Custom field (Account ID)", "Custom field (Task ID)", "Custom field (Escalation level)",
    "Custom field (Blocked business days)", "Custom field (Notify)",
]
SHEET_COLUMNS = [
    "rank", "account_id", "account_name", "segment", "arr_usd", "tier", "health_score", "health_band",
    "priority_score", "top_task", "issue_kind", "age_business_days", "escalation_level", "sla_state",
    "acting_role", "downstream_tasks_held", "headline", "next_action",
]


def safe_cell(value: object) -> str:
    """Neutralise spreadsheet formula injection: prefix cells that begin with = + - @ or a control character."""
    s = "" if value is None else str(value)
    if s and s[0] in "=+-@\t\r":
        return "'" + s
    return s


def _label(s: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in s.lower()).strip("-")


def escalation_issues(items: Sequence[QueueItem]) -> list[dict]:
    """One Jira-style record per root issue at escalation level 1 or higher, in queue order."""
    out = []
    for it in items:
        r = it.review
        by_id = index_tasks(r.account.tasks)
        for s in r.issues:
            if s.escalation.level < 1:
                continue
            t = by_id[s.issue.task_id]
            out.append(
                {
                    "account": r.account,
                    "task": t,
                    "scored": s,
                    "labels": ["onboarding-escalation", f"level-{s.escalation.level}", _label(s.issue.kind.value), _label(t.category), _label(r.account.segment.value)],
                    "summary": f"[{r.account.account_id}] {t.title}: {s.issue.reasons[0]}",
                    "description": (
                        f"Account: {r.account.name} ({r.account.account_id}, {r.account.segment.value}, ARR ${r.account.arr:,})\n"
                        f"Task: {t.title} ({t.task_id})\n"
                        f"Issue: {s.issue.kind.value}; {', '.join(s.issue.reasons)}\n"
                        f"Cause: {t.blocker.reason if t.blocker else 'no blocker recorded'}\n"
                        f"Action needed from: {ROLE_LABELS[s.issue.actor_role]}\n"
                        f"Escalation level {s.escalation.level} ({s.escalation.level_name}); SLA {s.escalation.sla_state.value}\n"
                        f"Notify: {', '.join(ROLE_LABELS[x] for x in s.escalation.recipients)}\n"
                        f"Downstream tasks held up: {len(s.issue.impacted_task_ids)}\n"
                        "Synthetic data from the onboarding-workspace project."
                    ),
                }
            )
    return out


def jira_csv(items: Sequence[QueueItem], as_of: date) -> str:
    """CSV for the Jira importer. Dates are ISO yyyy-MM-dd; set that format in the importer's date field.

    The importer reads repeated "Labels" columns as separate labels, so each issue has exactly five.
    """
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(JIRA_COLUMNS)
    for rec in escalation_issues(items):
        s, a, t = rec["scored"], rec["account"], rec["task"]
        due = as_of + timedelta(days=ESCALATION_SLA_DAYS[s.escalation.level])
        w.writerow(
            [
                safe_cell(rec["summary"]), "Task", JIRA_PRIORITY[s.escalation.level], safe_cell(rec["description"]),
                *rec["labels"], safe_cell(a.name), due.isoformat(), a.account_id, t.task_id,
                s.escalation.level, s.issue.age_bdays, "; ".join(ROLE_LABELS[x] for x in s.escalation.recipients),
            ]
        )
    return buf.getvalue()


def jira_json(items: Sequence[QueueItem], as_of: date) -> str:
    """Body for POST /rest/api/2/issue/bulk. Custom fields are omitted because their ids differ per site."""
    updates = []
    for rec in escalation_issues(items):
        s = rec["scored"]
        due = as_of + timedelta(days=ESCALATION_SLA_DAYS[s.escalation.level])
        updates.append(
            {
                "fields": {
                    "project": {"key": JIRA_PROJECT_KEY},
                    "issuetype": {"name": "Task"},
                    "summary": rec["summary"],
                    "description": rec["description"],
                    "priority": {"name": JIRA_PRIORITY[s.escalation.level]},
                    "labels": rec["labels"],
                    "duedate": due.isoformat(),
                }
            }
        )
    return json.dumps({"issueUpdates": updates}, indent=2, sort_keys=True) + "\n"


def sheets_csv(items: Sequence[QueueItem]) -> str:
    """The full review queue, one row per account, with text cells protected against formula injection."""
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(SHEET_COLUMNS)
    for it in items:
        r = it.review
        top = r.issues[0] if r.issues else None
        w.writerow(
            [
                it.rank, r.account.account_id, safe_cell(r.account.name), r.account.segment.value, r.account.arr, r.tier.value,
                r.health_score, r.health_band, f"{r.priority:.2f}", top.issue.task_id if top else "",
                top.issue.kind.value if top else "", top.issue.age_bdays if top else 0, top.escalation.level if top else 0,
                top.escalation.sla_state.value if top else "within_sla", top.issue.actor_role.value if top else "",
                len(top.issue.impacted_task_ids) if top else 0, safe_cell(it.headline), safe_cell(it.next_action),
            ]
        )
    return buf.getvalue()
