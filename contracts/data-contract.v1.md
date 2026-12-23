# Контракт данных UC-4 / FR-4 «Доля AI-кода и эффективность AI-агентов»

**Версия контракта: 1.1.0.** Владелец: участник 1 (данные и контракт).
Источник: `data/raw/dataset_case_effectiveness_2.json` (кейс 2.3, срез на 01.05.2026), только чтение.
Приёмник: SQLite `data/ai_share.db`, схема в `etl/schema.sql`.

Контракт `1.1.0` расширяет `1.0.0` (UC-4, метрики M1–M4) таблицами и представлениями
для сценария **UC-3 / FR-4** (оценка эффективности AI-агентов, метрики E1–E8) и полностью
сохраняет обратную совместимость: существующие таблицы, ключи, `v_mr_lines`, `v_file_changes`
и формат `dq_report.json` не меняются (добавлены только новые поля отчёта).

## 1. Версионирование

Версия записывается в `meta.contract_version` и в `dq_report.json`.

| Что меняется | Какой номер растёт |
|---|---|
| Удаление или переименование поля, смена типа, ключа или смысла; несовместимое изменение представлений | major |
| Новое необязательное поле, таблица, колонка, представление или проверка без нарушения совместимости | minor |
| Уточнение текста без изменения поведения | patch |

Формулы метрик сюда не входят: у них своя `metric_version`.

### Изменения `1.0.0 → 1.1.0`

* Новые необязательные разделы входа: `discussions` (с вложенными `notes`) и `pipelines`.
* Новые таблицы: `discussions`, `discussion_notes`, `pipeline_results`.
* Новые представления: `v_mr_facts`, `v_thread_facts`, `v_pipeline_facts`.
* Новые DQ-проверки (раздел 5); в отчёт добавлены `warning_count`, `severity` и `status: "warning"`,
  а в `info` — наблюдения по тредам и проверкам.
* Новые ключи в сводке `load()`: `fr4_rows` (словарь `rows` с пятью таблицами UC-4 не изменился).
* MR без автора или с автором, которого нет в `users`, относится к «неизвестно» (бизнес-правило 5),
  а не отменяет загрузку: добавлены служебный актор `actor_id = 0`, предупреждение DQ
  `mr_author_known`, ошибка `actor_reserved_values` и ключ `meta.dq_warning_count`.
* Таблицы, представления, ключи и поведение UC-4 не изменены.

## 2. Входные данные

Корень файла: объект с массивами `users`, `projects`, `merge_requests`, `diffs`, `releases`
(обязательные) и необязательными `discussions`, `pipelines`. Разделы `_comment` и не перечисленные
ниже поля игнорируются. Типы проверяются строго: строка `"40"` вместо числа `40` является ошибкой.
Даты: ISO 8601 **с часовым поясом**, при загрузке приводятся к UTC (`YYYY-MM-DDTHH:MM:SSZ`, доли секунды отбрасываются).

Если раздела `discussions` или `pipelines` нет (например, датасет UC-4), он считается пустым:
таблицы FR-4 остаются без строк, проверки по ним проходят без нарушений.

### 2.1. users → `actors`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `id` | integer | да | `actor_id` | ключ |
| `username` | string | да | `username` | уникален |
| `name` | string \| null | нет | `name` | для отображения |
| `actor_type` | любое | нет | `source_actor_type`, `actor_type` | см. раздел 4 |
| `role` | string \| null | нет | `role` | роль агента или человека |

### 2.2. projects → `projects`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `id` | integer | да | `project_id` | ключ |
| `path` | string | да | `path` | |
| `path_with_namespace` | string | да | `path_with_namespace` | имя проекта в отчёте |
| `group_path` | string | да | `group_path` | срез по группе |
| `parent_id` | integer \| null | нет | `parent_id` | ссылка на `projects.id`; в срезе всегда null |

