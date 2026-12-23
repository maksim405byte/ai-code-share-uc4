# ETL (участник 1)

JSON из `data/raw/` превращается в SQLite `data/ai_share.db`. Контракт данных — `1.1.0`
(UC-4 + FR-4/UC-3), подробности: `contracts/data-contract.v1.md`.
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
MR без автора или с автором не из `users`, а также комментарий с пустым автором загружается как «неизвестно» (служебный актор `actor_id = 0`) с предупреждением в `dq_report.json`. Остальные битые ссылки (проект, релиз, diff) отменяют загрузку.

При обновлении старой БД настоящий пользователь с `actor_id = 0` или `username = unknown-author` не затирается служебным актором: он переносится на отрицательный архивный `actor_id` (не пересекается с будущими id GitLab) и/или переименовывается с учётом имён из входного датасета, ручная классификация и журнал сохраняются (работает и с `--reload`). Ручное решение не переносится на другого пользователя при совпадении id с другим username: старая строка уходит в архив. Конфликты username с входным датасетом обрабатываются при каждой загрузке — архивный или ручной актор вне среза переименовывается с сохранением классификации и журнала. Акторы, оставленные в БД только ради ручной классификации, помечаются `in_source = 0` и не влияют на представления FR-4 — один и тот же срез даёт одинаковый результат в новой и ранее использованной БД.

Статусы `running`, `pending`, `skipped`, `canceled`, `unknown` и `null` для E6–E8 ядро У2 нормализует в `missing`; ETL сохраняет их как есть (в `v_pipeline_facts` `null` и отсутствие pipeline уже дают `missing`).
Пути меняются параметрами `--source`, `--db`, `--report` (у `classify` параметр `--db` идёт перед командой).

Тесты: `pip install pytest && pytest`.
FR-4-тесты: `pytest tests/unit/test_etl_fr4.py -v` (фикстура `tests/fixtures/mini_fr4.json`).

## Что загружается в 1.1.0

К таблицам UC-4 (`actors`, `projects`, `releases`, `merge_requests`, `mr_changes`) добавлены
необязательные разделы входа и таблицы FR-4:

| Раздел JSON | Таблицы | Полный датасет |
|---|---|---|
| `discussions` (с вложенными `notes`) | `discussions`, `discussion_notes` | 988 тредов, 2510 комментариев |
| `pipelines` | `pipeline_results` | 241 запуск |

Если разделов нет, таблицы остаются пустыми — датасет UC-4 загружается как раньше.
Сводка `load()` сохраняет прежний словарь `rows` (5 таблиц UC-4) и добавляет `fr4_rows`.

DQ-проверки важности `error` блокируют загрузку (дубли ключей, ссылки на несуществующий MR,
недопустимые статусы). Проверки важности `warning` (несогласованные `resolved`/`resolved_by`,
автор комментария или разрешения вне `users`, несколько авторов разрешения, тред без комментариев)
фиксируются в `dq_report.json` (`warning_count`, `status: "warning"`), но загрузку не отменяют:
записи сохраняются как есть.

## Участнику 2

UC-4 (без изменений):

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

FR-4 / UC-3 (новое):

* `v_mr_facts` — одна строка на MR: `mr_id`, `mr_iid`, `project_id`, `project_path`, `group_path`,
  `author_id`, `actor_type`, `role`, `state`, `release_tag`, `created_at`, `merged_at`, `closed_at`.
  Для E1–E3 когорту периода фильтруйте по `created_at` (`[from, to)`), а не по `merged_at`.
* `v_thread_facts` — одна строка на тред: `eligible`, `resolved`, `resolver_state`,
  `resolved_by_id`/`resolved_by_actor_type`/`resolved_by_known`, `is_self_resolved`,
  `is_unknown_resolver`, `is_ambiguous_resolver`, `mr_author_actor_type`. E4 — доля
  `eligible = 1 AND resolved = 0` среди `eligible = 1`; E5 — `is_self_resolved = 1` среди
  `eligible = 1 AND resolved = 1`. Не считайте неизвестное разрешение самостоятельным исправлением:
  `resolved_by_known = 1` и `is_self_resolved = 1` требуют настоящего актора из текущего среза
  (`in_source = 1`, не служебный `actor_id = 0`). Пустой `resolved_by`/`id: null` или автор вне
  `users`/среза даёт `unknown_resolver` (в том числе если другой автор разрешения подтверждён);
  `ambiguous_resolver` — только при разных подтверждённых авторах.
  Детализация до комментария — `discussion_notes`.
* `v_pipeline_facts` — одна строка на MR: последний запуск (`pipeline_id`, `run_seq`, `runs_count`,
  `has_pipeline`) и статусы `status`, `lint_status`, `test_status`, `sast_status`. MR без pipeline
  имеет `has_pipeline = 0` и статусы `missing`. `not_configured` и `missing` — не `failed`:
  E6–E8 считайте как `success / (success + failed)` по соответствующему статусу. История всех
  запусков — `pipeline_results` (`is_latest = 1` у последнего).
* Тип автора MR в этих представлениях берётся из `actors` при запросе, поэтому переклассификация
  сразу отражается в метриках.

Примеры запросов и полное описание колонок — `contracts/data-contract.v1.md`, раздел 9.
