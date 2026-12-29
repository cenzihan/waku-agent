# Helix agent

This branch uses Waku's ToolRegistry to ask a Codex backend to write a standalone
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

## Development credentials

On Windows, run `python -m competition.set_key` in a local terminal to set or
rotate the key. The encrypted file lives at
`%LOCALAPPDATA%/HelixAgent/openai.dpapi`. Windows DPAPI ties it to your account.
Programs running as that user can also decrypt it. Keep generated policies in
an isolated environment. Never put this file or an API key in a submission.

With this file present on Windows, Helix agent defaults to the OpenAI Responses
API with gpt-5.3-codex. It sends rules, prior policy and review data and incurs
API charges. Set HELIX_BACKEND=codex to use local CLI login instead, or
HELIX_BACKEND=openai to require the API. Failed requests never switch backends.
The two recorded rounds used CLI login before the API backend was added.

## Windows development worker

The local kitchen deployment runs `python -m competition.auto` once per scheduled check.
It needs the signed-in user's DPAPI credentials, a seeded state and ledger, the kitchen
rules and schema, and the pinned CPython WASI runtime under %LOCALAPPDATA%/HelixAgent/kitchen.
Install wasmtime 51.0.0 and jsonschema alongside Waku. Never commit that directory.
The worker is for AGX public play. Keep external API calls outside frozen evaluation.