### 2.3. merge_requests → `merge_requests`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `id` | integer | да | `mr_id` | глобальный id, первичный ключ БД |
| `project_id` | integer | да | `project_id` | часть бизнес-ключа |
| `iid` | integer | да | `iid` | часть бизнес-ключа |
| `author.id` | integer | нет | `author_id` | ссылка на `users.id`. Если автора нет, `author` пуст или такого пользователя нет в `users`, MR относится к служебному актору `actor_id = 0` (раздел 4) |
| `title` | string | да | `title` | |
| `state` | `opened` \| `closed` \| `merged` | да | `state` | |
| `target_branch` | string | да | `target_branch` | |
| `created_at`, `updated_at` | datetime | да | одноимённые | |
| `merged_at` | datetime \| null | у `merged` | `merged_at` | заполнен тогда и только тогда, когда `state = merged` |
| `closed_at` | datetime \| null | нет | `closed_at` | |
| `release_tag` | string | нет | `release_tag` | ссылка на `releases.tag`; только у `merged` |
| `files` | string[] | да | не хранится | должен совпадать с путями в `diffs` |

### 2.4. diffs → `mr_changes`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `mr_iid` | integer | да | `mr_id` (через `iid`) | ссылка на MR |
| `file_path` | string | да | `file_path`, `file_ext` | ключ вместе с MR |
| `added_lines` | integer ≥ 0 | да | `added_lines` | |
| `removed_lines` | integer ≥ 0 | да | `removed_lines` | |

### 2.5. releases → `releases`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `tag` | string | да | `tag` | ключ; `unreleased` и `all` запрещены (раздел 3, п. 6) |
| `id` | integer | да | `release_id` | уникален |
| `project_id` | integer | да | `project_id` | ссылка на `projects.id` |
| `released_at` | datetime | да | `released_at` | |

### 2.6. discussions → `discussions`, `discussion_notes` (FR-4, новое в 1.1.0)

`discussions[]` — массив тредов; комментарии вложены в `notes`.

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `id` | string | да | `discussions.discussion_id` | ключ треда, уникален |
| `mr_iid` | integer | да | `discussions.mr_id` (через `iid`) | ссылка на существующий MR |
| `individual_note` | boolean | да | `individual_note` | одиночный комментарий, а не тред |
| `notes` | array | да | — | может быть пустым (DQ-предупреждение) |
| `notes[].id` | integer | да | `discussion_notes.note_id` | ключ комментария, уникален глобально |
| `notes[].author.id` | integer | да | `author_id` | без внешнего ключа: может отсутствовать в `users`; пустой `author` или `id: null` сохраняется как служебный `actor_id = 0` (см. раздел 4) |
| `notes[].author.username` | string \| null | нет | `author_username` | для трассировки |
| `notes[].body` | string | да | `body` | |
| `notes[].created_at` | datetime | да | `created_at` | приводится к UTC |
| `notes[].system` | boolean | да | `is_system` | служебная запись |
| `notes[].resolvable` | boolean | да | `resolvable` | замечание можно разрешить |
| `notes[].resolved` | boolean | да | `resolved` | замечание разрешено |
| `notes[].resolved_by` | object \| null | нет | `resolved_by_id`, `resolved_by_username` | исходный `id` сохраняется, даже если пользователя нет в `users`; пустой объект или `id: null` даёт `resolved_by_id = NULL` (неизвестный автор разрешения) |

### 2.7. pipelines → `pipeline_results` (FR-4, новое в 1.1.0)

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `mr_iid` | integer | да | `mr_id` (через `iid`) | ссылка на существующий MR |
| `status` | string | да | `status` | допустимые значения — раздел 5 |
| `lint_status` | string \| null | нет | `lint_status` | статус проверки код-стайла; `null` → `missing` в представлении |
| `test_status` | string \| null | нет | `test_status` | статус тестов (алиас `tests_status`) |
| `sast_status` | string \| null | нет | `sast_status` | статус SAST |

