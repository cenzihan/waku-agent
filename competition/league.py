"""Helix writes both the simulator and competing policies. Only GPU1 runs them."""

import json
import sqlite3
from uuid import uuid4

from . import guard
from .auto import BASE, REVIEW_USD, now, write
from .journal import ROOT, digest, learn, read
from .tank_lab import invoke

TANK = ROOT / "tank"
LAB = ROOT / "tank-league"


def context(db, state):
    raw = (TANK / state["folder"] / "agent.js").read_bytes()
    if digest(raw) != state["source"] or state["hash"] != state["source"]:
        raise ValueError("Unexpected incumbent")
    return {
        "rules": (TANK / "rules.md").read_text(encoding="utf8"),
        "incumbent": raw.decode(),
        "feedback": learn(db, "tank")[:2],
    }


def simulator(db, state, folder, feedback=None):
    task = """Helix, write a standalone efficient deterministic QuickJS approximation of the
AGX game in the supplied rules to compare real, externally supplied policies in self-play.
Write ALL game mechanics and scoring yourself. Provide function simulate(seed, actors)
where actors is an array of four already isolated fresh act functions. Use all four fairly
and identically. Call actors[i](observation) with faithful deep copied AGX data including
first tick. No inspecting functions, no built-in bots. Return an array in original seat order
of exactly four objects {rank,score,kills,lives,stars,faults,calls}. Rank from 1 to 4,
score=3*kills+2*stars+2*lives. Count actual calls and invalid actions/exceptions. Use
seeded deterministic PRNG, no Math.random, time, external APIs or imports. Match actual
rules as closely as possible including map, movements, collisions, projectiles, items,
skills, fog, elimination and tiebreaks. Keep fast for hundreds of games. Provide pure JS
without fences in source, limitations in Chinese. No strategy edits here. Data: """
    result = invoke(
        db,
        task
        + "Calibrate against the supplied audit and actual online feedback. Explain limitations. "
        + json.dumps(dict(context(db, state), online_audit=feedback), ensure_ascii=False),
        ["source", "limitations"],
    )
    source = result.pop("source")
    if not source or "function simulate(" not in source:
        raise ValueError("Simulator contract")
    (folder / "sim.js").write_bytes(source.encode())
    write(folder / "sim.json", dict(result, hash=digest(source.encode())))


def challengers(db, state, folder, previous=None):
    from concurrent.futures import ThreadPoolExecutor

    data = context(db, state)
    data["last_tournament"] = previous
    task = """Helix, your user wants aggressive exploration. Your low ranking warrants a
materially new, competitive strategy. Author one full standalone AGX JS challenger,
not a patch. Preserve function act(o) and official API. No external APIs, imports,
dynamic evaluation, speech, messages, hardcoded tests, secrets or identifiers.
No simulator exploits. Output plain JS without fences, keep under 3500 tokens.
Include short Chinese hypothesis. You own all strategic decisions. Research brief: """
    briefs = [
        "Develop your strongest alternative based on your last reviews.",
        "Invent a radically new approach from scratch, unlike your past proposals.",
        "Build a compact robust challenger specifically to beat your existing policy.",
    ]

    def generate(i):
        if (BASE / "paused").exists():
            raise RuntimeError("Paused")
        path = folder / ("ABC"[i] + ".json")
        if not path.exists():
            with sqlite3.connect(BASE / "ledger.db", timeout=30) as conn:
                result = invoke(
                    conn,
                    task + briefs[i] + " Data: " + json.dumps(data, ensure_ascii=False),
                    ["hypothesis", "source"],
                )
                write(path, result)
        return read(path)

    with ThreadPoolExecutor(max_workers=3) as pool:
        result = dict(zip("ABC", pool.map(generate, range(3))))
    write(folder / "edits.json", result)
    materialize(state, folder, result)


def materialize(state, folder, edits):
    import subprocess

    raw = (TANK / state["folder"] / "agent.js").read_bytes()
    if digest(raw) != state["source"]:
        raise ValueError("Parent drift")
    hashes = [digest(raw)]
    for name in "ABC":
        edit = edits[name]
        code = edit["source"]
        if "function act(" not in code or "sk-proj-" in code or len(code.encode()) > 60000:
            raise ValueError("Contract " + name)
        subprocess.run(
            ["node", "--check"], input=code.encode(), capture_output=True, timeout=10, check=True
        )
        hashes.append(digest(code.encode()))
        (folder / (name + ".js")).write_bytes(code.encode())
    if len(set(hashes)) != 4:
        raise ValueError("Duplicate candidates")
    write(folder / "hashes.json", hashes)


