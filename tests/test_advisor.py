"""The rule engine is the baseline; oqllm may override but is always labelled."""

from __future__ import annotations

from retire import advisor


def _row(**over):
    row = {
        "port": 8004, "name": "nlp2dsl worker", "family": "nlp2dsl", "category": "gui",
        "categoryLabel": "Aplikacje GUI", "status": "running", "http": 404, "httpError": None,
        "web": True, "stopped": False, "unit": None, "scope": None, "container": "nlp2dsl-worker-1",
        "process": "python3", "actions": ["open", "docker-restart", "docker-stop"],
        "cpu": 0.1, "rssMiB": 10.0, "readMBs": 0.0, "writeMBs": 0.0, "gpuMiB": None,
        "swapMiB": 0.0, "cgroup": None, "repository": None, "url": "http://127.0.0.1:8004/",
        "thumbKey": None, "thumbUrl": None, "thumbState": None, "ageSeconds": None,
        "events": 0, "lastEventAt": "", "nameLooksDisposable": False,
    }
    row.update(over)
    return row


def test_an_unused_404_service_is_a_retire_candidate():
    scored = advisor.heuristic([_row()])[0]
    assert scored["verdict"] == "retire"
    assert scored["score"] >= advisor.RETIRE_AT
    assert any("uribus" in reason for reason in scored["reasons"])
    assert scored["decidedBy"] == "heuristic"


def test_a_busy_answering_service_is_kept():
    row = _row(http=200, cpu=42.0, rssMiB=800, events=120, unit="portalhub.service", scope="user")
    scored = advisor.heuristic([row])[0]
    assert scored["verdict"] == "keep"
    assert scored["score"] < advisor.WATCH_AT


def test_stopped_container_ranks_high():
    row = _row(port=8088, name="artifact-viewer", http=None, stopped=True,
               actions=["docker-start"], container="artifact-viewer")
    scored = advisor.heuristic([row])[0]
    assert scored["verdict"] == "retire"
    assert "kontener zatrzymany" in scored["reasons"][0]


def test_llm_overlay_is_recorded_with_its_model():
    def fake_ask(rows, *, model=None):
        return {"ok": True, "model": model or "glm-5.2",
                "verdicts": {8004: {"verdict": "keep", "confidence": 0.9, "reason": "używana"}}}

    advice = advisor.advise([_row()], ask=fake_ask,
                            health=lambda: {"ok": True, "gateway": "healthy", "error": None},
                            probe=lambda *a, **k: None)
    candidate = advice["all"][0]
    assert candidate["verdict"] == "keep"
    assert candidate["decidedBy"] == "oqllm:glm-5.2"
    assert candidate["heuristicVerdict"] == "retire"
    assert advice["llm"]["ok"] is True


def test_a_broken_gateway_never_blocks_the_answer():
    def failing(rows, *, model=None):
        return {"ok": False, "model": model, "error": "HTTP Error 502: Bad Gateway", "verdicts": {}}

    advice = advisor.advise([_row()], ask=failing,
                            health=lambda: {"ok": True, "gateway": "healthy", "error": None},
                            probe=lambda *a, **k: None)
    assert advice["llm"]["ok"] is False
    assert "502" in advice["llm"]["error"]
    assert advice["all"][0]["verdict"] == "retire"  # heuristic still decides
    assert advice["all"][0]["decidedBy"] == "heuristic"


def test_advice_lists_only_candidates_and_counts_everything():
    rows = [_row(port=1, http=404, cpu=0.1), _row(port=2, http=200, cpu=30.0, events=50)]
    advice = advisor.advise(rows, use_llm=False)
    assert set(advice["counts"]) == {"retire", "watch", "keep"}
    assert sum(advice["counts"].values()) == 2
    assert all(row["verdict"] in {"retire", "watch"} for row in advice["candidates"])


def test_choose_model_falls_back_to_a_working_model(monkeypatch):
    monkeypatch.setattr(advisor, "_PROBE", {"at": 0.0, "ok": False, "model": None,
                                            "error": None, "tried": [], "gateway": None})
    calls = []

    def fake_health():
        return {"ok": True, "gateway": "healthy", "error": None}

    def fake_probe(model, **kwargs):
        calls.append(model)
        return "HTTP Error 502: Bad Gateway" if model == advisor.MODEL else None

    picked = advisor.choose_model(now=1000.0, health=fake_health, probe=fake_probe)
    expected = next(item for item in advisor.FALLBACK_MODELS if item != advisor.MODEL)
    assert picked["model"] == expected
    assert calls[0] == advisor.MODEL
    assert picked["tried"][0]["ok"] is False and picked["tried"][1]["ok"] is True


def test_a_broken_gateway_is_not_hammered(monkeypatch):
    monkeypatch.setattr(advisor, "_PROBE", {"at": 0.0, "ok": False, "model": None,
                                            "error": None, "tried": [], "gateway": None})
    probes = []

    def dead_health():
        return {"ok": False, "gateway": "unreachable", "error": "connection refused"}

    def fake_probe(model, **kwargs):
        probes.append(model)
        return "should not be called"

    first = advisor.choose_model(now=1000.0, health=dead_health, probe=fake_probe)
    assert first["model"] is None
    assert first["gateway"] == "unreachable"
    assert probes == []  # a dead gateway is not asked for completions
    second = advisor.choose_model(now=1100.0, health=dead_health, probe=fake_probe)
    assert second["cached"] is True
    assert second["nextProbeAt"] == 1000.0 + advisor.BACKOFF_SECONDS


def test_a_working_model_is_remembered(monkeypatch):
    monkeypatch.setattr(advisor, "_PROBE", {"at": 0.0, "ok": False, "model": None,
                                            "error": None, "tried": [], "gateway": None})
    probes = []

    def ok_health():
        return {"ok": True, "gateway": "healthy", "error": None}

    def ok_probe(model, **kwargs):
        probes.append(model)
        return None

    first = advisor.choose_model(now=2000.0, health=ok_health, probe=ok_probe)
    assert first["model"] == advisor.MODEL
    second = advisor.choose_model(now=2100.0, health=ok_health, probe=ok_probe)
    assert second["cached"] is True
    assert len(probes) == 1  # no second request while the answer is fresh


def test_advice_reports_why_no_llm_was_used(monkeypatch):
    monkeypatch.setattr(advisor, "_PROBE", {"at": 0.0, "ok": False, "model": None,
                                            "error": None, "tried": [], "gateway": None})

    def dead_health():
        return {"ok": False, "gateway": "unreachable", "error": "connection refused"}

    advice = advisor.advise([_row()], use_llm=True, health=dead_health,
                            probe=lambda *a, **k: "x", ask=advisor.ask_oqllm)
    assert advice["llm"]["ok"] is False
    assert advice["llm"]["gateway"] == "unreachable"
    assert "connection refused" in advice["llm"]["error"]
    assert advice["all"][0]["decidedBy"] == "heuristic"
