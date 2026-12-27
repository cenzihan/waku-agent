"""Read only the frozen seats owned by this account. Keep raw records local."""

import gzip
import json
import shutil
from collections import Counter
from uuid import UUID

from .agx import request


def load(folder, match):
    job = str(UUID(match["id"]))
    (seat,) = match["training_seats"]
    file = folder / (job + ".gz")
    if not file.exists():
        temp = file.with_suffix(".part")

        def save(r):
            src = gzip.GzipFile(fileobj=r) if r.headers.get("Content-Encoding") == "gzip" else r
            with gzip.open(temp, "wb", compresslevel=2) as out:
                shutil.copyfileobj(src, out)

        request(f"/jobs/{job}/training.jsonl?seat={int(seat)}", stream=save)
        temp.replace(file)
    summary = Counter()
    levels = {}
    cases = []
    with gzip.open(file) as f:
        meta = json.loads(next(f))
        (owner,) = meta["participants"]
        if (meta["job_id"], meta["game_id"], meta["rules_version"], owner["seat"]) != (
            job,
            "kitchen",
            "rsi-kitchen-3.3",
            seat,
        ):
            raise ValueError("Unexpected match")
        prev = None
        events = []
        examples = {}
        count = 0
        final = outcome = None
        for line in f:
            row = json.loads(line)
            if row.get("type") == "outcome":
                outcome = row
                continue
            if row.get("type") == "export_complete":
                final = row
                continue
            o = row["observation"]
            if o["seat"] != seat or row["seat"] != seat:
                raise ValueError("Unexpected seat")
            count += 1
            if count % 150 == 1:
                cases.append(o)
            stats = levels.setdefault(o["level"]["id"], Counter())
            a = row.get("applied_action") or {}
            hand = o["me"]["held"]
            item = next((v for v in o["items"] if v["id"] == hand), {})
            pos = (
                round(o["me"]["x"], 1),
                round(o["me"]["y"], 1),
                hand,
                a.get("act"),
                a.get("target"),
            )
            stats["ticks"] += 1
            if row.get("fault"):
                summary["faults"] += 1
            if prev == pos:
                stats[
                    "repeated_"
                    + (a.get("act") or "idle_or_stuck")
                    + "_"
                    + item.get("kind", "empty")
                ] += 1
            prev = pos
            for ev in o["events"]:
                if ev.get("seat") == seat:
                    stats["event_" + ev["type"]] += 1
                    if ev["type"] in ("grab", "place", "serve", "combine", "pour", "throw"):
                        level = o["level"]["id"]
                        events.append(
                            (level, o["tick"], ev["type"], ev.get("item"), ev.get("tile"))
                        )
                        events = events[-4:]
                        if (
                            len(events) == 4
                            and [e[2] for e in events] == ["grab", "place"] * 2
                            and events[-1][1] - events[0][1] <= 25
                            and events[0][0] == level
                            and events[0][3]
                            and len({e[3] for e in events}) == 1
                        ):
                            stats["rapid_same_item_cycles"] += 1
                            examples.setdefault(level, [(e[1], e[2], e[4]) for e in events])
    if not final or not final["complete"] or final["rows"] != count or not outcome:
        file.unlink(missing_ok=True)
        raise ValueError("Incomplete trace")
    return (
        owner,
        {
            "completion": outcome["completion_ratio"],
            "team": outcome["team_score"],
            "seat": seat,
            "faults": summary["faults"],
            "levels": levels,
            "example_cycles": examples,
        },
        cases,
    )