`id` запуска и временные метки в исходных данных отсутствуют, поэтому `pipeline_id` синтетический:
`pipeline:<mr_iid>:<run_seq>`, где `run_seq` — порядковый номер запуска этого MR в файле (с 1).

## 3. Ключи, связи и допущения

1. **Ключ MR: пара `(project_id, iid)`.** В реальном GitLab `iid` уникален только внутри проекта.
2. **`diffs`, `discussions` и `pipelines` связаны с MR только по `mr_iid`.** Поэтому в этом источнике `iid` обязан быть уникален и глобально; это проверяется отдельно. Если источник станет нумеровать MR по проектам, в эти разделы нужно добавить `project_id` (изменение major).
3. **Релиз сквозной для группы и определяется тегом.** Все теги в `releases` имеют `project_id = 101`, но встречаются в MR всех четырёх проектов. MR привязывается по `release_tag`, а не по паре «проект + тег».
4. **Атрибуция по автору MR.** Все строки MR относятся к типу его автора. Для тредов и проверок тип автора MR берётся из `actors` в момент запроса (`mr_author_actor_type`), поэтому переклассификация сразу видна во всех представлениях.
5. **Нет явной маркировки, значит `unknown`.** Тип по имени пользователя не угадывается. То же для MR, у которого автор не указан или не найден: изменение нельзя отнести ни к людям, ни к агентам.
6. **«Без релиза»**: `state = 'merged' AND release_tag IS NULL`. Это ещё не выпущенные изменения, а не ошибка. Значения `unreleased` и `all` зарезервированы для выбора релиза в расчётном ядре, поэтому тегом релиза быть не могут (без учёта регистра и пробелов по краям).
7. **Тип автора не хранится в MR.** Он берётся из `actors` в момент запроса.
8. **Тип автора комментария и автора разрешения не хранится в `discussion_notes`.** Он определяется по `actors` в представлении `v_thread_facts`; отсутствие пользователя в `actors` даёт `unknown`/неизвестное разрешение, а исходный `id` сохраняется.
9. **Учитываемый тред (FR-4, E4–E5).** Тред учитывается (`eligible = 1`), если `individual_note = 0` и в нём есть хотя бы один разрешаемый несистемный комментарий (`resolvable = 1 AND is_system = 0`). Записи с `individual_note = 1` (одиночный комментарий, а не тред) в E4–E5 не входят. Остальные треды исключаются с причиной в `exclusion_reason`: `individual_note`, `no_notes`, `no_resolvable_notes`. Единица E4–E5 — тред, а не комментарий. Это правило согласовано с У2 и У5: такие записи исключаются из E4–E5.
10. **Разрешённый тред.** Учитываемый тред считается разрешённым (`resolved = 1`), когда разрешены **все** его разрешаемые несистемные комментарии.
11. **Автор разрешения.** Если разрешённые комментарии треда разрешены одним и тем же пользователем и он есть в текущем срезе `actors` (`in_source = 1`, не служебный `actor_id = 0`), это `resolved_by_id` (`resolved_by_known = 1`). Если `resolved_by` отсутствует, его `id` пуст или его нет в `actors` — `resolver_state = 'unknown_resolver'`, `resolved_by_id = NULL`; если у разрешённых комментариев разные подтверждённые авторы — `resolver_state = 'ambiguous_resolver'`, `resolved_by_id = NULL`. Если один автор разрешения подтверждён, а второй отсутствует в `users`/срезе, это `unknown_resolver`, а не `ambiguous_resolver`. Тред при этом не дублируется. `is_self_resolved = 1` только при подтверждённом совпадении `resolved_by_id = mr_author_id`, где оба — настоящие акторы из текущего среза. Служебный `actor_id = 0` никогда не подтверждает самостоятельное исправление, поэтому один и тот же датасет даёт одинаковое покрытие E5 в новой и ранее использованной БД.
12. **Проверки (E6–E8).** Статус `not_configured`, `missing` и отсутствие pipeline — это отсутствие результата, а не `failed`. MR без pipeline всё равно присутствует в `v_pipeline_facts` с `has_pipeline = 0` и статусами `missing`. `runs_count > 1` означает несколько запусков; в `v_pipeline_facts` попадает последний по `run_seq`, история остаётся в `pipeline_results`.
    **Согласовано с У2:** статусы `running`, `pending`, `skipped`, `canceled`, `unknown` и `null` ядро У2 нормализует в `missing` (отсутствие результата проверки). ETL сохраняет исходные значения как есть; в `v_pipeline_facts` `null` и отсутствующий pipeline уже дают `missing`. В знаменатель E6–E8 входят только `success` и `failed`.
