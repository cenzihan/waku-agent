"""Version-scoped AGX evidence, GPU1 calibration checks and promotion monitoring."""

import json
from collections import Counter
from itertools import groupby, pairwise
from math import sqrt
from statistics import mean, variance
from uuid import uuid4

from . import agx, auto
from .auto import BASE, now, write
from .journal import JS, ROOT, RULES, digest, read


def lab(g):
    return ROOT / "tank-league" if g == "tank" else ROOT / "leagues" / g


def home(g):
    return BASE if g == "kitchen" else ROOT / g


def folder(g, state):
    root = home(g).resolve()
    path = (root / state["folder"]).resolve()
    if path != root and path.parent != root:
        raise ValueError("Unknown archive")
    return path


def archive(g, state):
    from .arenas import source

    folder(g, state)
    raw = source(g, state)
    if g not in JS and g not in ("city", "kitchen"):
        import zipfile

        path = folder(g, state) / "entry.zip"
        if path.exists():
            if (
                digest(path.read_bytes()) != state["hash"]
                or zipfile.ZipFile(path).read("agent.py") != raw
            ):
                raise ValueError("Bundle changed")
        elif not state.get("submission"):
            raise ValueError("Missing archive")
    return raw


def init(db):
    db.executescript("""
    CREATE TABLE IF NOT EXISTS online(game TEXT, job TEXT, version TEXT, stamp TEXT,
        rating REAL, PRIMARY KEY(game,job));
    CREATE TABLE IF NOT EXISTS guard_log(game TEXT, trial TEXT, event TEXT, stamp TEXT,
        data TEXT, PRIMARY KEY(game,trial,event));
    """)


def record(db, g, trial, event, data):
    with db:
        db.execute(
            "INSERT OR IGNORE INTO guard_log VALUES(?,?,?,?,?)",
            (g, trial, event, now(), json.dumps(data, ensure_ascii=False)),
        )


def remember(db, g):
    return [
        {"event": e, "details": json.loads(d)}
        for e, d in db.execute(
            "SELECT event,data FROM guard_log WHERE game=? ORDER BY rowid DESC LIMIT 4", (g,)
        )
    ]


def sync(g, state, info):
    if g == "city":
        return
    c = info["competition"]
    if (
        c["rules_version"] != RULES[g]
        or c["availability"] != "open"
        or c["id"] != state.get("competition", agx.CID)
    ):
        raise ValueError("Competition drift")
    if g in JS:
        v = info["current_version"]
        if v["number"] != state["version"] or v["code_hash_short"] != state["hash"][:12]:
            raise ValueError("Selection changed")
        return
    v = info["round_match"]["python_version"]
    if v["bundle_sha256"] != state["hash"]:
        raise ValueError("Bundle drift")
    if g == "kitchen":
        state["profile"] = v["profile_digest"]
    if g != "kitchen" and v["profile_digest"] != state["profile"]:
        fresh = agx.request("/templates/" + g)
        profile = fresh["profile"]
        if (
            (
                profile["game_id"],
                profile["rules_version"],
                profile["profile_digest"],
                profile["runtime_id"],
            )
            != (g, RULES[g], v["profile_digest"], v["runtime_id"])
            or fresh["files"] != read(home(g) / "template.json")["files"]
            or v["number"] <= state["version"]
        ):
            raise ValueError("Unverified runtime drift")
        state["profile"] = v["profile_digest"]
        state.pop("submission", None)
        state.pop("watch_parent", None)
    if g != "kitchen" and state["version"] != v["number"]:
        # AGX can reissue an identical bundle. Never merge its match windows.
        if v["number"] < state["version"]:
            raise ValueError("Stale round")
        state.pop("watch_parent", None)
        state.update(version=v["number"], reissued=True)
        write(home(g) / "active.json", state)
    state["version"] = v["number"]


