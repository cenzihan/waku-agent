"""Adaptive reflection. The author chooses the next evidence view and edit scope.
Only an enumerated plan can cross the boundary. The scoring and budget stay fixed.
"""

import json
from statistics import mean

VIEWS = ("contrast", "bottleneck", "transfer")
SIZES = ("narrow", "standard")
INITIAL_PLAN = {"view": "contrast", "scope": "narrow"}
CAP = {"narrow": 1300, "standard": 3500}


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS learning(
        trial TEXT PRIMARY KEY, plan TEXT, proposed TEXT, local INTEGER,
        baseline REAL, outcome TEXT, delta REAL)""")
    db.execute(
        "CREATE TABLE IF NOT EXISTS reflections(trial TEXT PRIMARY KEY, lesson TEXT, axes TEXT, ok INTEGER)"
    )
    db.commit()


def record(db, trial, plan, proposal, passed, reference):
    if proposal["view"] not in VIEWS or proposal["scope"] not in SIZES:
        raise ValueError("Unknown learning plan")
    with db:
        db.execute(
            "INSERT OR IGNORE INTO learning VALUES (?,?,?,?,?,?,NULL)",
            (
                trial,
                json.dumps(plan),
                json.dumps(proposal),
                int(passed),
                reference,
                "awaiting" if passed else "local_rejection",
            ),
        )


def settle(db, trial, samples, regression):
    if len(samples) != 3:
        return
    current = mean(x["completion"] for x in samples)
    with db:
        db.execute(
            """UPDATE learning SET delta=?-baseline,
            outcome=CASE WHEN ? THEN 'rollback' WHEN ?>baseline+0.03 THEN 'positive'
            WHEN ?<baseline-0.03 THEN 'negative' ELSE 'uncertain' END
            WHERE trial=? AND outcome='awaiting'""",
            (current, regression, current, current, trial),
        )


def choose(db):
    history = []
    for plan, proposal, outcome, delta in db.execute(
        "SELECT plan,proposed,outcome,delta FROM learning ORDER BY rowid DESC LIMIT 12"
    ):
        history.append(
            {
                "used": json.loads(plan),
                "next": json.loads(proposal),
                "result": outcome,
                "team_delta": delta,
            }
        )
    if not history:
        return INITIAL_PLAN.copy(), history
    last = history[0]
    plan = last["next"].copy()
    if last["result"] in ("rollback", "negative", "local_rejection", "admission_failed"):
        # Revert to a previously productive review method, or try different evidence.
        good = next(
            (x for x in history if x["result"] == "positive" and x["used"] != last["used"]), None
        )
        if good:
            plan = good["used"].copy()
        elif plan["view"] == last["used"]["view"]:
            plan["view"] = VIEWS[(VIEWS.index(plan["view"]) + 1) % len(VIEWS)]
        plan["scope"] = "narrow"
    return plan, history


def focus(plan, feedback):
    def waste(level):
        return sum(n for k, n in level.items() if k.startswith(("repeated_idle", "repeated_grab")))

    if plan["view"] == "contrast":
        rows = sorted(feedback, key=lambda x: x["completion"])
        return {"compare_best_and_worst_seat_events": [rows[-1], rows[0]]}
    levels = {k for x in feedback for k in x["levels"]}
    totals = {k: [waste(x["levels"].get(k, {})) for x in feedback] for k in sorted(levels)}
    if plan["view"] == "bottleneck":
        name = max(totals, key=lambda k: sum(totals[k]))
        return {"investigate_possible_stalls": name, "ticks_per_game": totals[name]}
    return {
        "compare_repeat_patterns_across_layouts": totals,
        "question": "Which failure recurs in distinct layouts? Check contrary evidence.",
    }


def schema_fields():
    return {
        "next_view": {"type": "string", "enum": list(VIEWS)},
        "next_scope": {"type": "string", "enum": list(SIZES)},
        "method_reason": {"type": "string"},
    }


def archive(db, trial, lesson, gate):
    """Preserve separate objectives instead of averaging away a regression."""
    t = gate.get("ticks", [])
    axes = [sum(t[:4]), sum(t[4:]), max(t)] if len(t) == 8 else None
    with db:
        db.execute(
            "INSERT OR IGNORE INTO reflections VALUES(?,?,?,?)",
            (trial, lesson[:600], json.dumps(axes), int(gate["passed"])),
        )


def playbook(db):
    rows = db.execute("SELECT trial,lesson,axes,ok FROM reflections ORDER BY rowid DESC LIMIT 80")
    seen = set()
    failed = []
    entries = []
    for trial, lesson, axes, ok in rows:
        signature = " ".join(lesson.lower().split())
        if signature in seen:
            continue
        seen.add(signature)
        score = json.loads(axes)
        if not ok and len(failed) < 2:
            failed.append({"unconfirmed": lesson, "ticks": score})
        if score:
            entries.append(
                {"trial": trial, "ticks": score, "lesson": lesson, "local_pass": bool(ok)}
            )

    def dominates(x, y):
        return all(a <= b for a, b in zip(x, y)) and x != y

    frontier = [x for x in entries if not any(dominates(y["ticks"], x["ticks"]) for y in entries)]
    return {
        "axes": "lower is better: serve sum, chop sum, worst probe; local evidence only",
        "frontier": frontier[:4],
        "failed_attempts": failed,
    }
