"""Scoring for the usability test in docs/usability_test_protocol.md.

No sessions have been run. This module turns a filled-in scoring sheet into the two predefined criteria, and it is
tested with invented rows that live only in the test suite. The six-person test is formative: it can reveal
problems and give a rough signal, not establish an effect.

Four outcomes are scored for each participant and condition, in order of strength:
  1. account identified   (the named account is the planted one)
  2. root cause identified (the named task is the planted root-cause task)
  3. action initiated      (the facilitator rubric marks the participant's action correct, within 300 seconds, on the right task)
  4. blocker removed       (observed in the prototype; only the party the blocker waits on can do this)

Criteria (predefined in the project brief and the first commit; there is no earlier immutable record):
  1. Action initiated: at least 5 of 6 participants in the workspace condition. Blocker removal is reported, not required,
     because for most roles it depends on someone else.
  2. Review time: the median workspace review time is at least 25% below the median baseline review time, and accuracy does
     not drop (median recall of the flagged accounts is no lower in the workspace). The customer admin does not review
     accounts, so this uses the internal participants (five). With five pairs, individual paired values are shown; no
     interval is computed from them.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Mapping, Sequence

from .models import Dataset
from .review import Tier
from .stats import clopper_pearson, median

TIME_LIMIT_S = 300
TARGET_ACTION_INITIATED = 5
TARGET_REDUCTION = 0.25
CONDITIONS = ("baseline", "workspace")
PER_CONDITION = ("found_account", "root_cause_task", "action_correct", "seconds_to_action", "blocker_removed", "review_seconds", "review_flagged_accounts", "seq_ease_1to7")
COLUMNS = ["participant_id", "role", "first_condition", "baseline_set", "workspace_set"] + [f"{c}_{f}" for c in CONDITIONS for f in PER_CONDITION] + ["facilitator_notes"]

ROLES = ("csm", "implementation_engineer", "account_exec", "customer_admin", "security_reviewer", "onboarding_manager")


def template_rows() -> list[dict[str, str]]:
    """Six empty rows with the counterbalanced order and dataset assignment filled in."""
    rows = []
    for i, role in enumerate(ROLES):
        first = "baseline" if i % 2 == 0 else "workspace"
        base_set = "A" if (i // 2) % 2 == 0 else "B"
        ws_set = "B" if base_set == "A" else "A"
        row = {c: "" for c in COLUMNS}
        row.update(participant_id=f"P{i + 1:02d}", role=role, first_condition=first, baseline_set=base_set, workspace_set=ws_set)
        rows.append(row)
    return rows


def template_csv() -> str:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n")
    w.writeheader()
    w.writerows(template_rows())
    return buf.getvalue()


@dataclass(frozen=True)
class Truth:
    account_id: str
    task_id: str
    flagged_accounts: frozenset[str]  # accounts a correct review should flag


def _num(v: str) -> float | None:
    v = (v or "").strip()
    return float(v) if v else None


def account_identified(row: Mapping[str, str], cond: str, truth: "Truth") -> bool:
    return row.get(f"{cond}_found_account", "").strip() == truth.account_id


def root_cause_identified(row: Mapping[str, str], cond: str, truth: "Truth") -> bool:
    return account_identified(row, cond, truth) and row.get(f"{cond}_root_cause_task", "").strip() == truth.task_id


def action_initiated(row: Mapping[str, str], cond: str, truth: "Truth", limit: int = TIME_LIMIT_S) -> bool:
    """Right account, right root-cause task, an action the rubric marks correct, all within the time limit."""
    secs = _num(row.get(f"{cond}_seconds_to_action", ""))
    return (
        root_cause_identified(row, cond, truth)
        and row.get(f"{cond}_action_correct", "").strip() == "1"
        and secs is not None
        and 0 <= secs <= limit
    )


def blocker_removed(row: Mapping[str, str], cond: str) -> bool:
    return row.get(f"{cond}_blocker_removed", "").strip() == "1"


def recall_precision(row: Mapping[str, str], cond: str, truth: Truth) -> tuple[float, float] | None:
    raw = (row.get(f"{cond}_review_flagged_accounts", "") or "").strip()
    if _num(row.get(f"{cond}_review_seconds", "")) is None:
        return None
    flagged = {x.strip() for x in raw.split(";") if x.strip()}
    tp = len(flagged & truth.flagged_accounts)
    recall = tp / len(truth.flagged_accounts) if truth.flagged_accounts else 1.0
    precision = tp / len(flagged) if flagged else 1.0
    return recall, precision


def score(rows: Sequence[Mapping[str, str]], truths: Mapping[str, Truth], seed: int = 1) -> dict:
    """Compute both criteria. Raises if the sheet is not six rows with distinct participants and known sets."""
    if len(rows) != 6:
        raise ValueError(f"expected 6 participants, got {len(rows)}")
    if len({r["participant_id"] for r in rows}) != 6:
        raise ValueError("participant ids must be distinct")
    out: dict = {"n": 6}
    for cond in CONDITIONS:
        t = lambda r: truths[r[f"{cond}_set"]]
        k = sum(action_initiated(r, cond, t(r)) for r in rows)
        lo, hi = clopper_pearson(k, 6)
        out[f"{cond}_account_identified"] = sum(account_identified(r, cond, t(r)) for r in rows)
        out[f"{cond}_root_cause_identified"] = sum(root_cause_identified(r, cond, t(r)) for r in rows)
        out[f"{cond}_action_initiated"] = k
        out[f"{cond}_action_initiated_ci95"] = (lo, hi)
        out[f"{cond}_blocker_removed"] = sum(blocker_removed(r, cond) for r in rows)
        out[f"{cond}_action_initiated_by_participant"] = {r["participant_id"]: action_initiated(r, cond, t(r)) for r in rows}
    out["criterion_1_met"] = out["workspace_action_initiated"] >= TARGET_ACTION_INITIATED

    pairs = []
    for r in rows:
        if r["role"] == "customer_admin":
            continue
        b = _num(r["baseline_review_seconds"])
        w = _num(r["workspace_review_seconds"])
        rb = recall_precision(r, "baseline", truths[r["baseline_set"]])
        rw = recall_precision(r, "workspace", truths[r["workspace_set"]])
        if b is None or w is None or rb is None or rw is None:
            continue
        pairs.append((r["participant_id"], b, w, rb[0], rw[0]))
    out["review_n"] = len(pairs)
    if len(pairs) >= 2:
        mb, mw = median([p[1] for p in pairs]), median([p[2] for p in pairs])
        out["median_baseline_s"], out["median_workspace_s"] = mb, mw
        out["median_reduction"] = 1 - mw / mb
        per = [1 - p[2] / p[1] for p in pairs]
        out["paired_reductions"] = dict(zip((p[0] for p in pairs), per))
        out["paired_reduction_range"] = (min(per), max(per))  # five pairs: look at the values, not an interval
        recall_ok = median([p[4] for p in pairs]) >= median([p[3] for p in pairs])
        out["accuracy_guard_met"] = recall_ok
        out["criterion_2_met"] = out["median_reduction"] >= TARGET_REDUCTION and recall_ok
    else:
        out["criterion_2_met"] = None
        out["note"] = "fewer than two complete review pairs"
    return out


def parse_csv(text: str) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(text)))


def truth_for_dataset(ds: Dataset) -> Truth:
    """Ground truth for scoring: the seeded task and every account with a root issue (tier act or watch)."""
    from .views import workspace_queue

    flagged = frozenset(i.review.account.account_id for i in workspace_queue(ds) if i.review.tier is not Tier.OK)
    return Truth(ds.seeded.account_id, ds.seeded.task_id, flagged)


def main(argv: list[str] | None = None) -> int:
    """python -m onboardws.usability scoring_sheet.csv  (prints both criteria; refuses an incomplete sheet)."""
    import sys

    from .generate import SEED_A, SEED_B, generate_dataset

    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("usage: python -m onboardws.usability SCORING_SHEET.csv")
        return 2
    rows = parse_csv(open(args[0], newline="").read())
    truths = {"A": truth_for_dataset(generate_dataset(SEED_A, blocker_index=14)), "B": truth_for_dataset(generate_dataset(SEED_B, blocker_index=9))}
    out = score(rows, truths)
    for k in sorted(out):
        print(f"{k}: {out[k]}")
    print("Criterion 1 (5 of 6 initiate the right action in workspace):", out["criterion_1_met"])
    print("Criterion 2 (median review time 25% lower, accuracy not lower):", out["criterion_2_met"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
