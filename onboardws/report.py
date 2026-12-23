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
from .exports import jira_csv, jira_json, sheets_csv
from .generate import SEED_A, SEED_B, generate_dataset
from .checklist import current_stage
from .models import STAGE_LABELS, Dataset, Segment, Status
from .review import QueueItem, QueueWeights
from .usability import template_csv, truth_for_dataset
from .views import baseline_account_list, baseline_task_detail, baseline_task_list, workspace_queue
from .walkthrough import SIMULATION_LABEL, STEP_BUDGET, WalkResult, run_walkthroughs

SETS = (("A", SEED_A, 14), ("B", SEED_B, 9))
MC_DRAWS = 5000
BUDGETS = (10, 20, 30, 40, 60, 1000)


def _csv(rows: list[dict], columns: list[str] | None = None) -> str:
    buf = io.StringIO(newline="")
    w = csv.DictWriter(buf, fieldnames=columns or list(rows[0].keys()), lineterminator="\n")
    w.writeheader()
    for r in rows:
        w.writerow({k: (f"{v:.4f}" if isinstance(v, float) else v) for k, v in r.items()})
    return buf.getvalue()


def rank_robustness(ds: Dataset, n: int = 300, seed: int = 7) -> dict:
    """Re-rank the queue under randomly perturbed priority weights. Reports how often the seeded account stays first."""
    rng = random.Random(seed)
    ranks = []
    for _ in range(n):
        w = QueueWeights(
            kind=((QueueWeights().kind[0][0], 3.0 * (0.5 + rng.random())), (QueueWeights().kind[1][0], 2.0 * (0.5 + rng.random())), (QueueWeights().kind[2][0], 1.0 * (0.5 + rng.random()))),
            impact_per_task=0.1 + 0.4 * rng.random(),
            segment=((Segment.ENTERPRISE, 1.0 + rng.random()), (Segment.MID_MARKET, 1.0 + 0.5 * rng.random()), (Segment.SMB, 1.0)),
            go_live_missed_bonus=10 * rng.random(),
        )
        q = workspace_queue(ds, weights=w)
        ranks.append(next(i.rank for i in q if i.review.account.account_id == ds.seeded.account_id))
    return {"draws": n, "rank_1": sum(r == 1 for r in ranks), "worst_rank": max(ranks)}


def detection_check(ds: Dataset, items: list[QueueItem]) -> dict:
    """Compare detected root issues with the planted ones. Everything else in the data should be clean."""
    planted = {ds.seeded.task_id} | {t for _a, t, _n in ds.seeded.distractors}
    found = {s.issue.task_id for it in items for s in it.review.issues}
    return {"planted": len(planted), "detected": len(found & planted), "missed": sorted(planted - found), "extra": sorted(found - planted)}


def evaluate_set(label: str, seed: int, blocker_index: int) -> dict:
    ds = generate_dataset(seed, blocker_index=blocker_index)
    items = workspace_queue(ds)
    feats = tm.features_from_queue(items)
    mc = sorted(tm.monte_carlo(feats, MC_DRAWS, seed=1))
    walks = run_walkthroughs(ds)
    budget_rows = []
    for b in BUDGETS:
        for cond in ("baseline", "workspace"):
            rs = [r for r in run_walkthroughs(ds, budget=b) if r.condition == cond]
            budget_rows.append({"set": label, "budget_steps": b, "condition": cond, "successes": sum(r.success for r in rs), "of": len(rs)})
    return {
        "label": label, "ds": ds, "items": items, "feats": feats, "mc": mc, "walks": walks, "budget_rows": budget_rows,
        "detect": detection_check(ds, items), "robust": rank_robustness(ds),
        "seeded_rank": next(i.rank for i in items if i.review.account.account_id == ds.seeded.account_id),
        "scenarios": tm.scenarios(feats), "tornado": tm.tornado(feats),
        "breakeven": {k: tm.break_even(feats, k, *rng) for k, rng in (("spot_check", (0.0, 1.0)), ("triage_s", (0.0, 600.0)), ("investigate_factor", (0.0, 1.5)))},
        "flag_sweep": tm.flagged_share_sweep(feats, [0.2, 0.4, 0.6, 0.8, 1.0]),
    }


# ---------- SVG charts (no plotting dependency, fixed number formatting) ----------

