"""Decisions reach the bus without ever blocking or reversing the decision."""

from __future__ import annotations

import json

from retire import publish


def _entry(**over):
    entry = {"id": "dec-abc123", "at": "2026-12-12T09:00:00Z", "mode": "execute",
             "ports": [8094, 8119], "ok": True, "of": None}
    entry.update(over)
    return entry


def test_dsl_for_execute_names_the_decision_and_the_advice():
    dsl = publish.dsl_for(_entry())
    assert dsl.startswith("LOG URT(at=2026-12-12T09:00:00Z) ")
    assert "URI(proc://retire/decision/execute)" in dsl
    assert "URN_IN(urn:retire:advice:dec-abc123)" in dsl
    assert "URN_OUT(urn:retire:decision:dec-abc123)" in dsl
    assert dsl.endswith("STATUS(succeeded)")


def test_dsl_for_undo_points_at_the_reversed_decision_and_reports_failure():
    dsl = publish.dsl_for(_entry(mode="undo", of="dec-orig", ok=False))
    assert "URI(proc://retire/decision/undo)" in dsl
    assert "URN_IN(urn:retire:decision:dec-orig)" in dsl
    assert dsl.endswith("STATUS(failed)")


def test_publish_posts_the_dsl_and_returns_the_event_id(monkeypatch):
    seen = {}

    class _Response:
        def read(self):
            return json.dumps({"inserted": True, "event_id": "evt-1", "dsl": "echo"}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

    def fake(request, timeout=0):
        seen["url"] = request.full_url
        seen["body"] = json.loads(request.data.decode())
        return _Response()

    monkeypatch.setattr(publish.urllib.request, "urlopen", fake)
    result = publish.publish(_entry(), base_url="http://127.0.0.1:18799/")
    assert result["ok"] is True and result["event_id"] == "evt-1"
    assert seen["url"].endswith("/v1/events/dsl")
    assert seen["body"]["dsl"].startswith("LOG URT(")


def test_a_rejected_dsl_is_reported_with_the_bus_reason(monkeypatch):
    import io
    import urllib.error

    def reject(request, timeout=0):
        body = json.dumps({"error": "missing required DSL clause: URN_IN(...)"}).encode()
        raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, io.BytesIO(body))

    monkeypatch.setattr(publish.urllib.request, "urlopen", reject)
    result = publish.publish(_entry())
    assert result["ok"] is False
    assert "URN_IN" in result["error"]


def test_a_dead_bus_never_raises(monkeypatch):
    import urllib.error

    def dead(request, timeout=0):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(publish.urllib.request, "urlopen", dead)
    result = publish.publish(_entry())
    assert result["ok"] is False and "refused" in result["error"]
    assert result["dsl"].startswith("LOG URT(")


def test_publish_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(publish, "ENABLED", False)
    result = publish.publish(_entry())
    assert result["ok"] is False and result["skipped"] is True
