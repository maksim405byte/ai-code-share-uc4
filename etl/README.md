# ETL (У1) — контракт данных `1.1.0`

Модуль У1 отвечает за загрузку read-only среза `data/raw/dataset_case_effectiveness_2.json`, валидацию через Pydantic, нормализацию дат в UTC, проверки качества данных (DQ), идемпотентную загрузку в SQLite и публикацию представлений без fan-out для У2 (`core/`).

## Установка и запуск

```bash
pip install -r requirements.txt

# 1. Проверить качество данных без записи в БД
python3 -m etl.dq_checks --input data/raw/dataset_case_effectiveness_2.json

# 2. Пробный прогон загрузчика (валидация + DQ, без изменений SQLite)
python3 -m etl.load --dry-run

# 3. Идемпотентная загрузка (upsert + удаление устаревших записей)
python3 -m etl.load

# 4. Полная перезагрузка таблиц снимка (ручные actor_overrides сохраняются)
python3 -m etl.load --reload

# 5. Тесты
python3 -m unittest tests/unit/test_etl_fr4.py -v
# или через pytest:
pytest tests/unit/test_etl_fr4.py -v
```

## Интеграция с У2 (`core/`)

- Для UC-4 (M1–M4) и E1–E3 читайте `v_mr_facts` (ровно 1 строка на MR, без fan-out).
- Для E4 (доля неразрешённых тредов) и E5 (доля самостоятельных исправлений) читайте `v_thread_facts` (1 строка на тред). Обязательно учитывайте флаг `resolved_by_known = 1`, если нужно отделять подтверждённые случаи от `resolved_by_id IS NULL` или внешних ID вне `users`.
- Для детального разбора замечаний читайте `v_discussion_notes`.
- Для E6–E8 (lint/tests/sast) читайте `v_pipeline_facts WHERE is_latest = 1` (ровно 1 строка на MR с пайплайном). Если нужна история всех прогонов CI — уберите фильтр `is_latest = 1`.
- Исходный каталог `data/raw/` никогда не изменяется.