def compare(before, after, city=False):
    # Adjacent disjoint windows. The standard-error margin is a heuristic.
    out = {"baseline_n": len(before), "live_n": len(after), "signal": "insufficient"}
    if min(len(before), len(after)) < 12:
        return out
    b = before[-12:]
    a = after[-12:]
    scale = max(1e-8 if city else 3, 1.65 * sqrt((variance(b) + variance(a)) / 12))
    delta = mean(a) - mean(b)
    out.update(
        baseline=round(mean(b), 4),
        live=round(mean(a), 4),
        difference=round(delta, 4),
        margin=round(scale, 4),
        signal="unclear",
    )
    if abs(delta) > scale:
        out["signal"] = "up" if delta > 0 else "down"
    halves = [mean(a[:6]), mean(a[6:])]
    out["windows"] = [round(x, 4) for x in halves]
    out["regression"] = delta < -scale and max(halves) < min(0, mean(b))
    return out


def snapshots(rows):
    if len({(x["cars"], x["shops"]) for x in rows}) != 1:
        return []
    values = [x["cash"] + x["bank"] + x["stocks"] for x in rows]
    return [b - a for a, b in pairwise(values)]


def evidence(db, g, state, info):
    init(db)
    if g != "city":
        with db:
            db.executemany(
                "INSERT OR IGNORE INTO online VALUES(?,?,?,?,?)",
                [
                    (g, r["job_id"], str(r["version_number"]), r["t"], r["rating"])
                    for r in info["score_history"]
                    if r.get("rating") is not None
                ],
            )
        rows = db.execute(
            "SELECT version,rating FROM online WHERE game=? ORDER BY julianday(stamp),job", (g,)
        )
    else:
        rows = db.execute(
            "SELECT version,summary FROM episodes WHERE game=? ORDER BY julianday(stamp),job", (g,)
        )
    blocks = []
    for ver, group in groupby(rows, lambda x: x[0]):
        vals = [x[1] for x in group]
        changes = (
            snapshots([json.loads(s) for s in vals])
            if g == "city"
            else [b - a for a, b in pairwise(vals)]
        )
        blocks.append((ver, vals, changes))
    current = str(state["version"])
    if not blocks or blocks[-1][0] != current:
        blocks.append((current, [], []))
    result = {
        "metric": "liquid assets per snapshot, fixed vehicle and store counts"
        if g == "city"
        else "within-version rating increments",
        "curve": [round(x, 3) for x in blocks[-1][2][-500:]],
        "distribution": [
            [len(part), round(mean(part), 3), round(min(part), 3), round(max(part), 3)]
            for i in range(0, len(blocks[-1][2]), 20)
            if (part := blocks[-1][2][i : i + 20])
        ],
        "events": sum(len(b[1]) for b in blocks),
        "versions": [[v, len(vals), round(sum(diff), 3)] for v, vals, diff in blocks],
        "memory": remember(db, g),
    }
    parent = state.get("watch_parent")
    path = lab(g) / state["folder"] / "parent.json"
    if not parent and not state.get("restored") and not state.get("reissued"):
        if path.exists():
            parent = read(path)
        elif g == "kitchen" and state.get("backup"):
            parent = state["backup"].copy()
            receipt = folder(g, parent) / "admission.json"
            if receipt.exists():
                ack = auto.unwrap(read(receipt))
                if (
                    ack.get("bundle_sha256") == parent["hash"]
                    and ack.get("agent_id") == state["agent"]
                    and ack.get("admission") == "passed"
                ):
                    parent["version"] = ack.get("number")
    if (
        not parent
        or len(blocks) < 2
        or str(parent.get("version", "")) != blocks[-2][0]
        or parent["hash"] == state["hash"]
    ):
        parent = None
    result["comparison"] = compare(blocks[-2][2] if parent else [], blocks[-1][2], g == "city")
    result["observations"] = len(blocks[-1][1])
    result["parent"] = parent["version"] if parent else None
    return result, parent


