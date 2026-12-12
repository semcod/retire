"""Evidence joins: uribus mentions and swap per cgroup, without inventing facts."""

from __future__ import annotations

from retire import evidence


def test_event_index_maps_tokens_to_activity():
    index = evidence.event_index([
        {"actor": "cli:heyasa-use", "action": "sync", "at": "2026-12-11T22:00:00Z",
         "repository": "heyasa/willman", "summary": "sync resources"},
        {"actor": "uribus:urtlog-rest", "action": "record", "at": "2026-12-11T23:00:00Z",
         "repository": None, "summary": "LOG proc://uribus/eval/record"},
    ])
    assert index["heyasa"]["count"] == 1
    assert index["heyasa"]["lastAt"] == "2026-12-11T22:00:00Z"
    assert index["uribus"]["lastAt"] == "2026-12-11T23:00:00Z"


def test_events_for_sums_every_token_of_the_service():
    index = {"twinpilot": {"count": 3, "lastAt": "2026-12-11T21:00:00Z"},
             "campus": {"count": 2, "lastAt": "2026-12-11T22:00:00Z"}}
    found = evidence._events_for({"name": "twinpilot campus", "family": "twinpilot"}, index)
    assert found["events"] == 5
    assert found["lastEventAt"] == "2026-12-11T22:00:00Z"


def test_unknown_tokens_give_zero_events_not_a_guess():
    assert evidence._events_for({"name": "nieznane", "family": "x"}, {}) == {"events": 0, "lastEventAt": ""}


def test_swap_is_read_per_cgroup_name():
    swaps = evidence._swap_by_group({"groups": [
        {"name": "portalhub.service", "swapMiB": 12.5},
        {"name": "vte-spawn-1.scope", "swapMiB": 340.0},
    ]})
    assert swaps["portalhub.service"] == 12.5
    assert swaps["vte-spawn-1.scope"] == 340.0


def test_snapshot_reports_a_missing_portalhub_instead_of_failing():
    original = evidence.PORTALHUB
    evidence.PORTALHUB = "http://127.0.0.1:1"
    try:
        snap = evidence.snapshot()
    finally:
        evidence.PORTALHUB = original
    assert snap["ok"] is False
    assert "portalhub" in snap["error"]
    assert snap["rows"] == []


def test_generic_words_never_match_every_service():
    tokens = evidence._tokens("connect-template backend", "connect", "connect-template-backend-1")
    assert "connect" in tokens and "template" in tokens
    assert "backend" not in tokens and "service" not in tokens