13. **Неоднозначные данные не блокируют загрузку.** Несогласованные сочетания `resolved`/`resolved_by`/`resolvable`/`system`, автор комментария или разрешения вне `users`, несколько авторов разрешения фиксируются как предупреждения DQ; записи сохраняются как есть и трактуются по правилам 9–12.

## 4. Классификация акторов

| `users.actor_type` (без учёта регистра и пробелов по краям) | `actor_type` | `classification_basis` |
|---|---|---|
| `human`, `ai_agent`, `unknown` | то же | `users.actor_type=<значение>` |
| поля нет, `null` или пустая строка | `unknown` | `default:missing_marking` |
| любое другое значение | `unknown` | `default:unrecognized_value users.actor_type=<значение>` |
| ручное решение | заданное | `manual_reclassification: <причина>` |
| автор MR не указан или нет в `users` | `unknown`, служебный актор `actor_id = 0`, `username = unknown-author` | `default:missing_author` |

`unknown` является отдельной категорией и не объединяется ни с людьми, ни с агентами.

Служебный актор создаётся только если в файле есть MR без известного автора или комментарий с пустым автором, и пропадает, когда их нет. Его нельзя переклассифицировать, `actor_id = 0` и `username = unknown-author` нельзя использовать для настоящих пользователей. Исходный `author.id` из файла в БД не хранится, он указан в предупреждении отчёта `dq_report.json`.

**Миграция старой БД.** До контракта 1.1.0 значения `actor_id = 0` и `username = unknown-author` могли принадлежать настоящим пользователям. При загрузке такие строки не перезаписываются служебным актором: реальный пользователь переносится на отрицательный архивный `actor_id` (`-1`, `-2`, …), который не пересекается с будущими положительными id GitLab, и/или переименовывается (`<username>#<id>`, с учётом имён из входного датасета), ручная классификация и `is_manual` сохраняются, в сводке `load()` выводится предупреждение. Ручное решение не переносится на другого пользователя, если тот же `actor_id` во входном датасете занят другим `username`: старая строка уходит в архив. Это работает и с `--reload`.

**Конфликты username при каждой загрузке.** Ручной или архивный актор вне текущего среза, чей `username` снова появился во входном датасете, переименовывается (`<username>#<id>`) с сохранением `actor_id`, ручной классификации и журнала. Поэтому валидный датасет загружается и в уже использованную БД, и с `--reload`.

**Почему смена `username` при том же `actor_id` считается сменой пользователя.** Во входных данных личность определяется только парой `actor_id` и `username`; если `actor_id` совпадает, а `username` другой, консервативно считаем это другим пользователем, чтобы не перенести чужое ручное решение (защита от подмены идентичности). Старая классификация не теряется — она остаётся в архиве с отрицательным `actor_id`. Это методическое решение: если команда подтвердит, что `username` может меняться у одного и того же пользователя, правило можно ослабить отдельным изменением контракта.

Колонка `actors.in_source` (внутренняя): `1` — актор есть в текущем срезе, `0` — строка оставлена только ради ручной классификации. Представления считают подтверждённым автором разрешения только актор с `in_source = 1`, поэтому сохранённый ручной актор не влияет на метрики и покрытие E5.