Outside the GPU1 leagues, each kitchen attempt uses three unused training matches from one version. The model proposes
one edit, a hypothesis and a next review method. Inspired by [Reflexion](https://arxiv.org/abs/2303.11366),
[ACE](https://arxiv.org/abs/2510.04618) and [GEPA](https://arxiv.org/abs/2507.19457),
the harness stores feedback, preserves non-dominated test results and failures,
and adapts evidence selection and edit size. It cannot alter its own budget or tests.
Eight kitchen probes and sampled observations test compatibility. They cannot predict
live wins. A seat fault or a drop exceeding 15 percentage points in mean team completion
over three games triggers a one-step rollback when a backup exists. In portfolio mode,
a completion drop requires confirmation from three additional unused matches. Team mix adds noise.

The daily Beijing-time budget is USD 5 in estimated model usage across all games.
Initial policies generated with python -m competition.entries --docs DIR --output DIR GAME
share the dollar limit. Supply GAME.md and for regular Python games the corresponding
GAME.json public template. City uses the exported action reference as city.md.
Initial generation does not publish or schedule evolution for other games.
Review token prices before changing models. A failed call may retain a reservation.
Create a file named paused in the local kitchen directory to suspend the worker.
This does not pause public matchmaking.

## Helix portfolio

The portfolio is a local Waku ToolRegistry deployment for eight AGX public games.
A supervisor wakes the worker every three hours. The Helix model decides which
eligible games to fund, in order, and may keep attempts unused. The host deduplicates
games, enforces a shared daily budget and relays immutable artifacts. On a seeded
Windows installation, run from the deployed runtime directory.

~~~sh
python -m competition.portfolio inspect
python -m competition.portfolio run
python -m competition.portfolio flush
~~~

Inspect reads and caches evidence. Run asks Helix for an allocation, then calls its
policy author on the selected games. Flush reconciles outstanding submissions with
AGX without making a model call. Keep Node on PATH for JavaScript syntax checks.
The deployment uses the kitchen ledger and a portfolio directory beside it.
Seed each game with the matching local agent file, rules, active metadata, original
review and applicable Python template and receipt. Never guess a remote version.
When portfolio/leagues/enabled exists, the frequent kitchen check only reconciles pending submissions. The portfolio runs reviews, validation and rollback. Helix decides how many eligible games to review. There is no daily attempt limit.
Planning and review share the USD 5 cap. Each request temporarily reserves USD 0.26
for planning or USD 0.40 for review. The ledger settles estimates from token usage. The entry prefix in the existing ledger distinguishes
non-evolution calls, including briefings. Uncertain requests retain their reservation.

### Memory and evidence

- Episodes store a version and a unique event. For ordinary games the newest three
  unused scores are joined to the owner's training export. Verify the seat, rules,
  source digest and end marker before using actions. Retain action frequencies,
  bounded examples and the final decision. The kitchen uses its own trace reader.
- Portfolio reviews require three other events from the same version. Two windows
  of up to 15 other events each summarize rating levels and available traces.
  The general policy author records alternatives, evidence and a falsifier.
  These observations do not establish causality.
- Experiments keep the parent, proposed change rationale, decision and outcome.
  The author reads the last six experiments of its game. The next three samples
  update the selected experiment with observations. A match result is observational.
- The portfolio planner reads two prior briefings and short per-game summaries.
  Only the learning method goes from the planner to another game's policy author.
  The kitchen also has reflections and learning tables for its specialized evaluator.
- Hosted City uses verified browser snapshots of the active version and assets,
  at most once per clock hour. Pass --city with one quoted string containing the
  version without the hash sign, cash, deposits, cars, shops and stock value.
  League reviews require 13 observations, including three fresh snapshots. Browser handoff requires a matching
  source digest and verified new active version before city-confirm --city VERSION.
  Never infer a purchase or causal effect from an asset balance alone.
- Candidate code is parsed locally without execution. The kitchen also has WASI
  regression probes. Other games depend on AGX admission and subsequent matches.
  All eight leagues use the live guard below. Missing data blocks only that game.
- Keep the ledger, private training evidence, reports and credentials local.
  The configured model receives bounded game feedback and source for review.
  A paused file in the kitchen directory halts new runs.

## Server-only tank RL lab

Helix authors the simulator, reward, opponents, learner and policy. The host supplies
the interface, isolated execution, held-out seeds, paired statistics and a report
request through the existing Waku registry. No lab artifact is sent to AGX.
The local ledger charges design, revisions and reporting to the shared USD 5 daily
budget. Lab calls have a separate key space and never consume fresh match IDs.
A failed model call with usage is charged using that usage even if the output was
incomplete. Avoid re-running paid stages unnecessarily.

Only the GPU1 SSH alias can execute training. The client requires training-server.json
with host GPU1 in the kitchen directory. On GPU1 the private ~/.helix-lab directory
contains worker.cjs (a byte-identical copy of remote_worker.cjs) and quickjs-emscripten
0.31.0 installed with npm --ignore-scripts. Node runs the guest inside QuickJS WASM
on server CPU. No server GPU acceleration is implemented in this JavaScript learner.
The client streams only the experiment source, its digest, seeds and episode count.
Missing configuration, mismatched worker hashes and SSH failures stop execution.
There is no local training fallback. A failed dispatch can be retried with the same seeds.
Use the deployed runtime with the seeded tank portfolio. The first command
creates an experiment directory under portfolio/tank-lab and prints its ID.

~~~sh
python -m competition.tank_lab new
python -m competition.tank_lab measure PILOT_ID
python -m competition.tank_lab report PILOT_ID
python -m competition.tank_lab repair PILOT_ID
python -m competition.tank_lab confirm REVISION_ID
python -m competition.tank_lab report REVISION_ID
~~~

Measure uses QuickJS for three independent training starts and rotates each of
24 unseen seeds per start through all four seats. Confirm uses the same remote runtime for ten starts, 400 training episodes each, and 50 unseen seeds per
start across all seats. The first evaluation pair in each start is checked
against a new QuickJS context on the server. The JS runtime has memory and execution limits.
Use only Helix artifacts. The isolation mechanism is not a general security
guarantee for hostile code.

Inputs and outputs include design.json, helix.js, seeds.json, checkpoints,
pairs.json, metrics.json and the Helix report. The experiment baseline is the
zero-training model on the same simulator and opponents. Paired intervals for
confirmation use independent start-level mean differences and a two-sided
Student t interval with nine degrees of freedom. Positive rank gain means
a lower numeric finishing position. Do not pool the pilot and revised simulator.
The most recent report's offline lesson is visible only to future tank policy
reviews. It never counts as a real match or proof of online improvement.

## GPU1 policy tournaments

When a tank league has been initialized with a Helix simulator and a completed
report, a tank allocation compares three new Helix challengers with the live
incumbent. Only the isolated QuickJS worker on GPU1 runs matches. Each phase
uses 16 independent map seeds and four seat rotations. Select the fault-free
policy with lowest mean rank, breaking ties by first-place rate, then score.
Only a challenger winning both phases may be submitted. These simulated games
do not establish live performance. No RL weights are promoted by this process.
The model calls share the portfolio budget. No local simulation fallback exists.

## Other GPU1 leagues

The portfolio marker leagues/enabled routes all seven non-tank allocations to
arenas.py. Helix authors the proxy environment, comparison metric and three
independent edits to the incumbent. Helix audits the available history before generating candidates. It can rebuild the simulator on each review. When all policies tie, Helix regenerates the simulator.
No generated policy or simulator executes on the coordinator.

Each phase compares four policies against the same 16 seeds and four scenarios.
The second phase uses 16 different seeds. A challenger must have the highest
mean score in both phases, win more paired comparisons than it loses to the
incumbent in each phase and record no faults. Ties and negligible improvements
do not promote. All scores are simulator-specific, never live ratings.
Kitchen additionally runs the existing compatibility probes on GPU1.
City still requires a fresh browser snapshot, upload, selection and confirmation.
Selection of a Python bundle can precede its first live round.

The remote worker expects QuickJS as for tank, and for Python the pinned
CPython WASI runtime under ~/.helix-lab/py, Wasmtime 52.0.1 under
~/.helix-lab/wasmtime-v52.0.1-x86_64-linux and the compatible Debian loader
under ~/.helix-lab/libc/lib/x86_64-linux-gnu. No credentials are copied to GPU1.


## Online validation in the eight leagues

The portfolio ledger deduplicates AGX rating events by game and job. It keeps
the complete available history, a per-version summary, recent increments and
aggregates of verified training exports. Exports are filled in batches. Missing
exports remain missing. City uses time-stamped browser observations. The model
receives a compact view and records its own diagnosis, calibration plan and
falsifier. The ledger remembers failed transfers and blocks identical failed code.

A review needs 13 observations on the current version and three fresh examples.
With an identified predecessor, GPU1 replays the two archived policies under
shared seeds. A proxy that contradicts a clear online direction or produces a
fault blocks promotion. Without an informative comparison, the simulator remains
unverified. Paired screen and holdout still apply. Helix writes the simulator,
its calibration and the three challengers. No game code executes locally.

Every run checks regression before allocating model funds. Each side needs 12
within-version changes. The last two six-change windows must both average
below zero and below the previous version's last 12-change mean. The overall
gap must exceed 1.65 times the estimated standard error and three rating points
per match. This operational heuristic cannot isolate opponent or map effects.
City uses liquid asset changes instead of rating and requires stable vehicle
and store counts within each compared block. The rating-point floor is omitted.

A durable rollback intent freezes further edits. Recheck the archived source
and current version before restoring one predecessor. JavaScript uses a new
idempotency key per restore. Python uses an admitted bundle. A live hash read
confirms the switch. City requires a browser handoff to the exact previous
version followed by city-confirm. Never treat a pending switch as confirmed.
