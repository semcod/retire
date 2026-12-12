"""Publish one decision to the UriBus, best effort.

The bus is the shared memory of the host, so a closing decision belongs there too:
``proc://retire/decision/execute`` (or ``/undo``) with ``URN_OUT(urn:retire:decision:<id>)``.
That URN is the join key between the bus and the local decision log — the log
keeps the ports, the order and the verdicts; the bus only records that it happened.

Contract (verified against ``urtlog serve-rest``): ``POST /v1/events/dsl`` with
``{"dsl": "LOG URT(at=…) URI(…) URN_IN(…) URN_OUT(…) STATUS(…)"}``; every clause is
required. A dead bus never blocks or reverses the decision — the outcome is simply
recorded as ``bus: {ok: false, error: …}``.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request

URIBUS = os.environ.get("RETIRE_URIBUS", "http://127.0.0.1:18799")
TIMEOUT = float(os.environ.get("RETIRE_PUBLISH_TIMEOUT", "5"))
ENABLED = os.environ.get("RETIRE_PUBLISH", "1") != "0"


def dsl_for(entry: dict) -> str:
    """The one line the bus stores. ``entry`` is a record from :mod:`retire.history`."""
    mode = "undo" if entry.get("mode") == "undo" else "execute"
    decision_id = str(entry.get("id") or "unknown")
    at = str(entry.get("at") or "").strip()
    status = "succeeded" if entry.get("ok") else "failed"
    if mode == "undo":
        urn_in = "urn:retire:decision:%s" % (entry.get("of") or decision_id)
    else:
        urn_in = "urn:retire:advice:%s" % (entry.get("adviceId") or decision_id)
    return "LOG URT(at=%s) URI(proc://retire/decision/%s) URN_IN(%s) URN_OUT(urn:retire:decision:%s) STATUS(%s)" % (
        at, mode, urn_in, decision_id, status)


def publish(entry: dict, *, base_url: str | None = None, timeout: float | None = None) -> dict:
    """Post the decision. Always returns a dict; never raises into the caller."""
    if not ENABLED:
        return {"ok": False, "skipped": True, "error": "wyłączone (RETIRE_PUBLISH=0)"}
    dsl = dsl_for(entry)
    body = json.dumps({"dsl": dsl}).encode("utf-8")
    request = urllib.request.Request((base_url or URIBUS).rstrip("/") + "/v1/events/dsl",
                                     data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout or TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        try:
            detail = json.loads(error.read().decode("utf-8")).get("error")
        except (OSError, ValueError):
            detail = None
        return {"ok": False, "error": detail or ("HTTP %s" % error.code), "dsl": dsl}
    except (urllib.error.URLError, OSError, ValueError) as error:
        return {"ok": False, "error": str(error)[:200], "dsl": dsl}
    return {"ok": bool(payload.get("inserted")), "event_id": payload.get("event_id"),
            "dsl": payload.get("dsl") or dsl, "error": None if payload.get("inserted") else "nie zapisano"}
