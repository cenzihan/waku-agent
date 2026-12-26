"""Evaluate reviewed code on isolated kitchen subtasks, never as an official score."""

import argparse
import copy
import hashlib
import json
import math
import runpy
import zipfile
from pathlib import Path

from jsonschema import Draft202012Validator


def fixture(doc):
    text = doc.read_text(encoding="utf8")
    return json.JSONDecoder().raw_decode(text[text.index('{\n  "game_id": "kitchen"') :])[0]


def trial(source, base, schema, seat, mode):
    o = copy.deepcopy(base)
    o["seat"] = seat
    me = o["me"] = o["chefs"][seat]
    rows = o["level"]["rows"]
    valid = runpy.run_path(str(source))
    if "init" in valid:
        valid["init"](
            {"seed": 11, "weights_dir": "", "contract_id": "kitchen", "seat": seat, "role": "chef"}
        )
    if mode == "serve":
        plate = o["items"][-1]
        plate.update(contents=o["recipes"]["garden_salad"]["components"].copy(), loc={"chef": seat})
        me["held"] = plate["id"]
        o["stacks"]["rack@12,5"] -= 1
    else:
        o["items"].append(
            {
                "kind": "ingredient",
                "id": "i8",
                "name": "tomato",
                "state": "raw",
                "chop": 24,
                "loc": {"tile": [5, 5]},
            }
        )
    for t in range(100):
        o["level"]["tick"] = o["tick"] = t
        o["orders"][0]["remaining_ticks"] = 700 - t
        o["time"] = t / 10
        snapshot = copy.deepcopy(o)
        a = valid["act"](snapshot)
        if snapshot != o:
            raise ValueError("Mutated observation")
        schema.validate(json.loads(json.dumps(a, allow_nan=False)))
        dx, dy = a.get("move", [0, 0])
        scale = 0.36 / max(1, math.hypot(dx, dy))
        for key, d in (("x", dx), ("y", dy)):
            old = me[key]
            me[key] += d * scale
            if any(
                rows[int(me["y"] + j)][int(me["x"] + i)] != "."
                for i in (-0.29, 0.29)
                for j in (-0.29, 0.29)
            ):
                me[key] = old
        if "act" in a:
            x, y = a["target"]
            close = (
                math.hypot(
                    max(0, x - me["x"], me["x"] - x - 1), max(0, y - me["y"], me["y"] - y - 1)
                )
                <= 0.65
            )
            if close and (
                (mode == "serve" and a["act"] == "grab" and [x, y] in [[12, 1], [12, 2]])
                or (mode == "chop" and a["act"] == "use" and [x, y] == [5, 5])
            ):
                return t + 1
    return None


def review(doc, schema_path, target):
    if (target / "review.json").exists():
        raise ValueError("Already evaluated")
    source = target / "agent.py"
    result = {
        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
        "task": "Harbor, four starts, 100 ticks each. Serve a held complete salad or use the board with a nearly chopped tomato. Other interactions do not change this test world.",
    }
    base = fixture(doc)
    schema = Draft202012Validator(json.loads(schema_path.read_bytes()))
    try:
        result["ticks"] = {
            m: [trial(source, base, schema, s, m) for s in range(4)] for m in ("serve", "chop")
        }
        times = [t for group in result["ticks"].values() for t in group]
        result["passed"] = sum(t is not None for t in times)
        result["cost"] = sum(t or 101 for t in times)
    except Exception as exc:
        result.update(error=str(exc)[:300], passed=-1, cost=9999)
    root = target.parent
    active = root / "active.json"
    old = json.loads(active.read_bytes()) if active.exists() else {"passed": 0, "cost": 808}
    result["promoted"] = result["passed"] > 0 and (result["passed"], -result["cost"]) > (
        old["passed"],
        -old["cost"],
    )
    result["version"] = target.name
    if result["promoted"]:
        with zipfile.ZipFile(target / "entry.zip", "w") as z:
            z.writestr("agent.py", source.read_bytes())
        active.write_text(json.dumps(result, indent=2), encoding="utf8")
    (target / "review.json").write_text(json.dumps(result, indent=2), encoding="utf8")
    return result


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    for name in ("doc", "schema", "target"):
        p.add_argument(name, type=Path)
    a = p.parse_args()
    print(review(a.doc, a.schema, a.target))
