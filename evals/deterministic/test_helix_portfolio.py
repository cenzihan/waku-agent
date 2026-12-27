"""Exercise the architecture with fake receipts, without generating game code."""

import json
import sqlite3
import uuid

import pytest

from competition import auto, journal, portfolio


@pytest.fixture
def db():
    db = sqlite3.connect(":memory:")
    auto.dbinit(db)
    journal.init(db)
    return db


def test_shared_money_only(db):
    db.execute(
        "insert into spend values (?,?,?,NULL)", ("entry:brief:sample", auto.now()[:10], 0.2)
    )
    db.commit()
    for n in range(12):
        assert auto.reserve(db, str(n), [str(n) + c for c in "abc"], auto.now()[:10])
    b = portfolio.balance(db)
    assert b["available_usd"] == 0
    assert not auto.reserve(db, "extra", list("abc"), auto.now()[:10])
    with pytest.raises(ValueError):
        portfolio.ask(db, "", {}, "bad", ["same"] * 3)


def test_city_isolated_and_deduplicated(db, monkeypatch):
    monkeypatch.setattr(journal, "now", lambda: "2026-12-27T09:05:00+08:00")
    s = {"version": "abababab"}
    event = dict(s, active=True, bank=100, cash=200, shops=0, cars=0, stocks=0)
    for _ in range(2):
        journal.city_sample(db, s, event)
    assert len(journal.explain(db, "city", s["version"])) == 1
    assert not journal.explain(db, "tank", s["version"])
    assert not journal.explain(db, "city", "other")
    with pytest.raises(ValueError):
        journal.city_sample(db, {"version": "other"}, event)


def test_private_trace():
    rows = [
        {
            "game_id": "tank",
            "rules_version": journal.RULES["tank"],
            "job_id": "job",
            "participants": [{"seat": 1, "source_hash": "a"}],
        },
        {"seat": 1, "step": 1},
        {"type": "outcome"},
        {"type": "export_complete", "complete": True, "rows": 1},
    ]

    def fetch():
        return journal.extract(iter(map(json.dumps, rows)), "tank", "job", "a")

    assert fetch()["decisions"] == 1
    rows[-1]["complete"] = False
    with pytest.raises(ValueError):
        fetch()
    rows[1]["seat"] = 2
    with pytest.raises(ValueError):
        fetch()


@pytest.mark.parametrize("game", ["fps", "mcai", "racing", "rts", "tank", "poker", "city"])
def test_admission_and_memory(db, monkeypatch, tmp_path, game):
    monkeypatch.setattr(portfolio, "ROOT", tmp_path)
    monkeypatch.setattr(portfolio, "BASE", tmp_path)
    d = tmp_path / game
    dest = d / "trial"
    dest.mkdir(parents=True)
    raw = b"opaque fixture"
    (dest / portfolio.filename(game)).write_bytes(raw)
    agent, sid, cid = [str(uuid.uuid4()) for _ in range(3)]
    target = {
        "agent": agent,
        "competition": cid,
        "version": 1,
        "submission": sid,
        "hash": journal.digest(raw),
        "source": journal.digest(raw),
        "folder": "trial",
        "profile": "p",
    }
    auto.write(d / "pending.json", target)
    db.execute(
        "INSERT INTO experiments VALUES(?,?,?,?,?,?,?)",
        (game, "trial", "1", None, "t", "pending", "{}"),
    )

    def request(path, **kwargs):
        if path.endswith("/submissions"):
            return {"version": {"number": 2}}
        if path.startswith("/bundles/"):
            return {
                "admission": "passed",
                "profile_digest": "p",
                "bundle_sha256": target["hash"],
                "agent_id": agent,
                "number": 2,
                "rules_version": journal.RULES[game],
            }
        return {"agent_id": agent, "submission_id": sid}

    monkeypatch.setattr(portfolio.agx, "request", request)
    if game == "city":
        assert portfolio.publish(db, game, target).startswith("browser handoff")
    assert portfolio.publish(db, game, target, "abababab").startswith("selected")
    assert not (d / "pending.json").exists()
    assert journal.learn(db, game)[0]["outcome"].startswith("selected")
    assert not journal.learn(db, "kitchen")
    portfolio.settle(db, game, target, [{"rating": 2}] * 3)
    assert "causal effect unknown" in journal.learn(db, game)[0]["outcome"]


def test_comparison_is_bound_to_exact_batch_and_game(db):
    for game, batch, job in [("tank", "a", "x"), ("tank", "b", "y"), ("poker", "a", "z")]:
        db.execute(
            "INSERT INTO episodes VALUES(?,?,?,?,?)",
            (
                game,
                "1",
                job,
                "t",
                json.dumps({"rating": job, "trace": {"samples": ["private"], "faults": 0}}),
            ),
        )
        db.execute("INSERT INTO used VALUES(?,?)", (job, batch))
    assert portfolio.comparison(db, "tank", {"folder": "a"}) == [{"rating": "x", "faults": 0}]


def test_many_settled_reviews_and_briefings(db, monkeypatch):
    day = auto.now()[:10]

    def response(route, body):
        assert auto.spend_today(db, day) <= 5
        return {
            "status": "completed",
            "usage": {"input_tokens": 8000, "output_tokens": 4000},
            "output": [{"content": [{"type": "output_text", "text": "{}"}]}],
        }

    monkeypatch.setattr(portfolio.vault, "request", response)
    for i in range(66):
        portfolio.ask(db, "", {}, str(i), [str(i) + c for c in "abc"])
    assert portfolio.balance(db)["available_usd"] == 0.38
    with pytest.raises(RuntimeError):
        portfolio.ask(db, "", {}, "blocked", list("abc"))
    assert not db.execute("select 1 from used where job='a'").fetchone()
    portfolio.ask(db, "", {}, "entry:brief:sample")
    assert portfolio.balance(db)["available_usd"] == 0.31