**Переклассификация** (`python -m etl.classify set|reset`) меняет только `actors` и добавляет строку в
`actor_classification_log` (старый тип, новый тип, причина, время). MR, треды и проверки не меняются:
тип автора берётся из `actors` в момент запроса. Ручное решение сохраняется при повторной загрузке и
`--reload`, пока его не снимут командой `reset`. Изменение маркировки в новом файле источника тоже
записывается в журнал. Переклассификация действует на весь период: отчёт за прошлый релиз пересчитается с новым типом.

Журнал и ручные решения хранятся только в БД. Если удалить файл `ai_share.db`, они будут потеряны.

## 5. Проверки качества

Выполняются до записи в БД. Проверки важности **error** блокируют загрузку: при любом их нарушении БД не меняется.
Проверки важности **warning** фиксируются в отчёте (`status: "warning"`, `warning_count`) и в `meta.dq_warning_count`, но загрузку не отменяют.
Предупреждением является `mr_author_known` (по бизнес-правилу 5 для такого MR есть однозначное правило «неизвестно»), а также неоднозначности FR-4 из раздела 5.2.

### 5.1. UC-4 (error)

| Идентификатор | Что проверяется |
|---|---|
| `schema_valid` | поля и типы соответствуют разделу 2 |
| `unique_reference_keys` | уникальны `users.id`, `users.username`, `projects.id`, `releases.id`, `releases.tag`, `merge_requests.id` |
| `mr_key_unique` | уникальна пара `(project_id, iid)` |
| `mr_iid_unique` | уникален `iid` (допущение 2) |
| `diff_mr_exists` | каждый diff ссылается на существующий MR |
| `mr_has_diff` | у каждого MR есть diff |
| `diff_pair_unique` | нет дублей `(mr_iid, file_path)` |
| `diff_lines_non_negative` | строки не отрицательные |
| `mr_files_match_diffs` | `files` MR совпадает с путями в diff |
| `mr_author_known` | **предупреждение**: автор указан и есть в `users`, иначе MR относится к «неизвестно» |
| `actor_reserved_values` | `id <= 0` и `username = unknown-author` не заняты пользователями |
| `project_refs_exist` | существуют проекты MR, релизов и `parent_id` |
| `mr_release_exists` | релиз с тегом существует |
| `release_tag_not_reserved` | тег релиза не равен `unreleased` или `all` |
| `release_tag_only_merged` | `release_tag` только у `merged` |
| `merged_at_matches_state` | `merged_at` заполнен только у `merged` и всегда у него |
| `merged_not_after_release` | `merged_at` не позже `released_at` |

### 5.2. FR-4 (новое в 1.1.0)

| Идентификатор | Важность | Что проверяется |
|---|---|---|
| `discussion_id_unique` | error | `discussions.id` уникальны |
| `discussion_mr_exists` | error | каждый тред ссылается на существующий MR |
| `note_id_unique` | error | `notes.id` уникальны глобально |
| `pipeline_mr_exists` | error | каждый pipeline ссылается на существующий MR |
| `pipeline_status_valid` | error | `status` ∈ `success`, `failed`, `canceled`, `skipped`, `running`, `pending`, `manual`, `unknown` |
| `check_status_valid` | error | `lint_status`/`test_status`/`sast_status` (если не `null`) ∈ `success`, `failed`, `not_configured`, `missing`, `skipped`, `canceled`, `running`, `pending`, `unknown` |
| `discussion_has_notes` | warning | у каждого треда есть комментарии |
| `note_author_exists` | warning | автор комментария есть в `users` (пустой автор сохраняется как `actor_id = 0`) |
| `resolved_by_exists` | warning | автор разрешения (если его `id` указан) есть в `users` |
| `resolved_by_consistency` | warning | `resolved=true` ⇒ есть `resolved_by` с `id`; `resolved=false` ⇒ нет `resolved_by`; `resolvable=false` ⇒ нет `resolved`/`resolved_by`; `system=true` ⇒ `resolvable=false`; `resolved_by` без `id` — неизвестный автор разрешения |
| `thread_resolver_ambiguous` | warning | у треда не более одного подтверждённого автора разрешения (пустые `id` не сравниваются) |

