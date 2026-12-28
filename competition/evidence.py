"""Separate fresh review jobs from same-version historical controls."""

import json
from collections import Counter
from statistics import median


def window(rows):
    ratings = [p["rating"] for p in rows if isinstance(p.get("rating"), (float, int))]
    traces = [p["trace"] for p in rows if "trace" in p]
    actions = Counter()
    for trace in traces:
        actions.update(dict(trace.get("frequent", [])))
    result = {"n": len(rows), "traces": len(traces)}
    if traces:
        result.update(
            faults=sum(t["faults"] for t in traces),
            decisions=sum(t["decisions"] for t in traces),
            top_recorded_actions=actions.most_common(3),
        )
    if ratings:
        result.update(
            rated=len(ratings), median_rating=median(ratings),
            oldest_rating=ratings[-1], newest_rating=ratings[0],
        )
    return result


def history(db, game, version, jobs):
    rows = db.execute(
        """SELECT job,summary FROM episodes WHERE game=? AND version=?
           ORDER BY stamp DESC, job""", (game, str(version))
    )
    controls = []
    seen = set()
    for job, raw in rows:
        if job in jobs:
            seen.add(job)
        else:
            controls.append(raw)
    prior = [json.loads(s) for s in controls[:30]]
    return {
        "other_events": len(controls),
        "checkpoint": checkpoint(db, game, version),
        "ready": len(seen) == 3 and len(controls) >= 3,
        "recent_excluding_batch": window(prior[:15]),
        "preceding": window(prior[15:]),
    }


def checkpoint(db, game, version):
    """Carry the first commitment through interim reviews, even across time zones."""
    row = db.execute(
        """SELECT stamp,review FROM experiments
           WHERE game=? AND parent=? AND outcome='retained'
           ORDER BY rowid DESC LIMIT 1""", (game, str(version))
    ).fetchone()
    if not row:
        return None
    stamp, raw = row
    review = json.loads(raw)
    previous = review.get("checkpoint") or {}
    if previous and previous["n"] < 20:
        stamp, rule = previous["start"], previous["criterion"]
    else:
        rule = review.get("falsifier")
    if not rule:
        return None
    rows = db.execute(
        """SELECT summary FROM episodes WHERE game=? AND version=?
           AND julianday(stamp)>julianday(?) ORDER BY julianday(stamp),job LIMIT 20""",
        (game, str(version), stamp),
    )
    points = [json.loads(item[0]) for item in rows]
    ranks = [p.get("trace", {}).get("outcome", {}).get("ranks") for p in points]
    ranks = [r for r in ranks if isinstance(r, (int, float))]
    ratings = [p["rating"] for p in points if isinstance(p.get("rating"), (int, float))]
    return {
        "start": stamp, "criterion": rule[:900], "n": len(points),
        "rated": len(ratings), "ranked": len(ranks),
        "mean_rating": sum(ratings) / len(ratings) if ratings else None,
        "mean_zero_based_rank": sum(ranks) / len(ranks) if ranks else None,
        "observed_faults": sum(p.get("trace", {}).get("faults", 0) for p in points),
        "traces": sum("trace" in p for p in points),
    }
