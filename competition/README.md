# Kitchen RSI development harness

This branch uses Waku's ToolRegistry to ask a local Codex CLI to write a standalone
AGX kitchen policy. The model sees public rules, prior reviews and its own previous
source. It never receives the earlier hand-written entry. This is a development
experiment. Do not use an external model during a closed competition season.

## Reproduce

Use Python 3.11+, an authenticated Codex CLI and an isolated environment. From the
repository root, install the harness dependencies and download the public inputs.

~~~sh
python -m pip install anthropic openai python-dotenv rich jsonschema pytest
curl -fL https://agx.cool/docs/kitchen.zh.md -o kitchen.md
curl -fL https://agx.cool/docs/schema/kitchen.action.schema.json -o action.json
python -m competition.author kitchen.md runs
~~~

Inspect the generated source before executing it in a disposable environment with
no credentials or network. The evaluator runs Python directly. It is not a sandbox.

~~~sh
python -I competition/review.py kitchen.md action.json runs/round-001
python -m competition.author kitchen.md runs
python -I competition/review.py kitchen.md action.json runs/round-002
python -m pytest -q evals/deterministic/test_competition_rsi.py
~~~

Review the second candidate before running it too. Each author call uses one
Codex session. The rule excerpt targets the reviewed rsi-kitchen-3.3 manual.
Check the section offsets if AGX changes the manual. Never store secrets,
credentials or private observations in this repository.

Each round contains the raw agent.py, proposal.json and review.json. Compare
passes first, then total ticks with a 101-tick penalty per timeout. A regression
or tie keeps the active version intact. Each promoted round has an entry.zip
with just agent.py. Keep the previous archives for rollback. AGX upload is a
separate step. Only the policy runs in AGX.

The evaluator checks movement and the first relevant interaction from four
Harbor spawns under two initial conditions. Teammates, other interactions,
cooking, real collision resolution and full order flow are not simulated.
These repeated development cases measure latency on a small suite, not
generalization, leaderboard score or proof of recursive improvement.

## Recorded run

The two history directories contain the unedited development model outputs.
Round 001 completed eight probes in 164 ticks. Round 002 saw its own first
source and feedback and completed them in 149 ticks. Both passed all eight.
The online v2 ZIP has SHA-256
`efa401920dfae8294a2073cbe6adea66fd28901ff9bbaf6f34b1e1a79973b629`.
The live platform version is separate from the local round number.
