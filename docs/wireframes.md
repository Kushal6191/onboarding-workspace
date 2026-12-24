# Wireframe spec (Figma-ready, text form)

Three screens. Frame size 1440 x 900, 12-column grid, 24 px gutters, 8 px spacing unit. These are specs for a Figma file to be built from; no Figma file exists yet. The Streamlit app (`app/streamlit_app.py`) is a working approximation of the same three screens.

Components to define once and reuse: **StatusChip** (done, in progress, ready, waiting, waiting on blocked, blocked), **SlaBadge** (within SLA, at risk, breached, critical), **RolePicker**, **AgeLabel** ("14 business days"), **NotifyList** (role pills), **EmptyState**.

Colour is never the only signal: every chip carries a text label and an icon shape. Minimum text size 14 px, contrast 4.5:1 or better.

## Screen 1. Role checklist

Purpose: show one role everything it owns, most urgent first. Data: `workspace_role_checklist(ds, role, account_ids)`.

```
+--------------------------------------------------------------------------------+
| Onboarding workspace          [Role: Customer admin v]  [Account: All v]  (S) |
+--------------------------------------------------------------------------------+
| 8 items need your action                                                       |
+--------------------------------------------------------------------------------+
| ! BLOCKED   Complete security questionnaire         ACC-014   due Oct 6   14d  |
|             Questionnaire returned incomplete: data residency section and ...  |
|             [Open] [Mark input provided]                                       |
| > IN PROGRESS  Validate imported data               ACC-003   due Nov 4        |
| o READY        Name customer admin and sponsor      ACC-021   due Nov 3        |
| . WAITING      Roll out end-user training           ACC-014   waits for: ...   |
|   (done items hidden)  [Show done]                                             |
+--------------------------------------------------------------------------------+
```

Values in the sketch are illustrative except the ACC-014 and ACC-005 rows, which match dataset A. A role also sees a section "Requested from you" for blocked tasks owned by another role that are waiting on this role (the customer admin's main view); items there are marked as requested, not owned. A persona restricted to some accounts sees only those accounts, in every screen and action.

Behaviour: sorted blocked, in progress, ready, waiting on blocked, waiting, then done; within a group by due date. "Action needed" items carry a left bar. A blocked row expands to the reason, who it waits on, and the downstream tasks it holds up. Empty state: "Nothing needs your action. Next due: ...".

## Screen 2. Blocker escalation

Purpose: show open issues that have passed their first escalation age, what happens next and who is told. Data: `escalation_rows`, `workspace_issue_detail`, `ladder_rows`, `apply_action`.

```
+--------------------------------------------------------------------------------+
| Escalations (6)                                       [Filter: level >= 1 v]   |
+------------------------------------------+-------------------------------------+
| L4 CRITICAL ACC-014 Complete security... | Complete security questionnaire     |
|    blocked 14 bd   waiting: Customer admin| ACC-014 Juniper Learning  Enterprise|
| L2 BREACHED ACC-005 Schedule kickoff...  |                                     |
| L2 BREACHED ACC-018 Review security...   | Cause                               |
| L2 BREACHED ACC-012 Configure SSO        |  Questionnaire returned incomplete: |
| L1 AT RISK  ACC-010 Roll out training    |  data residency section ...         |
| ...                                      |                                     |
|                                          | Held up (6): Review security ...,   |
|                                          |  Configure SSO, Admin training, ... |
|                                          |                                     |
|                                          | Ladder (enterprise, business days)  |
|                                          |  L1 owner reminder        from 1    |
|                                          |  L2 account team (SLA)    from 3    |
|                                          |  L3 onboarding manager    from 5    |
|                                          |  L4 executive sponsor  [now] from 8 |
|                                          |                                     |
|                                          | Notified now: Customer admin, CSM,  |
|                                          |  Account exec, Onboarding manager,  |
|                                          |  VP customer success                |
|                                          |  ( ) Nudge owner  ( ) Escalate      |
|                                          |  [Record action]                    |
+------------------------------------------+-------------------------------------+
```

Behaviour: list is sorted as the review queue. Selecting a row fills the detail pane. The ladder highlights the current level and shows "next level in N business days". "Record action" logs who would be notified; in the prototype nothing is sent. Jira export button produces the CSV or JSON for the listed issues.

## Screen 3. Review queue

Purpose: one prioritised list of all 25 accounts for the weekly review. Data: `queue_rows`, `sheets_csv`.

```
+--------------------------------------------------------------------------------+
| Review queue   25 accounts · 8 flagged   [Segment v] [Tier v] [Download CSV]   |
+----+---------+----------------------+------+--------+---------------------------+
| #  | Account | Name                 | Tier | Health | Top issue                 |
+----+---------+----------------------+------+--------+---------------------------+
| 1  | ACC-014 | Juniper Learning     | ACT  | 60 red | Security questionnaire    |
|    |         | Enterprise           |      |        | blocked 14 bd, 6 held up  |
| 2  | ACC-005 | Kestrel Robotics     | ACT  | 68 amb | Kickoff: no update 6 bd   |
| ...                                                                            |
| 8  | ACC-001 | ...                  | OK   | 100 grn| No issues                 |
+----+---------+----------------------+------+--------+---------------------------+
```

Behaviour: an account whose go-live target has passed with first-value work incomplete is listed with a go-live headline even when no task is flagged. Accounts with no issues stay listed (greyed, "OK") so the reviewer can see coverage. Clicking a row opens Screen 2's detail for that account. Filter chips: segment, tier, issue kind, category. The CSV matches `evaluation/review_queue.csv`, with the formula-injection guard on text cells.

## States and edge cases to design

Account with no tasks; role with no tasks; all tasks done (account "Complete"); dependency cycle in imported data (show a data-error banner naming the tasks, never a blank screen); an account in a time zone where today's date differs from the reviewer's; very long blocker reason (truncate at two lines, expand on click).