Отчёт `data/dq_report.json` содержит SHA-256 источника и не содержит времени запуска, поэтому для одного файла он всегда одинаков.
Кроме `checks`, в нём есть `records` (число записей каждого раздела) и `info`: `unknown_actors`, `merged_without_release`, `merged_changed_lines`, а для FR-4 — `eligible_threads`, `excluded_threads`, `resolved_threads`, `unresolved_threads`, `self_resolved_threads`, `unknown_resolver_threads`, `ambiguous_resolver_threads`, `pipelines`, `mrs_without_pipeline`, `mrs_with_multiple_pipelines`.

## 6. Загрузка и пересчёт

* Один запуск выполняется одной транзакцией, включая миграцию схемы: при неудачной загрузке не меняются ни данные, ни схема.
* Upsert по ключам: `actors.actor_id`, `projects.project_id`, `releases.tag`, `merge_requests(project_id, iid)`, `mr_changes(mr_id, file_path)`, `discussions.discussion_id`, `discussion_notes.note_id`, `pipeline_results.pipeline_id`.
* Повторный запуск с тем же файлом не меняет ни одной строки, включая `meta.loaded_at`.
* **Файл считается полным срезом.** MR, изменения файлов, треды, комментарии, pipeline, проекты, релизы и пользователи, которых в нём нет, удаляются из БД в той же транзакции, загрузчик сообщает об этом. Поэтому `meta.source_sha256` всегда описывает фактические данные.
* Исключение: пользователь с ручной переклассификацией остаётся в `actors` с `in_source = 0`, чтобы решение не потерялось. MR у него нет, на числа и представления он не влияет.
* Перед загрузкой конфликтующие со служебным актором старые строки (`actor_id = 0` или `username = unknown-author`) мигрируются без потери ручной классификации (раздел 4).
* Неполный (инкрементальный) файл загружать нельзя: всё, чего в нём нет, будет удалено.
* `--reload` очищает `discussion_notes`, `discussions`, `pipeline_results`, `mr_changes`, `merge_requests`, `releases`, `projects` и лишних акторов, затем загружает файл заново. Журнал и ручные решения сохраняются.
* Загружаются **все** MR. Статус, релиз и тип автора фильтрует расчётное ядро.
* Пересчёт за исторический период: загрузить нужный файл с `--reload` (или в отдельную БД через `--db`); `meta.source_sha256` показывает, по каким данным получены числа.

## 7. Что получает расчётное ядро

### 7.1. UC-4

#### `v_mr_lines`: одна строка на MR

`mr_id`, `mr_iid`, `project_id`, `project_path`, `group_path`, `title`, `author_id`, `author_username`,
`author_name`, `actor_type`, `role`, `state`, `release_tag`, `created_at`, `merged_at`, `files_count`,
`added_lines`, `removed_lines`, `changed_lines`.

#### `v_file_changes`: одна строка на файл в MR

`mr_id`, `mr_iid`, `project_id`, `project_path`, `group_path`, `author_id`, `author_username`,
`actor_type`, `role`, `state`, `release_tag`, `merged_at`, `file_path`, `file_ext`,
`added_lines`, `removed_lines`, `changed_lines`.

`changed_lines = added_lines + removed_lines`. Суммы по двум представлениям совпадают.

### 7.2. FR-4 (новое в 1.1.0)

Все три представления без fan-out: каждая многозначная связь агрегируется отдельно до соединения.

#### `v_mr_facts`: одна строка на MR (260 строк на полном датасете)

