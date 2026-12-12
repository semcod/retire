# Retire — które usługi zamknąć

Osobna usługa (nie część Portal Hub): zbiera **dowody** z Portal Hub i UriBusa, pyta
**oqllm** o drugą opinię, a ostateczną decyzję — co i w jakiej kolejności zamknąć —
podejmuje **człowiek w tabeli**.

Portal Hub pozostaje integracją: obserwuje porty, jednostki, kontenery, zużycie
i miniatury. `retire` tylko z tego czyta (i nigdy nie zamyka nic bez kliknięcia).

## Co widzi doradca

| Dowód | Źródło |
| --- | --- |
| port, nazwa, rodzina, kategoria, status HTTP | `GET /api/services` |
| jednostka systemd / kontener / cgroup, dostępne akcje | `GET /api/services` |
| CPU %, RAM, dysk IO, pamięć GPU | `GET /api/services` (`usage`) |
| swap trzymany przez cgroup | `GET /api/resources` |
| użycie w czasie: ile zdarzeń i kiedy ostatnio | `GET /api/uribus?limit=200` |
| miniatura ekranu (jeśli usługa ma WWW) | `/thumb/<key>.png` |

## Jak powstaje ocena

1. **Reguły (zawsze)** — jawny wynik 0–100 z listą powodów, np.
   `+25 kontener zatrzymany`, `+25 brak zdarzeń w uribus`, `+15 HTTP 404`,
   `-25 używana: 120 zdarzeń`, `-15 CPU 42% — pracuje`.
   Próg: `≥55 retire`, `≥30 watch`, reszta `keep`.
2. **oqllm (advisoryjnie)** — ten sam zestaw dowodów trafia do bramki
   (`/v1/chat/completions`), model może nadpisać werdykt, ale wtedy wiersz mówi
   `decidedBy: oqllm:<model>` i zachowuje `heuristicVerdict`.
   Gdy bramka nie odpowiada (np. `502`), doradca **dalej działa** i mówi to wprost.
3. **Decyzja** — tabela w przeglądarce: szczegóły, zużycie, zdarzenia, miniatura,
   werdykt, powody, checkbox i **kolejność**. Zamknięcie to osobny przycisk.

## Historia decyzji i UriBus

Każde zamknięcie i cofnięcie jest zapisywane w `~/.cache/retire/decisions.jsonl`
(append-only, limit 500 wpisów, najnowsze pierwsze) **z werdyktami widzianymi w chwili
decyzji**, aktorem i wynikiem — a także publikowane na magistralę:

```
LOG URT(at=…) URI(proc://retire/decision/execute)
    URN_IN(urn:retire:advice:dec-…) URN_OUT(urn:retire:decision:dec-…) STATUS(succeeded)
```

- `URN_OUT(urn:retire:decision:<id>)` to **klucz łączący** magistralę z lokalnym dziennikiem:
  magistrala wie, *że* decyzja zapadła, dziennik — *co dokładnie* zawierała;
- cofnięcie wskazuje origin: `URI(proc://retire/decision/undo) URN_IN(urn:retire:decision:<of>)`;
- wynik publikacji (`event_id` albo powód błędu) ląduje w tym samym wpisie jako `bus` i jest
  widoczny w kolumnie „Magistrala” w historii na stronie;
- martwa magistrala **nigdy nie blokuje ani nie odwraca** decyzji — wpis po prostu mówi
  `bus: {ok: false, error: …}`; `RETIRE_PUBLISH=0` wyłącza publikację.

API: `GET /api/history?limit=20`, `POST /api/undo {decision?, confirm}`.

## Uruchomienie

```bash
cd /home/tom/github/semcod/retire
uv pip install -e .            # albo PYTHONPATH=src
retire list --no-llm           # kandydaci bez bramki
retire explain 8004            # pełne dowody dla jednego portu
retire serve                   # tabela decyzyjna na http://127.0.0.1:18881/
```

Zmienne środowiskowe:

| Zmienna | Domyślnie | Znaczenie |
| --- | --- | --- |
| `RETIRE_PORTALHUB` | `http://127.0.0.1:18880` | źródło dowodów |
| `RETIRE_OQLLM` | `http://127.0.0.1:11437` | bramka LLM |
| `RETIRE_MODEL` | `glm-5.2` | model do drugiej opinii |
| `RETIRE_USE_LLM` | `1` | `0` = tylko reguły |
| `RETIRE_EXECUTE` | `0` | `1` = przycisk zamknięcia naprawdę działa |
| `RETIRE_PORT` / `RETIRE_BIND` | `18881` / `127.0.0.1` | adres strony |

## Bezpieczeństwo

- `POST /api/execute` wymaga `confirm: true` **i** `RETIRE_EXECUTE=1`; domyślnie odmawia.
- Zamyka wyłącznie to, co wiersz realnie oferuje (`stop` albo `docker-stop`);
  wiersz bez takiej akcji jest pomijany z powodem.
- Każda akcja idzie przez Portal Hub (`/api/services/action`), więc obowiązują jego
  bramki (loopback/token, jednostki systemowe tylko z hosta).
- Wywołania są sekwencyjne, w kolejności podanej przez człowieka; wynik widać w logu.

## Testy

```bash
python3 -m pytest      # 11 testów: reguły, overlay oqllm, awaria bramki, dowody
```
