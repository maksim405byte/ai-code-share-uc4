# Контракт данных UC-4 «Отчёт по доле AI-кода»

**Версия контракта: 1.0.0.** Владелец: участник 1 (данные и контракт).
Источник: `data/raw/dataset_case_effectiveness_2.json` (кейс 2.3, срез на 01.05.2026), только чтение.
Приёмник: SQLite `data/ai_share.db`, схема в `etl/schema.sql`.

## 1. Версионирование

Версия записывается в `meta.contract_version` и в `dq_report.json`.

| Что меняется | Какой номер растёт |
|---|---|
| Удаление или переименование поля, смена типа, ключа или смысла; несовместимое изменение представлений | major |
| Новое необязательное поле, таблица, колонка или проверка без нарушения совместимости | minor |
| Уточнение текста без изменения поведения | patch |

Формулы метрик сюда не входят: у них своя `metric_version`.

## 2. Входные данные

Корень файла: объект с массивами `users`, `projects`, `merge_requests`, `diffs`, `releases`.
Разделы `discussions`, `pipelines`, `_comment` и не перечисленные ниже поля игнорируются.
Типы проверяются строго: строка `"40"` вместо числа `40` является ошибкой.
Даты: ISO 8601 **с часовым поясом**, при загрузке приводятся к UTC (`YYYY-MM-DDTHH:MM:SSZ`, доли секунды отбрасываются).

### users → `actors`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `id` | integer | да | `actor_id` | ключ |
| `username` | string | да | `username` | уникален |
| `name` | string \| null | нет | `name` | для отображения |
| `actor_type` | любое | нет | `source_actor_type`, `actor_type` | см. раздел 4 |
| `role` | string \| null | нет | `role` | роль агента или человека |

### projects → `projects`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `id` | integer | да | `project_id` | ключ |
| `path` | string | да | `path` | |
| `path_with_namespace` | string | да | `path_with_namespace` | имя проекта в отчёте |
| `group_path` | string | да | `group_path` | срез по группе |
| `parent_id` | integer \| null | нет | `parent_id` | ссылка на `projects.id`; в срезе всегда null |

### merge_requests → `merge_requests`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `id` | integer | да | `mr_id` | глобальный id, первичный ключ БД |
| `project_id` | integer | да | `project_id` | часть бизнес-ключа |
| `iid` | integer | да | `iid` | часть бизнес-ключа |
| `author.id` | integer | да | `author_id` | ссылка на `users.id` |
| `title` | string | да | `title` | |
| `state` | `opened` \| `closed` \| `merged` | да | `state` | |
| `target_branch` | string | да | `target_branch` | |
| `created_at`, `updated_at` | datetime | да | одноимённые | |
| `merged_at` | datetime \| null | у `merged` | `merged_at` | заполнен тогда и только тогда, когда `state = merged` |
| `closed_at` | datetime \| null | нет | `closed_at` | |
| `release_tag` | string | нет | `release_tag` | ссылка на `releases.tag`; только у `merged` |
| `files` | string[] | да | не хранится | должен совпадать с путями в `diffs` |

### diffs → `mr_changes`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `mr_iid` | integer | да | `mr_id` (через `iid`) | ссылка на MR |
| `file_path` | string | да | `file_path`, `file_ext` | ключ вместе с MR |
| `added_lines` | integer ≥ 0 | да | `added_lines` | |
| `removed_lines` | integer ≥ 0 | да | `removed_lines` | |

### releases → `releases`

| Поле источника | Тип | Обязательно | Колонка БД | Правило |
|---|---|---|---|---|
| `tag` | string | да | `tag` | ключ |
| `id` | integer | да | `release_id` | уникален |
| `project_id` | integer | да | `project_id` | ссылка на `projects.id` |
| `released_at` | datetime | да | `released_at` | |

## 3. Ключи, связи и допущения

1. **Ключ MR: пара `(project_id, iid)`.** В реальном GitLab `iid` уникален только внутри проекта.
2. **`diffs` связаны с MR только по `mr_iid`.** Поэтому в этом источнике `iid` обязан быть уникален и глобально; это проверяется отдельно. Если источник станет нумеровать MR по проектам, в `diffs` нужно добавить `project_id` (изменение major).
3. **Релиз сквозной для группы и определяется тегом.** Все теги в `releases` имеют `project_id = 101`, но встречаются в MR всех четырёх проектов. MR привязывается по `release_tag`, а не по паре «проект + тег».
4. **Атрибуция по автору MR.** Все строки MR относятся к типу его автора.
5. **Нет явной маркировки, значит `unknown`.** Тип по имени пользователя не угадывается.
6. **«Без релиза»**: `state = 'merged' AND release_tag IS NULL`. Это ещё не выпущенные изменения, а не ошибка.
7. **Тип автора не хранится в MR.** Он берётся из `actors` в момент запроса.

