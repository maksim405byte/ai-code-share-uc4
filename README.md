# Кейс 2.3, UC-4: «Отчёт по доле AI-кода»

Сервис с веб-отчётом и API для расчёта доли изменений кода (AI-агенты, люди, неизвестно) по релизам `v1.1.0`–`v1.6.0`, «Без релиза» и всему периоду.

## Структура и роли
- `data/raw/` — исходный `dataset_case_effectiveness_2.json` (только чтение)
- `contracts/` — `data-contract.v1.md`, `report.schema.json`, `openapi.yaml`
- `etl/` — У1: загрузка, нормализация, DQ-проверки, схема SQLite
- `core/` — У2: расчёт долей (M1–M4) и трассировка (`explain`)
- `api/` — У3: FastAPI, OpenAPI, моки, экспорт CSV/XLSX/JSON
- `web/` — У4: дашборд и отчёт (React + TS + Vite + Recharts)
- `tests/`, `docs/`, `.github/workflows/` — У5: эталон, тесты, CI, документация

## Правила работы
1. Ветки: `feature/u<номер>-<задача>` (например, `feature/u1-schema`).
2. Прямые пуши в `main` запрещены — только через Pull Request с зелёным CI.
3. Ревью по кольцу: У1 → У2 → У3 → У4 → У5 → У1.
