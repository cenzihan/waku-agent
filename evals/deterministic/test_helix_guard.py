"""Offline regression checks. No game or model execution."""

import sqlite3

import pytest

from competition import arenas, auto, guard, journal, portfolio


@pytest.fixture
def db(tmp_path, monkeypatch):
    for mod in [guard, journal, arenas, auto, portfolio]:
        monkeypatch.setattr(mod, "BASE", tmp_path)
        if hasattr(mod, "ROOT"):
            monkeypatch.setattr(mod, "ROOT", tmp_path)
    db = sqlite3.connect(":memory:")
    auto.dbinit(db)
    journal.init(db)
    guard.init(db)
    return db


def test_gate():
    assert guard.compare([2] * 12, [-4] * 12)["regression"]
    assert not guard.compare([2] * 12, [-4] * 11).get("regression")
    assert not guard.compare([2] * 12, [-20] * 6 + [1] * 6)["regression"]
    assert not guard.compare([2] * 12, [-1, 1] * 6)["regression"]
    assert guard.snapshots([{"cars": 0, "shops": 1}, {"cars": 1, "shops": 1}]) == []


@pytest.mark.parametrize("g", journal.RULES)
def test_restore(db, monkeypatch, g):
    root = guard.home(g)
    root.mkdir(exist_ok=True)
    current = {
        "folder": "cur",
        "hash": journal.digest(b"current"),
        "version": "aabb1111" if g == "city" else 8,
        "agent": "a",
        "profile": "p",
    }
    prev = dict(
        current,
        folder="prev",
        hash=journal.digest(b"previous"),
        version="11223344" if g == "city" else 7,
        submission="old",
    )
    monkeypatch.setattr(
        guard, "archive", lambda _, s: b"current" if s["folder"] == "cur" else b"previous"
    )
    calls = []
    observed = [current]

    def request(route, **kw):
        if route == "/me/competitions":
            item = observed[0]
            version = {
                "number": item["version"],
                "code_hash_short": item["hash"][:12],
                "bundle_sha256": item["hash"],
            }
            return {
                "items": [
                    {
                        "competition": {
                            "game_id": g,
                            "id": guard.agx.CID,
                            "rules_version": journal.RULES[g],
                            "availability": "open",
                        },
                        "current_version": version,
                        "round_match": {"python_version": version},
                    }
                ]
            }
        if route == "/bundles/old":
            return {
                "agent_id": "a",
                "profile_digest": "p",
                "admission": "passed",
                "bundle_sha256": prev["hash"],
                "rules_version": journal.RULES[g],
            }
        calls.append(route)
        if g in journal.JS:
            assert kw["body"]["source"] == "previous"
            return {"version": {"code_hash_short": prev["hash"][:12]}}
        assert kw["body"] == {"submission_id": "old"}
        return {"agent_id": "a", "submission_id": "old"}

    monkeypatch.setattr(guard.agx, "request", request)
    result = guard.rollback(db, g, current, prev, {"regression": True})
    if g == "city":
        assert "handoff" in result
        with pytest.raises(ValueError):
            guard.rollback(db, g, current, city_version="bad")
    else:
        assert "awaiting" in result
        assert "awaiting" in guard.rollback(db, g, current)
        assert len(calls) == 1
    observed[0] = prev
    assert "confirmed" in guard.rollback(db, g, current, city_version=prev["version"])
    active = journal.read(root / ("state.json" if g == "kitchen" else "active.json"))
    assert active["hash"] == prev["hash"] and "watch_parent" not in active
    assert not (root / "rollback.json").exists()
    assert guard.failed(db, g, b"current")
    assert not guard.failed(db, g, b"previous")


def test_calibration_blocks_reversed_signal(db, monkeypatch, tmp_path):
    work = tmp_path / "work"
    work.mkdir()
    auto.write(work / "parent.json", {"watch_parent": {"version": 1}})
    monkeypatch.setattr(guard, "archive", lambda *args: b"old")
    monkeypatch.setattr(arenas, "prepare", lambda *args: {"sources": ["new"]})
    monkeypatch.setattr(arenas, "phase_rows", lambda *args: [[[1, 0, 1, 1], [2, 0, 1, 1]] * 2] * 32)
    assert not guard.calibration(
        db, "poker", work, {"online": {"comparison": {"signal": "up"}, "parent": 1}}
    )
    assert guard.remember(db, "poker")[0]["event"] == "mismatch"


def test_wrong_hash_stops_sync(db):
    state = {"hash": "bad", "version": 3}
    with pytest.raises(ValueError):
        guard.sync(
            "racing",
            state,
            {
                "competition": {
                    "rules_version": journal.RULES["racing"],
                    "availability": "open",
                    "id": guard.agx.CID,
                },
                "round_match": {"python_version": {"bundle_sha256": "other"}},
            },
        )
    assert state["version"] == 3


def test_no_local_server_fallback():
    from competition.remote_lab import remote

    with pytest.raises(ValueError):
        remote("local", "")


def test_ledger_compares_adjacent_versions_without_duplicates(db):
    state = {
        "folder": "new",
        "version": 2,
        "hash": "new",
        "watch_parent": {"version": 1, "hash": "old"},
    }
    rows = [
        {
            "version_number": v,
            "job_id": str(i),
            "t": f"2026-01-01T00:{i:02d}:00Z",
            "rating": (100 + i if v == 1 else 700 - 8 * i),
        }
        for i, v in enumerate([1] * 13 + [2] * 13)
    ]
    for _ in range(2):
        online, prev = guard.evidence(db, "tank", state, {"score_history": rows})
        assert online["events"] == 26 and prev["version"] == 1
        assert online["comparison"]["regression"]
    state["watch_parent"]["version"] = 0
    assert guard.evidence(db, "tank", state, {"score_history": rows})[1] is None


def test_paused_restore_has_no_side_effects(db, tmp_path):
    (tmp_path / "paused").touch()
    assert guard.rollback(db, "city", {}) == "rollback blocked"
    assert not (tmp_path / "city/rollback.json").exists()


def test_missing_trace_stays_out_of_review(db):
    import json

    for i in range(4):
        summary = {"unverified": True} if i == 3 else {"trace": {"samples": [1]}}
        db.execute(
            "insert into episodes values(?,?,?,?,?)",
            ("poker", "2", str(i), f"2026-01-01T00:0{i}:00Z", json.dumps(summary)),
        )
    info = {
        "competition": {"availability": "open", "rules_version": journal.RULES["poker"]},
        "score_history": [],
        "current_version": {"number": 2, "code_hash_short": "abcdef123456"},
    }
    jobs, _ = journal.collect(db, "poker", info, {"version": 2, "hash": "abcdef123456"})
    assert jobs == ["2", "1", "0"]
