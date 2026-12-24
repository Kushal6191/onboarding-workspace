# Usability test protocol (ready to run, not yet run)

**Status: no session has been run.** This document is the plan and the scripts. Nothing in this repository reports a human result. The targets below are predefined success criteria, written before any data exists. They are not pre-registered in any auditable sense: they were stated in the project brief and appear in this repository's first commit, and no earlier immutable record exists. The study is **formative**: six people can reveal gross failures and confusing screens, not establish an effect.

## 1. Questions and predefined criteria

| # | Question | Predefined criterion |
|---|---|---|
| 1 | Can users find the seeded blocker and start the right action in the workspace? | At least **5 of 6** participants reach **action initiated** in the workspace condition: the right account, the right root-cause task, and an action the facilitator rubric marks correct, all within **300 seconds**. |
| 2 | Is account review faster? | The median workspace review time is at least **25% below** the median baseline review time, **and** accuracy does not drop (median recall of the flagged accounts is no lower in the workspace). |

With six participants these criteria can screen a design, not prove it. A result of 5 of 6 has an exact 95% interval of about 36% to 100%; 6 of 6 has a lower bound of about 54%. Report the interval with the count.

If a criterion is missed, report it as missed. Do not change a threshold, a time limit or a rubric after seeing data. If a change is unavoidable (for example a broken prototype screen), record it in the notes column and in a "changes" section of the write-up.

Four outcomes are recorded and reported separately, because notifying someone is not the same as removing the problem:

1. **Account identified.** The participant named the right account.
2. **Root cause identified.** The right account and the right root-cause task.
3. **Action initiated** (the endpoint for criterion 1). Root cause identified, plus an action the rubric marks correct, within 300 seconds. A nudge, an escalation or a request counts; it does not mean the blocker is gone.
4. **Blocker removed and dependent work resumed.** The blocked task is no longer blocked and work that waited on it has restarted. Only the party that owes the input can do this, so internal participants will normally score no here; record it, but do not score criterion 1 on it.

## 2. Design

Within-subject, two conditions, counterbalanced.

- **Baseline condition (manual scan).** The participant sees an account list, then opens one account at a time to see its task list (title, owner, status, due date). A detail lookup gives last update, blocker start date and reason. This is `data/baseline_set_{a,b}_*.csv` loaded into a spreadsheet (one tab per file, the participant may filter and sort). It reproduces what `baseline_*` views in `onboardws/views.py` show.
- **Workspace condition.** The Streamlit prototype (`streamlit run app/streamlit_app.py`) with the role checklist, blocker escalation and review queue tabs. Pick the dataset in the sidebar.
- **Two parallel datasets.** Set A (seeded blocker on ACC-014) and Set B (ACC-009) have the same structure and different data, so a participant never sees the same blocker twice. Assignment and order are in `data/usability_scoring_template.csv`: three participants start with the baseline, three with the workspace; each dataset is used in each condition by three participants.
- **Facilitator-only files.** `data/set_*_accounts.json` and `data/facilitator_ground_truth_set_*.json` reveal the seeded blocker. Never open them on a shared screen.

## 3. Participants

Six, one per role: customer success manager, implementation engineer, account executive, customer admin, security reviewer, onboarding manager. Recruit people who do this work or something close to it (a customer-side IT or operations admin can stand in for the customer admin). Do not recruit classmates who have seen the prototype.

The customer admin sees only their own account, so that participant does Task 1 in both conditions and skips Task 2. Review time (criterion 2) therefore rests on **five** participants.

## 4. Consent note (read aloud; keep a signed or recorded yes)

> You are helping test a prototype, not testing you. All the accounts and people in it are made up. I will ask you to find a problem in a set of onboarding accounts and then to review a list of accounts, once with each of two tools, while I time you. I will take notes on what you do and say. I will not record audio or video unless you agree separately. Your name will not appear in anything we share; we use a participant number. You can stop at any time or skip a task without giving a reason. Do you agree to take part?

Store the consent record separately from the scoring sheet. The scoring sheet holds participant numbers only.

## 5. Session script (about 90 minutes; allow 100)

1. Consent and background (5 min). Ask role, years in the role, tools used. Do not ask for employer or customer names.
2. Orientation (5 min). Read: "You will use two tools. The first one shows account task lists. The second one is a prototype of a workspace. Think aloud as you work. I will not help once a task starts."
3. First condition (about 35 min): Task 1, SEQ, Task 2, SEQ.
4. Break (5 min).
5. Second condition (about 35 min): the same, with the other tool and the other dataset.
6. Debrief (5 min): what was easy, what was confusing, what would they change. Write down words used, but do not treat them as measures.

