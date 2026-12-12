"""Append-only decision log: what was decided, by whom, and how it ended.

Every execute and every undo writes one JSON line, so the audit answers three
questions without asking anybody's memory: what did the human choose (ports,
order, the verdicts at that moment), who did it, and what happened — including a
reversal. The file is never rewritten; ``recent`` only reads the tail.
"""

from __future__ import annotations

import json
import os
import time
import uuid
from pathlib import Path

PATH = Path(os.environ.get("RETIRE_HISTORY", Path.home() / ".cache" / "retire" / "decisions.jsonl"))
MAX_KEEP = int(os.environ.get("RETIRE_HISTORY_MAX", "500"))


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def draft(mode: str, *, actor: str, ports: list[int], **details) -> dict:
    """A decision with its id and timestamp, not yet written.

    The id is needed *before* the write, so the bus can name the decision it
    records and the log can then store the publication outcome next to it.
    """
    return {"id": "dec-%s" % uuid.uuid4().hex[:12], "at": _now(), "mode": mode,
            "actor": actor, "ports": list(ports), **details}


def record_entry(entry: dict) -> dict:
    """Append a prepared decision; returns the stored record."""
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        with PATH.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
        _trim()
    except OSError:
        pass  # the log must never block the decision itself
    return entry


def record(mode: str, *, actor: str, ports: list[int], **details) -> dict:
    """Append one decision; returns the stored record with its id."""
    return record_entry(draft(mode, actor=actor, ports=ports, **details))


def _trim() -> None:
    try:
        lines = PATH.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    if len(lines) <= MAX_KEEP:
        return
    tmp = PATH.with_suffix(".tmp")
    tmp.write_text("\n".join(lines[-MAX_KEEP:]) + "\n", encoding="utf-8")
    tmp.replace(PATH)


def recent(limit: int = 20) -> list[dict]:
    """Newest first, bounded; a damaged line is skipped, never fatal."""
    try:
        lines = PATH.read_text(encoding="utf-8").splitlines()[-limit:]
    except OSError:
        return []
    out: list[dict] = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def last_execute() -> dict | None:
    """The most recent execute, so it can be offered for reversal."""
    for entry in recent(50):
        if entry.get("mode") == "execute":
            return entry
    return None
