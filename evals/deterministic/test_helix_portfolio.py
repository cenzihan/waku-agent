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


def test_history_separates_versions_batches_and_windows(db):
    from competition.evidence import history

    for i in range(35):
        db.execute(
            "INSERT INTO episodes VALUES(?,?,?,?,?)",
            ("tank", "1" if i == 0 else "2", str(i), f"{i:02}", json.dumps({"rating": i})),
        )
        if i == 5:
            assert not history(db, "tank", 2, ["3", "4", "5"])["ready"]
    result = history(db, "tank", 2, ["34", "33", "32"])
    assert result["ready"] and result["other_events"] == 31
    assert result["recent_excluding_batch"]["median_rating"] == 24
    assert result["preceding"]["median_rating"] == 9
    assert not history(db, "tank", 2, ["0", "1", "2"])["ready"]
    assert not history(db, "tank", 2, ["1", "1", "2"])["ready"]


def test_checkpoint_does_not_move_with_interim_reviews(db):
    from competition.evidence import checkpoint

    def retain(day, review):
        db.execute(
            "INSERT INTO experiments VALUES(?,?,?,?,?,?,?)",
            ("tank", str(day), "3", None, f"2026-12-{day}T08:00:00+08:00", "retained",
             json.dumps(review)),
        )

    retain(10, {"falsifier": "first"})
    for i in range(25):
        db.execute(
            "INSERT INTO episodes VALUES(?,?,?,?,?)",
            ("tank", "3", str(i), f"2026-12-10T00:{i:02}:00Z", json.dumps({"rating": i})),
        )
        if i == 3:
            interim = checkpoint(db, "tank", 3)
            assert interim["n"] == 3
            retain(11, {"checkpoint": interim, "falsifier": "second"})
    final = checkpoint(db, "tank", 3)
    assert final["criterion"] == "first" and final["n"] == 20
    assert final["mean_rating"] == 10.5 and final["mean_zero_based_rank"] is None


def test_old_unused_scores_are_controls_only(db):
    info = {
        "competition": {"rules_version": journal.RULES["kitchen"], "availability": "open"},
        "score_history": [
            {"version_number": 1, "job_id": str(i), "rating": i, "t": f"2026-12-10T00:0{i}:00Z"}
            for i in range(8)
        ],
    }
    db.execute("INSERT INTO used VALUES('5', 'old')")
    jobs, _ = journal.collect(db, "kitchen", info, {"version": 1})
    assert jobs == ["7", "6"]
    assert db.execute("SELECT count(*) FROM episodes").fetchone()[0] == 8


def test_league_prefers_ranks_and_excludes_faults():
    from competition.league import best, summarize, validate

    rows = [
        dict(rank=i, kills=1, stars=0, lives=1, score=5, calls=30, faults=int(i == 1))
        for i in range(1, 5)
    ]
    validate(rows)
    stats = summarize([dict(order=[3, 2, 1, 0], rows=rows)])
    assert best(stats) == "B"
    assert stats["C"]["first"] == 1
    rows[1]["score"] = 9
    with pytest.raises(ValueError):
        validate(rows)


def test_league_disagreement_keeps_incumbent(monkeypatch, tmp_path):
    from competition import league

    seeds = list(range(32))
    auto.write(tmp_path / "seeds.json", seeds)

    def fake(folder, lineup, maps):
        order = [1, 0, 2, 3] if maps[0] < 16 else [2, 0, 1, 3]
        rows = [dict(rank=i, score=1, calls=10, faults=0) for i in range(1, 5)]
        return [dict(order=order, rows=rows)] * 8

    monkeypatch.setattr(league, "remote_games", fake)
    result = league.tournament(tmp_path)
    assert result["screen_best"] == "A"
    assert result["holdout_best"] == "B"
    assert result["winner"] is None


def test_arena_scores_and_rejections():
    from competition.arenas import rank

    def row(a, b, c):
        return [[score, 0, 2, 2] for score in (1, a, b, c)]

    assert rank([row(2, 0, 1)])["best"] == "A"
    assert rank([row(1, 0, 1)])["best"] is None
    assert rank([row(2, 2, 0)])["best"] is None
    assert rank([row(5, 0, 0), row(0, 0, 0)])["best"] is None
    broken = row(3, 2, 1)
    broken[1][1] = 1
    assert rank([broken])["best"] == "B"
    broken[2][2] = 0
    with pytest.raises(ValueError):
        rank([broken])
    with pytest.raises(ValueError):
        rank([row(float("nan"), 1, 1)])


def test_arena_trials_have_disjoint_maps_and_no_local_fallback(tmp_path, monkeypatch):
    from competition import arenas

    seen = set()

    def fake(g, inputs, seeds):
        assert not seen.intersection(seeds)
        best = 1 if not seen else 2
        seen.update(seeds)
        return [[[int(i == best), 0, 3, 3] for i in range(4)] for _ in range(64)]

    monkeypatch.setattr(arenas, "prepare", lambda g, folder: {"sim": "stub"})
    monkeypatch.setattr(arenas, "run_block", fake)
    result = arenas.measure("poker", tmp_path)
    assert len(seen) == 32 and result["winner"] is None
    assert arenas.measure("poker", tmp_path)["winner"] is None

    def offline(*args):
        raise RuntimeError("offline")

    monkeypatch.setattr(arenas, "run_block", offline)
    monkeypatch.setattr(arenas, "prepare", lambda g, folder: {"sim": "changed"})
    with pytest.raises(RuntimeError, match="offline"):
        arenas.measure("poker", tmp_path)


def test_league_research_spends_shared_budget(db):
    assert auto.reserve(db, "league:city:one", [], research=True)
    assert portfolio.balance(db)["spent_or_reserved_usd"] == auto.REVIEW_USD
    with pytest.raises(ValueError):
        auto.reserve(db, "league:city:two", ["x"], research=True)


def test_arena_city_needs_matching_browser_version(tmp_path, monkeypatch):
    from competition import arenas

    parent = {"version": "deadbeef"}
    monkeypatch.setattr(arenas, "BASE", tmp_path)
    monkeypatch.setattr(arenas, "state", lambda g: parent)
    monkeypatch.setattr(arenas, "home", lambda g: tmp_path)
    with pytest.raises(ValueError, match="Verify active"):
        arenas.verify("city", parent)
    arenas.verify("city", parent, "deadbeef")
    (tmp_path / "pending.json").touch()
    with pytest.raises(ValueError, match="selection changed"):
        arenas.verify("city", parent, "deadbeef")


def test_all_seven_are_routed_and_require_distinct_feedback(db):
    from competition import arenas

    assert set(arenas.GAMES) == {"poker", "racing", "rts", "mcai", "kitchen", "city", "fps"}
    for game in arenas.GAMES:
        with pytest.raises(ValueError, match="Fresh feedback"):
            arenas.compete(db, game, ["a", "b", "a"], {"eligible": True})


def test_faulting_incumbent_invalidates_simulator():
    from competition.arenas import rank, reusable

    rows = [[[v, 0, 3, 3] for v in (0, 2, 4, 6)]]
    good = rank(rows)
    assert reusable({"screen": good, "holdout": good})
    rows[0][0][1] = 1
    broken = rank(rows)
    assert broken["best"] is None
    assert not reusable({"screen": broken, "holdout": good})
