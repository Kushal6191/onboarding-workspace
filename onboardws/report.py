"""Build data/ and evaluation/ from the code. Every number in the report comes from this module running."""

from __future__ import annotations

import csv
import io
import json
import random
from dataclasses import asdict
from pathlib import Path

from . import timemodel as tm
from .dataio import dataset_json, tasks_csv
from .detection_eval import evaluate_hand_cases, evaluate_portfolios
from .exports import jira_csv, jira_json, sheets_csv
from .generate import SEED_A, SEED_B, generate_dataset
from .hardset import HARD_SEEDS, SCENARIOS, Portfolio, evaluate_portfolio, generate_portfolio, unflagged_critical
from .models import Dataset, Segment, Status
from .review import QueueItem, QueueWeights, review_queue
from .stats import bootstrap_ci, mean, paired_bootstrap_diff
from .usability import template_csv, truth_for_dataset
from .views import baseline_account_list, baseline_task_detail, baseline_task_list, workspace_queue
from .walkthrough import BOUNDED_ITEMS, POLICIES, SIMULATION_LABEL, STEP_BUDGET, WalkResult, run_walkthroughs

SETS = (("A", SEED_A, 14), ("B", SEED_B, 9))
MC_DRAWS = 1000
BUDGETS = (10, 20, 30, 40, 60, 1000)
METRICS = ("recall_at_3", "ndcg_at_5", "critical_miss_rate")
RANKER_ORDER = ("engine_queue", "oldest_blocker_first", "earliest_due_first", "escalation_level_first", "random_expected")
INTERNAL = ("P1", "P2", "P3", "P5", "P6")


def _csv(rows: list[dict], columns: list[str] | None = None) -> str:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=columns or list(rows[0].keys()), lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: (f"{v:.4f}" if isinstance(v, float) else v) for k, v in r.items()})
    return buf.getvalue()


