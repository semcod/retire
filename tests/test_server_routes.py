"""The page is only as good as its routes: a renamed route must fail here, not in the browser."""

from __future__ import annotations
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from retire import history, server


@pytest.fixture()
def http(tmp_path, monkeypatch):
    monkeypatch.setattr(history, "PATH", tmp_path / "decisions.jsonl")
    monkeypatch.setattr(server, "candidates", lambda *, use_llm=False: {
        "ok": True, "counts": {"retire": 1, "watch": 0, "keep": 0},
        "candidates": [{"port": 8094, "name": "x", "verdict": "retire", "score": 90,
                        "actions": ["open", "docker-stop"], "reasons": ["+25 stopped"],
                        "decidedBy": "heuristic", "confidence": 0.9, "events": 0}],
        "all": [], "llm": {"ok": False, "error": "off"}, "executeEnabled": False})
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % httpd.server_address[1]
    httpd.shutdown()


def _get(url: str) -> tuple[int, dict | str]:
    try:
        with urllib.request.urlopen(url, timeout=5) as response:
            body = response.read().decode()
            return response.status, body
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def test_candidates_route_answers_the_page(http):
    status, body = _get(http + "/api/candidates?llm=0")
    assert status == 200, body
    payload = json.loads(body)
    assert payload["ok"] is True and payload["counts"]["retire"] == 1


def test_history_route_is_json_and_empty_before_any_decision(http):
    status, body = _get(http + "/api/history?limit=5")
    assert status == 200
    assert json.loads(body)["decisions"] == []


def test_page_and_liveness_are_served(http):
    assert _get(http + "/healthz")[0] == 200
    status, body = _get(http + "/")
    assert status == 200 and "Retire" in body and "/api/candidates" in body


def test_execute_is_refused_without_the_switch(http, monkeypatch):
    monkeypatch.setattr(server, "EXECUTE", False)
    request = urllib.request.Request(http + "/api/execute",
                                     data=json.dumps({"ports": [8094], "confirm": True}).encode(),
                                     headers={"Content-Type": "application/json"})
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request, timeout=5)
    assert error.value.code == 400
    assert "RETIRE_EXECUTE" in error.value.read().decode()
