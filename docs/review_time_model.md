# Review-time cost model

This is a **model with assumptions I chose**, not a measurement. Nobody has timed a reviewer. It exists to show what the 25% target depends on, and where it would fail. Code: `onboardws/timemodel.py`. Outputs: `evaluation/review_time_*.csv` and the two SVG charts.

## Definitions

Seconds of reviewer time for one review cycle over all accounts.

**Baseline (manual scan).** For each account: open it, read every task row, and investigate each account that has an issue.

```
B = sum over accounts [ open_s + n_tasks * scan_s + n_issues * investigate_s ]
```

**Workspace (prioritised queue).** Load the queue once. Triage each flagged account from its summary. Spend a fraction of the baseline investigation time per issue, because the cause is already summarised. Glance at each unflagged account. Spot-check a share of unflagged accounts the baseline way, because reviewers may not trust the queue at first.

```
W = queue_load_s
  + sum over flagged accounts   [ triage_s + n_issues * investigate_s * investigate_factor ]
  + sum over unflagged accounts [ glance_s + spot_check * (open_s + n_tasks * scan_s) ]
```

**Modelled reduction** = `1 - W / B`. Target: 25% or more.

`n_tasks`, `n_issues` and the flagged flag come from the real engine run on the 25 accounts. An account is flagged when it has at least one root-cause issue (tier act or watch).

## Assumptions

| Parameter | Meaning | Low | Nominal | High |
|---|---|---|---|---|
| `open_s` | Open one account from the list | 10 | 20 | 40 |
| `scan_s` | Read one task row | 2 | 4 | 8 |
| `investigate_s` | Open a flagged task and work out what is wrong, manual | 45 | 90 | 180 |
| `queue_load_s` | Load and read the top of the queue, once | 5 | 10 | 30 |
| `triage_s` | Read a flagged account's row and summary | 15 | 30 | 90 |
| `investigate_factor` | Share of the manual investigation still needed | 0.3 | 0.6 | 1.0 |
| `glance_s` | Read an unflagged row | 1 | 2 | 5 |
| `spot_check` | Share of unflagged accounts re-checked manually | 0.0 | 0.10 | 0.5 |

None of these comes from observation. The ranges were set before the first run and have not changed.

## Analyses

- **Nominal** value of the reduction.
- **Monte Carlo**: all eight parameters drawn together from triangular distributions over the ranges above, resampling the 25 accounts with replacement each draw (5,000 draws, seed 1). The spread mixes assumption uncertainty with account-mix uncertainty. The share of draws above 25% is a statement about my ranges, not about reality.
- **One-at-a-time sensitivity** (tornado): each parameter at its low and high value, the rest nominal.
- **Break-even**: the value of a parameter at which the reduction equals exactly 25%, found by bisection.
- **Flagged share sweep**: the reduction if 20% to 100% of accounts carried issues instead of 28%.
- **Stress scenarios**, including full re-scanning of unflagged accounts and an adversarial corner (baseline costs low, workspace costs high), where the workspace loses.

## What the model cannot say

- It treats both workflows as finding the same issues. In the baseline task list a stalled task shows no signal, so a real manual review may miss issues and be faster and less accurate. The human test checks accuracy with a guard.
- Savings come from skipping the scan of unflagged accounts. If the real portfolio has many flagged accounts, or reviewers re-scan, the saving shrinks (see the sweep). The break-even for re-scanning is the main risk to the target.
- It ignores learning time, acting on issues, interruptions, and the cost of a wrong queue.