def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _md_table(header: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def rank_robustness(ds: Dataset, n: int = 300, seed: int = 7) -> dict:
    """Re-rank a demonstration dataset under randomly perturbed priority weights. A side check only."""
    rng = random.Random(seed)
    base = QueueWeights()
    ranks = []
    for _ in range(n):
        w = QueueWeights(
            kind=tuple((k, v * (0.5 + rng.random())) for k, v in base.kind),
            impact_per_task=0.1 + 0.4 * rng.random(),
            segment=((Segment.ENTERPRISE, 1.0 + rng.random()), (Segment.MID_MARKET, 1.0 + 0.5 * rng.random()), (Segment.SMB, 1.0)),
            go_live_missed_bonus=10 * rng.random(),
        )
        q = workspace_queue(ds, weights=w)
        ranks.append(next(i.rank for i in q if i.review.account.account_id == ds.seeded.account_id))
    return {"draws": n, "rank_1": sum(r == 1 for r in ranks), "worst_rank": max(ranks)}


def detection_check(ds: Dataset, items: list[QueueItem]) -> dict:
    """Regression fixture: planted issues of a demonstration dataset must be found, with no other root issue flagged."""
    planted = {ds.seeded.task_id} | {t for _a, t, _n in ds.seeded.distractors}
    found = {s.issue.task_id for it in items for s in it.review.issues}
    return {"planted": len(planted), "detected": len(found & planted), "missed": sorted(planted - found), "extra": sorted(found - planted)}


# ---------------- Evaluations ----------------

def evaluate_demo_set(label: str, seed: int, blocker_index: int) -> dict:
    ds = generate_dataset(seed, blocker_index=blocker_index)
    items = workspace_queue(ds)
    return {
        "label": label, "ds": ds, "items": items, "detect": detection_check(ds, items),
        "robust": rank_robustness(ds), "walks": run_walkthroughs(ds),
        "seeded_rank": next(i.rank for i in items if i.review.account.account_id == ds.seeded.account_id),
        "seeded_task": ds.seeded.task_id,
    }


def evaluate_ranking(portfolios: list[Portfolio]) -> dict:
    per = [evaluate_portfolio(p) for p in portfolios]
    summary = []
    for r in RANKER_ORDER:
        row: dict = {"ranker": r}
        for m in METRICS:
            vals = [x[r][m] for x in per]
            lo, hi = bootstrap_ci(vals, mean, n=2000, seed=11)
            row[m], row[m + "_lo"], row[m + "_hi"] = mean(vals), lo, hi
        summary.append(row)
    diffs = []
    for base in RANKER_ORDER[1:]:
        for m in METRICS:
            d, lo, hi = paired_bootstrap_diff([x["engine_queue"][m] for x in per], [x[base][m] for x in per], n=2000, seed=13)
            diffs.append({"versus": base, "metric": m, "engine_minus_other": d, "lo": lo, "hi": hi})
    unflagged = crit_total = 0
    ranks: dict[str, list[int]] = {}
    fp: dict[str, int] = {}
    seen: dict[str, int] = {}
    for p in portfolios:
        q = review_queue(p.dataset.accounts, p.dataset.as_of)
        unflagged += len(unflagged_critical(p, q))
        crit_total += len(p.critical_ids)
        for it in q:
            lab = p.labels[it.review.account.account_id]
            ranks.setdefault(lab.scenario, []).append(it.rank)
            if lab.grade == 0:
                seen[lab.scenario] = seen.get(lab.scenario, 0) + 1
                if it.review.tier.value != "ok":
                    fp[lab.scenario] = fp.get(lab.scenario, 0) + 1
    scen = [{"scenario": k, "accounts": len(v), "mean_engine_rank": mean(v), "worst_engine_rank": max(v)} for k, v in sorted(ranks.items(), key=lambda kv: (mean(kv[1]), kv[0]))]
    fp_rows = [{"scenario": k, "grade0_accounts": seen[k], "flagged": fp.get(k, 0)} for k in sorted(seen)]
    per_portfolio = [{"seed": p.seed, "ranker": r, **{m: x[r][m] for m in METRICS}} for p, x in zip(portfolios, per) for r in RANKER_ORDER]
    return {"summary": summary, "diffs": diffs, "unflagged": unflagged, "critical_total": crit_total, "scenario_rows": scen, "fp_rows": fp_rows, "per_portfolio": per_portfolio, "n": len(portfolios)}


def _adversarial() -> tm.Params:
    """Baseline-side costs at their low end, workspace-side costs and distrust at their high end."""
    base = ("open_s", "scan_s", "investigate_s", "p_hidden", "benign_share")
    return tm.Params(**{k: (v[0] if k in base else v[2]) for k, v in tm.RANGES.items()})


def evaluate_time(portfolios: list[Portfolio]) -> dict:
    views = [tm.views_from_portfolio(p, review_queue(p.dataset.accounts, p.dataset.as_of)) for p in portfolios]
    rng = random.Random("shuffle")
    spots = [i / 20 for i in range(21)]
    factors = [i / 10 for i in range(16)]
    return {
        "views": views, "nominal": tm.evaluate(views, tm.Params()),
        "mc": tm.monte_carlo(views, MC_DRAWS, seed=1),
        "shuffled": tm.evaluate([tm.shuffled_rank_views(v, rng) for v in views], tm.Params()),
        "tornado": tm.tornado(views),
        "trust": tm.trust_sweep(views, [0.0, 0.25, 0.5, 0.75, 1.0]), "trust_break_even": tm.trust_break_even(views),
        "break_even": {k: tm.break_even(views, k) for k in tm.RANGES},
        "grid": tm.failure_grid(views, spots, factors), "spots": spots, "factors": factors,
        "errors": tm.detection_error_table(views, [0.0, 0.1, 0.25, 0.5], [0.0, 0.1, 0.25]),
        "reviewer_case": tm.evaluate(views, tm.Params(spot_check=0.5, investigate_factor=1.0, triage_s=70)),
        "adversarial": tm.evaluate(views, _adversarial()),
        "full_recheck": tm.evaluate(views, tm.Params(spot_check=1.0)),
    }


def _walk_rows(label: str, walks: list[WalkResult]) -> list[dict]:
    return [{"dataset": label, "label": SIMULATION_LABEL, **asdict(w)} for w in walks]


def evaluate_walkthroughs_hard(portfolios: list[Portfolio]) -> dict:
    runs: list[dict] = []
    budget_rows: list[dict] = []
    for p in portfolios:
        runs += _walk_rows(f"hard-{p.seed}", run_walkthroughs(p.dataset))
        for b in BUDGETS:
            for w in run_walkthroughs(p.dataset, budget=b):
                budget_rows.append({"budget": b, "interface": w.interface, "policy": w.policy, "persona_id": w.persona_id, "account_identified": w.account_identified, "action_initiated": w.action_initiated, "gave_up": w.gave_up})
    return {"runs": runs, "budget_rows": budget_rows}


def _summ(rows: list[dict], by: tuple[str, ...]) -> list[dict]:
    groups: dict[tuple, list[dict]] = {}
    for r in rows:
        groups.setdefault(tuple(r[k] for k in by), []).append(r)
    out = []
    for key, rs in sorted(groups.items()):
        ident = [r["first_correct_identification_step"] for r in rs if r["first_correct_identification_step"] not in (None, "")]
        out.append({
            **dict(zip(by, key)), "runs": len(rs),
            "account_identified": sum(bool(r["account_identified"]) for r in rs),
            "root_cause_identified": sum(bool(r["root_cause_identified"]) for r in rs),
            "action_initiated": sum(bool(r["action_initiated"]) for r in rs),
            "blocker_removed": sum(bool(r["blocker_removed"]) for r in rs),
            "dependent_work_resumed": sum(bool(r["dependent_work_resumed"]) for r in rs),
            "mean_screens": mean([r["screens"] for r in rs]),
            "mean_rows_read": mean([r["rows_read"] for r in rs]),
            "mean_screens_to_first_identification": mean(ident) if ident else 0.0,
            "never_identified": len(rs) - len(ident),
        })
    return out


# ---------------- SVG charts (no plotting dependency, fixed number formatting) ----------------

def _svg_hist(values: list[float], target: float, nominal: float, title: str) -> str:
    w, h, left, bottom, top = 640, 340, 60, 50, 50
    lo, hi, bins = -0.2, 1.0, 24
    counts = [0] * bins
    for v in values:
        counts[min(bins - 1, max(0, int((v - lo) / (hi - lo) * bins)))] += 1
    cmax = max(counts)
    pw, ph = w - left - 20, h - top - bottom
    x = lambda v: left + (v - lo) / (hi - lo) * pw
    bars = []
    for i, c in enumerate(counts):
        bh = c / cmax * ph
        bars.append(f'<rect x="{x(lo + i * (hi - lo) / bins):.1f}" y="{top + ph - bh:.1f}" width="{pw / bins - 1:.1f}" height="{bh:.1f}" fill="#4c78a8"/>')
    ticks = "".join(f'<text x="{x(t / 10):.1f}" y="{top + ph + 18}" font-size="11" text-anchor="middle">{t * 10}%</text>' for t in range(-2, 11, 2))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="sans-serif" role="img" aria-label="{title}">'
        f'<rect width="{w}" height="{h}" fill="white"/><text x="{left}" y="24" font-size="14" font-weight="bold">{title}</text>'
        f'{"".join(bars)}<line x1="{left}" y1="{top + ph}" x2="{left + pw}" y2="{top + ph}" stroke="#333"/>{ticks}'
        f'<line x1="{x(target):.1f}" y1="{top}" x2="{x(target):.1f}" y2="{top + ph}" stroke="#c0392b" stroke-width="2" stroke-dasharray="5 4"/>'
        f'<text x="{x(target) + 4:.1f}" y="{top + 12}" font-size="11" fill="#c0392b">25% target</text>'
        f'<line x1="{x(nominal):.1f}" y1="{top}" x2="{x(nominal):.1f}" y2="{top + ph}" stroke="#222" stroke-width="2"/>'
        f'<text x="{x(nominal) + 4:.1f}" y="{top + 26}" font-size="11">nominal {nominal * 100:.1f}%</text>'
        f'<text x="{left + pw / 2}" y="{h - 10}" font-size="12" text-anchor="middle">Modelled reduction, ranked list with summaries vs manual scan (assumption draws; not measured)</text></svg>\n'
    )


