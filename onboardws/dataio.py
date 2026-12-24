"""Write and read datasets as JSON and CSV so data/ can be inspected without running Python."""

from __future__ import annotations

import csv
import io
import json
from datetime import date

from .models import Account, Blocker, Dataset, Role, SeededCase, Segment, Stage, Status, Task


def _d(v: date | None) -> str | None:
    return v.isoformat() if v else None


def _pd(v: str | None) -> date | None:
    return date.fromisoformat(v) if v else None


def dataset_to_dict(ds: Dataset) -> dict:
    return {
        "notice": "All data is synthetic. Companies, people and numbers are invented.",
        "seed": ds.seed,
        "as_of": ds.as_of.isoformat(),
        "seeded": {
            "account_id": ds.seeded.account_id,
            "task_id": ds.seeded.task_id,
            "description": ds.seeded.description,
            "distractors": [{"account_id": a, "task_id": t, "note": n} for a, t, n in ds.seeded.distractors],
        },
        "accounts": [
            {
                "account_id": a.account_id, "name": a.name, "segment": a.segment.value, "plan": a.plan, "arr": a.arr,
                "timezone": a.timezone, "contract_date": a.contract_date.isoformat(), "go_live_target": a.go_live_target.isoformat(),
                "team": {r.value: n for r, n in a.team.items()},
                "tasks": [
                    {
                        "task_id": t.task_id, "key": t.key, "title": t.title, "stage": t.stage.value, "category": t.category,
                        "owner_role": t.owner_role.value, "owner_name": t.owner_name, "depends_on": list(t.depends_on),
                        "status": t.status.value, "due": t.due.isoformat(), "last_update": t.last_update.isoformat(),
                        "started_on": _d(t.started_on), "completed_on": _d(t.completed_on),
                        "paused_until": _d(t.paused_until), "extended_due": _d(t.extended_due),
                        "blocker": None if t.blocker is None else {"reason": t.blocker.reason, "since": t.blocker.since.isoformat(), "waiting_on": t.blocker.waiting_on.value},
                    }
                    for t in a.tasks
                ],
            }
            for a in ds.accounts
        ],
    }


def dataset_from_dict(d: dict) -> Dataset:
    accounts = []
    for a in d["accounts"]:
        tasks = tuple(
            Task(
                task_id=t["task_id"], account_id=a["account_id"], key=t["key"], title=t["title"], stage=Stage(t["stage"]),
                category=t["category"], owner_role=Role(t["owner_role"]), owner_name=t["owner_name"], depends_on=tuple(t["depends_on"]),
                status=Status(t["status"]), due=date.fromisoformat(t["due"]), last_update=date.fromisoformat(t["last_update"]),
                started_on=_pd(t["started_on"]), completed_on=_pd(t["completed_on"]),
                paused_until=_pd(t.get("paused_until")), extended_due=_pd(t.get("extended_due")),
                blocker=None if t["blocker"] is None else Blocker(t["blocker"]["reason"], date.fromisoformat(t["blocker"]["since"]), Role(t["blocker"]["waiting_on"])),
            )
            for t in a["tasks"]
        )
        accounts.append(
            Account(
                account_id=a["account_id"], name=a["name"], segment=Segment(a["segment"]), plan=a["plan"], arr=a["arr"], timezone=a["timezone"],
                contract_date=date.fromisoformat(a["contract_date"]), go_live_target=date.fromisoformat(a["go_live_target"]),
                team={Role(k): v for k, v in a["team"].items()}, tasks=tasks,
            )
        )
    s = d["seeded"]
    seeded = SeededCase(s["account_id"], s["task_id"], s["description"], tuple((x["account_id"], x["task_id"], x["note"]) for x in s["distractors"]))
    return Dataset(seed=d["seed"], as_of=date.fromisoformat(d["as_of"]), accounts=tuple(accounts), seeded=seeded)


def dataset_json(ds: Dataset) -> str:
    return json.dumps(dataset_to_dict(ds), indent=1, sort_keys=False) + "\n"


def tasks_csv(ds: Dataset) -> str:
    buf = io.StringIO(newline="")
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["account_id", "task_id", "title", "stage", "category", "owner_role", "owner_name", "status", "due", "last_update", "depends_on", "blocker_reason", "blocked_since", "waiting_on"])
    for a in ds.accounts:
        for t in a.tasks:
            b = t.blocker
            w.writerow([a.account_id, t.task_id, t.title, t.stage.value, t.category, t.owner_role.value, t.owner_name, t.status.value, t.due.isoformat(), t.last_update.isoformat(), ";".join(t.depends_on), b.reason if b else "", b.since.isoformat() if b else "", b.waiting_on.value if b else ""])
    return buf.getvalue()
