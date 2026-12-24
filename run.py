"""Regenerate data/ and every output in evaluation/ from the code."""

from pathlib import Path

from onboardws.report import INTERNAL, build

if __name__ == "__main__":
    r = build(Path(__file__).resolve().parent)
    rank, time = r["rank"], r["time"]
    s = {x["ranker"]: x for x in rank["summary"]}
    print(f"Ranking on the hard set ({rank['n']} portfolios), Recall@3: "
          + ", ".join(f"{k} {s[k]['recall_at_3']:.3f}" for k in ("engine_queue", "oldest_blocker_first", "escalation_level_first", "earliest_due_first", "random_expected")))
    print(f"Review time (modelled, not measured): nominal D vs A {time['nominal']['D']['reduction_vs_A']:.1%}; "
          f"full target met in {time['mc']['share_target_met']:.1%} of joint draws; reduction reaches 25% at distrust tau {time['trust_break_even']}")
    for iface in ("baseline", "workspace"):
        rows = [w for w in r["wh"]["runs"] if w["interface"] == iface and w["persona_id"] in INTERNAL]
        print(f"SIMULATED walkthroughs, hard set, {iface}: action initiated {sum(w['action_initiated'] for w in rows)} of {len(rows)} (scripted personas, not human evidence)")