def _svg_tornado(rows: list[dict], nominal: float, target: float) -> str:
    w, rowh, left, top = 640, 28, 170, 56
    h = top + rowh * len(rows) + 50
    pw = w - left - 30
    lo_x, hi_x = -0.3, 1.0
    x = lambda v: left + (v - lo_x) / (hi_x - lo_x) * pw
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="sans-serif" role="img" aria-label="One-at-a-time sensitivity of modelled reduction"><rect width="{w}" height="{h}" fill="white"/>',
             '<text x="20" y="24" font-size="14" font-weight="bold">One assumption at a time, others at nominal</text>']
    for i, r in enumerate(rows):
        y = top + i * rowh
        a, b = sorted((r["reduction_at_low"], r["reduction_at_high"]))
        parts.append(f'<text x="{left - 8}" y="{y + 16}" font-size="12" text-anchor="end">{r["parameter"]}</text>')
        parts.append(f'<rect x="{x(a):.1f}" y="{y + 4}" width="{max(1.0, x(b) - x(a)):.1f}" height="16" fill="#4c78a8"/>')
        parts.append(f'<text x="{x(b) + 4:.1f}" y="{y + 16}" font-size="10">{a * 100:.0f}% to {b * 100:.0f}%</text>')
    ybot = top + rowh * len(rows)
    parts.append(f'<line x1="{x(nominal):.1f}" y1="{top - 4}" x2="{x(nominal):.1f}" y2="{ybot}" stroke="#222" stroke-width="2"/>')
    parts.append(f'<line x1="{x(target):.1f}" y1="{top - 4}" x2="{x(target):.1f}" y2="{ybot}" stroke="#c0392b" stroke-width="2" stroke-dasharray="5 4"/>')
    parts.append(f'<text x="{x(target):.1f}" y="{top - 8}" font-size="11" fill="#c0392b" text-anchor="middle">25% target</text>')
    parts.append(f'<text x="{x(nominal):.1f}" y="{ybot + 16}" font-size="11" text-anchor="middle">nominal {nominal * 100:.1f}%</text>')
    parts.append(f'<text x="{left + pw / 2}" y="{h - 8}" font-size="12" text-anchor="middle">Modelled reduction (not measured)</text></svg>\n')
    return "".join(parts)


def _svg_failure_grid(grid: list[dict], spots: list[float], factors: list[float], nominal_spot: float, nominal_factor: float) -> str:
    cw, ch, left, top = 22, 20, 70, 60
    w = left + cw * len(spots) + 190
    h = top + ch * len(factors) + 70
    fidx = {round(f, 6): i for i, f in enumerate(factors)}
    sidx = {round(s, 6): i for i, s in enumerate(spots)}
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="sans-serif" role="img" aria-label="Where the 25 percent target fails: spot-check share against summary cost"><rect width="{w}" height="{h}" fill="white"/>',
             '<text x="20" y="24" font-size="14" font-weight="bold">Failure boundary: spot-check share vs cost of reading a summary</text>',
             '<text x="20" y="42" font-size="11">Other assumptions at nominal. Cell colour: does D beat the manual scan by 25% while finding at least as many critical accounts?</text>']
    for r in grid:
        i, j = sidx[round(r["spot_check"], 6)], fidx[round(r["investigate_factor"], 6)]
        parts.append(f'<rect x="{left + i * cw}" y="{top + (len(factors) - 1 - j) * ch}" width="{cw - 1}" height="{ch - 1}" fill="{"#4c78a8" if r["target_met"] else "#f58518"}"/>')
    for i in range(0, len(spots), 4):
        parts.append(f'<text x="{left + i * cw + cw / 2:.1f}" y="{top + ch * len(factors) + 14}" font-size="10" text-anchor="middle">{spots[i] * 100:.0f}%</text>')
    for j in range(0, len(factors), 3):
        parts.append(f'<text x="{left - 6}" y="{top + (len(factors) - 1 - j) * ch + 14}" font-size="10" text-anchor="end">{factors[j]:.1f}</text>')
    nx = left + round(nominal_spot * (len(spots) - 1)) * cw + cw / 2
    ny = top + (len(factors) - 1 - round(nominal_factor * 10)) * ch + ch / 2
    parts.append(f'<circle cx="{nx:.1f}" cy="{ny:.1f}" r="5" fill="white" stroke="black" stroke-width="2"/>')
    parts.append(f'<text x="{left + cw * len(spots) / 2}" y="{h - 26}" font-size="12" text-anchor="middle">Share of unflagged accounts re-checked manually (spot_check)</text>')
    parts.append(f'<text transform="translate(14 {top + ch * len(factors) / 2}) rotate(-90)" font-size="12" text-anchor="middle">investigate_factor</text>')
    lx = left + cw * len(spots) + 20
    parts.append(f'<rect x="{lx}" y="{top}" width="14" height="14" fill="#4c78a8"/><text x="{lx + 20}" y="{top + 12}" font-size="11">target met</text>')
    parts.append(f'<rect x="{lx}" y="{top + 24}" width="14" height="14" fill="#f58518"/><text x="{lx + 20}" y="{top + 36}" font-size="11">target missed</text>')
    parts.append(f'<circle cx="{lx + 7}" cy="{top + 55}" r="5" fill="white" stroke="black" stroke-width="2"/><text x="{lx + 20}" y="{top + 59}" font-size="11">nominal</text></svg>\n')
    return "".join(parts)


# ---------------- Markdown ----------------

def _wsum(rows: list[dict], interface: str, policy: str) -> dict:
    internal = [x for x in rows if x["persona_id"] in INTERNAL]
    return next(r for r in _summ(internal, ("interface", "policy")) if r["interface"] == interface and r["policy"] == policy)