## 4. Классификация акторов

| `users.actor_type` (без учёта регистра и пробелов по краям) | `actor_type` | `classification_basis` |
|---|---|---|
| `human`, `ai_agent`, `unknown` | то же | `users.actor_type=<значение>` |
| поля нет, `null` или пустая строка | `unknown` | `default:missing_marking` |
| любое другое значение | `unknown` | `default:unrecognized_value users.actor_type=<значение>` |
| ручное решение | заданное | `manual_reclassification: <причина>` |

`unknown` является отдельной категорией и не объединяется ни с людьми, ни с агентами.

**Переклассификация** (`python -m etl.classify set|reset`) меняет только `actors` и добавляет строку в
`actor_classification_log` (старый тип, новый тип, причина, время). MR не меняются.
Ручное решение сохраняется при повторной загрузке и `--reload`, пока его не снимут командой `reset`.
Изменение маркировки в новом файле источника тоже записывается в журнал.
Переклассификация действует на весь период: отчёт за прошлый релиз пересчитается с новым типом.

Журнал и ручные решения хранятся только в БД. Если удалить файл `ai_share.db`, они будут потеряны.

## 5. Проверки качества

Выполняются до записи в БД. **Любое нарушение отменяет загрузку**, БД не меняется.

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
| `mr_author_exists` | автор существует |
| `project_refs_exist` | существуют проекты MR, релизов и `parent_id` |
| `mr_release_exists` | релиз с тегом существует |
| `release_tag_only_merged` | `release_tag` только у `merged` |
| `merged_at_matches_state` | `merged_at` заполнен только у `merged` и всегда у него |
| `merged_not_after_release` | `merged_at` не позже `released_at` |

Отчёт `data/dq_report.json` содержит SHA-256 источника и не содержит времени запуска, поэтому для одного файла он всегда одинаков.

## 6. Загрузка и пересчёт

* Один запуск выполняется одной транзакцией.
* Upsert по ключам: `actors.actor_id`, `projects.project_id`, `releases.tag`, `merge_requests(project_id, iid)`, `mr_changes(mr_id, file_path)`.
* Повторный запуск с тем же файлом не меняет ни одной строки, включая `meta.loaded_at`.
* Файл, пропавший из diff загружаемого MR, удаляется из `mr_changes`.
* MR, проект, релиз или пользователь, пропавший из нового файла, остаётся в БД, загрузчик выводит предупреждение.
* `--reload` очищает `mr_changes`, `merge_requests`, `releases`, `projects` и лишних акторов, затем загружает файл заново. Журнал и ручные решения сохраняются.
* Загружаются **все** MR. Статус, релиз и тип автора фильтрует расчётное ядро.
* Пересчёт за исторический период: загрузить нужный файл с `--reload` (или в отдельную БД через `--db`); `meta.source_sha256` показывает, по каким данным получены числа.

## 7. Что получает расчётное ядро

### `v_mr_lines`: одна строка на MR

`mr_id`, `mr_iid`, `project_id`, `project_path`, `group_path`, `title`, `author_id`, `author_username`,
`author_name`, `actor_type`, `role`, `state`, `release_tag`, `created_at`, `merged_at`, `files_count`,
`added_lines`, `removed_lines`, `changed_lines`.

### `v_file_changes`: одна строка на файл в MR

`mr_id`, `mr_iid`, `project_id`, `project_path`, `group_path`, `author_id`, `author_username`,
`actor_type`, `role`, `state`, `release_tag`, `merged_at`, `file_path`, `file_ext`,
`added_lines`, `removed_lines`, `changed_lines`.

`changed_lines = added_lines + removed_lines`. Суммы по двум представлениям совпадают.

### Служебные таблицы

* `meta(key, value)`: `source_file`, `source_sha256`, `contract_version`, `loaded_at`, `dq_status`, `dq_error_count`.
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
