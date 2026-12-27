"""Isolated JS execution, paired measurements and audit records. No policy logic."""

import json
import math
import random
import time
from statistics import mean

from .auto import write
from .journal import digest, read


def call(source, fn, args, seconds):
    import quickjs

    if fn not in ("train", "evaluate"):
        raise ValueError("invalid entry")
    ctx = quickjs.Context()
    ctx.set_memory_limit(96 * 1024**2)
    ctx.set_max_stack_size(1024 * 1024)
    ctx.set_time_limit(seconds)
    ctx.eval(source)
    payload = json.dumps(args, allow_nan=False, separators=(",", ":"))
    raw = ctx.eval("JSON.stringify(" + fn + "(..." + payload + "))")
    if not isinstance(raw, str) or len(raw) > 3000000:
        raise ValueError("invalid output size")
    data = json.loads(raw)
    json.dumps(data, allow_nan=False)
    return data


def check(row):
    for k in ("rank", "score", "reward", "kills", "lives", "stars"):
        if type(row[k]) not in (int, float) or not math.isfinite(row[k]):
            raise ValueError(k)
    if row["rank"] not in (1, 2, 3, 4):
        raise ValueError("rank")
    for k in ("kills", "lives", "stars"):
        if type(row[k]) is not int or row[k] < 0:
            raise ValueError(k)
    if row["score"] != 3 * row["kills"] + 2 * row["stars"] + 2 * row["lives"]:
        raise ValueError("score inconsistent with published contract")
    return row


def summarize(rows):
    if not rows:
        raise ValueError("empty evaluation")

    def summary(kind):
        a = [r[kind] for r in rows]
        return {
            k: round(mean(x[k] for x in a), 5)
            for k in ("rank", "score", "reward", "kills", "stars", "lives")
        } | {"first_rate": round(mean(x["rank"] == 1 for x in a), 5)}

    return {
        "pairs": len(rows),
        "initial": summary("initial"),
        "trained": summary("trained"),
        "rank_better_equal_worse": [
            sum(
                (x["trained"]["rank"] > x["initial"]["rank"])
                - (x["trained"]["rank"] < x["initial"]["rank"])
                == i
                for x in rows
            )
            for i in (-1, 0, 1)
        ],
    }


def accelerated(source, fn, args, seconds):
    from py_mini_racer import MiniRacer

    if fn not in ("train", "evaluate"):
        raise ValueError("invalid entry")
    c = MiniRacer()
    try:
        c.set_hard_memory_limit(96 * 1024**2)
        c.eval(source, timeout_sec=3)
        value = c.eval(
            "JSON.stringify(" + fn + "(..." + json.dumps(args, allow_nan=False) + "))",
            timeout_sec=seconds,
        )
        if not isinstance(value, str) or len(value) > 3000000:
            raise ValueError("invalid output size")
        return json.loads(value)
    finally:
        c.close()


def _replica(d, source, n, seeds, i, seed):
    engine = accelerated if seeds.get("confirm") else call
    size = len(seeds["evaluation"]) // len(seeds["train"])
    t0 = time.monotonic()
    before = engine(source, "train", [seed, 0], 4)
    after = engine(source, "train", [seed, n], 150)
    if (
        before["episodes"] != 0
        or before["updates"] != 0
        or after["episodes"] != n
        or after["updates"] <= 0
        or after["model"] == before["model"]
    ):
        raise ValueError("Missing learning signal")
    write(d / f"checkpoint-{i}.json", after)
    print("trained", i, n, after["updates"], round(time.monotonic() - t0, 2), flush=True)
    block = []
    for j in seeds["evaluation"][i * size : i * size + size]:
        for seat in range(4):
            row = {"run": i, "seed": j, "seat": seat}
            for kind, model in (("initial", before["model"]), ("trained", after["model"])):
                args = [j, seat, model]
                row[kind] = check(engine(source, "evaluate", args, 3))
                if not block and row[kind] != call(source, "evaluate", args, 3):
                    raise ValueError("Non-repeatable evaluation")
            block.append(row)
    return block, {"seed": seed, "updates": after["updates"], **summarize(block)}


def measure(d, confirm=False):
    info = read(d / "design.json")
    raw = (d / "helix.js").read_bytes()
    if digest(raw) != info["source_hash"]:
        raise ValueError("Unexpected source")
    source = raw.decode()
    n = int(info["episodes"])
    if not 100 <= n <= 1200:
        raise ValueError("Episode range")
    if confirm:
        n = 400
    plan = d / "seeds.json"
    if not plan.exists():
        rng = random.SystemRandom()
        write(
            plan,
            {
                "confirm": confirm,
                "train": rng.sample(range(1, 10000000), 10 if confirm else 3),
                "evaluation": rng.sample(range(100000000, 999999999), 500 if confirm else 72),
            },
        )
    seeds = read(plan)
    if confirm != seeds.get("confirm", False):
        raise ValueError("Protocol changed")
    rows = []
    runs = []
    started = time.monotonic()
    from concurrent.futures import ProcessPoolExecutor

    with ProcessPoolExecutor(max_workers=3) as pool:
        futures = [
            pool.submit(_replica, d, source, n, seeds, i, seed)
            for i, seed in enumerate(seeds["train"])
        ]
        for i, future in enumerate(futures):
            block, stats = future.result()
            rows.extend(block)
            runs.append(stats)
            write(d / "pairs.json", rows)
            print("measured", i, flush=True)
    result = {
        "per_run": runs,
        "overall": summarize(rows),
        "elapsed_seconds": round(time.monotonic() - started, 2),
        "episodes_each": n,
        "training_runs": len(runs),
        "source_hash": info["source_hash"],
        "reference": "untrained initialization, NOT live AGX policy",
    }
    if confirm:
        from statistics import stdev

        # Paired deltas by independent training replica, two-sided t(9).
        intervals = {}
        for k, sign in (("rank", -1), ("first_rate", 1), ("score", 1)):
            values = [(r["trained"][k] - r["initial"][k]) * sign for r in runs]
            margin = 2.262157 * stdev(values) / math.sqrt(len(values))
            intervals[k] = [round(mean(values) - margin, 6), round(mean(values) + margin, 6)]
        result["paired_gain_95pct_t_interval_across_10_training_runs_positive_is_better"] = (
            intervals
        )
        result["protocol"] = (
            "Helix follow-up: 10 seeds x 400 episodes; rank gain >=0.05 and first rate gain >=0.02 with both lower bounds positive; held-out 50 maps x 4 seats per seed; first pair cross-checked in QuickJS"
        )
    write(d / "metrics.json", result)
    print(result["overall"], flush=True)
    return result