def render_report(demo: list[dict], hard: list[Portfolio], rank: dict, det_hand: dict, det_hard: dict, time: dict, wh: dict) -> str:
    a, b = demo
    ds: Dataset = a["ds"]
    L: list[str] = []
    n_acc = sum(len(p.dataset.accounts) for p in hard)
    grade_counts = {g: sum(1 for p in hard for lab in p.labels.values() if lab.grade == g) for g in range(4)}
    nom = time["nominal"]
    mcr = time["mc"]["reductions"]
    lo, med, hi = tm.percentile(mcr, 2.5), tm.percentile(mcr, 50), tm.percentile(mcr, 97.5)
    share_met = time["mc"]["share_target_met"]
    tau = time["trust_break_even"]
    L.append("# Evaluation report\n")
    L.append("> **Data notice.** Every account, person and number is synthetic. **No usability test has been run with any human.** "
             "The walkthrough results are scripted personas (SIMULATED). The review-time results are a cost model with assumptions I chose: a conditional feasibility analysis, not a measurement. "
             "The ranking results compare the review queue with simpler orderings on synthetic portfolios labelled by my own written rubric. "
             "None of this is evidence about real users or real accounts. Everything here is regenerated by `python run.py`.\n")
    L.append("## Targets and where they stand\n")
    L.append(_md_table(
        ["Target (predefined)", "How it will be measured", "Result here", "Status"],
        [
            ["5 of 6 users find the blocker and initiate an appropriate action", "Six participants, workspace condition, 300 s limit (docs/usability_test_protocol.md). Formative: six people can only show gross failure", "None: no session has run. Scripted personas are in section 4", "**Unmeasured.** Protocol ready"],
            ["25% faster account review", "Median review time, baseline vs workspace, five internal participants, with an accuracy guard", f"Cost model: {_pct(nom['D']['reduction_vs_A'])} at nominal assumptions; the full target is met in {_pct(share_met)} of joint assumption draws; the reduction falls to 25% at a distrust level of " + ("none within range" if tau is None else f"{tau:.2f} on a 0 to 1 scale"), "**Unmeasured with humans.** Feasible under stated conditions only"],
        ]))
    L.append("\n\"Predefined\" means the targets were written in the project brief and appear in this repository's first commit. There is no earlier immutable record, so they are not pre-registered in any auditable sense. The repository has one commit before this revision.\n")

    L.append("## 1. Data and labels\n")
    seg = {s: sum(x.segment is s for x in ds.accounts) for s in Segment}
    st = {s: sum(t.status is s for x in ds.accounts for t in x.tasks) for s in Status}
    L.append(f"**Demonstration datasets.** Set A (seed {ds.seed}, as-of {ds.as_of.isoformat()}): 25 accounts ({seg[Segment.SMB]} SMB, {seg[Segment.MID_MARKET]} mid-market, {seg[Segment.ENTERPRISE]} enterprise), "
             f"{sum(len(x.tasks) for x in ds.accounts)} tasks ({st[Status.DONE]} done, {st[Status.IN_PROGRESS]} in progress, {st[Status.BLOCKED]} blocked, {st[Status.TODO]} to do). "
             "Set B has the same structure with the planted blocker on a different account. Each has one planted blocker and six distractors. They are teaching fixtures, regression fixtures and the source of the usability-test materials. "
             "They are not an evaluation of ranking quality: the planted blocker is the oldest, most escalated issue by construction.\n")
    for s in demo:
        L.append(f"- Set {s['label']}: planted account {s['ds'].seeded.account_id}, task `{s['seeded_task']}`, queue rank {s['seeded_rank']} of 25; detection regression: {s['detect']['detected']} of {s['detect']['planted']} planted issues found, missed {s['detect']['missed'] or 'none'}, extra {s['detect']['extra'] or 'none'}.")
    L.append("")
    L.append(f"**Hard evaluation set.** {len(hard)} portfolios (seeds {HARD_SEEDS[0]} to {HARD_SEEDS[-1]}), 25 accounts each, {n_acc} accounts. Every portfolio plants the same {len(SCENARIOS)} scenarios on different accounts, with parameters drawn per seed; the other accounts are clean apart from natural slippage and natural go-live misses. Scenarios:\n")
    L.append(_md_table(["Scenario", "Segment", "Task", "Kind", "Calendar days (inclusive range)"], [[s.name, s.segment.value, s.key, s.kind, f"{s.days[0]} to {s.days[1]}"] for s in SCENARIOS]))
    L.append(f"\nRelevance grades come from the written rubric in `docs/hard_set_rubric.md`, applied to each account's planted facts. The rubric functions do not call the detection, escalation or scoring code and ignore segment and ARR. "
             f"Grade counts over all {n_acc} accounts: grade 3 (critical) {grade_counts[3]}, grade 2 {grade_counts[2]}, grade 1 {grade_counts[1]}, grade 0 {grade_counts[0]}. "
             "I wrote both the rubric and the engine, and the rubric's age cut-offs are chosen near the engine's thresholds on purpose (both state the same intended policy), so agreement is not independent confirmation. What the evaluation does test is ordering: whether the priority score puts the rubric's worst accounts at the top.\n")

    L.append("## 2. Detection and ranking\n")
    L.append("### 2a. Detection against independent labels\n")
    ht, ha = det_hand["task"], det_hand["account"]
    L.append(f"Hand-labelled cases: {det_hand['cases']} small accounts covering threshold edges, the weekend boundary, and benign exceptions (customer-requested pause, approved extension, recently unblocked, stale status after completion, newly actionable task). "
             f"Task level: precision {ht['precision']:.3f}, recall {ht['recall']:.3f} over {ht['n']} tasks. Account level: precision {ha['precision']:.3f}, recall {ha['recall']:.3f} over {ha['n']} cases. "
             f"Disagreements with my labels: {det_hand['disagreements'] or 'none'}. I wrote these cases after the engine, so they pin down intended behaviour; they are not a blind test.\n")
    dh_a, dh_t = det_hard["account"], det_hard["planted_task"]
    L.append(f"Hard set ({len(hard)} portfolios): account level precision {dh_a['precision']:.3f}, recall {dh_a['recall']:.3f} ({dh_a['tp']} true flags, {dh_a['fp']} false flags, {dh_a['fn']} missed, {dh_a['tn']} true negatives); "
             f"planted-task level precision {dh_t['precision']:.3f}, recall {dh_t['recall']:.3f} over {dh_t['n']} planted tasks.\n")
    L.append("False flags: accounts the rubric grades 0 that the queue still marks as needing a look, by scenario:\n")
    L.append(_md_table(["Scenario", "Grade-0 accounts", "Flagged"], [[r["scenario"], r["grade0_accounts"], r["flagged"]] for r in rank["fp_rows"] if r["flagged"] or r["scenario"].startswith("benign")]))
    L.append("\nA stale status is recognised only when work that depends on the task has already started; when it has not, the engine cannot tell it from a stall. Recall of 1.000 partly reflects the labels and thresholds sharing one written policy.\n")
    L.append("### 2b. Ranking against simpler orderings\n")
    L.append(f"{rank['n']} portfolios. Metrics: Recall@3 (critical accounts in the top 3, divided by min(3, number of critical accounts)), NDCG@5 (gain 2^grade - 1), critical miss rate (share of critical accounts outside the top 5). "
             "Intervals are 95% percentile bootstrap over portfolios. Baselines: oldest blocker first; earliest unfinished due date first; highest escalation level first (the engine's detection and ladder without its priority score); random order (expected value over 200 shuffles).\n")
    rows = [[r["ranker"]] + [f"{r[m]:.3f} ({r[m + '_lo']:.3f} to {r[m + '_hi']:.3f})" for m in METRICS] for r in rank["summary"]]
    L.append(_md_table(["Ranker", "Recall@3", "NDCG@5", "Critical miss rate (lower is better)"], rows))
    L.append("\nEngine minus each baseline, paired over portfolios (miss rate: negative favours the engine):\n")
    L.append(_md_table(["Versus", "Metric", "Engine minus other (95% interval)"], [[d["versus"], d["metric"], f"{d['engine_minus_other']:+.3f} ({d['lo']:+.3f} to {d['hi']:+.3f})"] for d in rank["diffs"]]))
    ahead: list[str] = []
    behind: list[str] = []
    unsep: list[str] = []
    for d in rank["diffs"]:
        sign = -1 if d["metric"] == "critical_miss_rate" else 1
        lo_f, hi_f = sorted((sign * d["lo"], sign * d["hi"]))
        txt = f"{d['versus']} on {d['metric']} ({sign * d['engine_minus_other']:+.3f}, interval {lo_f:+.3f} to {hi_f:+.3f}, positive favours the engine)"
        (ahead if lo_f > 0 else behind if hi_f < 0 else unsep).append(txt)
    L.append("\nReading the intervals: the engine is ahead of " + ("; ".join(ahead) if ahead else "nothing") + ". It is behind " + ("; ".join(behind) if behind else "nothing") + ". Not separable from zero: " + ("; ".join(unsep) if unsep else "nothing") + ".\n")
    L.append("Most critical scenarios in this set are long-standing blockers (four of five), which is exactly what an oldest-blocker ordering ranks first, and the rubric grades blockers by age. The engine's other signals (stalls, go-live risk, escalation level, impact) therefore have less to add here. This set cannot show whether they pay off on real portfolios, and on it the oldest-blocker ordering is at least as good as the engine.\n")
    L.append(f"The queue leaves {rank['unflagged']} of {rank['critical_total']} critical accounts at tier ok, so they are never shown as needing a look.\n")
    L.append("Mean and worst engine rank by scenario (1 is the top of 25):\n")
    L.append(_md_table(["Scenario", "Accounts", "Mean rank", "Worst rank"], [[r["scenario"], r["accounts"], f"{r['mean_engine_rank']:.1f}", r["worst_engine_rank"]] for r in rank["scenario_rows"]]))
    L.append("\nSide check on the demonstration datasets, minor: under 300 random perturbations of the priority weights the planted blocker stays first in "
             f"{a['robust']['rank_1']} of {a['robust']['draws']} draws on set A (worst rank {a['robust']['worst_rank']}) and {b['robust']['rank_1']} of {b['robust']['draws']} on set B (worst rank {b['robust']['worst_rank']}). It only shows the planted case is not a fragile tuning; it says nothing about ranking quality.\n")

    L.append("## 3. Review time: a conditional feasibility analysis (modelled, not measured)\n")
    L.append("Model in `onboardws/timemodel.py`, described in `docs/review_time_model.md`. Conditions: A manual scan; B unranked flagged list; C ranked flagged list; D ranked list with summaries. "
             "It runs on the hard portfolios using the engine's real flags, so detection misses and false flags are inside every number. "
             "The break-even points and failure boundary are the primary results. The nominal row is one point inside them.\n")
    cond_rows = []
    for c, lab in (("A", "A manual scan"), ("B", "B unranked flagged list"), ("C", "C ranked flagged list"), ("D", "D ranked + summaries")):
        r = nom[c]
        cond_rows.append([lab, f"{r['total_s'] / 60:.1f}", _pct(r["reduction_vs_A"]), f"{r['first_critical_s'] / 60:.1f}", _pct(r["found_10min"]), _pct(r["found_20min"]), _pct(r["found_all"])])
    L.append("Nominal assumptions, mean over portfolios (critical accounts found are expected shares):\n")
    L.append(_md_table(["Condition", "Total review (min)", "Reduction vs A", "Expected time to first critical (min)", "Critical found within 10 min", "within 20 min", "overall"], cond_rows))
    sh = time["shuffled"]["C"]
    L.append(f"\nRank changes how fast the critical accounts are reached, not the total time: B and C take the same total, but C reaches the first critical account in {nom['C']['first_critical_s'] / 60:.1f} min against {nom['B']['first_critical_s'] / 60:.1f} for B. "
             f"With the queue order scrambled (same flags), C's expected time to the first critical account becomes {sh['first_critical_s'] / 60:.1f} min and its critical accounts found within 10 minutes become {_pct(sh['found_10min'])}.\n")
    L.append("**Break-even points** (D's reduction against A reaches exactly 25% when this one assumption moves and the rest stay nominal; \"none\" means no crossing inside the declared range):\n")
    L.append(_md_table(["Assumption", "Declared range (low, nominal, high)", "Break-even value"], [[k, f"{tm.RANGES[k][0]}, {tm.RANGES[k][1]}, {tm.RANGES[k][2]}", "none" if v is None else f"{v:.2f}"] for k, v in time["break_even"].items()]))
    L.append("\n**Correlated distrust.** Spot-checking, summary cost and triage time rise together with tau (0 nominal, 1 distrusts everything). The reduction falls to 25% at tau = " + ("none within range" if tau is None else f"{tau:.2f}") + ":\n")
    L.append(_md_table(["tau", "Reduction D vs A", "Critical found overall, D", "Critical found overall, A", "Full target met"], [[t["tau"], _pct(t["reduction_D"]), _pct(t["found_all_D"]), _pct(t["found_all_A"]), "yes" if t["target_met"] else "no"] for t in time["trust"]]))
    rc, adv, fr = time["reviewer_case"], time["adversarial"], time["full_recheck"]
    L.append(f"\nNamed stress cases (D's reduction against A): spot-check 50%, summary factor 1.0, triage 70 s gives {_pct(rc['D']['reduction_vs_A'])}; "
             f"re-checking every unflagged account (spot-check 100%) gives {_pct(fr['D']['reduction_vs_A'])}; the adversarial corner (baseline-side costs at their low end, workspace-side costs and distrust at their high end) gives {_pct(adv['D']['reduction_vs_A'])}.\n")
    L.append(f"**Joint draws.** All ten assumptions drawn together from triangular ranges, portfolios resampled ({time['mc']['n']} draws, seed 1): median {_pct(med)}, 2.5th to 97.5th percentile {_pct(lo)} to {_pct(hi)}. "
             f"The full target (25% faster and no fewer critical accounts found overall than the manual scan) holds in {_pct(share_met)} of draws. That share reflects my ranges and independent draws, not reality.\n")
    L.append("**Detection errors.** The real flags degraded further: each correct flag dropped with the miss rate, each clean account flagged with the false-flag rate (mean over 20 draws):\n")
    L.append(_md_table(["Miss rate", "False-flag rate", "Reduction D vs A", "Critical found overall, D minus A", "Draws meeting the full target"], [[_pct(e["miss_rate"]), _pct(e["false_flag_rate"]), _pct(e["reduction_D"]), f"{e['found_all_D_minus_A'] * 100:+.1f} points", _pct(e["share_draws_target_met"])] for e in time["errors"]]))
    L.append("\nA higher miss rate raises the modelled reduction because there is less to review; the cost shows in critical accounts found, which falls below the manual scan at 25% misses. Charts: `review_time_failure_boundary.svg` (spot-check share against summary cost), `review_time_tornado.svg`, `review_time_distribution.svg`. One-at-a-time values: `review_time_sensitivity.csv`.\n")
    L.append("What the model cannot say: learning time, the cost of acting on an issue, interruptions, how real reviewers react to a queue they find wrong, and whether the rubric's idea of critical matches an operator's. The parameter ranges are my guesses. "
             "The pessimistic end deliberately includes summaries that cost more than a manual look (factor up to 1.5) and reviewers who re-check every unflagged account (up to 100%).\n")

    L.append("## 4. Simulated walkthroughs (SIMULATED)\n")
    hr = wh["runs"]
    n_internal = sum(1 for r in hr if r["interface"] == "workspace" and r["policy"] == "exhaustive" and r["persona_id"] in INTERNAL)
    L.append(f"**{SIMULATION_LABEL}.** Five internal personas (CSM, implementation engineer, account executive, security reviewer, onboarding manager) drive the real views and engine in two interfaces under the same three search policies: exhaustive, first match, and bounded ({BOUNDED_ITEMS} items). "
             f"The task: find the account blocked longest on a security or SSO item, name the root-cause task and take one role action; the right answer is computed from the raw data. Budget {STEP_BUDGET} screens. "
             "Personas differ only in the order they open accounts in the baseline; they are not chosen using knowledge of the planted case. "
             f"Run on all {len(hard)} hard portfolios ({n_internal} runs per interface and policy) and on the two demonstration sets.\n")
    rows = []
    for pol in POLICIES:
        for iface in ("baseline", "workspace"):
            s_ = _wsum(hr, iface, pol)
            rows.append([pol, iface, s_["runs"], s_["account_identified"], s_["root_cause_identified"], s_["action_initiated"], s_["blocker_removed"], f"{s_['mean_screens']:.1f}", f"{s_['mean_rows_read']:.0f}", f"{s_['mean_screens_to_first_identification']:.1f}", s_["never_identified"]])
    L.append("Hard set, internal personas:\n")
    L.append(_md_table(["Policy", "Interface", "Runs", "Account identified", "Root cause identified", "Action initiated", "Blocker removed", "Mean screens", "Mean rows read", "Mean screens to first correct identification (runs that identified)", "Never identified"], rows))
    L.append("\nFirst-match search acts on the first candidate it meets. In the workspace that is the top-ranked security or SSO item, and it was the right one in " + str(_wsum(hr, "workspace", "first_match")["action_initiated"]) + " of 200 runs: the queue orders by priority, not by blocker age, so this policy gains nothing from it. The baseline and workspace results under the same policy are directly comparable; the exhaustive and bounded rows show the workspace's advantage, the first-match row shows none.\n\nOnly supplying the missing input removes a blocker, so internal personas can initiate an action but never remove one; that column is reported for completeness. 'Rows read' counts task rows seen (baseline) or queue rows read (workspace); reading a row costs no screen.\n")
    bud = []
    for b_ in BUDGETS:
        cells = []
        for iface in ("baseline", "workspace"):
            rs = [r for r in wh["budget_rows"] if r["budget"] == b_ and r["interface"] == iface and r["persona_id"] in INTERNAL]
            cells.append(f"{sum(r['action_initiated'] for r in rs)} of {len(rs)}")
        bud.append([str("none" if b_ == 1000 else b_)] + cells)
    L.append("Action initiated by screen budget (all policies and portfolios together):\n")
    L.append(_md_table(["Budget (screens)", "Baseline", "Workspace"], bud))
    cr = _summ([r for r in hr if r["persona_id"] == "P4"], ("interface",))
    L.append("\nCustomer admin persona, reported separately. It is authorised for one account only, so it tests the scoped views and the 'requested from you' checklist rather than search: "
             + "; ".join(f"{c['interface']}: action initiated {c['action_initiated']} of {c['runs']}, blocker removed {c['blocker_removed']} of {c['runs']}, dependent work resumed {c['dependent_work_resumed']} of {c['runs']}, mean screens {c['mean_screens']:.1f}" for c in cr)
             + ". See `walkthrough.py` for how 'removed' and 'resumed' are scored.\n")
    L.append("Demonstration sets (all policies, internal personas):\n")
    drows = []
    for s_ in demo:
        for iface in ("baseline", "workspace"):
            rs = [w for w in s_["walks"] if w.interface == iface and w.persona_id in INTERNAL]
            drows.append([f"Set {s_['label']}", iface, len(rs), sum(w.account_identified for w in rs), sum(w.action_initiated for w in rs), f"{mean([w.screens for w in rs]):.1f}"])
    L.append(_md_table(["Dataset", "Interface", "Runs", "Account identified", "Action initiated", "Mean screens"], drows))
    L.append("\nHow to read this: the harness shows that the screens carry what a person would need and that a scripted path to the answer exists in each. It does not test whether people find the screens clear. The baseline personas' account orderings are heuristics I wrote.\n")

    L.append("## 5. Changes after seeing results\n")
    L.append("**First version (commit a1ffc19)**, as disclosed in its report:\n\n"
             "- The first dataset run showed three of six distractors missing from the queue, because the generator placed the planted task before its upstream work had finished. I fixed the generator. This predates the time-model and walkthrough numbers of that version.\n"
             "- I added downstream impact to the account health penalty because the seeded account scored 70 and read as amber.\n"
             "- Pluralisation in issue text was fixed. The customer admin persona's recognition of its blocker changed from a title match to a category match; results were identical before and after.\n"
             "- That report also stated that no time-model parameter, step budget, threshold or persona order was changed after any model or walkthrough result was seen.\n\n"
             "**This version**, written after an independent review of the first. I reproduced the engine, time-model and statistics findings with scripts against the first version before changing code. The evaluation-design and walkthrough findings (C1, C4, H5, H6, H7, M7, M8, L6, L7) were confirmed by reading the code, data and report, not by a run. These changes were made after seeing the first version's results:\n\n"
             "- **Ranking evaluation.** The first version only showed the planted blocker ranking first. I added the hard set, rubric and baselines above. The design (scenarios, rubric, baselines, metrics) was written before the 40-portfolio numbers existed. While building it I had seen exploratory output: one portfolio's ranking metrics and aggregate detection counts. After that I fixed a labelling bug (natural go-live misses were not graded, which created false flags in the detection count); the rubric now grades go-live from account facts for every account.\n"
             "- **Time model.** Replaced the first version's model, in which the shuffled queue gave identical times, with the rank-aware four-condition model. The headline of the first version, 67.8% faster, is withdrawn, as is its 91.6% re-check break-even. The new model's parameter ranges were set and widened (summary cost to 1.5, spot-checking to 100%, plus hidden-issue and look-alike parameters) while I looked at exploratory nominal outputs, so they are not predefined against its results.\n"
             "- **Engine.** Escalation now follows the worst running clock, so it cannot fall as a task worsens; the primary issue is chosen by escalation level; a missed go-live is an account-level risk with its own tier, action and priority; inactivity counts from the later of the last update and the day the task became actionable; health bands are raised by severity; role checklists include requests from other roles; impact counts only waiting tasks and does not pass through completed ones; equal upstream roots are all kept; cycle reports name only tasks on a loop; escalation policies merge with defaults and cannot escalate a dependency-only issue; benign exceptions (pause, extension, stale status) are not flagged.\n"
             "- **Demonstration data.** Sets A and B were regenerated. The generator now requires a planted overdue task to have been actionable before its due date; this was needed because the new inactivity rule stopped detecting one planted distractor. The go-live rule also flags accounts whose go-live target has passed with first-value work incomplete.\n"
             "- **Walkthroughs.** Rewritten so the baseline's answer is scored from the discovered task, personas see data only through access-checked screens, policies are identical in both interfaces, personas are not assigned using the planted case, and outcomes are split into identification, action initiated and blocker removed. Step budgets are reported at several values.\n"
             "- **Usability scoring and wording.** Scoring reports four outcomes with exact intervals and individual paired values instead of a bootstrap at n = 5. 'Pre-registered' became 'predefined'.\n\n"
             "Numbers in this file come from the run that wrote it. If a number changes in a later revision, the commit that changes it should say why.\n")
    return "\n".join(L)