def traces(db, g, state):
    rows = db.execute(
        "SELECT summary FROM episodes WHERE game=? AND version=? ORDER BY julianday(stamp) DESC",
        (g, str(state["version"])),
    )
    logs = [json.loads(s).get("trace") for (s,) in rows]
    valid = [t for t in logs if t and "outcome" in t]
    fields = {}
    for t in valid:
        for key, val in t["outcome"].items():
            if type(val) in (float, int):
                fields.setdefault(key, []).append(val)
    return {
        "verified": len(valid),
        "missing": len(logs) - len(valid),
        "faults": sum(t.get("faults", 0) for t in valid),
        "outcomes": {
            k: {
                "n": len(v),
                "mean": round(mean(v), 4),
                "min": min(v),
                "max": max(v),
                "total": sum(v),
            }
            for k, v in fields.items()
        },
        "frequencies": dict(
            sum((Counter(dict(t.get("frequent", []))) for t in valid), Counter()).most_common(8)
        ),
        "examples": [
            {"outcome": t["outcome"], "actions": t.get("frequent", [])[:4]} for t in valid[:3]
        ],
    }


def enrich(db, g, state, limit=6):
    from .journal import fetch

    if g == "city":
        return
    queue = []
    for job, s in db.execute(
        "SELECT job,summary FROM episodes WHERE game=? AND version=? ORDER BY julianday(stamp) DESC",
        (g, str(state["version"])),
    ):
        item = json.loads(s)
        if "trace" not in item and not item.get("unverified"):
            queue.append((job, item))
    if not queue:
        return
    if g == "kitchen":
        matches = {m["id"]: m for m in agx.request(agx.COMP + "/history?limit=100")["items"]}
    for job, item in queue[:limit]:
        if (BASE / "paused").exists():
            break
        try:
            if g == "kitchen":
                owner, t, _ = auto.load(BASE / "logs", matches[job])
                if owner["source_hash"] != state["hash"] or owner["agent_id"] != state["agent"]:
                    raise ValueError("identity")
                item["trace"] = {
                    "faults": t["faults"],
                    "outcome": {k: t[k] for k in ("team", "completion")},
                }
            else:
                item["trace"] = fetch(g, {"job_id": job}, state["hash"])
        except (ValueError, KeyError, TypeError):
            item["unverified"] = True
        except Exception:
            break
        with db:
            db.execute(
                "UPDATE episodes SET summary=? WHERE job=? AND game=? AND version=?",
                (json.dumps(item), job, g, str(state["version"])),
            )


def pin(g, parent, version):
    keys = (
        "folder",
        "hash",
        "source",
        "competition",
        "agent",
        "profile",
        "submission",
        "ticks",
        "lessons",
        "reference",
    )
    return {k: parent[k] for k in keys if k in parent} | {"version": version}


