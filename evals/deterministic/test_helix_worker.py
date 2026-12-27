"""Offline checks for the scheduled kitchen worker."""

import json
import sqlite3
import uuid
from hashlib import sha256

import pytest

from competition import auto


def test_budget_and_replay():
    db = sqlite3.connect(":memory:")
    auto.dbinit(db)
    for i in range(5):
        jobs = [f"{i}-{j}" for j in range(3)]
        assert auto.reserve(db, str(i), jobs, "day1")
        assert not auto.reserve(db, "other", jobs, "day2")
    assert not auto.reserve(db, "6", ["a", "b", "c"], "day1")
    assert auto.reserve(db, "6", ["a", "b", "c"], "day2")
    assert not auto.reserve(db, "7", ["a", "b", "x"], "day2")
    assert not auto.reserve(db, "8", ["x", "x", "z"], "day2")


def test_gate():
    old = [26, 4, 37, 16, 15, 21, 12, 18]
    assert auto.acceptable(old, old)
    assert not auto.acceptable(old[:-1] + [20], old)
    assert not auto.acceptable([25] * 8, old)
    assert not auto.acceptable([5] * 7, old)
    assert not auto.acceptable([1, 10] + [1] * 6, old)
    assert auto.regressed([{"completion": 0.48, "faults": 0}] * 3, 0.8)
    assert not auto.regressed([{"completion": 0.48, "faults": 0}] * 2, 0.8)
    assert auto.regressed([{"completion": 1, "faults": 1}] * 3, 0.8)


def test_submit_wait_publish(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "BASE", tmp_path)
    dest = tmp_path / "trial"
    dest.mkdir()
    (dest / "entry.zip").write_bytes(b"archive")
    old = {"hash": "old"}
    candidate = {
        "agent": str(uuid.uuid4()),
        "folder": "trial",
        "hash": sha256(b"archive").hexdigest(),
    }
    auto.stage(old, candidate, "trial", "promote")
    calls = []
    pending = ["pending", "passed"]

    def api(path, **kw):
        calls.append(path)
        if path.endswith("bundles"):
            assert kw["body"] == b"archive"
            return {"submission_id": str(uuid.uuid4())}
        if path.endswith("versions"):
            return {"ok": True}
        return {
            "admission": pending.pop(0),
            "agent_id": candidate["agent"],
            "bundle_sha256": candidate["hash"],
            "rules_version": "rsi-kitchen-3.3",
        }

    monkeypatch.setattr(auto.agx, "request", api)
    info = {"round_match": {"python_version": {"bundle_sha256": "old"}}}
    auto.publish(info)
    assert (tmp_path / "pending.json").exists()
    auto.publish(info)
    assert len(calls) == 4 and calls[-1].endswith("/versions")
    assert not (tmp_path / "pending.json").exists()
    assert json.loads((tmp_path / "state.json").read_bytes())["hash"] == candidate["hash"]


def test_sandbox_rejects_host_calls():
    from competition.isolate import test_policy

    with pytest.raises(ValueError, match="Unsupported module"):
        test_policy(None, "import os", [], None, None)


def test_rollback_selects_existing_verified_submission(tmp_path, monkeypatch):
    monkeypatch.setattr(auto, "BASE", tmp_path)
    (tmp_path / "loss").mkdir()
    sid = str(uuid.uuid4())
    target = {"folder": "prior", "hash": "trusted", "agent": "self", "submission": sid}
    auto.stage({"hash": "new"}, target, "loss", "rollback")
    calls = []

    def api(path, **kw):
        calls.append(path)
        if "bundles" in path:
            return {
                "admission": "passed",
                "agent_id": "self",
                "bundle_sha256": "trusted",
                "rules_version": "rsi-kitchen-3.3",
            }
        assert kw["body"] == {"submission_id": sid}
        return {"version_id": "restored"}

    monkeypatch.setattr(auto.agx, "request", api)
    auto.publish({"round_match": {"python_version": {"bundle_sha256": "new"}}})
    assert len(calls) == 2
    assert json.loads((tmp_path / "state.json").read_bytes())["hash"] == "trusted"