def _write_baseline_materials(data_dir: Path, k: str, ds: Dataset) -> None:
    """Files for the human baseline condition: exactly what the baseline views show, nothing more."""
    (data_dir / f"baseline_set_{k}_accounts.csv").write_text(_csv(baseline_account_list(ds.accounts)))
    lists = [{"account_id": a.account_id, **{c: r[c] for c in ("task_id", "title", "owner", "status", "due")}} for a in ds.accounts for r in baseline_task_list(a)]
    (data_dir / f"baseline_set_{k}_task_list.csv").write_text(_csv(lists))
    details = []
    for a in ds.accounts:
        for t in a.tasks:
            d = baseline_task_detail(a, t.task_id)
            details.append({"task_id": t.task_id, "last_update": d["last_update"], "blocked_since": d["blocked_since"] or "", "blocker_reason": d["blocker_reason"] or "", "waiting_on": d["waiting_on"] or ""})
    (data_dir / f"baseline_set_{k}_task_detail.csv").write_text(_csv(details))
    tr = truth_for_dataset(ds)
    gt = {"FACILITATOR ONLY": "Do not show to participants.", "seeded_account": tr.account_id, "seeded_task": tr.task_id, "accounts_a_correct_review_flags": sorted(tr.flagged_accounts)}
    (data_dir / f"facilitator_ground_truth_set_{k}.json").write_text(json.dumps(gt, indent=1) + "\n")


