"""Tests of orchestration only. No simulated game behavior is supplied by the host."""

import sqlite3

import pytest

from competition import auto, lab_runner, portfolio


def test_lab_cost_shares_budget_and_does_not_consume_matches():
    db = sqlite3.connect(":memory:")
    auto.dbinit(db)
    assert auto.reserve(db, "tank-rl:one", [], "test", research=True)
    assert auto.spend_today(db, "test") == auto.REVIEW_USD
    assert not db.execute("SELECT * FROM used").fetchall()
    db.execute("INSERT INTO spend VALUES('previous','test',4.3,NULL)")
    db.commit()
    assert not auto.reserve(db, "tank-rl:two", [], "test", research=True)
    with pytest.raises(ValueError):
        auto.reserve(db, "tank-rl:bad", ["j"], "test", research=True)


def test_lab_aggregation():
    a = lab_runner.check({"rank": 2, "kills": 1, "stars": 1, "lives": 2, "reward": -1, "score": 9})
    b = {**a, "rank": 1}
    data = lab_runner.summarize([{"initial": a, "trained": b}, {"initial": b, "trained": b}])
    assert data["rank_better_equal_worse"] == [1, 1, 0]
    assert data["initial"]["first_rate"] == 0.5
    assert data["trained"]["first_rate"] == 1
    for patch in ({"score": 8}, {"rank": 0}, {"reward": float("nan")}):
        with pytest.raises(ValueError):
            lab_runner.check({**a, **patch})


def test_offline_memory_not_shared(tmp_path, monkeypatch):
    monkeypatch.setattr(portfolio, "ROOT", tmp_path)
    assert portfolio.lab_memory("tank") is None
    (tmp_path / "tank-lab").mkdir()
    auto.write(tmp_path / "tank-lab/latest.json", {"memory": "pilot"})
    assert portfolio.lab_memory("tank")["lesson"] == "pilot"
    assert portfolio.lab_memory("poker") is None


def test_no_local_training_fallback(tmp_path, monkeypatch):
    from competition import remote_lab

    monkeypatch.setattr(remote_lab, "BASE", tmp_path)
    with pytest.raises(RuntimeError):
        remote_lab.execute("", 1, 1, [1])
    auto.write(tmp_path / "training-server.json", {"host": "localhost"})
    with pytest.raises(ValueError):
        remote_lab.execute("", 1, 1, [1])
    auto.write(tmp_path / "training-server.json", {"host": "GPU1"})

    def offline(*args, **kwargs):
        raise TimeoutError("offline")

    monkeypatch.setattr(remote_lab, "remote", offline)
    with pytest.raises(TimeoutError):
        remote_lab.execute("", 1, 1, [1])


def test_directions():
    from competition.tank_lab import audit

    a = {"rank": 3, "score": 4, "first_rate": 0.1}
    b = {"rank": 2, "score": 3, "first_rate": 0.1}
    results = audit({"per_run": [{"initial": a, "trained": b}]})
    assert results["rank"]["improved"] == 1
    assert results["score"]["worse"] == 1
    assert results["first_rate"]["same"] == 1
