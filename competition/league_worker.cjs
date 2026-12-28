"use strict";
const {getQuickJS, shouldInterruptAfterDeadline} = require("quickjs-emscripten");
const fs = require("fs");
async function main() {
  const job = JSON.parse(fs.readFileSync(0, "utf8"));
  const q = await getQuickJS();
  const games = [];
  for (const seed of job.seeds) {
    for (let rotation = 0; rotation < 4; rotation++) {
      const order = job.lineup.map((_, i) => job.lineup[(i + rotation) % 4]);
      const actors = order.map(i => "(()=>{\n" + job.sources[i] + "\n;return act;})()");
      const code = "(()=>{\n" + job.sim + "\n;return simulate;})()";
      const run = () => q.evalCode(
        "JSON.stringify((" + code + ")(" + seed + ",[" + actors.join(",") + "]))",
        {memoryLimitBytes: 96 * 1024 * 1024,
         shouldInterrupt: shouldInterruptAfterDeadline(Date.now() + 15000)}
      );
      const output = run();
      if (typeof output !== "string" || output.length > 8000) throw Error("Output");
      if (!games.length && run() !== output) throw Error("Nonrepeatable");
      games.push({seed, order, rows: JSON.parse(output)});
    }
  }
  process.stdout.write(JSON.stringify(games));
}
main().catch(e => { console.error(String(e).slice(0, 150)); process.exitCode = 1; });
