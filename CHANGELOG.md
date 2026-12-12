# Changelog

## 0.1.0

- Dowody z Portal Hub (usługi, zużycie, swap per cgroup, miniatury) i UriBusa (200 zdarzeń).
- Regułowy scoring 0–100 z jawnymi powodami; progi retire/watch/keep.
- Opcjonalna druga opinia z oqllm (`decidedBy: oqllm:<model>`), odporna na awarię bramki.
- Strona decyzyjna: tabela z podglądami, werdyktami, checkboxami i kolejnością.
- `POST /api/execute` za `RETIRE_EXECUTE=1` + `confirm`, sekwencyjnie, tylko przez Portal Hub.
- CLI: `retire list`, `retire explain <port>`, `retire serve`.