`mr_id`, `mr_iid`, `project_id`, `project_path`, `group_path`, `author_id`, `author_username`,
`author_name`, `actor_type`, `role`, `title`, `state`, `release_tag`, `created_at`, `updated_at`,
`merged_at`, `closed_at`.

Для E1–E3: когорта периода — `created_at` в полуоткрытом интервале `[from, to)`; `state` и `release_tag`
берутся из среза. E2 = `state = 'merged' AND release_tag IS NOT NULL`.

#### `v_thread_facts`: одна строка на тред (988 строк на полном датасете)

| Колонка | Смысл |
|---|---|
| `discussion_id`, `mr_id`, `mr_iid`, `project_id`, `project_path`, `group_path` | ключи и срез |
| `mr_author_id`, `mr_author_actor_type`, `mr_author_role` | автор MR и его тип/роль из `actors` |
| `individual_note` | признак одиночного комментария |
| `eligible` | 1 — учитываемый тред (правило 9) |
| `exclusion_reason` | `individual_note`, `no_notes`, `no_resolvable_notes` или `NULL` |
| `resolved` | 1 — учитываемый тред разрешён полностью (правило 10) |
| `notes_count`, `resolvable_notes_count`, `resolved_notes_count` | счётчики комментариев треда |
| `resolved_by_id`, `resolved_by_username` | однозначный подтверждённый автор разрешения или `NULL` |
| `resolved_by_actor_type` | тип актора разрешения из `actors` или `NULL` |
| `resolved_by_known` | 1 — автор разрешения подтверждён в `actors` текущего среза (`in_source = 1`, не `actor_id = 0`) |
| `resolver_state` | `resolved`, `unresolved`, `unknown_resolver`, `ambiguous_resolver`, `not_eligible` |
| `is_self_resolved` | 1 — подтверждённое исправление автором MR (E5) |
| `is_external_resolved` | 1 — подтверждённое исправление другим пользователем |
| `is_unknown_resolver` | 1 — тред разрешён, но автор разрешения неизвестен |
| `is_ambiguous_resolver` | 1 — у разрешённых комментариев разные авторы разрешения |

E4: числитель — `eligible = 1 AND resolved = 0`, знаменатель — `eligible = 1`.
E5: числитель — `is_self_resolved = 1`, знаменатель — `eligible = 1 AND resolved = 1` (покрытие показывать отдельно через `resolved_by_known`).
Детализация до комментария — таблица `discussion_notes` (ключ `note_id`, поля `discussion_id`, `mr_id`, `author_id`, `is_system`, `resolvable`, `resolved`, `resolved_by_id`, `created_at`).

#### `v_pipeline_facts`: одна строка на MR (260 строк на полном датасете)

`mr_id`, `mr_iid`, `project_id`, `project_path`, `group_path`, `mr_author_id`, `mr_author_actor_type`,
`mr_author_role`, `pipeline_id`, `run_seq`, `runs_count`, `has_pipeline`, `status`, `lint_status`,
`test_status`, `sast_status`.

Для MR без pipeline: `has_pipeline = 0`, `pipeline_id = NULL`, `runs_count = 0`, все статусы `missing`.
Для MR с несколькими запусками: последний по `run_seq`; полная история — `pipeline_results`
(`pipeline_id`, `mr_id`, `run_seq`, `status`, `lint_status`, `test_status`, `sast_status`, `is_latest`).
E6–E8: знаменатель — `status IN ('success', 'failed')`, числитель — `status = 'success'` отдельно для
`lint_status`, `test_status`, `sast_status`; `not_configured` и `missing` в знаменатель не входят.
Статусы `running`, `pending`, `skipped`, `canceled`, `unknown` и `null` ядро У2 нормализует в `missing`
(отсутствие результата проверки); ETL хранит их без изменений.

### 7.3. Служебные таблицы