def _svg_hist(values: list[float], target: float, nominal: float, title: str) -> str:
    w, h, left, bottom, top = 640, 340, 60, 50, 50
    lo, hi, bins = 0.0, 1.0, 20
    counts = [0] * bins
    for v in values:
        counts[min(bins - 1, max(0, int((v - lo) / (hi - lo) * bins)))] += 1
    cmax = max(counts)
    pw, ph = w - left - 20, h - top - bottom
    x = lambda v: left + (v - lo) / (hi - lo) * pw
    bars = []
    for i, c in enumerate(counts):
        bh = c / cmax * ph
        bars.append(f'<rect x="{x(lo + i / bins):.1f}" y="{top + ph - bh:.1f}" width="{pw / bins - 1:.1f}" height="{bh:.1f}" fill="#4c78a8"/>')
    ticks = "".join(f'<text x="{x(t / 10):.1f}" y="{top + ph + 18}" font-size="11" text-anchor="middle">{t * 10}%</text>' for t in range(0, 11, 2))
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" font-family="sans-serif" role="img" aria-label="{title}">'
        f'<rect width="{w}" height="{h}" fill="white"/><text x="{left}" y="24" font-size="14" font-weight="bold">{title}</text>'
        f'{"".join(bars)}<line x1="{left}" y1="{top + ph}" x2="{left + pw}" y2="{top + ph}" stroke="#333"/>{ticks}'
        f'<line x1="{x(target):.1f}" y1="{top}" x2="{x(target):.1f}" y2="{top + ph}" stroke="#c0392b" stroke-width="2" stroke-dasharray="5 4"/>'
        f'<text x="{x(target) + 4:.1f}" y="{top + 12}" font-size="11" fill="#c0392b">25% target</text>'
        f'<line x1="{x(nominal):.1f}" y1="{top}" x2="{x(nominal):.1f}" y2="{top + ph}" stroke="#222" stroke-width="2"/>'
        f'<text x="{x(nominal) + 4:.1f}" y="{top + 26}" font-size="11">nominal {nominal * 100:.1f}%</text>'
        f'<text x="{left + pw / 2}" y="{h - 10}" font-size="12" text-anchor="middle">Modelled review-time reduction (assumption draws; not measured)</text></svg>\n'
    )


def _svg_tornado(rows: list[dict], nominal: float, target: float) -> str:
    w, rowh, left, top = 640, 28, 170, 56
    h = top + rowh * len(rows) + 50
    pw = w - left - 30
    x = lambda v: left + v * pw  # 0..1 scale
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


# ---------- Markdown ----------

def _pct(x: float) -> str:
    return f"{x * 100:.1f}%"


