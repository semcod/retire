"""Who could be closed? A deterministic score, with oqllm as an advisory overlay.

The rule engine is the baseline and always runs: it is explainable, testable and
works with the LLM gateway down. oqllm then gets the same evidence and may
override the verdict — but its answer is recorded as ``decidedBy: "oqllm:<model>"``
so nobody mistakes a model opinion for a measurement. Nothing here closes a
service; the human does that in the table.
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request

OQLLM = os.environ.get("RETIRE_OQLLM", "http://127.0.0.1:11437")
MODEL = os.environ.get("RETIRE_MODEL", "glm-5.2")
TIMEOUT = float(os.environ.get("RETIRE_LLM_TIMEOUT", "45"))
FALLBACK_MODELS = tuple(part.strip() for part in os.environ.get(
    "RETIRE_MODELS", "glm-5.2,qwen2.5:1.5b,qwen3:8b").split(",") if part.strip())
PROBE_TIMEOUT = float(os.environ.get("RETIRE_PROBE_TIMEOUT", "8"))
BACKOFF_SECONDS = float(os.environ.get("RETIRE_LLM_BACKOFF", "300"))
GOOD_SECONDS = float(os.environ.get("RETIRE_LLM_GOOD", "600"))
_PROBE: dict = {"at": 0.0, "ok": False, "model": None, "error": None, "tried": [], "gateway": None}

RETIRE_AT = 60
WATCH_AT = 35


def _score(row: dict) -> tuple[int, list[str]]:
    """0..100 with the reasons that moved it — no hidden weights."""
    score = 0
    why: list[str] = []

    def add(points: int, reason: str) -> None:
        nonlocal score
        score += points
        why.append("%+d %s" % (points, reason))

    if row.get("stopped"):
        add(25, "kontener zatrzymany — port nie nasłuchuje")
    if row.get("web") and row.get("http") is None and row.get("httpError"):
        add(15, "brak odpowiedzi HTTP (%s)" % row["httpError"])
    if row.get("http") and 400 <= int(row["http"]) < 500:
        add(15, "HTTP %s — trasa nie istnieje" % row["http"])
    if not row.get("events"):
        add(25, "brak zdarzeń w uribus")
    if (row.get("cpu") or 0) < 0.5:
        add(10, "CPU %.1f%% — praktycznie bezczynna" % (row.get("cpu") or 0))
    if (row.get("rssMiB") or 0) < 60:
        add(5, "RAM %.0f MiB" % (row.get("rssMiB") or 0))
    if (row.get("swapMiB") or 0) >= 100:
        add(10, "trzyma %.0f MiB swapu" % row["swapMiB"])
    if row.get("category") in {"raw", "service"}:
        add(10, "kategoria %s — zwykle efemeryczna" % row.get("categoryLabel"))
    if row.get("nameLooksDisposable"):
        add(10, "nazwa wskazuje na test/pilotaż")
    if not row.get("repository"):
        add(5, "brak repozytorium w zdarzeniach")
    if not row.get("actions"):
        add(5, "brak jednostki i kontenera — nie ma czym zarządzać")

    if row.get("events"):
        add(-25, "używana: %d zdarzeń w uribus" % row["events"])
    if row.get("http") and 200 <= int(row["http"]) < 400:
        add(-15, "odpowiada HTTP %s" % row["http"])
    if (row.get("cpu") or 0) >= 5:
        add(-15, "CPU %.1f%% — pracuje" % row["cpu"])
    if row.get("unit") and row.get("scope") == "user" and row.get("http") == 200:
        add(-10, "jednostka user z poprawną odpowiedzią")
    return max(0, min(100, score)), why


def verdict_for(score: int) -> str:
    if score >= RETIRE_AT:
        return "retire"
    if score >= WATCH_AT:
        return "watch"
    return "keep"


def heuristic(rows: list[dict]) -> list[dict]:
    """Every row with a score, a verdict and the reasons behind it."""
    out = []
    for row in rows:
        score, why = _score(row)
        out.append({**row, "score": score, "verdict": verdict_for(score),
                    "confidence": round(min(0.95, 0.5 + score / 200), 2),
                    "reasons": why, "decidedBy": "heuristic"})
    out.sort(key=lambda item: item["score"], reverse=True)
    return out


def _get(url: str, timeout: float) -> dict:
    with urllib.request.urlopen(url, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def gateway_health(*, base_url: str | None = None, timeout: float = 3.0) -> dict:
    """Is the gateway itself alive? (it answers /health even when models fail)."""
    base = (base_url or OQLLM).rstrip("/")
    try:
        payload = _get(base + "/health", timeout)
    except (urllib.error.URLError, OSError, ValueError) as error:
        return {"ok": False, "gateway": "unreachable", "error": str(error)[:200]}
    return {"ok": bool(payload.get("ok")), "gateway": str(payload.get("status") or "unknown"),
            "version": payload.get("version"), "error": None if payload.get("ok") else "unhealthy"}


def _probe_model(model: str, *, base_url: str | None = None, timeout: float | None = None) -> str | None:
    """Ask for one word; returns the error, or None when the model answers."""
    base = (base_url or OQLLM).rstrip("/")
    body = json.dumps({"model": model, "temperature": 0, "max_tokens": 8,
                       "messages": [{"role": "user", "content": "powiedz OK"}]}).encode()
    request = urllib.request.Request(base + "/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout or PROBE_TIMEOUT) as response:
            json.loads(response.read().decode("utf-8"))
        return None
    except (urllib.error.URLError, OSError, ValueError) as error:
        return str(error)[:200]


def choose_model(*, now: float | None = None, health=gateway_health,
                 probe=_probe_model) -> dict:
    """Pick a model that answers, and do not hammer a broken gateway.

    A success is remembered for ``GOOD_SECONDS``, a failure for
    ``BACKOFF_SECONDS``; inside that window no request leaves the process.
    """
    import time

    moment = now if now is not None else time.time()
    keep = GOOD_SECONDS if _PROBE["ok"] else BACKOFF_SECONDS
    if _PROBE["at"] and moment - _PROBE["at"] < keep:
        return {**_PROBE, "cached": True, "nextProbeAt": _PROBE["at"] + keep}

    state = health()
    tried: list[dict] = []
    chosen: str | None = None
    error: str | None = None
    if state.get("ok"):
        for model in (MODEL, *[item for item in FALLBACK_MODELS if item != MODEL]):
            problem = probe(model)
            tried.append({"model": model, "ok": problem is None, "error": problem})
            if problem is None:
                chosen = model
                break
            error = problem
    else:
        error = state.get("error") or "gateway unavailable"
    _PROBE.update({"at": moment, "ok": chosen is not None, "model": chosen,
                   "error": error, "tried": tried, "gateway": state.get("gateway")})
    return {**_PROBE, "cached": False, "nextProbeAt": moment + (GOOD_SECONDS if chosen else BACKOFF_SECONDS)}


def _prompt(rows: list[dict], limit: int = 40) -> list[dict]:
    """The smallest evidence that still supports a decision."""
    return [{
        "port": row["port"], "name": row["name"], "category": row["categoryLabel"],
        "http": row["http"], "httpError": row["httpError"], "stopped": row["stopped"],
        "cpu": row["cpu"], "ramMiB": row["rssMiB"], "swapMiB": row["swapMiB"],
        "gpuMiB": row["gpuMiB"], "uribusEvents": row["events"],
        "lastEventAt": row["lastEventAt"], "unit": row["unit"], "container": row["container"],
        "heuristic": row["verdict"], "score": row["score"],
    } for row in rows[:limit]]


def ask_oqllm(rows: list[dict], *, model: str | None = None, base_url: str | None = None,
              timeout: float | None = None) -> dict:
    """Ask the gateway for verdicts. Returns ``{"ok": bool, "verdicts": {...}}``."""
    model = model or MODEL
    base = (base_url or OQLLM).rstrip("/")
    system = ("Jestes doradca operacyjnym. Oceniasz lokalne uslugi na podstawie danych "
              "obserwacyjnych. Odpowiadasz WYLACZNIE JSON-em: "
              '{"verdicts":[{"port":<int>,"verdict":"keep|watch|retire","confidence":<0..1>,'
              '"reason":"<krotko po polsku>"}]}. Nie proponuj komend, nie wymyslaj danych.')
    body = json.dumps({
        "model": model,
        "temperature": 0,
        "max_tokens": 1200,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": "Uslugi:\n" + json.dumps(_prompt(rows), ensure_ascii=False)},
        ],
    }).encode("utf-8")
    request = urllib.request.Request(base + "/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=timeout or TIMEOUT) as response:
            payload = json.loads(response.read().decode("utf-8"))
        content = payload["choices"][0]["message"]["content"]
    except (urllib.error.URLError, OSError, ValueError, KeyError, IndexError) as error:
        return {"ok": False, "model": model, "error": str(error)[:300], "verdicts": {}}
    start, end = content.find("{"), content.rfind("}")
    if start < 0 or end <= start:
        return {"ok": False, "model": model, "error": "model nie zwrocil JSON-a", "verdicts": {}}
    try:
        parsed = json.loads(content[start:end + 1])
    except ValueError as error:
        return {"ok": False, "model": model, "error": "niepoprawny JSON: %s" % error, "verdicts": {}}
    verdicts: dict[int, dict] = {}
    for item in parsed.get("verdicts") or []:
        try:
            port = int(item["port"])
        except (KeyError, TypeError, ValueError):
            continue
        verdict = str(item.get("verdict") or "").lower()
        if verdict not in {"keep", "watch", "retire"}:
            continue
        try:
            confidence = max(0.0, min(1.0, float(item.get("confidence", 0.5))))
        except (TypeError, ValueError):
            confidence = 0.5
        verdicts[port] = {"verdict": verdict, "confidence": round(confidence, 2),
                          "reason": str(item.get("reason") or "")[:300]}
    return {"ok": bool(verdicts), "model": model, "verdicts": verdicts,
            "error": None if verdicts else "brak ocen w odpowiedzi"}


def advise(rows: list[dict], *, use_llm: bool = True, model: str | None = None,
           ask=ask_oqllm, health=gateway_health, probe=_probe_model) -> dict:
    """Heuristic baseline + optional oqllm overlay, merged honestly."""
    scored = heuristic(rows)
    llm = {"ok": False, "model": None, "error": "wylaczone (use_llm=False)", "verdicts": {}}
    gate = None
    if use_llm and scored:
        gate = choose_model(health=health, probe=probe)
        if gate.get("model"):
            llm = ask(scored, model=model or gate["model"])
        else:
            llm = {"ok": False, "model": model or MODEL, "verdicts": {},
                   "error": gate.get("error") or "brak działającego modelu"}
        for row in scored:
            overlay = (llm.get("verdicts") or {}).get(row["port"])
            if not overlay:
                continue
            row["heuristicVerdict"] = row["verdict"]
            row["heuristicScore"] = row["score"]
            row["verdict"] = overlay["verdict"]
            row["confidence"] = overlay["confidence"]
            row["llmReason"] = overlay["reason"]
            row["decidedBy"] = "oqllm:%s" % (llm.get("model") or "?")
        scored.sort(key=lambda item: (item["verdict"] != "retire", -item["score"]))
    candidates = [row for row in scored if row["verdict"] in {"retire", "watch"}]
    return {
        "schema": "wellmanifest.retire/advice/v1",
        "generatedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "llm": {"ok": bool(llm.get("ok")), "model": llm.get("model"), "error": llm.get("error"),
                "gateway": (gate or {}).get("gateway"), "tried": (gate or {}).get("tried") or [],
                "cached": (gate or {}).get("cached"), "nextProbeAt": (gate or {}).get("nextProbeAt")},
        "counts": {name: sum(1 for row in scored if row["verdict"] == name)
                   for name in ("retire", "watch", "keep")},
        "candidates": candidates,
        "all": scored,
    }
