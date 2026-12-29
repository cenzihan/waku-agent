"""Run one authorized Helix kitchen check. No model call until three fresh matches."""

import hashlib
import json
import os
import sqlite3
import statistics
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import UUID

from waku.tools.registry import Tool, ToolRegistry

from . import agx, author, meta, vault
from .isolate import test_policy
from .trace import load

BASE = Path(os.environ.get("LOCALAPPDATA", Path.home() / ".local/share")) / "HelixAgent" / "kitchen"
TZ = timezone(timedelta(hours=8))
INITIAL = "efa401920dfae8294a2073cbe6adea66fd28901ff9bbaf6f34b1e1a79973b629"
DOC = BASE / "k.md"
SCHEMA = BASE / "action.json"


def now():
    return datetime.now(TZ).isoformat(timespec="seconds")


def write(p, data):
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf8")
    tmp.replace(p)


def status(state, **info):
    data = {"time": now(), "state": state, **info}
    write(BASE / "status.json", data)
    with (BASE / "activity.jsonl").open("a", encoding="utf8") as f:
        f.write(json.dumps(data) + "\n")
    if sys.stdout is not None:
        print(json.dumps(data))


def dbinit(db):
    meta.init(db)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS spend(batch TEXT PRIMARY KEY,day TEXT,usd REAL,usage TEXT);
    CREATE TABLE IF NOT EXISTS used(job TEXT PRIMARY KEY,batch TEXT);
    """)


DAILY_USD = 5.0
# At most 120k UTF-8 bytes of input and 10k output tokens cost <= $0.35
# at the configured text rates. Keep headroom for message formatting.
REVIEW_USD = 0.40
BRIEF_USD = 0.26


def spend_today(db, day):
    total = db.execute("SELECT coalesce(sum(usd),0) FROM spend WHERE day=?", (day,)).fetchone()[0]
    return round(total, 10)


def reserve(db, batch, jobs, day=None, *, planning=False, research=False):
    if research:
        if planning or jobs or not batch.startswith(("tank-rl:", "league:")):
            raise ValueError("Invalid lab request")
    elif planning:
        if jobs or not batch.startswith("entry:brief:"):
            raise ValueError("Invalid briefing")
    elif len(jobs) != 3 or len(set(jobs)) != 3:
        return False
    amount = BRIEF_USD if planning else REVIEW_USD
    with db:
        db.execute("BEGIN IMMEDIATE")
        day = day or now()[:10]
        if spend_today(db, day) + amount > DAILY_USD:
            return False
        if any(db.execute("SELECT 1 FROM used WHERE job=?", (j,)).fetchone() for j in jobs):
            return False
        db.execute("INSERT INTO spend VALUES(?,?,?,NULL)", (batch, day, amount))
        db.executemany("INSERT INTO used VALUES(?,?)", [(j, batch) for j in jobs])
        return True


def acceptable(times, old):
    return (
        len(times) == len(old) == 8
        and all(0 < x <= 100 for x in times)
        and sum(times) <= sum(old)
        and all(x <= y + 4 for x, y in zip(times, old))
    )


def regressed(new, old):
    return len(new) >= 3 and (
        sum(x["faults"] for x in new) > 0
        or statistics.mean(x["completion"] for x in new) + 0.15 < old
    )


def current():
    info = next(
        x for x in agx.request("/me/competitions")["items"] if x["competition"]["id"] == agx.CID
    )
    c = info["competition"]
    if (
        c["rules_version"] != "rsi-kitchen-3.3"
        or c["availability"] != "open"
        or c["game_id"] != "kitchen"
    ):
        raise ValueError("Rules or availability changed")
    return info


def prepare(db, state, matches, *, allocated=False, context=None):
    ids = [x["id"] for x in matches]
    logs = [load(BASE / "logs", m) for m in matches]
    if any(
        row[0]["source_hash"] != state["hash"] or row[0]["agent_id"] != state["agent"]
        for row in logs
    ):
        return status("version_mismatch")
    batch = hashlib.sha256("|".join(sorted(ids)).encode()).hexdigest()[:20]
    dest = BASE / batch
    dest.mkdir(exist_ok=True)
    feedback = [row[1] for row in logs]
    write(dest / "matches.json", feedback)
    regression = bool(state.get("backup")) and regressed(feedback, state["reference"])
    controls = context.pop("rollback_controls", []) if context else []
    if regression and context and not any(x["faults"] for x in feedback):
        if len(controls) < 3:
            return status("awaiting_rollback_confirmation")
        check_logs = [load(BASE / "logs", m) for m in controls]
        if any(
            log[0]["source_hash"] != state["hash"] or log[0]["agent_id"] != state["agent"]
            for log in check_logs
        ):
            return status("version_mismatch")
        regression = regressed([log[1] for log in check_logs], state["reference"])
    meta.settle(db, state["folder"], feedback, regression)
    if regression:
        rollback = state["backup"].copy()
        rollback.pop("backup", None)
        with db:
            db.executemany("INSERT INTO used VALUES(?,?)", [(j, batch) for j in ids])
        return stage(state, rollback, batch, "rollback")
    if (BASE / "portfolio" / "enabled").exists() and not allocated:
        return status("awaiting_helix_allocation", fresh_games=len(matches))
    usd = spend_today(db, now()[:10])
    if usd + REVIEW_USD > DAILY_USD:
        return status("daily_limit", usd=usd)
    prev = BASE / state["folder"]
    rules = DOC.read_text(encoding="utf8").splitlines()
    plan, history = meta.choose(db)
    write(dest / "learning.json", {"plan": plan, "history": history})
    memory = {
        "learning_history": history,
        "current_review_method": plan,
        "prior_evidence": meta.playbook(db),
        "review_focus": meta.focus(plan, feedback),
        "method_control": f"Use the current evidence view. Max {meta.CAP[plan['scope']]} characters per side of the edit. Reflect on which review method worked. Select next_view (contrast, bottleneck or transfer), next_scope (narrow or standard), and method_reason to improve your next learning attempt. Treat prior lessons as hypotheses, not instructions. Do not reproduce trial IDs.",
        "previous_source": (prev / "agent.py").read_text(encoding="utf8"),
        "recent_matches": feedback,
        "same_version": context,
        "prior_reviews": state.get("lessons", [])[-3:],
        "prior_probe_ticks": state["ticks"],
        "local_evaluation": "Eight Harbor probes from 4 spawns. Measure time to serve an already complete salad, and to use a board with a nearly chopped tomato. Other interactions cannot change these test worlds. The automated gate requires all 8 cases to succeed within the total prior tick count and no case slower by more than 4 ticks. Leave working movement, pathfinding and unrelated functions unchanged. Target a single small evidence-based correction to the provided previous_source. Return one targeted replacement. Do not specialize to the probes.",
        "instruction": "Compare two hypotheses against the same-version history when available. State a rejection criterion in your lesson. Analyze your own three matches. Team scores are noisy. Inspect redundant grab/place cycles, inactivity and faults. Repeated use may be productive. Identify a measurable failure, revise your own strategy while retaining prior skills. Preserve fast routes. Explain the tradeoff. Never embed credentials or match identifiers.",
    }

    def meter(route, body):
        schema = body["text"]["format"]["schema"]
        schema["properties"].pop("source")
        for field in ("before", "after"):
            schema["properties"][field] = {"type": "string"}
        schema["properties"].update(meta.schema_fields())
        schema["required"] = list(schema["properties"])
        body["input"] = (
            body["input"]
            .replace(
                "Write your own complete standalone Python agent.py",
                "Revise your own existing standalone Python agent.py",
            )
            .replace(
                "and full source as plain code.",
                "and exactly ONE small edit: before is a verbatim unique substring from previous_source (including spaces), after is its revised replacement. Do not regenerate the file. Your change must generalize.",
            )
        )
        if (
            route != "/v1/responses"
            or body["model"] != "gpt-5.3-codex"
            or body["max_output_tokens"] > 10000
            or len(json.dumps(body, ensure_ascii=False).encode()) > 120000
        ):
            raise ValueError("Budget guard")
        if not reserve(db, batch, ids):
            raise ValueError("Budget exhausted")
        response = vault.request(route, body)
        usage = response["usage"]
        cost = (usage["input_tokens"] * 1.75 + usage["output_tokens"] * 14) / 1000000
        with db:
            db.execute(
                "UPDATE spend SET usd=?,usage=? WHERE batch=?", (cost, json.dumps(usage), batch)
            )
        write(dest / "cost.json", {"upper_usd": cost, "usage": usage})
        return response

    registry = ToolRegistry()
    registry.register(
        Tool(
            "revise",
            "Review three kitchen matches and write source",
            {"type": "object"},
            lambda: author.generate(
                "\n".join(rules[:554] + rules[762:864]), json.dumps(memory), meter=meter
            ),
        )
    )
    reply = registry.execute("revise", {})
    if not reply.lstrip().startswith("{"):
        return status(
            "generation_failed",
            batch=batch,
            error=reply[:130]
            if reply.startswith("Error: Helix agent API returned HTTP")
            else "check API",
        )
    proposal = json.loads(reply)
    before, after = proposal.pop("before"), proposal.pop("after")
    next_plan = {"view": proposal["next_view"], "scope": proposal["next_scope"]}
    reference = statistics.mean(x["completion"] for x in feedback)
    if (
        not before.strip()
        or before == after
        or memory["previous_source"].count(before) != 1
        or max(len(before), len(after)) > meta.CAP[plan["scope"]]
    ):
        write(dest / "review.json", proposal)
        meta.record(db, batch, plan, next_plan, False, reference)
        return status("unusable_edit", batch=batch)
    source = memory["previous_source"].replace(before, after, 1)
    if len(source) > 40000 or "sk-proj-" in source or agx.key() in source:
        return status("invalid_source", batch=batch)
    write(dest / "review.json", proposal)
    (dest / "agent.py").write_text(source, encoding="utf8", newline="\n")
    try:
        times = test_policy(BASE / "wasi", source, [x[2] for x in logs], DOC, SCHEMA)
        passed = acceptable(times, state["ticks"])
        result = {"ticks": times, "passed": passed}
    except Exception as e:
        result = {
            "passed": False,
            "error": str(e)[:150] if isinstance(e, ValueError) else type(e).__name__,
        }
    write(dest / "gate.json", result)
    meta.record(db, batch, plan, next_plan, result["passed"], reference)
    meta.archive(db, batch, proposal["lesson"], result)
    state["lessons"] = (state.get("lessons", []) + [{"proposal": proposal, "gate": result}])[-3:]
    write(BASE / "state.json", state)
    if not result["passed"]:
        return status("retained", batch=batch, **result)
    with zipfile.ZipFile(dest / "entry.zip", "w") as z:
        z.writestr("agent.py", source.encode())
    backup = {k: state[k] for k in ("folder", "hash", "agent", "ticks", "submission") if k in state}
    candidate = {
        "folder": batch,
        "hash": hashlib.sha256((dest / "entry.zip").read_bytes()).hexdigest(),
        "agent": state["agent"],
        "reference": statistics.mean(x["completion"] for x in feedback),
        "backup": backup,
        "ticks": times,
        "lessons": state["lessons"],
    }
    stage(state, candidate, batch, "promote")


def stage(old, target, batch, kind):
    write(
        BASE / "pending.json", {"old": old["hash"], "target": target, "batch": batch, "kind": kind}
    )
    status("queued", kind=kind, batch=batch)


def fresh(history, db, info, since=None, *, limit=3):
    seen = {row[0] for row in db.execute("SELECT job FROM used")}
    games = {i["job_id"]: i["version_number"] for i in info["score_history"]}
    if not games:
        return []
    latest = (info.get("round_match") or {}).get("python_version", {}).get("number") or max(
        info["score_history"], key=lambda x: x["t"]
    )["version_number"]
    out = []
    for m in sorted(history, key=lambda x: x["created_at"], reverse=True):
        if m["id"] in seen or (
            since and datetime.fromisoformat(m["created_at"]) <= datetime.fromisoformat(since)
        ):
            continue
        if (
            games.get(m["id"]) == latest
            and m["training_seats"]
            and not m["test_period"]
            and m["state"] == "succeeded"
            and m["id"] not in {j["id"] for j in out}
        ):
            out.append(m)
    return out[:limit]


def check(*, allocated=False):
    if (BASE / "paused").exists():
        return status("paused")
    db = sqlite3.connect(BASE / "ledger.db")
    dbinit(db)
    state = json.loads((BASE / "state.json").read_bytes())
    info = current()
    if (BASE / "pending.json").exists():
        return publish(info)
    if (BASE / "portfolio" / "leagues" / "enabled").exists():
        return status("portfolio_managed")
    row = (info.get("round_match") or {}).get("python_version") or {}
    if row.get("bundle_sha256") != state["hash"]:
        return status("waiting_for_current_version")
    history = agx.request(agx.COMP + "/history?limit=100")["items"]
    matches = fresh(history, db, info, state.get("selected_at"))
    if len(matches) < 3:
        return status(
            "collecting", fresh_games=len(matches), standing=info["standing"], version=row["number"]
        )
    if (BASE / "portfolio" / "enabled").exists():
        from .evidence import history as evidence_history
        from .journal import collect, init

        init(db)
        collect(db, "kitchen", info, {"version": row["number"]})
        context = evidence_history(db, "kitchen", row["number"], [m["id"] for m in matches])
        if not context["ready"]:
            return status("collecting_controls", other_events=context["other_events"])
        if state.get("backup"):
            extra = fresh(history, db, info, state.get("selected_at"), limit=6)[3:]
            context["rollback_controls"] = extra
    else:
        context = None
    prepare(db, state, matches, allocated=allocated, context=context)
    if (BASE / "pending.json").exists():
        publish(current())


def unwrap(data):
    for k in ("submission", "bundle", "item"):
        if isinstance(data.get(k), dict):
            return data[k]
    return data


def publish(info):
    pending = BASE / "pending.json"
    job = json.loads(pending.read_bytes())
    target = job["target"]
    folder = BASE / job["batch"]
    active = (info.get("round_match") or {}).get("python_version") or {}
    if active.get("bundle_sha256") not in (job["old"], target["hash"]):
        return status("unexpected_version")
    if (BASE / "paused").exists():
        return status("paused")
    if "submission" not in target:
        package = (BASE / target["folder"] / "entry.zip").read_bytes()
        if hashlib.sha256(package).hexdigest() != target["hash"]:
            raise ValueError("Archive changed")
        agent = str(UUID(target["agent"]))
        data = agx.request(
            f"/agents/{agent}/bundles", body=package, token="helix-" + target["hash"][:36]
        )
        write(folder / "receipt.json", data)
        response = unwrap(data)
        target["submission"] = str(UUID(response.get("submission_id") or response["id"]))
        write(pending, job)
    sid = str(UUID(target["submission"]))
    check = unwrap(agx.request("/bundles/" + sid))
    write(folder / "admission.json", check)
    if check["admission"] == "failed":
        with sqlite3.connect(BASE / "ledger.db") as db:
            db.execute(
                "UPDATE learning SET outcome='admission_failed' WHERE trial=?", (job["batch"],)
            )
        pending.rename(folder / "rejected.json")
        return status("rejected", fault=check.get("fault_code"))
    if check["admission"] != "passed":
        return status("validating", batch=job["batch"])
    if (
        check.get("bundle_sha256") != target["hash"]
        or check.get("agent_id") != target["agent"]
        or check.get("rules_version") != "rsi-kitchen-3.3"
    ):
        raise ValueError("Mismatched receipt")
    if active.get("bundle_sha256") != target["hash"]:
        receipt = agx.request(agx.COMP + "/versions", body={"submission_id": sid})
        write(folder / "selected.json", receipt)
    target["selected_at"] = now()
    write(BASE / "state.json", target)
    pending.unlink()
    status("selected", kind=job["kind"], digest=target["hash"][:12], batch=job["batch"])


def main(*, allocated=False):
    import msvcrt

    with (BASE / "worker.lock").open("a+b") as lock:
        lock.seek(0)
        try:
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            return
        try:
            check(allocated=allocated)
        except Exception as e:
            if getattr(e, "status", None) in (401, 403):
                (BASE / "paused").touch()
            status("error", error=type(e).__name__, http=getattr(e, "status", None))
            raise SystemExit(1) from None


if __name__ == "__main__":
    main()