### Task 1: find and address the blocker (limit 300 seconds)

Read exactly (both tasks, both conditions): "Treat today as Monday 2 November 2026." Then read: "A customer success lead says one account is stuck before its security and SSO setup is finished. Find the account that has been blocked longest on a security or SSO item. Tell me which task is the root cause and who has to act next. Then show me what you would do about it from your role."

Start the clock when you finish reading. Stop it when the participant has named the account, the task and shown or stated an action. Write down account, task and action as they say them. At 300 seconds stop and record "no" if they have not finished.

**Action rubric** (judged by the facilitator from the notes, 1 = correct): the participant must direct the action to the party that has to act next (the customer admin, for the seeded blocker) or escalate it to the next level of the account team. Customer admin participants are correct if they supply or say they will supply the missing questionnaire answers. "I would look into it" without a named party or a recorded action is 0.

### Task 2: review all accounts (cap 35 minutes; internal roles only)

Read exactly: "Treat today as Monday 2 November 2026. Review all 25 accounts as you would on a Monday morning. List every account that has a stalled, blocked or overdue task that someone needs to follow up on. Say 'done' when you have your list."

Start the clock on the first screen action. Stop at "done". Record the list of account ids. If the cap is reached, record the cap and mark the row "censored" in notes. Do not tell the participant how many accounts the answer should hold.

### Single Ease Question (after each task)

"Overall, how difficult or easy was this task?" 1 (very difficult) to 7 (very easy). Record under `seq_ease_1to7` (one value per condition, taken after Task 1).

## 6. Scoring sheet

`data/usability_scoring_template.csv`, one row per participant:

| Column | Meaning |
|---|---|
| `participant_id`, `role` | Pre-filled, P01 to P06 |
| `first_condition`, `baseline_set`, `workspace_set` | Pre-filled counterbalancing |
| `<cond>_found_account`, `<cond>_root_cause_task` | What the participant named (e.g. `ACC-014`, `ACC-014/sec_quest`) |
| `<cond>_action_correct` | 1 or 0 from the rubric |
| `<cond>_blocker_removed` | 1 if the blocked task was actually unblocked in the session (customer admin only, normally), else 0 |
| `<cond>_seconds_to_action` | Task 1 time in seconds until the action was initiated; leave blank if not finished |
| `<cond>_review_seconds` | Task 2 time in seconds (blank for the customer admin) |
| `<cond>_review_flagged_accounts` | Account ids listed, separated by `;` |
| `<cond>_seq_ease_1to7` | SEQ after Task 1 |
| `facilitator_notes` | Anything that went wrong, censoring, protocol changes |

`<cond>` is `baseline` or `workspace`.

## 7. How to compute the two results

```bash
python -m onboardws.usability data/usability_scoring_template.csv   # replace with the filled copy
```

The scorer refuses a sheet that does not have six distinct participants. It then reports:

1. **The four outcomes** per condition, with the count of **action initiated** and its exact 95% interval (Clopper-Pearson; 5 of 6 is 35.9% to 99.6%, 6 of 6 is 54.1% to 100%). Criterion 1 is met when the workspace count of action initiated is 5 or more.
2. **Review reduction**: `1 - median(workspace review seconds) / median(baseline review seconds)` over the internal participants with complete rows, the five paired per-participant reductions, listed individually with their minimum and maximum (no bootstrap interval: with five values it only restates the range), and the accuracy guard (median recall of `facilitator_ground_truth_set_*.json` flagged accounts in the workspace is at least the baseline's). Criterion 2 is met when the reduction is 25% or more and the guard holds.

By hand: recall = (listed accounts that are in the ground-truth list) / (accounts in the ground-truth list); precision = the same count over the number listed.

The scoring code is tested on invented rows that live only in `tests/test_usability.py`. Do not copy them into a results table.

## 8. Reporting

Report the counts of all four outcomes, intervals, the five paired reductions, every participant's notes on failure, and the SEQ values as a list (not a mean of six). State the date, the prototype commit and the dataset seeds. Say plainly which criteria were met, which were not and that six people cannot establish an effect. Quotes are fine if they are real and the participant agreed; never paraphrase a participant into a quote.
