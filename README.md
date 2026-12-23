# Кейс 2.3 — целевой сценарий UC-3: «Оценка эффективности агента»

## Структура

- `data/raw/` — исходный JSON, используется как источник независимого эталона.
- `tests/support/effectiveness_reference.py` — независимый расчёт E1–E8 напрямую из raw JSON; не импортирует `etl/` и `core/`.
- `tests/golden/effectiveness_expected_v1.json` — контрольные числа, детализация по акторам, score и SHA-256 исходного датасета.
- `tests/acceptance/test_uc3_criteria.py` — независимые контрольные проверки UC-3.
- `tests/unit/test_effectiveness_reference.py` — проверки границ, unknown, pipeline и score.
- `docs/u5-uc3-validation.md` — методика, контрольные значения и границы текущего архива.
- `docs/score-weight-rationale.md` — обоснование предлагаемых весов.

Существующие `etl/`, `core/` и UC-4 тесты сохранены, чтобы не потерять прежние наработки. Но текущие ETL/SQLite/core обрабатывают в основном факты UC-4 и пока не предоставляют discussions/notes/pipelines для UC-3. У1/У2 должны согласовать и реализовать эти данные и вычислительный контракт. `api/` и `web/` остаются за У3/У4.

## Проверка

```bash
python -m pip install -r requirements-dev.txt
python -m pytest -q
```

Пересоздавать golden можно только после согласованного изменения методики:

```bash
python tests/golden/build_effectiveness_expected.py
```

## Принципы У5

1. Эталон не использует production-код, который проверяет.
2. Все доли хранят числитель и знаменатель; нулевой знаменатель даёт `null`.
3. AI, human и unknown не смешиваются.
4. Отсутствие pipeline и `not_configured` не считаются failed.
5. Score сопровождается весами, вкладом метрик и причинами отсутствия.
6. UC-4-регрессия может продолжать проверяться отдельно, но не заменяет критерии приёмки UC-3.