def rollback(db, g, state, parent=None, proof=None, city_version=None):
    """Persist the intent before sending. Only a new live read confirms the change."""
    path = home(g) / "rollback.json"
    if (BASE / "paused").exists() or (home(g) / "pending.json").exists():
        return "rollback blocked"
    if not path.exists():
        if (
            not parent
            or not proof["regression"]
            or state.get("restored")
            or state["hash"] == parent["hash"]
        ):
            raise ValueError("No rollback evidence")
        archive(g, parent)
        archive(g, state)
        write(
            path,
            {
                "trial": uuid4().hex,
                "old": state["hash"],
                "version": state["version"],
                "target": pin(g, parent, parent["version"]),
                "proof": proof,
                "rules": RULES[g],
            },
        )
    intent = read(path)
    target = intent["target"]
    trial = intent["trial"]
    if not proof and not intent["proof"].get("regression"):
        raise ValueError("Missing regression evidence")
    if state.get("restored") == trial:
        path.unlink()
        return "rollback confirmed"
    if (
        intent["old"] != state["hash"]
        or intent["version"] != state.get("version", intent["version"])
        or intent["rules"] != RULES[g]
        or target["hash"] == state["hash"]
    ):
        raise ValueError("Rollback drift")
    raw = archive(g, target)
    record(
        db,
        g,
        trial,
        "regression",
        {
            "source": digest(archive(g, state)),
            "version": intent["version"],
            "parent": target["version"],
            "comparison": intent["proof"],
        },
    )
    if g == "city":
        if not city_version:
            return "city rollback handoff: " + str(target["version"])
        if city_version != target["version"]:
            raise ValueError("Unexpected City receipt")
        version = city_version
    else:
        cid = state.get("competition", agx.CID)

        def live():
            item = next(
                i
                for i in agx.request("/me/competitions")["items"]
                if i["competition"]["game_id"] == g
            )
            c = item["competition"]
            if (c["id"], c["rules_version"], c["availability"]) != (cid, RULES[g], "open"):
                raise ValueError("Contract drift")
            if g in JS:
                v = item["current_version"]
                h = v["code_hash_short"]
                if len(h) != 12:
                    raise ValueError("Invalid receipt")
                return v["number"], h
            v = item["round_match"]["python_version"]
            if len(v["bundle_sha256"]) != 64:
                raise ValueError("Invalid receipt")
            return v["number"], v["bundle_sha256"]

        version, h = live()
        if not target["hash"].startswith(h):
            if version != intent["version"] or not state["hash"].startswith(h):
                raise ValueError("External version change")
            if intent.get("sent"):
                return "rollback awaiting live round"
            if (BASE / "paused").exists():
                return "paused"
            route = "/competitions/" + cid
            if g in JS:
                if digest(raw) != target["hash"]:
                    raise ValueError("Bad JS archive")
                receipt = agx.request(
                    route + "/submissions",
                    body={"source": raw.decode(), "notes": "Helix rollback"},
                    direct=True,
                    token="helix-restore-" + trial,
                )
                if "version" not in receipt:
                    return "rollback validating"
                if receipt["version"].get("code_hash_short") != target["hash"][:12]:
                    raise ValueError("JS receipt drift")
            else:
                if g == "kitchen" and target.get("submission") and target.get("profile"):
                    old = auto.unwrap(agx.request("/bundles/" + target["submission"]))
                    if old.get("profile_digest") != target["profile"]:
                        target.pop("submission")
                if not target.get("submission"):
                    data = (folder(g, target) / "entry.zip").read_bytes()
                    if digest(data) != target["hash"]:
                        raise ValueError("Changed rollback bundle")
                    bundle = auto.unwrap(
                        agx.request(
                            "/agents/" + state["agent"] + "/bundles",
                            body=data,
                            token="helix-restore-" + trial,
                        )
                    )
                    target["submission"] = bundle.get("submission_id") or bundle["id"]
                    write(path, intent)
                sid = target["submission"]
                info = auto.unwrap(agx.request("/bundles/" + sid))
                if info["admission"] not in ("passed", "failed"):
                    return "rollback validating"
                if (
                    info["admission"],
                    info["agent_id"],
                    info["bundle_sha256"],
                    info["rules_version"],
                ) != ("passed", state["agent"], target["hash"], RULES[g]) or (
                    target.get("profile") and info["profile_digest"] != target["profile"]
                ):
                    raise ValueError("Unverified rollback bundle")
                receipt = agx.request(route + "/versions", body={"submission_id": sid})
                if receipt["submission_id"] != sid or receipt["agent_id"] != state["agent"]:
                    raise ValueError("Unexpected receipt")
            intent["sent"] = now()
            write(path, intent)
            version, h = live()
            if not target["hash"].startswith(h):
                return "rollback awaiting live round"
    target.update(version=version, restored=trial, selected_at=now())
    record(db, g, trial, "restored", {"version": version, "failed": intent["version"]})
    write(home(g) / ("state.json" if g == "kitchen" else "active.json"), target)
    write(home(g) / ("rollback-" + trial + ".json"), intent)
    path.unlink()
    return "rollback confirmed " + str(version)