def remote_games(folder, lineup, seeds, control=None):
    import base64
    from pathlib import Path

    from .remote_lab import remote

    state = read(folder / "parent.json")
    sources = [(TANK / state["folder"] / "agent.js").read_bytes()]
    sources.extend((folder / (name + ".js")).read_bytes() for name in "ABC")
    sim = (folder / "sim.js").read_bytes()
    if [digest(s) for s in sources] != read(folder / "hashes.json") or digest(sim) != read(
        folder / "sim.json"
    )["hash"]:
        raise ValueError("Changed inputs")
    if control is not None:
        sources[1] = control
    worker = base64.b64encode(Path(__file__).with_name("league_worker.cjs").read_bytes()).decode()
    command = (
        "cd .helix-lab && nice -n 10 node -e \"eval(Buffer.from('"
        + worker
        + "','base64').toString())\""
    )
    job = {
        "sources": [s.decode() for s in sources],
        "sim": sim.decode(),
        "lineup": lineup,
        "seeds": seeds,
    }
    if (BASE / "paused").exists():
        raise RuntimeError("Paused")
    games = json.loads(
        remote(
            read(BASE / "training-server.json")["host"],
            command,
            json.dumps(job).encode(),
            timeout=1000,
        )
    )
    if len(games) != len(seeds) * 4:
        raise ValueError("Missing games")
    for i, game in enumerate(games):
        shift = i % 4
        if game["seed"] != seeds[i // 4] or game["order"] != lineup[shift:] + lineup[:shift]:
            raise ValueError("Wrong pairing")
        validate(game["rows"])
    return games


def validate(rows):
    if len(rows) != 4:
        raise ValueError("Seat count")
    for row in rows:
        for key in ("rank", "score", "kills", "stars", "lives", "faults", "calls"):
            if type(row[key]) is not int or row[key] < 0:
                raise ValueError(key)
        if row["rank"] not in range(1, 5) or not row["calls"]:
            raise ValueError("Invalid seat")
        if row["score"] != 3 * row["kills"] + 2 * row["stars"] + 2 * row["lives"]:
            raise ValueError("Invalid score")


def summarize(games):
    from statistics import mean

    result = {}
    for i in range(4):
        rows = [r for g in games for seat, r in zip(g["order"], g["rows"]) if seat == i]
        if rows:
            result["0ABC"[i]] = {
                "n": len(rows),
                "rank": mean(r["rank"] for r in rows),
                "first": mean(r["rank"] == 1 for r in rows),
                "score": mean(r["score"] for r in rows),
                "faults": sum(r["faults"] for r in rows),
                "calls": sum(r["calls"] for r in rows),
            }
    return result


def best(stats):
    return min(
        (k for k, v in stats.items() if v["faults"] == 0),
        key=lambda k: (stats[k]["rank"], -stats[k]["first"], -stats[k]["score"], k),
        default=None,
    )


def tournament(folder):
    from concurrent.futures import ThreadPoolExecutor
    from random import SystemRandom

    path = folder / "seeds.json"
    if not path.exists():
        write(path, SystemRandom().sample(range(1, 2**30), 32))
    seeds = read(path)
    if len(set(seeds)) != 32:
        raise ValueError("Overlapping maps")

    def block(i):
        path = folder / f"block-{i}.json"
        if not path.exists():
            games = remote_games(folder, [0, 1, 2, 3], seeds[2 * i : 2 * i + 2])
            write(path, games)
        return read(path)

    result = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for phase, start in (("screen", 0), ("holdout", 8)):
            games = [g for part in pool.map(block, range(start, start + 8)) for g in part]
            result[phase] = summarize(games)
            result[phase + "_best"] = best(result[phase])
            write(folder / "metrics.json", result)
    leader = result["screen_best"]
    result["winner"] = leader if leader and leader == result["holdout_best"] else None
    write(folder / "metrics.json", result)
    return result


def finish(db, folder, jobs=()):
    from . import agx
    from .journal import RULES
    from .portfolio import deliver

    parent = read(folder / "parent.json")
    metrics = read(folder / "metrics.json")
    winner = metrics["winner"]
    labels = {k: v["hypothesis"] for k, v in read(folder / "edits.json").items()}
    summary = {
        "hypotheses": labels,
        "metrics": metrics,
        "parent": parent["version"],
        "server": "GPU1",
        "trial": folder.name,
    }
    if (BASE / "paused").exists():
        return "paused"
    report = folder / "report.json"
    if not report.exists():
        result = invoke(
            db,
            """Helix, report your GPU1 tournament in concise Chinese.
0 is incumbent. Four seats rotated over 16 maps per phase. Only a fault-free winner
in both phases can replace it. Give observed metrics, limitation of simulator, and
a falsifiable test using the next 20 public AGX matches with uncontrolled opponents, maps and seats. Do not assume access to custom matches. Never claim a live gain or deployment.
Supply lesson for your next iteration. Data: """
            + json.dumps(summary, ensure_ascii=False),
            ["report", "lesson", "falsifier"],
        )
        write(report, result)
    review = read(report)
    promote = winner in ("A", "B", "C")
    review.update(
        decision="revise" if promote else "retain",
        hypothesis=labels.get(winner, "No consistent challenger"),
        tournament=summary,
    )
    write(LAB / "latest.json", review)
    if (BASE / "paused").exists():
        return "paused"
    if read(TANK / "active.json") != parent or (TANK / "pending.json").exists():
        raise ValueError("Selection changed")
    if promote:
        info = next(
            x
            for x in agx.request("/me/competitions")["items"]
            if x["competition"]["id"] == parent["competition"]
        )
        v = info["current_version"]
        c = info["competition"]
        if (
            c["rules_version"] != RULES["tank"]
            or c["availability"] != "open"
            or v["number"] != parent["version"]
            or v["code_hash_short"] != parent["hash"][:12]
        ):
            raise ValueError("AGX selection changed")
        raw = (folder / (winner + ".js")).read_bytes()
        sha = digest(raw)
        if sha != read(folder / "hashes.json")["0ABC".index(winner)] or agx.key() in raw.decode():
            raise ValueError("Unverified candidate")
    if promote and guard.failed(db, "tank", raw):
        promote = False
        review["decision"] = "previously regressed"
        write(LAB / "latest.json", review)
    trial = folder.name
    dest = TANK / trial
    dest.mkdir(exist_ok=True)
    write(dest / "review.json", review)
    with db:
        db.execute(
            "INSERT INTO experiments VALUES(?,?,?,?,?,?,?)",
            (
                "tank",
                trial,
                str(parent["version"]),
                None,
                now(),
                "pending" if promote else "retained",
                json.dumps(review),
            ),
        )
        db.executemany("INSERT INTO used VALUES(?,?)", [(job, trial) for job in jobs])
    if not promote:
        return "retained"
    (dest / "agent.js").write_bytes(raw)
    target = dict(
        parent,
        source=sha,
        hash=sha,
        folder=trial,
        watch_parent=guard.pin("tank", parent, parent["version"]),
    )
    target.pop("restored", None)
    write(TANK / "pending.json", target)
    return deliver(db, "tank", parent)


def compete(db, state, jobs, feedback):
    """Run a fresh challenge when Helix allocates a tank review."""
    from .portfolio import balance

    last = read(LAB / "latest.json")
    origin = LAB / last["tournament"]["trial"]
    if len(jobs) != 3 or len(set(jobs)) != 3 or not feedback["eligible"]:
        raise ValueError("Missing fresh feedback")
    if balance(db)["available_usd"] < 5 * REVIEW_USD:
        return "insufficient research reserve"
    feedback["last_tournament"] = last["tournament"]
    rebuild = guard.review(db, "tank", jobs, feedback)
    if balance(db)["available_usd"] < (4 + int(rebuild)) * REVIEW_USD:
        return "insufficient research reserve"
    folder = LAB / uuid4().hex
    folder.mkdir()
    write(folder / "parent.json", state)
    if rebuild:
        simulator(db, state, folder, feedback)
    else:
        for name in ("sim.js", "sim.json"):
            (folder / name).write_bytes((origin / name).read_bytes())
    challengers(db, state, folder, {"previous": last["tournament"], "AGX": feedback})
    if not guard.calibration(db, "tank", folder, feedback):
        return "calibration failed"
    tournament(folder)
    return finish(db, folder, jobs)
