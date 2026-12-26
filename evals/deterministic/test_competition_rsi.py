"""No model calls, AGX credentials or network required."""

import json
from pathlib import Path

import pytest

from competition import author, review


def test_uses_previous_feedback(tmp_path, monkeypatch):
    doc = tmp_path / "manual"
    doc.write_text("\n" * 452 + "kitchen" + "\n" * 500)
    seen = []

    def backend(rules, memory):
        seen.append(memory)
        return json.dumps({"lesson": "l", "hypothesis": "h", "source": "# example"})

    monkeypatch.setattr(author, "generate", backend)
    first = author.draft(doc, tmp_path)
    with pytest.raises(ValueError):
        author.draft(doc, tmp_path)
    (first / "review.json").write_text('{"cost":100}')
    author.draft(doc, tmp_path)
    assert json.loads(seen[1])["feedback"] == [{"cost": 100}]
    assert json.loads(seen[1])["previous_source"] == "# example"


def test_regression_retains_best(tmp_path, monkeypatch):
    monkeypatch.setattr(review, "fixture", lambda doc: {})
    schema = tmp_path / "schema"
    schema.write_text("{}")
    for n, score in enumerate([20, 24, None, 18]):
        path = tmp_path / f"round-{n:03}"
        path.mkdir()
        (path / "agent.py").write_text("# fixture")
        monkeypatch.setattr(review, "trial", lambda *args, ticks=score: ticks)
        result = review.review(Path(), schema, path)
        assert result["promoted"] == (n in (0, 3))
        version = json.loads((tmp_path / "active.json").read_text())["version"]
        assert version == ("round-003" if n == 3 else "round-000")
        with pytest.raises(ValueError):
            review.review(Path(), schema, path)
