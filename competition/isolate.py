"""Run generated code in a disposable WASI instance, with no host data mounts."""

import hashlib
import json
import tempfile
from pathlib import Path

WASM_HASH = "2b7e7e868a882c0ab926ff1c08ac0928c1185764267a56076588e6bdbac7c091"


def run(home, program, payload):
    import wasmtime as w

    raw = (home / "python.wasm").read_bytes()
    if hashlib.sha256(raw).hexdigest() != WASM_HASH:
        raise ValueError("Unexpected runtime")
    config = w.Config()
    config.consume_fuel = True
    engine = w.Engine(config)
    module = w.Module(engine, raw)
    with tempfile.TemporaryDirectory() as folder:
        stdin = Path(folder) / "input"
        stdin.write_text(json.dumps(payload), encoding="ascii")
        wasi = w.WasiConfig()
        wasi.argv = ["python", "-B", "-S", "-c", program]
        wasi.env = [("PYTHONHOME", "/runtime"), ("PYTHONHASHSEED", "1")]
        wasi.preopen_dir(str(home / "lib"), "/runtime/lib", False)
        wasi.stdin_file = str(stdin)
        result = bytearray()

        def capture(b):
            if len(result) + len(b) > 2000000:
                return -1
            result.extend(b)
            return len(b)

        wasi.stdout_custom = capture
        store = w.Store(engine)
        store.set_limits(memory_size=192 * 1024**2)
        store.set_fuel(120_000_000_000)
        store.set_wasi(wasi)
        linker = w.Linker(engine)
        linker.define_wasi()
        instance = linker.instantiate(store, module)
        try:
            instance.exports(store)["_start"](store)
        except w.ExitTrap as e:
            if e.code != 0:
                raise ValueError("Guest exited") from None
        return json.loads(result)


import inspect


def test_policy(home, source, samples, doc, schema, *, runner=run):
    import ast

    from . import review

    for n in ast.walk(ast.parse(source)):
        if isinstance(n, (ast.Import, ast.ImportFrom)):
            modules = [n.module] if isinstance(n, ast.ImportFrom) else [a.name for a in n.names]
            if any(m not in {"math", "itertools", "collections", "heapq"} for m in modules):
                raise ValueError("Unsupported module")
        if isinstance(n, ast.Attribute) and n.attr.startswith("_"):
            raise ValueError("Private attribute")
        if isinstance(n, ast.Name) and (
            n.id.startswith("__")
            or n.id
            in {
                "exec",
                "eval",
                "open",
                "print",
                "input",
                "compile",
                "getattr",
                "setattr",
                "globals",
                "locals",
                "breakpoint",
                "vars",
                "exit",
                "quit",
            }
        ):
            raise ValueError("Unsupported operation")
    guest = (
        """import sys,json,math,copy
data=json.load(sys.stdin)
class Recorder:
    def __init__(self):
        self.actions=[]
    def validate(self,a):
        self.actions.append(a)
def policy():
    ns={}
    exec(data["source"],ns)
    return ns
"""
        + inspect.getsource(review.trial).replace("runpy.run_path(str(source))", "policy()")
        + """
log=Recorder()
times=[trial(None,data["fixture"],log,seat,task) for task in ("serve","chop") for seat in range(4)]
for batch in data["samples"]:
    agent=policy()
    if "init" in agent: agent["init"]({"seat":batch[0]["seat"],"role":0,"seed":2,"contract_id":"kitchen","weights_dir":""})
    for obs in batch:
        snapshot=copy.deepcopy(obs)
        action=agent["act"](obs)
        if obs!=snapshot: raise ValueError("Changed input")
        log.validate(action)
print(json.dumps([times,log.actions],allow_nan=False))
"""
    )
    times, actions = runner(
        home, guest, {"source": source, "fixture": review.fixture(doc), "samples": samples}
    )
    if len(times) != 8 or any(type(x) != int or not 1 <= x <= 100 for x in times):
        raise ValueError(f"Subtask failed: {times} (serve x4, chop x4, None = timeout)")
    if len(actions) != sum(times) + sum(map(len, samples)):
        raise ValueError("Unexpected action count")
    validator = review.Draft202012Validator(json.loads(schema.read_bytes()))
    for a in actions:
        validator.validate(a)
        if len(json.dumps(a, allow_nan=False)) > 2736:
            raise ValueError("Action too large")
    return times