* `meta(key, value)`: `source_file`, `source_sha256`, `contract_version`, `loaded_at`, `dq_status`, `dq_error_count`, `dq_warning_count`.
* `releases`: справочник тегов и дат.
* `actor_classification_log`: история изменений типа.

## 8. Ограничения данных и как их снять

По п. 5.1 ТЗ фиксируем, чего не хватает, и что нужно на уровне требований. Реализацию это не определяет.

| Ограничение | Последствие | Как расширить данные |
|---|---|---|
| Нет коммитов и построчного авторства | доработки человека в MR агента не видны | передавать коммиты MR с автором и изменениями строк по каждому |
| Нет явной маркировки соавторства | смешанный вклад целиком уходит автору MR | согласовать метку MR или пометку соавтора в коммите |
| Нет содержимого файлов и blame | доля кода в репозитории не считается, только доля изменённых строк | передавать состояние файлов на релиз и построчный blame |
| `diffs` без `project_id` | нужен глобально уникальный `iid` | добавить `project_id` или `mr_id` в diff |
| Релизы оформлены на один проект | привязка только по тегу | передавать релиз или деплой по каждому проекту |
| Есть только автор MR, нет отдельного исполнителя действия (например, `merged_by`) | инициатор и исполнитель (FR-2 п. 2) не различаются; для UC-4 нужен только автор | передавать инициатора и исполнителя отдельными полями |
| Тип актора в источнике без основания и истории | видно лишь текущее значение маркировки | передавать, кем и когда выставлена маркировка |
| Нет `resolved_at` у комментариев и тредов | нельзя строить динамику разрешения замечаний | передавать время разрешения |
| Нет истории состояний MR | состояние и `release_tag` — только на момент среза; исторический статус на произвольную дату недостоверен | передавать события MR |
| Нет id, времени запуска и отдельных job у pipeline | `pipeline_id` синтетический; порядок запусков — по файлу; нет длительности | передавать `id`, `created_at`, `finished_at`, список job |
| Один pipeline на MR в текущем срезе | политика нескольких запусков проверена на синтетике, но не на реальных данных | передавать все запуски с временем |

## 9. Передача У2: примеры чтения

Маленькая фикстура: `tests/fixtures/mini_fr4.json` (9 тредов, 10 комментариев, 5 pipeline,
включая `individual_note`, системный комментарий, неизвестного и неоднозначного автора разрешения,
MR без pipeline и MR с двумя запусками). Ожидаемые значения — в `tests/unit/test_etl_fr4.py`.

```python
from etl import db
from etl.config import DEFAULT_DB

conn = db.connect(DEFAULT_DB)

# E1–E3 по типу автора MR
conn.execute(
    "SELECT actor_type, COUNT(*) AS mr_count,"
    " SUM(state = 'merged') AS merged,"
    " SUM(state = 'merged' AND release_tag IS NOT NULL) AS released,"
    " SUM(state = 'closed') AS closed"
    " FROM v_mr_facts GROUP BY actor_type"
).fetchall()

# E4–E5 по типу автора MR (только учитываемые треды)
conn.execute(
    "SELECT mr_author_actor_type, SUM(eligible) AS threads,"
    " SUM(eligible AND NOT resolved) AS unresolved,"
    " SUM(is_self_resolved) AS self_resolved,"
    " SUM(resolved_by_known) AS known_resolvers"
    " FROM v_thread_facts GROUP BY mr_author_actor_type"
).fetchall()

# E6–E8: not_configured и missing — не failed
conn.execute(
    "SELECT mr_author_actor_type,"
    " SUM(lint_status = 'success') AS lint_ok,"
    " SUM(lint_status IN ('success', 'failed')) AS lint_executed"
    " FROM v_pipeline_facts GROUP BY mr_author_actor_type"
).fetchall()
```

Предварительные сверочные значения по полному датасету (раздел 2.4 индивидуального ТЗ) подтверждены
тестом `test_real_dataset_fr4_views`.
