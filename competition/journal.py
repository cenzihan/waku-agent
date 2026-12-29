"""Durable per-game evidence and version journal for the Helix portfolio."""

import gzip
import hashlib
import json
from collections import Counter
from uuid import UUID

from . import agx
from .auto import BASE, now

ROOT = BASE / "portfolio"
JS = {"tank", "poker"}
RULES = {
    "tank": "rsi-tank-3.1",
    "poker": "rsi-poker-4.1",
    "racing": "rsi-racing-4.4",
    "rts": "rsi-rts-3.4",
    "fps": "rsi-fps-5.5",
    "mcai": "rsi-mcai-self-engine-1.0",
    "kitchen": "rsi-kitchen-3.3",
    "city": "hosted",
}


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS episodes(game TEXT,version TEXT,job TEXT PRIMARY KEY,stamp TEXT,summary TEXT);
    CREATE TABLE IF NOT EXISTS experiments(game TEXT,trial TEXT PRIMARY KEY,parent TEXT,version TEXT,stamp TEXT,outcome TEXT,review TEXT);
    CREATE TABLE IF NOT EXISTS briefings(stamp TEXT PRIMARY KEY,report TEXT);
    """)


def learn(db, g):
    rows = db.execute(
        "SELECT parent,version,outcome,review FROM experiments WHERE game=? ORDER BY rowid DESC LIMIT 6",
        (g,),
    )
    return [
        {"parent": p, "version": v, "outcome": o, "review": json.loads(r)} for p, v, o, r in rows
    ]


def explain(db, g, version):
    rows = db.execute(
        "SELECT summary FROM episodes WHERE game=? AND version=? ORDER BY stamp DESC LIMIT 3",
        (g, str(version)),
    )
    return [json.loads(r[0]) for r in rows]


def extract(stream, g, j, expected):
    meta = json.loads(next(stream))
    (owner,) = meta["participants"]
    if (meta["game_id"], meta["rules_version"], meta["job_id"], owner["source_hash"]) != (
        g,
        RULES[g],
        j,
        expected,
    ):
        raise ValueError("Wrong frozen source or rules")
    seat = owner["seat"]
    actions = Counter()
    count = faults = 0
    examples = []
    last = outcome = final = None
    for line in stream:
        row = json.loads(line)
        if row.get("type") == "outcome":
            outcome = row
            continue
        if row.get("type") == "export_complete":
            final = row
            continue
        if row["seat"] != seat:
            raise ValueError("Mixed seats")
        count += 1
        faults += bool(row.get("fault"))
        a = row.get("applied_action") or row.get("action") or {}
        if isinstance(a, dict):
            token = next(
                (a[k] for k in ("action", "type", "act", "commands", "kind") if k in a), sorted(a)
            )
        else:
            token = a
        actions[str(token)[:80]] += 1
        last = {
            "step": row.get("step"),
            "action": str(a)[:240],
            "fault": str(row.get("fault"))[:120],
            "observation": json.dumps(row.get("observation"), ensure_ascii=False)[:850],
        }
        if count in (1, 32, 128) or (row.get("fault") and len(examples) < 5):
            examples.append(last)
    if not final or not final["complete"] or final["rows"] != count or not outcome:
        raise ValueError("Incomplete export")
    return {
        "samples": examples,
        "decisions": count,
        "faults": faults,
        "frequent": actions.most_common(5),
        "last": last,
        "outcome": {
            k: (v[seat] if isinstance(v, list) and len(v) > seat else v)
            for k, v in outcome.items()
            if k
            in (
                "rank",
                "ranks",
                "scores",
                "score",
                "reward",
                "net",
                "reason",
                "winner",
                "place",
                "hands",
                "steps",
            )
        },
    }


def fetch(g, row, expected):
    j = str(UUID(row["job_id"]))

    def parse(resp):
        f = gzip.GzipFile(fileobj=resp) if resp.headers.get("Content-Encoding") == "gzip" else resp
        return extract(f, g, j, expected)

    return agx.request("/jobs/" + j + "/training.jsonl", direct=g in JS, stream=parse)


def city_sample(db, state, sample):
    if sample["version"] != state["version"] or sample["active"] is not True:
        raise ValueError("City selection changed")
    t = now()
    point = {k: int(sample[k]) for k in ("cash", "bank", "cars", "shops", "stocks")}
    point["observed"] = t
    with db:
        db.execute(
            "INSERT OR IGNORE INTO episodes VALUES(?,?,?,?,?)",
            ("city", state["version"], "city:" + t[:13], t, json.dumps(point)),
        )


def collect(db, g, info, state):
    if (
        info["competition"]["rules_version"] != RULES[g]
        or info["competition"]["availability"] != "open"
    ):
        raise ValueError("Changed contract")
    ver = state["version"]
    if g in JS:
        v = info["current_version"]
        if v["number"] != ver or v["code_hash_short"] != state["hash"][:12]:
            raise ValueError("Unexpected selection")
    elif g != "kitchen":
        v = (info.get("round_match") or {}).get("python_version") or {}
        if v and v["number"] >= ver and v["bundle_sha256"] != state["hash"]:
            raise ValueError("Unexpected selection")
    games = sorted(
        [x for x in info["score_history"] if x["version_number"] == ver],
        key=lambda r: r["t"],
        reverse=True,
    )
    with db:
        for x in games:
            db.execute(
                "INSERT OR IGNORE INTO episodes VALUES(?,?,?,?,?)",
                (g, str(ver), x["job_id"], x["t"], json.dumps({"rating": x["rating"]})),
            )
    rows = db.execute(
        """SELECT job,summary FROM episodes WHERE game=? AND version=?
         AND COALESCE(json_extract(summary,'$.unverified'),0)=0
         AND NOT EXISTS(SELECT 1 FROM used WHERE used.job=episodes.job)
         AND julianday(stamp) > COALESCE((
             SELECT MAX(julianday(e.stamp)) FROM episodes e JOIN used u ON u.job=e.job
             WHERE e.game=episodes.game AND e.version=episodes.version
         ), 0)
         ORDER BY julianday(stamp) DESC LIMIT 3""",
        (g, str(ver)),
    ).fetchall()
    evidence = []
    for j, s in rows:
        point = json.loads(s)
        if g != "kitchen" and "samples" not in point.get("trace", {}):
            try:
                point["trace"] = fetch(g, {"job_id": j}, state["hash"])
                with db:
                    db.execute("UPDATE episodes SET summary=? WHERE job=?", (json.dumps(point), j))
            except Exception as exc:
                point["missing_trace"] = type(exc).__name__
        point["recorded_at"] = db.execute(
            "SELECT stamp FROM episodes WHERE job=?", (j,)
        ).fetchone()[0]
        evidence.append(point)
    return [r[0] for r in rows], evidence
