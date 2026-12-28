"use strict";
const {getQuickJS,shouldInterruptAfterDeadline} = require("quickjs-emscripten");
const job=JSON.parse(require("fs").readFileSync(0,"utf8"));
async function run() {
  const q=await getQuickJS(), rows=[];
  for (const seed of job.seeds) for (let seat=0;seat<4;seat++) {
    const group=[];
    for (const policy of job.sources) {
      const code="const agent=(()=>{\n"+policy+"\n;return act;})();\n"+
        "const sim=(()=>{\n"+job.sim+"\n;return simulate;})();\n"+
        "let n=0;const r=sim("+seed+","+seat+",x=>{n++;return agent(x);});"+
        "JSON.stringify([r.score,r.faults,n,r.calls]);";
      const play=()=>q.evalCode(code,{memoryLimitBytes:96*1024*1024,
        shouldInterrupt:shouldInterruptAfterDeadline(Date.now()+5000)});
      const result=play();
      if(!rows.length && play()!==result)throw Error("Nonrepeatable");
      group.push(JSON.parse(result));
    }
    rows.push(group);
  }
  process.stdout.write(JSON.stringify(rows));
}
run().catch(e=>{console.error(String(e).slice(0,140));process.exitCode=1;});
