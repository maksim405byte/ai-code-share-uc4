# ETL (участник 1)

JSON из `data/raw/` превращается в SQLite `data/ai_share.db`. Подробности: `contracts/data-contract.v1.md`.
Нужен Python 3.11+.

```bash
pip install -r requirements.txt

python -m etl.load                # проверить и загрузить (повторный запуск ничего не меняет)
python -m etl.load --reload       # полная перезагрузка для пересчёта
python -m etl.dq_checks           # только проверки, отчёт в data/dq_report.json

python -m etl.classify set ci-runner ai_agent --reason "Подтверждено куратором"
python -m etl.classify reset ci-runner --reason "Отмена"
python -m etl.classify log
```

Файл считается полным срезом: записи, которых в нём нет, удаляются из БД.

MR без автора или с автором не из `users` загружается как «неизвестно» (служебный актор `actor_id = 0`) с предупреждением в `dq_report.json`. Остальные битые ссылки (проект, релиз, diff) отменяют загрузку.

Пути меняются параметрами `--source`, `--db`, `--report` (у `classify` параметр `--db` идёт перед командой).

Тесты: `pip install pytest && pytest`.

## Участнику 2

```python
from etl import db
from etl.config import DEFAULT_DB

conn = db.connect(DEFAULT_DB)
rows = conn.execute(
    "SELECT actor_type, SUM(changed_lines) AS lines, COUNT(*) AS mr_count "
    "FROM v_mr_lines WHERE state = 'merged' AND release_tag = ? GROUP BY actor_type",
    ("v1.3.0",),
).fetchall()
meta = db.read_meta(conn)  # source_sha256, contract_version, dq_status
```

* MR и релизы считать по `v_mr_lines`, файлы и расширения по `v_file_changes`.
* «Без релиза»: `state = 'merged' AND release_tag IS NULL`.
* Расширение лежит в `file_ext` без точки (`py`, `tsx`).
* Тип, по которому нет строк, в результате `GROUP BY` отсутствует: добавляйте его с нулём сами.