def _md_table(header: list[str], rows: list[list]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "|".join("---" for _ in header) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _walk_summary(walks: list[WalkResult]) -> dict:
    out = {}
    for cond in ("baseline", "workspace"):
        rs = [r for r in walks if r.condition == cond]
        steps = sorted(r.steps for r in rs)
        out[cond] = {"success": sum(r.success for r in rs), "n": len(rs), "median_steps": tm.percentile(steps, 50), "mean_steps": sum(steps) / len(steps), "total_steps": sum(steps)}
    return out


def render_report(sets: list[dict]) -> str:
    a = sets[0]
    ds: Dataset = a["ds"]
    feats = a["feats"]
    p = tm.Params()
    nominal = tm.reduction(feats, p)
    mc = a["mc"]
    lo, med, hi = tm.percentile(mc, 2.5), tm.percentile(mc, 50), tm.percentile(mc, 97.5)
    p_meet = sum(v >= tm.TARGET_REDUCTION for v in mc) / len(mc)
    ws = _walk_summary(a["walks"])
    wsb = _walk_summary(sets[1]["walks"])
    seg_counts = {s: sum(x.segment is s for x in ds.accounts) for s in Segment}
    status_counts = {s: sum(t.status is s for x in ds.accounts for t in x.tasks) for s in Status}
    n_tasks = sum(len(x.tasks) for x in ds.accounts)
    flagged = sum(f.flagged for f in feats)
    top = a["items"][0]
    L: list[str] = []
    L.append("# Evaluation report\n")
    L.append("> **Data notice.** Every account, person and number is synthetic. **No usability test has been run with any human.** "
             "The walkthrough results below are scripted personas (SIMULATED) and the review-time figures come from a cost model with stated assumptions. "
             "Neither is evidence about real users. Everything in this file is regenerated by `python run.py`.\n")
    L.append("## Targets and where they stand\n")
    L.append(_md_table(
        ["Target (pre-registered)", "How it will be measured", "Result here", "Status"],
        [
            ["5 of 6 users resolve the seeded blocker", "Six participants, workspace condition, 300 s limit (docs/usability_test_protocol.md)", f"Simulated personas: {ws['workspace']['success']}/{ws['workspace']['n']} (set A), {wsb['workspace']['success']}/{wsb['workspace']['n']} (set B). Baseline: {ws['baseline']['success']}/{ws['baseline']['n']} and {wsb['baseline']['success']}/{wsb['baseline']['n']}", "**Not measured with humans.** Simulation only."],
            ["25% faster account review", "Median review time, baseline vs workspace, internal participants, accuracy guard", f"Modelled reduction {_pct(nominal)} nominal; {_pct(lo)} to {_pct(hi)} over assumption draws", "**Not measured with humans.** Modelled only; the model is built so the queue skips most scanning."],
        ]))
    L.append("")
    L.append("## 1. The data\n")
    L.append(f"Set A (seed {ds.seed}, as-of {ds.as_of.isoformat()}, a Monday): {len(ds.accounts)} accounts ({seg_counts[Segment.SMB]} SMB, {seg_counts[Segment.MID_MARKET]} mid-market, {seg_counts[Segment.ENTERPRISE]} enterprise) and {n_tasks} tasks "
             f"({status_counts[Status.DONE]} done, {status_counts[Status.IN_PROGRESS]} in progress, {status_counts[Status.BLOCKED]} blocked, {status_counts[Status.TODO]} to do). "
             "Set B (seed 2027) is a second dataset with the same structure and the seeded blocker on a different account. It is the parallel set the usability protocol uses, and the harness is re-run on it as a replication.\n")
    L.append(f"The seeded blocker is `{ds.seeded.task_id}` ({ds.seeded.description.removeprefix('Seeded blocker: ')}). Six distractors are planted:\n")
    for acct, task, note in ds.seeded.distractors:
        L.append(f"- `{task}`: {note.removeprefix('Distractor: ')}")
    d = a["detect"]
    L.append(f"\nDetection check against the planted list: {d['detected']} of {d['planted']} planted issues detected; missed {d['missed'] or 'none'}; extra issues beyond the planted ones {d['extra'] or 'none'}. "
             "The generator adds no background slippage, so apart from the planted issues the accounts are clean at the default thresholds. A real portfolio would flag more accounts; the sensitivity below covers that.\n")
    L.append("## 2. Review queue\n")
    rows = []
    for it in a["items"][:8]:
        r = it.review
        rows.append([it.rank, r.account.account_id, r.account.segment.value, r.tier.value, r.health_score, f"{r.priority:.1f}", it.headline])
    L.append(_md_table(["Rank", "Account", "Segment", "Tier", "Health", "Priority", "Top issue"], rows))
    L.append(f"\n{flagged} of 25 accounts are flagged (tier act or watch). The seeded blocker ranks **{a['seeded_rank']}** of 25 "
             f"(set B: {sets[1]['seeded_rank']}). Under {a['robust']['draws']} random perturbations of the priority weights it stays first in {a['robust']['rank_1']} of {a['robust']['draws']} draws (worst rank {a['robust']['worst_rank']}). "
             "That robustness reflects the data: the seeded issue is the oldest blocker and sits at the highest escalation level by construction.\n")
    L.append("Escalation for the seeded blocker: " + top.review.issues[0].escalation.level_name + f" (level {top.review.issues[0].escalation.level}), SLA state `{top.review.issues[0].escalation.sla_state.value}`, "
             f"after {top.review.issues[0].issue.age_bdays} business days. The Jira and Sheets exports are `escalations_jira.csv`, `escalations_jira.json` and `review_queue.csv`.\n")
    L.append("## 3. Review-time cost model (modelled, not measured)\n")
    L.append("The model and its eight assumptions are in `onboardws/timemodel.py` and `docs/review_time_model.md`. "
             f"With nominal assumptions the manual scan costs {tm.baseline_seconds(feats, p) / 60:.1f} minutes per review cycle and the queue workflow {tm.workspace_seconds(feats, p) / 60:.1f} minutes: a modelled reduction of **{_pct(nominal)}**.\n")
    L.append(f"Joint draws of all eight assumptions from triangular ranges, resampling the 25 accounts with replacement each time ({MC_DRAWS} draws, seed 1): "
             f"median {_pct(med)}, 2.5th to 97.5th percentile {_pct(lo)} to {_pct(hi)}, and {_pct(p_meet)} of draws reach 25%. "
             "That share depends entirely on the ranges I chose and says nothing about real reviewers.\n")
    L.append(_md_table(["Scenario", "Baseline (min)", "Workspace (min)", "Modelled reduction"],
                       [[s["scenario"], f"{s['baseline_s'] / 60:.1f}", f"{s['workspace_s'] / 60:.1f}", _pct(s["reduction"])] for s in a["scenarios"]]))
    be = a["breakeven"]
    L.append("\n**What would have to be true for the target to fail.** Holding the other assumptions at nominal, the modelled reduction falls to 25% when "
             f"the reviewer re-checks {_pct(be['spot_check']) if be['spot_check'] is not None else 'n/a'} of unflagged accounts the manual way (nominal 10%), "
             f"or when triage costs {be['triage_s']:.0f} seconds per flagged account (nominal 30). "
             + ("The investigate-factor never reaches 25% within 0 to 1.5." if be["investigate_factor"] is None else f"Or when the investigate factor is {be['investigate_factor']:.2f}.")
             + " The risk to the 25% target is reviewer trust, not raw speed: if people do not believe the queue and scan anyway, the saving disappears.\n")
    L.append(f"Share of accounts flagged (this dataset has {_pct(flagged / len(feats))}; real portfolios may have more):\n")
    L.append(_md_table(["Flagged share", "Modelled reduction"], [[_pct(r["flagged_share"]), _pct(r["modelled_reduction"])] for r in a["flag_sweep"]]))
    L.append("\nOne-at-a-time sensitivity is in `review_time_sensitivity.csv` and the chart `review_time_tornado.svg`. The distribution chart is `review_time_distribution.svg`.\n")
    L.append("Limits of the model: it assumes both workflows find the same issues, but a stalled task with no update is invisible in the baseline task list "
             f"(set A: {sum(1 for it in a['items'] for s in it.review.issues if s.issue.kind.value == 'no_progress')} of {sum(len(it.review.issues) for it in a['items'])} detected issues are of that kind), so a real manual review may be faster and less accurate than modelled. "
             "It also ignores learning time, acting on the issue, and interruptions.\n")
    L.append("## 4. Simulated walkthroughs (SIMULATED)\n")
    L.append(f"**{SIMULATION_LABEL}.** Six scripted personas, one per role, drive the real views and engine. Task: find the account blocked longest on a security or SSO item, name the root-cause task, take one action for the role. "
             f"A step is one screen opened or one action; budget {STEP_BUDGET} steps, fixed before the first run. The personas' scan heuristics were also fixed in advance.\n")
    for s in sets:
        L.append(f"### Set {s['label']}\n")
        rows = []
        byp: dict[str, dict[str, WalkResult]] = {}
        for r in s["walks"]:
            byp.setdefault(r.persona_id, {})[r.condition] = r
        for pid, d2 in byp.items():
            b, w = d2["baseline"], d2["workspace"]
            rows.append([pid, b.role, b.steps, "yes" if b.success else f"no ({b.found_account or 'gave up'})", w.steps, "yes" if w.success else f"no ({w.found_account or 'gave up'})", b.note])
        L.append(_md_table(["Persona", "Role", "Baseline steps", "Baseline resolved", "Workspace steps", "Workspace resolved", "Baseline path"], rows))
        sm = _walk_summary(s["walks"])
        L.append(f"\nResolved: baseline {sm['baseline']['success']}/6, workspace {sm['workspace']['success']}/6. Median steps: baseline {sm['baseline']['median_steps']:.0f}, workspace {sm['workspace']['median_steps']:.0f}. Mean steps: baseline {sm['baseline']['mean_steps']:.1f}, workspace {sm['workspace']['mean_steps']:.1f}.\n")
    L.append("Success by step budget (both sets together, 12 personas per condition):\n")
    agg: dict[tuple[int, str], int] = {}
    for s in sets:
        for r in s["budget_rows"]:
            agg[(r["budget_steps"], r["condition"])] = agg.get((r["budget_steps"], r["condition"]), 0) + r["successes"]
    L.append(_md_table(["Budget (steps)", "Baseline resolved of 12", "Workspace resolved of 12"], [[("none" if b == 1000 else b), agg[(b, "baseline")], agg[(b, "workspace")]] for b in BUDGETS]))
    L.append("\nHow to read this. The harness checks that the views carry what a person needs and that the paths exist. It does not test whether people would find the screens clear.\n")
    for s_ in sets:
        d_ = s_["ds"]
        sid = d_.seeded.account_id
        arr_rank = [x.account_id for x in sorted(d_.accounts, key=lambda x: (-x.arr, x.account_id))].index(sid) + 1
        old_rank = [x.account_id for x in sorted(d_.accounts, key=lambda x: (x.contract_date, x.account_id))].index(sid) + 1
        stage = current_stage(next(x for x in d_.accounts if x.account_id == sid))
        wrong = [f"{r.persona_id} reached {r.found_account}" for r in s_["walks"] if r.condition == "baseline" and not r.success]
        L.append(f"- Set {s_['label']}: the seeded account is {sid}, ranked {arr_rank} by ARR and {old_rank} by contract age (1 = oldest), current stage: {STAGE_LABELS[stage] if stage else 'complete'}. "
                 "Baseline personas who stop at the first security blocker are sorting by exactly those signals, so they tend to reach it early. "
                 + (("Baseline failures: " + "; ".join(wrong) + " (a different security blocker, found first). ") if wrong else "No baseline persona reached a wrong account. "))
    L.append("\nThe workspace paths are short because the queue ranks the seeded account first by construction. A real blocker that the priority rules rank low would be harder to find, and these personas are not people.\n")
    L.append("## 5. Changes after seeing results\n")
    L.append("- The first dataset run showed three of six distractors missing from the queue, because the generator placed the planted task before its upstream work had finished. I fixed the generator (it now moves the contract date earlier until the planted task is reachable). This predates the time-model and walkthrough numbers above.\n"
             "- After the first run I added downstream impact to the account health penalty, because the seeded account scored 70 and read as amber. Health scores do not enter the time model or the walkthroughs.\n"
             "- Pluralisation in issue text (\"1 business day\") was fixed.\n"
             "- I refactored how the customer admin persona recognises the blocker on its own checklist (from matching the word \"security\" in the title to matching the task category, so it does not depend on title text). Every result was identical before and after.\n"
             "- No time-model parameter, step budget, threshold or persona scan order was changed after any model or walkthrough result was seen.\n")
    return "\n".join(L)


def _write_baseline_materials(data_dir: Path, k: str, ds: Dataset) -> None:
    """Files for the human baseline condition: exactly what the baseline views show, nothing more.

    The account list and task list omit last-update dates and blocker reasons. The detail file holds them,
    one row per task, to be looked up on request like a detail pane.
    """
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
    sets = [evaluate_set(label, seed, bi) for label, seed, bi in SETS]
    for s in sets:
        k = s["label"].lower()
        (root / "data" / f"set_{k}_accounts.json").write_text(dataset_json(s["ds"]))
        (root / "data" / f"set_{k}_tasks.csv").write_text(tasks_csv(s["ds"]))
        _write_baseline_materials(root / "data", k, s["ds"])
    (root / "data" / "usability_scoring_template.csv").write_text(template_csv())
    a = sets[0]
    ev = root / "evaluation"
    (ev / "review_queue.csv").write_text(sheets_csv(a["items"]))
    (ev / "escalations_jira.csv").write_text(jira_csv(a["items"], a["ds"].as_of))
    (ev / "escalations_jira.json").write_text(jira_json(a["items"], a["ds"].as_of))
    (ev / "review_time_sensitivity.csv").write_text(_csv(a["tornado"]))
    (ev / "review_time_scenarios.csv").write_text(_csv(a["scenarios"]))
    (ev / "review_time_flagged_share.csv").write_text(_csv(a["flag_sweep"]))
    mc = a["mc"]
    (ev / "review_time_monte_carlo.csv").write_text(_csv([{"statistic": n, "modelled_reduction": tm.percentile(mc, q)} for n, q in (("p2.5", 2.5), ("p25", 25), ("median", 50), ("p75", 75), ("p97.5", 97.5))]))
    (ev / "walkthrough_steps.csv").write_text(_csv([{"set": s["label"], "label": SIMULATION_LABEL, **asdict(r)} for s in sets for r in s["walks"]]))
    (ev / "walkthrough_budget_sensitivity.csv").write_text(_csv([r for s in sets for r in s["budget_rows"]]))
    nominal = tm.reduction(a["feats"], tm.Params())
    (ev / "review_time_distribution.svg").write_text(_svg_hist(mc, tm.TARGET_REDUCTION, nominal, "Modelled review-time reduction under assumption draws"))
    (ev / "review_time_tornado.svg").write_text(_svg_tornado(a["tornado"], nominal, tm.TARGET_REDUCTION))
    (ev / "report.md").write_text(render_report(sets))
    return {"sets": sets, "nominal": nominal}