def build(root: Path) -> dict:
    root = Path(root)
    (root / "data").mkdir(exist_ok=True)
    (root / "evaluation").mkdir(exist_ok=True)
    demo = [evaluate_demo_set(label, seed, bi) for label, seed, bi in SETS]
    for s in demo:
        k = s["label"].lower()
        (root / "data" / f"set_{k}_accounts.json").write_text(dataset_json(s["ds"]))
        (root / "data" / f"set_{k}_tasks.csv").write_text(tasks_csv(s["ds"]))
        _write_baseline_materials(root / "data", k, s["ds"])
    (root / "data" / "usability_scoring_template.csv").write_text(template_csv())

    hard = [generate_portfolio(s) for s in HARD_SEEDS]
    rank = evaluate_ranking(hard)
    det_hand = evaluate_hand_cases()
    det_hard = evaluate_portfolios(hard)
    time = evaluate_time(hard)
    wh = evaluate_walkthroughs_hard(hard)

    a = demo[0]
    ev = root / "evaluation"
    (ev / "review_queue.csv").write_text(sheets_csv(a["items"]))
    (ev / "escalations_jira.csv").write_text(jira_csv(a["items"], a["ds"].as_of))
    (ev / "escalations_jira.json").write_text(jira_json(a["items"], a["ds"].as_of))
    (ev / "ranking_summary.csv").write_text(_csv(rank["summary"]))
    (ev / "ranking_paired_differences.csv").write_text(_csv(rank["diffs"]))
    (ev / "ranking_per_portfolio.csv").write_text(_csv(rank["per_portfolio"]))
    (ev / "ranking_by_scenario.csv").write_text(_csv(rank["scenario_rows"]))
    (ev / "detection_summary.csv").write_text(_csv([
        {"source": "hand_cases_task", **det_hand["task"]},
        {"source": "hand_cases_account", **det_hand["account"]},
        {"source": "hard_set_account", **det_hard["account"]},
        {"source": "hard_set_planted_task", **det_hard["planted_task"]},
    ]))
    (ev / "detection_false_flags_by_scenario.csv").write_text(_csv(rank["fp_rows"]))
    (ev / "review_time_conditions.csv").write_text(_csv([{"condition": c, **v} for c, v in time["nominal"].items()]))
    (ev / "review_time_sensitivity.csv").write_text(_csv(time["tornado"]))
    (ev / "review_time_break_even.csv").write_text(_csv([{"parameter": k, "low": tm.RANGES[k][0], "nominal": tm.RANGES[k][1], "high": tm.RANGES[k][2], "break_even": "none" if v is None else f"{v:.4f}"} for k, v in time["break_even"].items()]))
    (ev / "review_time_trust_sweep.csv").write_text(_csv(time["trust"]))
    (ev / "review_time_detection_errors.csv").write_text(_csv(time["errors"]))
    (ev / "review_time_failure_grid.csv").write_text(_csv(time["grid"]))
    mcr = time["mc"]["reductions"]
    (ev / "review_time_monte_carlo.csv").write_text(_csv([{"statistic": n, "value": tm.percentile(mcr, q)} for n, q in (("p2.5_reduction", 2.5), ("p25_reduction", 25), ("median_reduction", 50), ("p75_reduction", 75), ("p97.5_reduction", 97.5))] + [{"statistic": "share_full_target_met", "value": time["mc"]["share_target_met"]}]))
    demo_runs = [r for s in demo for r in _walk_rows(f"set_{s['label']}", s["walks"])]
    (ev / "walkthrough_runs.csv").write_text(_csv(demo_runs + wh["runs"]))
    (ev / "walkthrough_summary.csv").write_text(_csv(_summ([r for r in wh["runs"] if r["persona_id"] in INTERNAL], ("interface", "policy"))))
    bs = []
    for b_ in BUDGETS:
        for iface in ("baseline", "workspace"):
            for pol in POLICIES:
                rs = [r for r in wh["budget_rows"] if r["budget"] == b_ and r["interface"] == iface and r["policy"] == pol and r["persona_id"] in INTERNAL]
                bs.append({"budget_screens": b_, "interface": iface, "policy": pol, "runs": len(rs), "action_initiated": sum(r["action_initiated"] for r in rs), "gave_up": sum(r["gave_up"] for r in rs)})
    (ev / "walkthrough_budget_sensitivity.csv").write_text(_csv(bs))
    nominal_red = time["nominal"]["D"]["reduction_vs_A"]
    (ev / "review_time_distribution.svg").write_text(_svg_hist(mcr, tm.TARGET_REDUCTION, nominal_red, "Modelled review-time reduction under assumption draws"))
    (ev / "review_time_tornado.svg").write_text(_svg_tornado(time["tornado"], nominal_red, tm.TARGET_REDUCTION))
    (ev / "review_time_failure_boundary.svg").write_text(_svg_failure_grid(time["grid"], time["spots"], time["factors"], tm.Params().spot_check, tm.Params().investigate_factor))
    (ev / "report.md").write_text(render_report(demo, hard, rank, det_hand, det_hard, time, wh))
    return {"demo": demo, "rank": rank, "time": time, "wh": wh, "det_hand": det_hand, "det_hard": det_hard, "hard": hard}