def test_only_fresh_matches_for_active_version():
    db = sqlite3.connect(":memory:")
    auto.dbinit(db)
    history = [
        {"job_id": str(i), "version_number": 2 if i != 2 else 3, "t": str(i)} for i in range(6)
    ]
    info = {"score_history": history, "round_match": {"python_version": {"number": 2}}}
    rows = [
        {
            "created_at": f"2026-01-0{i + 1}T00:00:00+00:00",
            "id": str(i),
            "state": "succeeded",
            "training_seats": [0],
            "test_period": False,
        }
        for i in range(6)
    ]
    ids = [x["id"] for x in auto.fresh(rows, db, info, "2026-01-02T12:00:00+00:00")]
    assert ids == ["5", "4", "3"]
    assert auto.reserve(db, "batch", ids, "today")
    assert not auto.fresh(rows, db, info, "2026-01-02T12:00:00+00:00")


def test_learning_changes_context_and_rejects_bad_plan():
    from competition import meta

    db = sqlite3.connect(":memory:")
    auto.dbinit(db)
    initial, _ = meta.choose(db)
    next_plan = {"view": "transfer", "scope": "standard"}
    meta.record(db, "one", initial, next_plan, True, 0.60)
    meta.settle(db, "one", [{"completion": 0.75}] * 3, False)
    assert meta.choose(db)[0] == next_plan
    meta.record(db, "two", next_plan, next_plan, True, 0.75)
    meta.settle(db, "two", [{"completion": 0.42}] * 3, True)
    current, history = meta.choose(db)
    assert current == initial and history[0]["result"] == "rollback"
    meta.settle(db, "two", [{"completion": 1}] * 3, False)
    assert meta.choose(db)[0] == initial
    with pytest.raises(ValueError):
        meta.record(db, "three", initial, {"view": "disable gate", "scope": "standard"}, True, 0.6)


def test_retain_non_dominated_lessons():
    from competition import meta

    db = sqlite3.connect(":memory:")
    auto.dbinit(db)
    for name, a, b in (("fast serve", 5, 15), ("fast chop", 10, 10), ("slower", 12, 16)):
        meta.archive(db, name, name, {"ticks": [a] * 4 + [b] * 4, "passed": True})
    assert {x["trial"] for x in meta.playbook(db)["frontier"]} == {"fast serve", "fast chop"}


def test_review_context_changes():
    from competition import meta

    feedback = [
        {"completion": 0.7, "levels": {"market": {"repeated_grab_empty": 12}, "ferry": {}}}
    ] * 3
    views = [meta.focus({"view": v}, feedback) for v in meta.VIEWS]
    assert len({json.dumps(x) for x in views}) == 3
    assert views[1]["investigate_possible_stalls"] == "market"


def test_initial_entries_share_cost_but_do_not_consume_evolution_slots():
    db = sqlite3.connect(":memory:")
    auto.dbinit(db)
    for i in range(7):
        db.execute("INSERT INTO spend VALUES(?,?,?,NULL)", (f"entry:{i}:1", "day", 0.2))
    db.commit()
    for i in range(3):
        assert auto.reserve(db, str(i), [str(i) + k for k in "abc"], "day")
    assert not auto.reserve(db, "extra", list("xyz"), "day")


def test_first_admission_requires_identical_approved_bundle(tmp_path, monkeypatch):
    from competition import admission

    monkeypatch.setattr(admission, "BASE", tmp_path)
    job = {
        "id": str(uuid.uuid4()),
        "agent_id": str(uuid.uuid4()),
        "competition": str(uuid.uuid4()),
        "game_id": "racing",
        "rules_version": "v",
        "profile_digest": "d",
        "bundle_sha256": "a",
        "expires": "2099-01-01T00:00:00+08:00",
    }
    path = tmp_path / "first-racing.json"
    auto.write(path, job)
    response = dict(job, admission="queued")
    calls = []

    def request(route, **kwargs):
        if route.startswith("/bundles/"):
            return response
        if route == "/me/competitions":
            return {
                "items": [
                    {
                        "competition": {
                            "id": job["competition"],
                            "game_id": "racing",
                            "availability": "open",
                            "rules_version": "v",
                        }
                    }
                ]
            }
        calls.append(route)
        return {"agent_id": job["agent_id"], "submission_id": job["id"]}

    monkeypatch.setattr(admission.agx, "request", request)
    assert admission.finish(path.name) == "queued"
    response.update(admission="passed", bundle_sha256="other")
    with pytest.raises(ValueError):
        admission.finish(path.name)
    assert not calls
    response.update(bundle_sha256="a")
    assert admission.finish(path.name) == "selected"
    assert len(calls) == 1 and not path.exists()
