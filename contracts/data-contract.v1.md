# Контракт данных `ai-code-share-uc4` — версия `1.1.0`

Расширяет контракт `1.0.0` (UC-4: «Отчёт по доле AI-кода») таблицами и представлениями для сценария **UC-3 / FR-4** (оценка эффективности AI-агентов E1–E8) при полной обратной совместимости с UC-4.

## 1. Изменения `1.0.0 → 1.1.0`

- Добавлены таблицы `discussions`, `discussion_notes`, `pipeline_results`.
- В `pipeline_results` **снято ограничение `UNIQUE(mr_id)`**, чтобы сохранять историю повторных запусков CI. Поле `is_latest` (0/1) помечает последний запуск MR по `(COALESCE(finished_at, created_at, ''), id)`.
- В `discussions.resolved_by_id`, `discussion_notes.author_id`, `discussion_notes.resolved_by_id` **намеренно отсутствует `FOREIGN KEY` на `users(id)`**, чтобы не терять записи с внешними/удалёнными участниками или `NULL`.
- Добавлена таблица ручных переопределений `actor_overrides`, которая **сохраняется при `python -m etl.load --reload`**.
- Добавлены 4 аналитических представления без дублирования строк (fan-out): `v_mr_facts`, `v_thread_facts`, `v_discussion_notes`, `v_pipeline_facts`.
- Разделы `discussions` и `pipelines` во входном JSON **необязательны**: при их отсутствии ETL не падает, а записывает неблокирующие предупреждения DQ.

## 2. Таблицы SQLite

| Таблица | Зерно (1 строка) | Ключ | Назначение |
| --- | --- | --- | --- |
| `users` | Пользователь | `id` | Актёры (`human`, `ai_agent`, `unknown`), источник метки `actor_type_source` (`explicit`, `manual_override`, `missing`). Эвристики по имени/логину запрещены. |
| `actor_overrides` | Переопределение типа | `user_id` | Ручная переклассификация актёра с причиной и меткой времени (сохраняется при `--reload`). |
| `projects` | Проект | `id` | Репозитории. |
| `releases` | Релиз | `tag` | Теги релизов (`v1.1.0`…`v1.6.0`). Отсутствие тега у MR отображается как «Без релиза». |
| `merge_requests` | Merge Request | `id` | Статус (`merged`/`opened`/`closed`), автор, релиз, временные метки UTC. |
| `diffs` | Файл в MR | `id` | Добавленные/удалённые строки (`additions >= 0`, `deletions >= 0`). |
| `discussions` | Тред обсуждения | `id` | Статус `resolvable`/`resolved`, `resolved_by_id` (без FK). |
| `discussion_notes` | Комментарий в треде | `id` | Автор (без FK), `system`, тело сообщения. |
| `pipeline_results` | Запуск CI | `id` | Статус пайплайна и проверок `lint_status`, `tests_status`, `sast_status`, флаг `is_latest`. |
| `schema_meta` | Параметр | `key` | `contract_version = 1.1.0`, путь и SHA-256 исходного файла. |
| `dq_reports` | Прогон DQ | `id` | Журнал блокирующих ошибок и предупреждений качества данных. |

## 3. Представления для У2 (`core/`)

- **`v_mr_facts`** — ровно 1 строка на `merge_request`. `diffs`, `discussions` и `pipeline_results (is_latest = 1)` предварительно агрегированы: `SUM(lines_changed)` гарантированно не дублируется при любом числе тредов, комментариев и запусков CI.
- **`v_thread_facts`** — 1 строка на `discussion`. Содержит флаги `resolved_by_known`, `is_self_resolved`, `is_external_resolved`, `has_human_comment` и счётчики несистемных комментариев (`human_notes_count`, `ai_notes_count`, `unknown_notes_count`).
- **`v_discussion_notes`** — 1 строка на `discussion_note` с контекстом MR, треда и флагами `author_in_users`, `resolved_by_in_users`.
- **`v_pipeline_facts`** — 1 строка на запуск CI, ранжированный окном `pipeline_run_rank`. Для метрик E6–E8 (1 строка на MR) фильтруйте **`WHERE is_latest = 1`**.

## 4. Известные ограничения данных

| Ограничение | Влияние на расчёт | Принятое решение / что нужно от источника |
| --- | --- | --- |
| Повторные запуски CI для одного MR | Нельзя смешивать все запуски с `merge_requests` (fan-out) | `UNIQUE(mr_id)` снят; история хранится в `pipeline_results`, в `v_mr_facts` и `v_pipeline_facts (WHERE is_latest = 1)` берётся последний запуск (правило: `COALESCE(finished_at, created_at, '') DESC, id DESC`). При необходимости перехода на «успешный вместо последнего» согласовать с У2 и У5. |
| Нет журнала смены состояний MR и тредов | Статус на произвольную прошлую дату недоступен | Требуется отдельная выгрузка `events` от источника; текущий срез хранит только последнее состояние. |
| `resolved_by_id` может быть `NULL` или вне `users` | Для E5 нельзя подтвердить самостоятельное разрешение треда | Записи сохраняются без FK, помечаются `resolved_by_known = 0` и предупреждением `DQ_RESOLVED_BY_MISSING_OR_EXTERNAL`. |

## 5. Коды проверок качества (DQ)

- **Блокирующие (`error`, exit code 1, запись в БД запрещена):** `DQ_DUP_USER_ID`, `DQ_DUP_PROJECT_ID`, `DQ_DUP_RELEASE_TAG`, `DQ_DUP_MR_ID`, `DQ_DUP_DISCUSSION_ID`, `DQ_DUP_NOTE_ID`, `DQ_DUP_PIPELINE_ID`, `DQ_INVALID_ACTOR_TYPE`, `DQ_INVALID_MR_STATE`, `DQ_INVALID_PIPELINE_STATUS`, `DQ_NEGATIVE_DIFF_LINES`, `DQ_ORPHAN_MR_PROJECT`, `DQ_ORPHAN_MR_AUTHOR`, `DQ_ORPHAN_DIFF_MR`, `DQ_ORPHAN_DISCUSSION_MR`, `DQ_ORPHAN_NOTE_DISCUSSION`, `DQ_ORPHAN_PIPELINE_MR`.
- **Неблокирующие (`warning`, пишутся в `dq_reports`):** `DQ_NO_DISCUSSIONS_SECTION`, `DQ_NO_PIPELINES_SECTION`, `DQ_UNKNOWN_ACTOR_PRESENT`, `DQ_MR_MISSING_RELEASE`, `DQ_MR_RELEASE_NOT_IN_RELEASES`, `DQ_MR_MERGED_WITHOUT_MERGED_AT`, `DQ_EMPTY_DIFF_MR`, `DQ_RESOLVED_BY_MISSING_OR_EXTERNAL`, `DQ_NOTE_AUTHOR_OUTSIDE_USERS`, `DQ_AMBIGUOUS_SELF_RESOLVED_THREAD`, `DQ_MULTIPLE_PIPELINES_PER_MR`, `DQ_MISSING_CHECK_STATUSES`.
