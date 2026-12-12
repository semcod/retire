"""Evidence for a retirement decision.

Portal Hub already observes everything a decision needs: which ports listen, who
owns them (systemd unit / container), how much CPU, RAM, disk I/O and GPU they
use, how much swap their cgroup holds, whether they answer HTTP, what they look
like, and what the UriBus recorded about them. This module only *collects and
joins* that evidence — it never decides and never acts.
"""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

PORTALHUB = os.environ.get("RETIRE_PORTALHUB", "http://127.0.0.1:18880")
TIMEOUT = float(os.environ.get("RETIRE_PORTALHUB_TIMEOUT", "10"))
EVENT_LIMIT = int(os.environ.get("RETIRE_EVENT_LIMIT", "200"))

#: name fragments that usually mark a throwaway or already finished service
#: words that appear in almost every name or log line and would match everything
GENERIC = {"service", "server", "core", "rest", "http", "https", "json", "true", "false",
           "none", "null", "2026", "sync", "record", "runtime", "store", "gateway", "worker",
           "backend", "frontend", "python", "python3", "docker", "scope", "slice", "system",
           "user", "local", "localhost", "process", "event", "events", "log", "logs", "eval"}

THROWAWAY = ("test", "tmp", "temp", "demo", "pilot", "probe", "example", "old",
             "deprecated", "unused", "stub", "sandbox", "playground")


def _get(path: str, *, timeout: float | None = None) -> dict:
    url = PORTALHUB.rstrip("/") + path
    with urllib.request.urlopen(url, timeout=timeout or TIMEOUT) as response:
        return json.loads(response.read().decode("utf-8"))


def _safe(path: str) -> dict:
    try:
        return _get(path)
    except (urllib.error.URLError, OSError, ValueError) as error:
        return {"error": str(error), "available": False}


def _tokens(*values: str) -> set[str]:
    words: set[str] = set()
    for value in values:
        for part in re.split(r"[^a-z0-9]+", str(value or "").lower()):
            part = part.strip()
            if len(part) >= 4 and part not in GENERIC and not part.isdigit():
                words.add(part)
    return words


def event_index(events: list[dict]) -> dict[str, dict]:
    """Who was mentioned in the bus window, and when for the last time."""
    index: dict[str, dict] = {}
    for event in events or []:
        at = str(event.get("at") or "")
        for token in _tokens(event.get("actor", ""), event.get("action", ""),
                            event.get("repository", ""), event.get("runId", ""),
                            event.get("summary", "")):
            slot = index.setdefault(token, {"count": 0, "lastAt": ""})
            slot["count"] += 1
            if at > slot["lastAt"]:
                slot["lastAt"] = at
    return index


def _events_for(row: dict, index: dict[str, dict]) -> dict:
    """Sum the bus mentions of every token that belongs to this service."""
    tokens = _tokens(row.get("name", ""), row.get("family", ""), row.get("container", ""),
                     row.get("unit", ""), row.get("process", ""))
    count, last = 0, ""
    for token in tokens:
        slot = index.get(token)
        if not slot:
            continue
        count += slot["count"]
        last = max(last, slot["lastAt"])
    return {"events": count, "lastEventAt": last}


def _swap_by_group(resources: dict) -> dict[str, float]:
    groups = {group.get("name"): group for group in (resources.get("groups") or [])}
    return {name: float(group.get("swapMiB") or 0) for name, group in groups.items() if name}


def snapshot() -> dict:
    """Everything the advisor needs, one row per service."""
    services = _safe("/api/services")
    resources = _safe("/api/resources")
    bus = _safe("/api/uribus?limit=%d" % EVENT_LIMIT)
    thumbs = _safe("/api/thumbs?capture=0")

    if services.get("error"):
        return {"ok": False, "error": "portalhub /api/services: %s" % services["error"],
                "rows": [], "sources": {"services": False}}
    index = event_index((bus.get("events") or []) if bus.get("available", True) else [])
    swaps = _swap_by_group(resources)
    thumb_state = {item.get("url"): item for item in (thumbs.get("items") or [])}

    rows: list[dict] = []
    for service in services.get("rows") or []:
        usage = service.get("usage") or {}
        probe = service.get("probe") or {}
        cgroup_name = (service.get("cgroup") or "").rstrip("/").rsplit("/", 1)[-1]
        thumb = service.get("thumb") or {}
        rows.append({
            "port": service.get("port"),
            "name": service.get("name"),
            "family": service.get("family"),
            "category": service.get("category"),
            "categoryLabel": service.get("categoryLabel"),
            "status": service.get("status"),
            "http": probe.get("status"),
            "httpError": probe.get("error"),
            "web": bool(service.get("web")),
            "stopped": bool(service.get("stopped")),
            "unit": service.get("unit"),
            "scope": service.get("scope"),
            "container": service.get("container"),
            "process": service.get("process"),
            "actions": service.get("actions") or [],
            "cpu": usage.get("cpu"),
            "rssMiB": usage.get("rssMiB"),
            "readMBs": usage.get("readMBs"),
            "writeMBs": usage.get("writeMBs"),
            "gpuMiB": usage.get("gpuMiB"),
            "swapMiB": swaps.get(cgroup_name, 0.0),
            "cgroup": service.get("cgroup"),
            "repository": None,
            "url": service.get("url"),
            "thumbKey": thumb.get("key"),
            # the page needs the PNG endpoint, not the URL that was screenshotted
            "thumbUrl": (PORTALHUB.rstrip("/") + "/thumb/" + thumb["key"] + ".png")
            if thumb.get("key") else None,
            "thumbCaptureUrl": thumb.get("url"),
            "thumbState": (thumb_state.get(thumb.get("url")) or {}).get("state"),
            "ageSeconds": (thumb_state.get(thumb.get("url")) or {}).get("ageSeconds"),
            **(_events_for(service, index)),
        })
    for row in rows:
        row["nameLooksDisposable"] = any(token in str(row["name"]).lower() for token in THROWAWAY)
    return {
        "ok": True,
        "portalhub": PORTALHUB,
        "sources": {"services": True, "resources": not resources.get("error"),
                    "uribus": bool(bus.get("available", False)), "thumbs": not thumbs.get("error")},
        "uribusEvents": len(bus.get("events") or []),
        "rows": rows,
    }
