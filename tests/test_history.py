"""Decision log: append-only, bounded, and never able to block a decision."""

from __future__ import annotations

import json

from retire import history


def test_record_appends_and_recent_reads_newest_first(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "PATH", tmp_path / "decisions.jsonl")
    first = history.record("execute", actor="127.0.0.1", ports=[8088, 8004],
                           decided=[{"port": 8088, "verdict": "retire", "score": 90}],
                           results=[{"port": 8088, "ok": True}], ok=True)
    second = history.record("undo", actor="127.0.0.1", ports=[8088], of=first["id"],
                            results=[{"port": 8088, "ok": True}], ok=True)
    assert first["id"].startswith("dec-") and second["of"] == first["id"]
    recent = history.recent(10)
    assert [entry["id"] for entry in recent] == [second["id"], first["id"]]
    assert recent[0]["mode"] == "undo"
    # one JSON object per line, readable by any tail
    lines = (tmp_path / "decisions.jsonl").read_text().splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["ports"] == [8088, 8004]


def test_last_execute_skips_undos(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "PATH", tmp_path / "decisions.jsonl")
    execution = history.record("execute", actor="human", ports=[1], ok=True)
    history.record("undo", actor="human", ports=[1], of=execution["id"], ok=True)
    assert history.last_execute()["id"] == execution["id"]


def test_damaged_line_is_skipped_not_fatal(monkeypatch, tmp_path):
    path = tmp_path / "decisions.jsonl"
    path.write_text("not json\n" + json.dumps({"id": "dec-ok", "mode": "execute"}) + "\n")
    monkeypatch.setattr(history, "PATH", path)
    assert [entry["id"] for entry in history.recent(5)] == ["dec-ok"]


def test_log_is_trimmed_but_keeps_the_tail(monkeypatch, tmp_path):
    path = tmp_path / "decisions.jsonl"
    monkeypatch.setattr(history, "PATH", path)
    monkeypatch.setattr(history, "MAX_KEEP", 5)
    for index in range(9):
        history.record("execute", actor="human", ports=[index])
    assert len(path.read_text().splitlines()) == 5
    assert history.recent(1)[0]["ports"] == [8]


def test_an_unwritable_log_never_blocks_the_decision(monkeypatch, tmp_path):
    monkeypatch.setattr(history, "PATH", tmp_path / "nope" / "decisions.jsonl")
    monkeypatch.setattr(history.Path, "open", lambda *a, **k: (_ for _ in ()).throw(OSError("read-only")), raising=False)
    entry = history.record("execute", actor="human", ports=[1])  # must not raise
    assert entry["ports"] == [1]
