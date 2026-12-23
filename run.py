"""Regenerate data/ and every output in evaluation/ from the code."""

from pathlib import Path

from onboardws import timemodel as tm
from onboardws.report import build

if __name__ == "__main__":
    r = build(Path(__file__).resolve().parent)
    a, b = r["sets"]
    mc = a["mc"]
    print(f"Seeded blocker rank in the review queue: set A {a['seeded_rank']}, set B {b['seeded_rank']}")
    print(f"Modelled review-time reduction: nominal {r['nominal']:.1%}, "
          f"2.5th to 97.5th percentile {tm.percentile(mc, 2.5):.1%} to {tm.percentile(mc, 97.5):.1%} (target 25%; modelled, not measured)")
    for s in (a, b):
        res = {c: sum(w.success for w in s["walks"] if w.condition == c) for c in ("baseline", "workspace")}
        print(f"SIMULATED walkthroughs, set {s['label']}: resolved baseline {res['baseline']}/6, workspace {res['workspace']}/6 (scripted personas, not human evidence)")
