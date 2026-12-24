# Review-time cost model: a conditional feasibility analysis

This is a **model with assumptions I chose**, not a measurement. Nobody has timed a reviewer. It asks under which assumptions a ranked review queue would beat a manual scan by 25%, and where it fails. The **break-even points and failure boundary are the primary results**; the nominal reduction is one point inside them. Code: `onboardws/timemodel.py`. Outputs: `evaluation/review_time_*.csv` and three SVG charts.

The first version of this project used a model in which rank did nothing (a shuffled queue gave the same time) and the saving was built into one structural assumption. Its 67.8% headline is withdrawn. This model is rank-aware and runs on the 40 hard portfolios (`docs/hard_set_rubric.md`), using the engine's real flags, so missed and false flags are part of every number.

## Conditions

Applied to the same portfolio of 25 accounts:

| | Condition | What the reviewer does |
|---|---|---|
| A | Manual scan | Opens accounts in id order, reads every task row, investigates what looks wrong |
| B | Unranked flagged list | Sees the engine's flags, in id order (a filter only); glances at unflagged accounts and re-checks a share of them |
| C | Ranked flagged list | As B, in queue-rank order |
| D | Ranked list with summaries | As C, and each investigation costs `investigate_factor` times the manual cost because the cause is already summarised |

```
manual(account)   = open_s + n_tasks * scan_s + investigate_s * (visible + p_hidden * hidden + benign_share * look-alikes)
flagged account   = triage_s + n_engine_issues * investigate_s * f        (f = 1 for B and C, investigate_factor for D)
unflagged account = glance_s + spot_check * manual(account)
B, C, D also pay queue_load_s once.
```

A critical account the engine leaves unflagged is found only through a spot-check. In the manual scan an issue that a status and due-date list does not show (a stall, a missed go-live) is noticed with probability `p_hidden`, and benign look-alikes cost `benign_share` of an investigation.

## Outcomes

Per condition: total review time; expected time to the first critical account found (an account never found counts as the full review time); the expected share of critical accounts found within 10 minutes, within 20 minutes, and overall. The full target is: D's total time at least 25% below A **and** critical accounts found overall no lower than in A.

## Assumptions (none comes from observation)

| Parameter | Meaning | Low | Nominal | High |
|---|---|---|---|---|
| `open_s` | Open one account from the list | 10 | 20 | 40 |
| `scan_s` | Read one task row | 2 | 4 | 8 |
| `investigate_s` | Open a flagged task and work out what is wrong, manually | 45 | 90 | 180 |
| `queue_load_s` | Load and read the top of the queue, once | 5 | 10 | 30 |
| `triage_s` | Read a flagged account's row and summary | 15 | 30 | 90 |
| `investigate_factor` | Share of manual investigation still needed (may exceed 1: a summary that costs more than looking) | 0.3 | 0.6 | 1.5 |
| `glance_s` | Read an unflagged row | 1 | 2 | 5 |
| `spot_check` | Share of unflagged accounts re-checked manually (up to 100%) | 0.0 | 0.10 | 1.0 |
| `p_hidden` | Chance a manual reviewer notices an issue that status and due dates do not show | 0.0 | 0.3 | 1.0 |
| `benign_share` | Share of benign look-alikes a manual reviewer investigates | 0.0 | 0.5 | 1.0 |

Parameters are validated at construction (no negative costs, shares between 0 and 1). The ranges were set and widened while I looked at exploratory output, so they are not predefined against the results; see section 5 of the report.

## Analyses

- **Break-even** for each assumption on its own: the value at which D's reduction is exactly 25%, by bisection, or "none" if it never crosses inside the range.
- **Failure boundary:** a grid of `spot_check` (0 to 100%) by `investigate_factor` (0 to 1.5) showing where the full target holds (`review_time_failure_boundary.svg`).
- **Correlated distrust:** spot-checking, summary cost and triage time rise together with a single parameter tau from 0 to 1; the tau at which the reduction falls to 25% is reported.
- **Detection errors:** the engine's flags degraded further by a miss rate and a false-flag rate.
- **Rank effect:** the same flags with the queue order scrambled.
- **Joint draws:** all ten assumptions drawn together from triangular distributions, portfolios resampled each draw. The share of draws meeting the target describes my ranges, not reality.
- **One-at-a-time sensitivity** (tornado) and named stress cases, including the adversarial corner.

## What the model cannot say

- Learning time, acting on issues, interruptions, how real reviewers react to a queue they find wrong, and whether the rubric's idea of "critical" matches an operator's.
- A higher miss rate raises the modelled reduction because there is less to review; the cost appears in the share of critical accounts found, which is why that is part of the target.
- Savings come mainly from not scanning unflagged accounts. Reviewers who re-check them (spot-check near 100%) or who distrust the summaries remove the saving.