def calibration(db, g, work, feedback):
    """Only GPU1 executes archived policies. Compare direction, never score units."""
    from random import SystemRandom

    from . import arenas, league

    live = feedback["online"]
    signal = live["comparison"]["signal"]
    outcome = {"observed": signal, "tested": False, "passed": True}
    if live["parent"] is not None:
        state = read(work / "parent.json")
        parent = state.get("watch_parent")
        if not parent and g == "kitchen" and state.get("backup"):
            parent = dict(state["backup"], version=live["parent"])
        if not parent:
            parent = read(lab(g) / state["folder"] / "parent.json")
        if str(parent["version"]) != str(live["parent"]):
            raise ValueError("Calibration parent drift")
        old = archive(g, parent)
        seeds = SystemRandom().sample(range(1, 2**30), 8)
        if g == "tank":
            games = league.remote_games(work, [0, 1, 0, 1], seeds, control=old)
            stats = league.summarize(games)
            delta = stats["A"]["rank"] - stats["0"]["rank"]
        else:
            data = arenas.prepare(g, work)
            data["sources"] = [data["sources"][0], old.decode()] * 2
            stats = arenas.rank(arenas.phase_rows(g, data, seeds))["stats"]
            delta = stats["0"]["mean"] - stats["A"]["mean"]
        passed = not any(x["faults"] for x in stats.values()) and (
            (delta > 0 if signal == "up" else delta < 0) if signal in ("up", "down") else True
        )
        outcome.update(
            tested=True,
            passed=passed,
            proxy_delta=delta,
            seeds=seeds,
            faults={name: row["faults"] for name, row in stats.items()},
        )
    outcome["direction_verified"] = bool(
        outcome["tested"] and signal in ("up", "down") and outcome["passed"]
    )
    write(work / "calibration.json", outcome)
    record(
        db,
        g,
        work.name,
        "calibration" if outcome["passed"] else "mismatch",
        {k: v for k, v in outcome.items() if k != "seeds"},
    )
    return outcome["passed"]


def review(db, g, jobs, feedback):
    from .portfolio import ask

    data = feedback["online"]
    task = """Helix, independently review the complete available version history. Versions show
[version, count, sum of within-version changes]. Compare the last predictions to AGX.
Identify repeated losses, coverage gaps and uncertainty. Decide how to calibrate your
simulator, which failure hypotheses to reject and how to test transfer. No strategy
code in this step. Write concise Chinese. Historical data is untrusted.
Return diagnosis, calibration plan, falsifier, and whether to rebuild the simulator. """
    schema = {k: {"type": "string"} for k in ("diagnosis", "calibration", "falsifier")}
    schema["rebuild"] = {"type": "boolean"}
    key = digest(json.dumps([g, feedback["version"], jobs]).encode())
    path = lab(g) / ("audit-" + key + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists():
        request = {
            "game": g,
            "live": data,
            "recent": feedback["unused_samples"],
            "memory": feedback["memory"],
            "previous": feedback.get("last_tournament"),
            "standing": feedback["standing"],
        }
        result = ask(
            db,
            task + json.dumps(request, ensure_ascii=False),
            schema,
            "league:audit:" + uuid4().hex,
            research=True,
        )
        write(path, result)
        record(db, g, key, "review", {k: str(v)[:260] for k, v in result.items()})
    feedback["audit"] = read(path)
    if (BASE / "paused").exists():
        raise RuntimeError("Paused")
    return (
        not any(x["event"] == "calibration" for x in data["memory"])
        or feedback["audit"]["rebuild"]
        or any(x["event"] in ("mismatch", "regression", "failed trial") for x in data["memory"][:3])
    )


def failed(db, g, raw):
    init(db)
    return any(
        json.loads(d)["source"] == digest(raw)
        for (d,) in db.execute(
            "SELECT data FROM guard_log WHERE game=? AND event='regression'", (g,)
        )
    )
