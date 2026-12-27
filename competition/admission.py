"""Finish a single explicitly staged initial AGX submission per game."""

import json
from datetime import datetime
from uuid import UUID

from . import agx
from .auto import BASE, now, unwrap, write


def finish(job):
    path = BASE / job
    expected = json.loads(path.read_bytes())
    if datetime.fromisoformat(now()) >= datetime.fromisoformat(expected["expires"]):
        return "expired"
    sid = str(UUID(expected["id"]))
    actual = unwrap(agx.request("/bundles/" + sid))
    for key in ("id", "agent_id", "game_id", "bundle_sha256", "rules_version", "profile_digest"):
        if expected[key] != actual[key]:
            raise ValueError("Receipt changed")
    state = actual["admission"]
    write(BASE / ("admit-" + actual["game_id"] + ".json"), actual)
    if state != "passed":
        if state == "failed":
            path.rename(path.with_suffix(".failed"))
        return state
    cid = str(UUID(expected["competition"]))
    info = next(
        x for x in agx.request("/me/competitions")["items"] if x["competition"]["id"] == cid
    )
    c = info["competition"]
    if (
        c["game_id"] != actual["game_id"]
        or c["rules_version"] != actual["rules_version"]
        or c["availability"] != "open"
    ):
        return "changed"
    version = (info.get("round_match") or {}).get("python_version") or {}
    if version.get("bundle_sha256") not in (None, actual["bundle_sha256"]):
        return "different selection"
    if (BASE / "paused").exists():
        return "paused"
    receipt = agx.request("/competitions/" + cid + "/versions", body={"submission_id": sid})
    if receipt["submission_id"] != sid or receipt["agent_id"] != actual["agent_id"]:
        raise ValueError("Unexpected selection")
    write(path.with_suffix(".selected"), receipt)
    path.unlink()
    return "selected"


def main():
    for job in BASE.glob("first-*.json"):
        if (BASE / "paused").exists():
            return
        try:
            state = finish(job.name)
        except Exception as exc:
            state = type(exc).__name__
        write(job.with_suffix(".status"), {"time": now(), "state": state})


if __name__ == "__main__":
    main()
