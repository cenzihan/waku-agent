"""Runner injected into a disposable WASI guest on GPU1 only."""

import json
import sys

job = json.load(sys.stdin)
sim = {}
exec(job["sim"], sim)  # noqa: S102 - isolated WASI guest only
policies = [compile(s, "agent.py", "exec") for s in job["sources"]]


def evaluate(seed, seat, policy):
    scope = {}
    exec(policy, scope)  # noqa: S102 - isolated WASI guest only
    if "init" in scope:
        scope["init"]({})
    calls = 0

    def callback(obs):
        nonlocal calls
        calls += 1
        return scope["act"](obs)

    result = sim["simulate"](seed, seat, callback)
    return [result["score"], result["faults"], calls, result["calls"]]


rows = []
for seed in job["seeds"]:
    for seat in range(4):
        group = []
        for policy in policies:
            result = evaluate(seed, seat, policy)
            if not rows and result != evaluate(seed, seat, policy):
                raise ValueError("Nonrepeatable")
            group.append(result)
        rows.append(group)
print(json.dumps(rows, allow_nan=False))
