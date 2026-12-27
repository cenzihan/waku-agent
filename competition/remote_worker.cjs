"use strict";
// Server-only adapter. No file, network or process handles enter the JS guest.
const { getQuickJS, shouldInterruptAfterDeadline } = require("quickjs-emscripten");
const fs = require("fs");
const crypto = require("crypto");

async function main() {
  const job = JSON.parse(fs.readFileSync(0, "utf8"));
  if (crypto.createHash("sha256").update(job.source).digest("hex") !== job.hash)
    throw Error("Source mismatch");
  const q = await getQuickJS();
  function run(fn, args, limit) {
    const src = job.source + "\n;JSON.stringify(" + fn + "(..." + JSON.stringify(args) + "))";
    const data = q.evalCode(src, {
      memoryLimitBytes: 96 * 1024 * 1024,
      shouldInterrupt: shouldInterruptAfterDeadline(Date.now() + limit)
    });
    if (typeof data !== "string" || data.length > 3000000) throw Error("Bad result");
    return JSON.parse(data);
  }
  const initial = run("train", [job.seed, 0], 5000);
  const trained = run("train", [job.seed, job.episodes], 1200000);
  const games = [];
  for (const seed of job.maps) {
    for (let seat = 0; seat < 4; seat++) {
      const pair = {seed, seat};
      for (const [name, checkpoint] of Object.entries({initial, trained})) {
        const args = [seed, seat, checkpoint.model];
        pair[name] = run("evaluate", args, 15000);
        if (!games.length &&
            JSON.stringify(pair[name]) !== JSON.stringify(run("evaluate", args, 15000)))
          throw Error("Not repeatable");
      }
      games.push(pair);
    }
  }
  process.stdout.write(JSON.stringify({hash:job.hash, initial, trained, games}));
}
main().catch(() => { process.exitCode = 1; });
