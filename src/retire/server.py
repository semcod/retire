"""The human decision table: evidence in, an ordered list out.

The page never closes anything by itself. It shows what the advisor believes,
with every number and a thumbnail behind it, and lets a person tick the services
and set the order. Execution is a separate, explicit click and needs
``RETIRE_EXECUTE=1`` in the service environment.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import __version__, advisor, evidence, history, publish

PAGE = """<!doctype html><html lang="pl"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Retire — co można zamknąć</title>
<style>
:root{--bg:#0b0f14;--panel:#121923;--line:#1f2a37;--tx:#e6edf3;--dim:#8b98a5;--ok:#3fb950;--warn:#d29922;--bad:#f85149;--acc:#58a6ff}
body{margin:0;background:var(--bg);color:var(--tx);font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
header{padding:14px 18px;border-bottom:1px solid var(--line);display:flex;gap:12px;align-items:center;flex-wrap:wrap}
h1{font-size:16px;margin:0}
.badge{border:1px solid var(--line);border-radius:999px;padding:1px 9px;font-size:11px;color:var(--dim)}
.badge.ok{color:var(--ok);border-color:var(--ok)}.badge.warn{color:var(--warn);border-color:var(--warn)}.badge.bad{color:var(--bad);border-color:var(--bad)}
main{padding:14px 18px 60px}
table{width:100%;border-collapse:collapse;background:var(--panel);border:1px solid var(--line);border-radius:10px;overflow:hidden}
td,th{padding:7px 9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top;font-size:12px}
th{color:var(--dim);font-weight:500;position:sticky;top:0;background:#0f1620}
tr:hover td{background:#0f1620}
img.thumb{width:96px;height:60px;object-fit:cover;object-position:top left;border:1px solid var(--line);border-radius:5px;background:#0f1620}
.meta{color:var(--dim);font-size:11px}
.v{border-radius:6px;padding:1px 7px;font-size:11px;border:1px solid}
.v.retire{color:var(--bad);border-color:var(--bad)}.v.watch{color:var(--warn);border-color:var(--warn)}.v.keep{color:var(--ok);border-color:var(--ok)}
ul.why{margin:3px 0 0 14px;padding:0;color:var(--dim);font-size:11px}
button{background:#161b22;color:var(--tx);border:1px solid var(--line);border-radius:7px;padding:6px 12px;cursor:pointer}
button.primary{border-color:var(--bad);color:var(--bad)}
button:disabled{opacity:.45;cursor:not-allowed}
input[type=number]{width:52px;background:#0f1620;color:var(--tx);border:1px solid var(--line);border-radius:6px;padding:3px 6px}
input[type=checkbox]{width:15px;height:15px;accent-color:var(--acc)}
.bar{display:flex;gap:10px;align-items:center;flex-wrap:wrap;margin-bottom:10px}
#log{margin-top:14px;background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px;font-family:ui-monospace,monospace;font-size:11px;white-space:pre-wrap;display:none}
</style></head><body>
<header><h1>Retire — które usługi zamknąć</h1><span class="badge" id="counts">…</span><span class="badge" id="llm">…</span>
<span class="badge" id="exec">…</span><span class="meta" id="stamp"></span></header>
<main>
<div class="bar"><button onclick="load()">Odśwież analizę</button>
<button id="run" class="primary" onclick="runSelected()" disabled>Zamknij zaznaczone w kolejności</button>
<span class="meta">zaznacz usługi i wpisz kolejność (1 = pierwsza). Ostatnią decyzję podejmuje człowiek.</span></div>
<table><thead><tr><th></th><th>#</th><th>Podgląd</th><th>Usługa</th><th>Dowody</th><th>Ocena</th><th>Dlaczego</th></tr></thead><tbody id="rows"></tbody></table>
<div id="log"></div>
<h2 style="font-size:14px;margin:22px 0 8px">Historia decyzji</h2>
<div class="bar"><button id="undo" onclick="undoLast()" disabled>Cofnij ostatnie zamknięcie</button><span class="meta">każda decyzja (zamknięcie i cofnięcie) trafia do ~/.cache/retire/decisions.jsonl</span></div>
<table><thead><tr><th>Czas</th><th>Tryb</th><th>Kto</th><th>Porty</th><th>Werdykty przy decyzji</th><th>Wynik</th><th>Magistrala</th></tr></thead><tbody id="hist"></tbody></table>
</main>
<script>
const esc=s=>String(s??'').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
let DATA=null;
function row(r){
  const usage=[r.cpu!=null?`CPU ${r.cpu}%`:'',r.rssMiB!=null?`RAM ${Math.round(r.rssMiB)} MiB`:'',
    r.readMBs!=null?`IO ${r.readMBs}/${r.writeMBs} MB/s`:'',r.gpuMiB!=null?`GPU ${Math.round(r.gpuMiB)} MiB`:''].filter(Boolean).join(' · ');
  const http=r.stopped?'zatrzymany':(r.http?('HTTP '+r.http):(r.httpError||'brak HTTP'));
  const hasThumb=r.thumbKey&&(r.thumbState==='fresh'||r.thumbState==='stale');
  const thumb=hasThumb?`<img class="thumb" src="${esc(r.thumbUrl)}" alt="" loading="lazy" onerror="this.parentNode.innerHTML='<span class=meta>brak</span>'">`:'<span class="meta">brak</span>';
  const why=(r.reasons||[]).slice(0,5).map(x=>`<li>${esc(x)}</li>`).join('');
  const llm=r.llmReason?`<div class="meta">oqllm: ${esc(r.llmReason)}</div>`:'';
  const canClose=(r.actions||[]).some(a=>a==='stop'||a==='docker-stop');
  return `<tr data-port="${r.port}">
    <td><input type="checkbox" class="pick" ${canClose?'':'disabled'} title="${canClose?'zaznacz do zamknięcia':'brak akcji stop — nie da się zamknąć z poziomu portalu'}"></td>
    <td><input type="number" class="ord" min="1" value=""></td>
    <td>${thumb}</td>
    <td><b>${esc(r.name)}</b><div class="meta">:${r.port} · ${esc(r.categoryLabel||'')}${r.container?' · '+esc(r.container):''}${r.unit?' · '+esc(r.unit):''}</div></td>
    <td>${esc(http)}<div class="meta">${esc(usage||'brak pomiaru')}</div><div class="meta">uribus: ${r.events} zdarzeń${r.lastEventAt?' · '+esc(String(r.lastEventAt).slice(0,19)):''}${r.swapMiB?' · swap '+Math.round(r.swapMiB)+' MiB':''}</div></td>
    <td><span class="v ${esc(r.verdict)}">${esc(r.verdict)}</span><div class="meta">${r.score}/100 · ${r.confidence} · ${esc(r.decidedBy)}</div></td>
    <td><ul class="why">${why}</ul>${llm}</td></tr>`}
async function loadHistory(){try{const r=await fetch('/api/history?limit=20',{cache:'no-store'});const j=await r.json();
  const all=j.decisions||[];
  const rows=all.map(d=>{const ports=(d.ports||[]).join(', ');
    const verdicts=(d.decided||[]).map(x=>`#${x.port} ${x.verdict}(${x.score})`).join(' · ');
    const res=(d.results||[]).map(x=>`${x.ok?'✓':'✗'}#${x.port}${x.error?' '+String(x.error).slice(0,30):''}`).join(' · ');
    const undoOf=d.mode==='undo'&&d.of?` <span class="meta">cofa ${d.of}</span>`:'';
    return `<tr><td>${esc(d.at)}</td><td><span class="v ${d.mode==='undo'?'watch':'retire'}">${esc(d.mode)}</span>${undoOf}</td><td>${esc(d.actor)}</td><td>${esc(ports)}</td><td class="meta">${esc(verdicts)}</td><td>${esc(res)}</td><td>${d.bus?(d.bus.ok?`<span class="v keep">${esc(d.bus.event_id||'ok')}</span>`:`<span class="v watch" title="${esc(d.bus.error||'')}">${d.bus.skipped?'pominięto':'błąd'}</span>`):'<span class="meta">—</span>'}</td></tr>`});
  document.getElementById('hist').innerHTML=rows.join('')||'<tr><td colspan="7" class="meta">brak decyzji — nic jeszcze nie zamknięto</td></tr>';
  const last=all.find(d=>d.mode==='execute'&&!all.find(u=>u.mode==='undo'&&u.of===d.id));
  const btn=document.getElementById('undo');
  btn.disabled=!last||!DATA||!DATA.executeEnabled;
  btn.dataset.decision=last?last.id:'';
  btn.textContent=last?`Cofnij ostatnie zamknięcie (${(last.ports||[]).length})`:'Cofnij ostatnie zamknięcie';
}catch(e){}}
async function undoLast(){const btn=document.getElementById('undo');
  if(!confirm('Uruchomić ponownie usługi z ostatniego zamknięcia?'))return;
  const r=await fetch('/api/undo',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({decision:btn.dataset.decision,confirm:true})});
  const j=await r.json();const log=document.getElementById('log');log.style.display='block';
  log.textContent=(j.results||[]).map(x=>`${x.ok?'OK ':'ERR'} #${x.port} ${x.action||''} ${x.error||''}`).join('\\n')||(j.error||'brak');
  await load();await loadHistory()}
async function load(withLlm){const url='/api/candidates'+(withLlm?'':'?llm=0');
  const r=await fetch(url,{cache:'no-store'});DATA=await r.json();
  document.getElementById('counts').textContent=DATA.ok?`retire ${DATA.counts.retire} · watch ${DATA.counts.watch} · keep ${DATA.counts.keep}`:'błąd: '+(DATA.error||'');
  document.getElementById('llm').textContent=DATA.llm&&DATA.llm.ok?('oqllm: '+(DATA.llm.model||'ok')):('oqllm: nieużyty'+(DATA.llm&&DATA.llm.error?' ('+DATA.llm.error.slice(0,60)+')':''));
  const exec=document.getElementById('exec');exec.textContent=DATA.executeEnabled?'wykonywanie: WŁĄCZONE':'wykonywanie: wyłączone (RETIRE_EXECUTE=1)';
  exec.className='badge '+(DATA.executeEnabled?'bad':'warn');
  document.getElementById('rows').innerHTML=(DATA.candidates||[]).map(row).join('')||'<tr><td colspan="7" class="meta">brak kandydatów</td></tr>';
  document.getElementById('stamp').textContent='analiza '+DATA.generatedAt;
  document.querySelectorAll('.pick').forEach(c=>c.addEventListener('change',syncRun))}
function syncRun(){const any=[...document.querySelectorAll('.pick')].some(c=>c.checked);document.getElementById('run').disabled=!any||!DATA.executeEnabled}
async function runSelected(){const picks=[...document.querySelectorAll('tr[data-port]')].filter(tr=>tr.querySelector('.pick').checked);
  const items=picks.map(tr=>({port:Number(tr.dataset.port),order:Number(tr.querySelector('.ord').value)||0}));
  items.sort((a,b)=>a.order-b.order);
  if(!confirm('Zamknąć '+items.length+' usług w kolejności: '+items.map(i=>i.port).join(' → ')+'?'))return;
  const r=await fetch('/api/execute',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({ports:items.map(i=>i.port),confirm:true})});
  const j=await r.json();const log=document.getElementById('log');log.style.display='block';
  log.textContent=(j.results||[]).map(x=>`${x.ok?'OK ':'ERR'} #${x.port} ${x.name||''} ${x.action||''} ${x.error||''}`).join('\\n')||(j.error||'brak');
  await load()}
load(false).then(()=>load(true));loadHistory();setInterval(loadHistory,30000);
setInterval(()=>{load(false).then(()=>load(true))},60000);
</script></body></html>"""

PORT = int(os.environ.get("RETIRE_PORT", "18881"))
BIND = os.environ.get("RETIRE_BIND", "127.0.0.1")
EXECUTE = os.environ.get("RETIRE_EXECUTE", "0") == "1"


_CACHE: dict = {"at": 0.0, "heuristic": None, "merged": None}
CACHE_SECONDS = float(os.environ.get("RETIRE_CACHE_SECONDS", "60"))


def candidates(*, use_llm: bool | None = None) -> dict:
    """Heuristic answer is instant and cached; the oqllm overlay is cached too.

    The gateway can take tens of seconds (or fail), so the page asks for the
    heuristic first and upgrades itself when the second opinion arrives.
    """
    import time

    want_llm = os.environ.get("RETIRE_USE_LLM", "1") == "1" if use_llm is None else use_llm
    slot = "merged" if want_llm else "heuristic"
    cached = _CACHE.get(slot)
    if cached and time.time() - float(_CACHE["at"]) < CACHE_SECONDS:
        return cached
    snapshot = evidence.snapshot()
    if not snapshot.get("ok"):
        return {"schema": "wellmanifest.retire/advice/v1", "ok": False,
                "error": snapshot.get("error"), "candidates": [], "all": [],
                "counts": {}, "llm": {"ok": False}}
    want_llm = os.environ.get("RETIRE_USE_LLM", "1") == "1" if use_llm is None else use_llm
    advice = advisor.advise(snapshot["rows"], use_llm=want_llm)
    advice["ok"] = True
    advice["sources"] = snapshot.get("sources")
    advice["uribusEvents"] = snapshot.get("uribusEvents")
    advice["executeEnabled"] = EXECUTE
    advice["llmRequested"] = want_llm
    _CACHE[slot] = advice
    _CACHE["at"] = time.time()
    return advice


def _stop_action(row: dict) -> str | None:
    for action in ("stop", "docker-stop"):
        if action in (row.get("actions") or []):
            return action
    return None


def _portalhub_action(port: int, action: str) -> dict:
    body = json.dumps({"port": port, "action": action, "confirm": True}).encode("utf-8")
    request = urllib.request.Request(evidence.PORTALHUB.rstrip("/") + "/api/services/action",
                                     data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.URLError as error:
        try:
            return json.loads(error.read().decode("utf-8"))
        except (OSError, ValueError):
            return {"ok": False, "error": str(error)[:200]}
    except (OSError, ValueError) as error:
        return {"ok": False, "error": str(error)[:200]}


def execute(ports: list[int], *, confirm: bool, actor: str = "human") -> dict:
    """Close the chosen services in the chosen order through Portal Hub."""
    if not confirm:
        return {"ok": False, "error": "confirm=true jest wymagane"}
    if not EXECUTE:
        return {"ok": False, "error": "wykonywanie wylaczone (RETIRE_EXECUTE=1)"}
    advice = candidates(use_llm=False)
    by_port = {row["port"]: row for row in advice.get("all") or []}
    decided = [{"port": port, "order": index + 1,
                "verdict": (by_port.get(port) or {}).get("verdict"),
                "score": (by_port.get(port) or {}).get("score"),
                "name": (by_port.get(port) or {}).get("name")}
               for index, port in enumerate(ports)]
    results = []
    for port in ports:
        row = by_port.get(port)
        if row is None:
            results.append({"port": port, "ok": False, "error": "nie znam portu"})
            continue
        action = _stop_action(row)
        if action is None:
            results.append({"port": port, "ok": False, "skipped": True,
                            "error": "brak akcji stop/docker-stop (" + ", ".join(row.get("actions") or []) + ")"})
            continue
        payload = _portalhub_action(port, action)
        results.append({"port": port, "name": row.get("name"), "action": action,
                        "ok": bool(payload.get("ok")), "error": payload.get("error"),
                        "code": payload.get("code"), "receipt": payload.get("receipt")})
    ok = all(item.get("ok") for item in results) if results else False
    draft = history.draft("execute", actor=actor, ports=list(ports), decided=decided,
                          results=results, ok=ok)
    entry = history.record_entry({**draft, "bus": publish.publish(draft)})
    return {"ok": ok, "results": results, "decision": entry}


def undo(decision_id: str | None, *, confirm: bool, actor: str = "human") -> dict:
    """Reverse the latest execute: start back what was stopped, and log it."""
    if not confirm:
        return {"ok": False, "error": "confirm=true jest wymagane"}
    if not EXECUTE:
        return {"ok": False, "error": "wykonywanie wylaczone (RETIRE_EXECUTE=1)"}
    target = None
    if decision_id:
        target = next((item for item in history.recent(50) if item.get("id") == decision_id), None)
    else:
        target = history.last_execute()
    if not target:
        return {"ok": False, "error": "brak decyzji do cofnięcia"}
    stopped = [item for item in (target.get("results") or []) if item.get("ok")]
    advice = candidates(use_llm=False)
    by_port = {row["port"]: row for row in advice.get("all") or []}
    results = []
    for item in stopped:
        port = item.get("port")
        row = by_port.get(port) or {}
        action = "start" if "start" in (row.get("actions") or []) else (
            "docker-start" if "docker-start" in (row.get("actions") or []) else None)
        if action is None:
            results.append({"port": port, "ok": False, "skipped": True,
                            "error": "brak akcji start/docker-start"})
            continue
        payload = _portalhub_action(port, action)
        results.append({"port": port, "action": action, "ok": bool(payload.get("ok")),
                        "error": payload.get("error"), "code": payload.get("code")})
    ok = all(item.get("ok") for item in results) if results else False
    draft = history.draft("undo", actor=actor, ports=[item.get("port") for item in stopped],
                          of=target.get("id"), results=results, ok=ok)
    entry = history.record_entry({**draft, "bus": publish.publish(draft)})
    return {"ok": ok, "results": results, "undid": target.get("id"), "decision": entry}


class Handler(BaseHTTPRequestHandler):
    server_version = "Retire/" + __version__

    def _send(self, status: int, content_type: str, body: str) -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        try:
            self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError):
            return  # the browser closed the tab first; not an error worth a traceback

    def log_message(self, fmt, *args):  # keep the journal quiet
        return

    def _control_allowed(self) -> bool:
        host = self.client_address[0]
        return host.startswith(("127.", "192.168.", "10.", "172.", "100.")) or host == "::1"

    def do_GET(self):  # noqa: N802 - http.server API
        if self.path.startswith("/healthz"):
            self._send(200, "text/plain", "ok\n")
            return
        if self.path.startswith("/api/history"):
            limit = 20
            if "limit=" in self.path:
                try:
                    limit = max(1, min(int(self.path.split("limit=", 1)[1].split("&")[0]), 100))
                except ValueError:
                    limit = 20
            self._send(200, "application/json", json.dumps({
                "schema": "wellmanifest.retire/history/v1", "path": str(history.PATH),
                "decisions": history.recent(limit)}, ensure_ascii=False))
            return
        if self.path.startswith("/api/candidates"):
            use_llm = "llm=0" not in self.path
            self._send(200, "application/json",
                       json.dumps(candidates(use_llm=use_llm), ensure_ascii=False))
            return
        if self.path in {"/favicon.ico"}:
            self._send(204, "image/x-icon", "")
            return
        if self.path in {"/", "/index.html"}:
            self._send(200, "text/html; charset=utf-8", PAGE)
            return
        self._send(404, "application/json", json.dumps({"error": "not_found", "path": self.path}))

    def do_POST(self):  # noqa: N802 - http.server API
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        if not self._control_allowed():
            self._send(403, "application/json", json.dumps({"ok": False, "error": "control denied"}))
            return
        try:
            payload = json.loads(raw or b"{}")
        except ValueError:
            self._send(400, "application/json", json.dumps({"ok": False, "error": "invalid json"}))
            return
        actor = self.headers.get("X-Retire-Actor") or self.client_address[0]
        if self.path.startswith("/api/execute"):
            ports = [int(port) for port in (payload.get("ports") or []) if str(port).isdigit()]
            result = execute(ports, confirm=bool(payload.get("confirm")), actor=actor)
            self._send(200 if result.get("ok") else 400, "application/json",
                       json.dumps(result, ensure_ascii=False))
            return
        if self.path.startswith("/api/undo"):
            result = undo(payload.get("decision"), confirm=bool(payload.get("confirm")), actor=actor)
            self._send(200 if result.get("ok") else 400, "application/json",
                       json.dumps(result, ensure_ascii=False))
            return
        self._send(404, "application/json", json.dumps({"error": "not_found", "path": self.path}))


def serve(host: str | None = None, port: int | None = None) -> None:
    bind, listen = host or BIND, port or PORT
    httpd = ThreadingHTTPServer((bind, listen), Handler)
    print("retire on http://%s:%d/ (execute=%s)" % (bind, listen, "on" if EXECUTE else "off"), flush=True)
    httpd.serve_forever()
