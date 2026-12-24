# Hard evaluation set: written relevance rubric

The hard set (`onboardws/hardset.py`) is 40 synthetic portfolios of 25 accounts. Each portfolio plants the same 20 scenarios on different accounts, with the number of days drawn per seed; the remaining accounts are clean apart from natural slippage and natural missed go-lives. The scenario list is printed in `evaluation/report.md`.

This rubric assigns each account a relevance grade from **how long things have been stuck**. The grading functions (`task_grade`, `golive_grade`, `account_grade`) take only those durations; they do not call the detection, escalation or scoring code, and they ignore segment and ARR. The engine weights segment, which can cost it rank; that is deliberately part of what is tested.

I wrote the rubric and the engine. The rubric's cut-offs (5 and 10 business days) sit near the engine's thresholds and ladders because both express the same intended policy. Agreement is therefore not independent confirmation of either. The hand-labelled detection cases (`onboardws/detection_eval.py`) were written after the engine.

## Task grade

Business days stuck are the business days between the planted start date and the as-of date (2 November 2026). The start date is the blocker start, the last update, or the due date, depending on the kind, and is placed a number of calendar days back that is drawn per seed from the scenario's range. A task is *on the path* unless it is the executive check-in, which happens after first value.

| Kind | On path | Off path |
|---|---|---|
| Blocked | 3 if stuck 10 or more; 2 if 5 to 9; 1 if 1 to 4 | 2 if 10 or more; 1 if 1 or more |
| Stalled (no update) | 3 if 10 or more; 2 if 5 to 9; else 0 | 2 if 10 or more; 1 if 5 to 9; else 0 |
| Late but moving | 2 if 10 or more; 1 if 3 to 9; else 0 | 1 if 3 or more; else 0 |
| Customer-requested pause, approved extension, stale status after completion, recently unblocked | 0 | 0 |

## Go-live grade

Business days past the go-live target while first-value work is incomplete: 3 if 10 or more, 2 if 5 to 9, 1 if 1 to 4, else 0. Natural missed go-lives are graded on every account, planted or not.

## Account grade

The highest task or go-live grade on the account. Two or more grade-2 problems on one account compound to grade 3. An account is *critical* when its grade is 3; an account should be *flagged* when its grade is at least 1.

## Metrics

- **Recall@3:** critical accounts in the top 3, divided by min(3, number of critical accounts in the portfolio).
- **NDCG@5:** gain 2^grade - 1, discounted by log2(rank + 1), against the ideal order.
- **Critical miss rate:** share of critical accounts outside the top 5.
- Baselines: oldest blocker first; earliest unfinished due date first; highest escalation level first; random order (expectation over 200 shuffles).
- Intervals: 95% percentile bootstrap over portfolios; paired differences against each baseline.

## History

The scenarios, rubric, baselines and seed range were designed before the 40-portfolio numbers existed. One labelling fix was made after exploratory output (natural go-live misses were not graded, which produced false flags in the detection count). See section 5 of `evaluation/report.md`.
