# Limitations and threats to validity

## What this project is not

- It is not a user study. No human has used the prototype. The "six users" test is a ready-to-run protocol (`usability_test_protocol.md`) and a simulated harness.
- The 5 of 6 and 25% figures are **predefined targets**. Neither has been measured with people, and they are not pre-registered in an auditable sense.
- The ranking evaluation is on synthetic portfolios labelled by a rubric I wrote. It compares orderings; it says nothing about real accounts.

## Threats to validity

**Construct validity**

- *Simulated walkthroughs are not users.* The personas follow scripts I wrote, including their scan heuristics and how many queue rows each reads. They can show that a path exists and what it costs in screens. They cannot show confusion, misreading, or what a real person would try.
- *Review time is a conditional feasibility analysis.* Its ten parameters are my guesses with ranges. The saving mostly reflects the structural assumption that a ranked queue lets a reviewer skip scanning unflagged accounts, so it is reported as break-even points and a failure boundary. See `review_time_model.md`.
- *"Action initiated" is defined by me.* The rubric asks for the right account, root-cause task and a role-appropriate action. Initiating an action is not the same as removing the blocker, which only the party owing the input can do; both are recorded.
- *Labels and engine share an author.* The hard-set rubric never calls the engine, but its cut-offs sit near the engine's thresholds on purpose, and the hand-labelled detection cases were written after the engine. Agreement is not independent confirmation. See `hard_set_rubric.md`.
- *Step counts are a proxy.* A step is one screen opened or one action. It ignores reading time and decision difficulty.

**Internal validity**

- *The demonstration blocker is built to be findable.* It is the oldest blocker, at the highest escalation level, on an enterprise account, so the queue ranks it first by construction. That is why ranking quality is evaluated separately on the hard set, against baselines. On that set an oldest-blocker-first ordering is at least as good as the engine, partly because most critical scenarios are long-standing blockers.
- *Baseline paths depend on my persona heuristics.* The baseline personas' account orderings are heuristics I wrote; they are fixed objects and do not depend on the planted case. Both interfaces run the same three search policies (exhaustive, first match, bounded). A different set of heuristics could give a lower or higher baseline success.
- *Parameters.* Detection thresholds (5 business days idle, 3 days overdue grace), escalation ladders and priority weights are documented assumptions. They were not tuned against outcomes. Changes made after seeing results are listed in `evaluation/report.md`, section 5.
- *Within-subject design in the protocol* risks learning and fatigue. Counterbalanced order and two parallel datasets reduce, not remove, this.

**External validity**

- *Synthetic accounts.* Companies, people and timings are generated. The hard set adds benign look-alikes, ordinary slippage and missed go-lives, but it is still far tidier than real data.
- *One seeded case type.* A security questionnaire stalled before SSO. Other kinds of stall (billing, data migration, champion turnover) are not tested.
- *Tiny sample for the real test.* Six participants, five for review time. Intervals are wide.
- *Business days* are Monday to Friday with no holidays. Account time zones affect the review date only through `local_date`, which the generator does not use for ages.

## Engineering caveats

- The Streamlit app is a prototype. It has been run headless with Streamlit's `AppTest` (see the README for the exact result). It has not been used in a browser by a person.
- The Jira CSV and bulk-create JSON follow the documented shapes. I have not imported them into a Jira instance. The project key `ONB` and custom field names are placeholders. Custom fields are left out of the JSON because their ids differ per site.
- The Sheets CSV has not been opened in Google Sheets; cells that begin with `=`, `+`, `-` or `@` are prefixed with `'` to block formula injection.
- No Figma file exists; `wireframes.md` is a spec. Retool is not used.
- Time zone handling uses the standard library `zoneinfo`; on Windows install the `tzdata` package.
- The test matrix ran on Python 3.11, 3.12 and 3.13. Output files are byte-identical across them.

## What a real pilot would measure

See the README section of the same name: time to find a seeded blocker, time to a correct review, accuracy of the flagged list, escalation response times in a live account base, and whether stalled accounts reach first value sooner.
