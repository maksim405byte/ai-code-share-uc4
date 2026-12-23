# Ядро У2 для UC-4

Расчётные функции принимают нормализованные записи на Python 3.11+ и возвращают словари, пригодные для сериализации в JSON. Для чтения базы У1 используется отдельный адаптер [`core.repository`](repository.py).

## Входные модели

| Модель | Обязательные поля | Необязательные поля |
|---|---|---|
| [`NormalizedMR`](models.py) | `project_id: int`, `iid: int`, `state: str` со значением `opened`, `closed` или `merged`, `added_lines: int`, `removed_lines: int` | `actor_type: str`, `release_tag: str`, `group_path: str`, `author_id: int`, `role: str`, `merged_at: datetime`, `title: str`, `author_name: str`, `mr_id: int`. Все допускают `None`. |
| [`NormalizedFileChange`](models.py) | `project_id: int`, `iid: int`, `file_path: str`, `added_lines: int`, `removed_lines: int` | — |
| [`NormalizedRelease`](models.py) | `tag: str`, `released_at: datetime` | — |
| [`ReportContext`](models.py) | `contract_version: str`, `dataset_sha256: str`, `calculated_at: datetime` | Сам объект необязателен. При передаче нужны все три поля. |
| [`ScopeParams`](scopes.py) | — | `coverage`, `release_tags`, `project_ids`, `group_paths`, `author_ids`, `roles`, `mr_keys`, `merged_from`, `merged_to`. |

Ключ MR — `(project_id, iid)`. Необязательный `mr_id` сохраняет глобальный идентификатор из источника. Ключ файла — `(project_id, file_path)`, ключ файлового изменения — `(project_id, iid, file_path)`. Счётчики строк целые и неотрицательные. Если переданы файловые изменения, для каждого входного MR ядро сверяет отдельно сумму добавленных и сумму удалённых строк. Дубли MR, дубли файловых изменений и ссылки на отсутствующий MR приводят к `ValueError`, включая записи за пределами выбранного среза.

Все входные даты должны быть timezone-aware. Ядро нормализует их в UTC. `dataset_sha256` содержит 64 шестнадцатеричные цифры и сериализуется в нижнем регистре. `contract_version` — непустой идентификатор входного контракта от У1.

## Метрики и доли

| Метрика | Значение |
|---|---|
| M1, `churn` | Сумма `added_lines + removed_lines`. |
| M2, `added` | Сумма `added_lines`. |
| M3, `mr_count` | Количество уникальных `(project_id, iid)`. |
| M4, `unique_files` | Количество уникальных `(project_id, file_path)` с положительным суммарным churn в срезе. Категория затрагивает файл при положительном churn её собственных изменений этого файла. |

Атрибуция идёт по типу автора MR. Точные значения `ai_agent` и `human` сохраняются, остальные значения и пропуски относятся к `unknown`. `changes_count` источника в расчёте строк не используется.

Доли выражены в процентах без промежуточного округления. Для M1–M3 знаменатель — значение выбранной меры по всем категориям соответствующего среза или группы. `categories.*.share` — доля внутри группы, `share_of_slice` — вклад всей группы в срез. При нулевом знаменателе доля равна `null`.

Для M4 знаменатель — число уникальных затронутых файлов. Один файл может входить в числители нескольких категорий. `combinations` образуют непересекающиеся множества файлов с точным набором категорий, `mixed_file_count` считает файлы с двумя или тремя категориями. По согласованному правилу файлы с нулевым суммарным churn в выбранном срезе исключаются из результата и знаменателя. В детализации файла, вошедшего в расчёт, сохраняются также его отдельные записи с нулевым churn.

## Срезы и группировки

- `coverage="merged"` по умолчанию отбирает смердженные MR. `"all"` позволяет учитывать записи всех состояний.
- Релизная группа смердженного MR определяется по `release_tag` независимо от проекта. Смердженный MR без тега относится к `unreleased`. Для несмердженного MR ключ релиза равен `None` независимо от тега.
- Фильтры `release_tags`, `project_ids`, `group_paths`, `author_ids`, `roles` и `mr_keys` принимают кортежи. Между полями действует И, между значениями одного поля — ИЛИ. Значение фильтра `None` оставляет поле без ограничения, пустой кортеж исключает все записи. `None` внутри кортежа сопоставляется с отсутствующим значением измерения, где оно допустимо.
- `merged_from` включается, `merged_to` исключается. Можно задать только одну границу. MR без `merged_at` исключаются при любой заданной границе, включая режим `all`.
- `group_by` поддерживает `release`, `project`, `project_group`, `author`, `role`, `mr`, `file` и `extension`, либо `None`. Ключ группировки `extension` — последний суффикс пути в нижнем регистре без точки или `null`. В отчёте ключи MR и файла сериализуются как объекты с `project_id` и `iid` или `file_path` соответственно.
- `file` и `extension` применимы к M1 и M2 и требуют файловых изменений. Их `mr_count` уникален внутри группы. Один MR может войти в несколько групп. M4 возвращает собственные сочетания категорий и файловую детализацию.

## Публичные функции и результаты

Все функции возвращают `dict[str, Any]`. В таблице `records` — `Iterable[NormalizedMR]`, `file_changes` — `Iterable[NormalizedFileChange]`, `releases` — `Iterable[NormalizedRelease]`, `context` — `ReportContext | None`. Параметры после `*` передаются по имени.

| Модуль и сигнатура | Результат и схема |
|---|---|
| `core.metrics.compute_share(records, *, metric="M1", scope=ScopeParams(), group_by=None, file_changes=None, context=None)` | `meta`, `totals`, `groups`, `trace` с числами входных и выбранных MR. [Корень схемы](../contracts/report.schema.json) |
| `core.metrics.compute_file_share(records, *, file_changes, scope=ScopeParams(), context=None)` | M4, `file_count`, `categories`, `combinations`, `mixed_file_count` и `files` с источниками изменений. [`$defs/file_share`](../contracts/report.schema.json#/$defs/file_share) |
| `core.metrics.compare_coverage(records, *, metric="M1", scope=ScopeParams(), group_by=None, file_changes=None, context=None)` | Пара полных отчётов `merged` и `all` с теми же остальными фильтрами и контекстом. Поддерживает M1–M4. [`$defs/coverage_comparison`](../contracts/report.schema.json#/$defs/coverage_comparison) |
| `core.trace.explain(records, *, file_changes, metric="M1", scope=ScopeParams(), group_by=None, actor_type=None, context=None)` | `numerator`, `denominator`, `share`, `groups` и строки `rows`. `actor_type` ограничивает строки и числитель. Знаменатель учитывает все категории. Для M1–M2 строка соответствует файловому изменению, для M3 — MR со списком файлов. [`$defs/explain`](../contracts/report.schema.json#/$defs/explain) |
| `core.reports.build_release_report(records, *, release_tag, file_changes, scope=ScopeParams(), top_n=10, context=None)` | M1 для тега или `unreleased`, разбивки, топ файлов и список MR. Тег пересекается с фильтром релизов. `top_n=None` возвращает все файлы. [`$defs/release_report`](../contracts/report.schema.json#/$defs/release_report) |
| `core.reports.build_trend(records, releases, *, scope=ScopeParams(), context=None)` | Точки M1 по датам релизов, затем `unreleased`. Охват всегда `merged`, остальные фильтры сохраняются. Пустые точки имеют нулевой объём и доли `null`. Дельта AI в процентных пунктах относится к предыдущей точке и равна `null`, если отсутствует одна из долей. [`$defs/trend`](../contracts/report.schema.json#/$defs/trend) |
| `core.metadata.build_report_run(report: Mapping[str, Any], *, context=None)` | Черновая запись с типом отчёта, охватом, копией `meta` и специфичными параметрами (`release_tag` или `actor_type`). Для сравнения передаётся один из вложенных отчётов. [`$defs/report_run`](../contracts/report.schema.json#/$defs/report_run) |

`meta.metric_version` версии `1.0.0` относится к метрикам. `meta.report_schema_version` версии `0.1.0` относится к формату отчёта. Поля `contract_version`, `dataset_sha256` и `calculated_at` появляются только из явного контекста. `build_report_run` наследует переданный ранее контекст или принимает его при формировании записи. Расхождение с уже переданными значениями вызывает `ValueError`. Системное время и идентификатор записи ядро не генерирует.

## Пример вызовов

```python
from datetime import datetime, timezone

from core.metadata import build_report_run
from core.metrics import compare_coverage, compute_file_share, compute_share
from core.models import NormalizedFileChange, NormalizedMR, NormalizedRelease, ReportContext
from core.reports import build_release_report, build_trend
from core.scopes import ScopeParams
from core.trace import explain

timestamp = datetime(2026, 3, 10, 12, 0, tzinfo=timezone.utc)
# Демонстрационный хеш. В интеграции передаётся SHA-256 исходных данных от У1.
context = ReportContext("input-v1", "ab" * 32, timestamp)
mrs = [NormalizedMR(10, 1, "merged", 7, 3, "ai_agent", "v2", merged_at=timestamp)]
changes = [NormalizedFileChange(10, 1, "src/main.py", 7, 3)]
releases = [NormalizedRelease("v2", timestamp)]
scope = ScopeParams(project_ids=(10,), merged_from=timestamp)

share = compute_share(mrs, metric="M2", scope=scope, context=context)
file_share = compute_file_share(mrs, file_changes=changes, scope=scope, context=context)
comparison = compare_coverage(mrs, metric="M4", file_changes=changes, scope=scope, context=context)
trace = explain(mrs, file_changes=changes, actor_type="ai_agent", scope=scope, context=context)
release = build_release_report(mrs, release_tag="v2", file_changes=changes, scope=scope, context=context)
trend = build_trend(mrs, releases, scope=scope, context=context)
run = build_report_run(comparison["merged"])
```

## Подключение SQLite для У3

`SQLiteRepository(path: str | Path).read_snapshot(*, calculated_at: datetime | None = None) -> RepositorySnapshot` читает `v_mr_lines`, `v_file_changes`, `releases` и, при запросе контекста, `meta` из существующей базы У1 в одной транзакции только для чтения. Снимок содержит кортежи `mrs`, `file_changes` и `releases` и поле `context`. Для вычислений с актуальной классификацией акторов следует прочитать новый снимок.

Передайте timezone-aware время расчёта из сервиса У3, чтобы получить `ReportContext` с версией входного контракта и SHA-256 исходных данных. При пропуске времени `context` равен `None`. Если запросили контекст, а нужных полей нет в `meta`, адаптер вернёт `ValueError`. Отсутствующая база вызывает `sqlite3.OperationalError`. Состав представлений описан в [контракте У1](../contracts/data-contract.v1.md#7-что-получает-расчётное-ядро).

```python
from datetime import datetime, timezone

from core.metrics import compute_share
from core.reports import build_trend
from core.repository import SQLiteRepository
from core.scopes import ScopeParams

# Путь к базе, подготовленной У1. Время передаёт вызывающий сервис.
snapshot = SQLiteRepository("data/ai_share.db").read_snapshot(calculated_at=datetime.now(timezone.utc))
scope = ScopeParams(coverage="all", project_ids=(101,))

share = compute_share(
    snapshot.mrs, group_by="extension", file_changes=snapshot.file_changes,
    scope=scope, context=snapshot.context,
)
trend = build_trend(snapshot.mrs, snapshot.releases, scope=scope, context=snapshot.context)
assert trend["meta"]["scope"]["coverage"] == "merged"
```

## Что передаёт У1

- Уникальные нормализованные MR со статусом, суммами строк, типом автора, проектом и релизным тегом. Для фильтрации по времени нужен `merged_at`. Для подписей и дополнительных разрезов передаются метаданные автора, группы проекта и название MR. Для трассировки исходного идентификатора передаётся `mr_id`.
- Файловые изменения, покрывающие все переданные MR, с путями и раздельными счётчиками добавлений и удалений. MR с нулевыми итогами допустимо передавать без файловых записей.
- Для тренда — каталог с уникальным тегом на релиз и `released_at`. Для каждого тега, попавшего в расчёт, требуется запись каталога. Группа `unreleased` формируется в ядре.
- Версию нормализованного входного контракта и SHA-256 точных байтов исходной выгрузки. Время расчёта передаёт вызывающий компонент. Формат хранения, идентификаторы и жизненный цикл `report_runs` подлежат согласованию с У1 и У3.

## Тесты

Из корня репозитория установить зависимости в виртуальном окружении Python 3.11+ и запустить unit- и интеграционные тесты. Интеграционные тесты создают SQLite во временной директории.

```sh
python3.11 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt pytest
.venv/bin/python -m pytest
.venv/bin/python -m json.tool contracts/report.schema.json > /dev/null
```

# FR-4 / UC-3. Черновой контракт расчёта эффективности

У1 передаёт нормализованный снимок MR, тредов и результатов проверок. У3 передаёт фильтры и измерение группировки, получает словарь для сериализации в JSON. Расчёт выполняется в памяти по входным записям.

## Входные модели

Все модели определены в [core.effectiveness_models](effectiveness_models.py).

| Модель | Поля |
|---|---|
| `EffectivenessMR` | `project_id: int`, `iid: int`, `state: Literal["opened", "closed", "merged"]`, `created_at: datetime`, `author_id: int \| None = None`, `actor_type: str \| None = None`, `role: str \| None = None`, `release_tag: str \| None = None`. |
| `DiscussionThread` | `mr_key: MRKey`, `discussion_id: str`, `notes: tuple[DiscussionNote, ...]`. Один объект соответствует одному обсуждению. |
| `DiscussionNote` | `system: bool`, `resolvable: bool`, `resolved: bool`, `resolved_by: int \| None = None`. У1 передаёт ID из `resolved_by.id` при наличии известного актора. |
| `PipelineResult` | `mr_key: MRKey`, `lint: CheckStatus = "missing"`, `tests: CheckStatus = "missing"`, `sast: CheckStatus = "missing"`. `CheckStatus = Literal["success", "failed", "missing", "not_configured"]`. |
| `EffectivenessScope` | `created_from: datetime \| None`, `created_to: datetime \| None`, `project_ids: tuple[int, ...] \| None`, `author_ids: tuple[int \| None, ...] \| None`, `actor_types: tuple[ActorCategory, ...] \| None`, `roles: tuple[str \| None, ...] \| None`. По умолчанию каждое поле равно `None`. |

У MR ключ `(project_id, iid)`, у треда ключ `(mr_key, discussion_id)`, у итогового pipeline ключ совпадает с ключом MR. При дубле ключа или ссылке на MR вне переданного набора ядро возвращает `ValueError` до применения фильтров. Срез включает все три состояния MR.

Период отбирает когорту по времени создания MR в интервале `[created_from, created_to)`. Даты с часовым поясом приводятся к UTC. Каждую границу можно опустить, равные границы дают пустой срез. Значения внутри одного фильтра объединяются по ИЛИ, разные фильтры по И. У фильтра `None` означает отсутствие ограничения, пустой кортеж исключает все записи. В фильтрах `author_ids` и `roles` элемент `None` выбирает пропуски.

## Публичная функция и результат

```python
# core.effectiveness
compute_effectiveness(
    records: Iterable[EffectivenessMR],
    *,
    discussions: Iterable[DiscussionThread] = (),
    pipelines: Iterable[PipelineResult] = (),
    scope: EffectivenessScope = EffectivenessScope(),
    group_by: EffectivenessGroupBy | None = None,
) -> EffectivenessReport
```

`EffectivenessReport` содержит `group_by`, `totals` для всего среза и список `groups`. У `totals` и каждой группы есть `mr_count` и словарь `metrics` с ключами E1–E8. Группа дополнительно содержит `key`. На вызов задаётся одно измерение `author`, `actor_type`, `role` или `project`. При `group_by=None` и при пустом срезе `groups` пуст. Для выбранного измерения возвращаются присутствующие в срезе группы, ключи сортируются по возрастанию, `null` в конце. Ключ автора или роли при отсутствии данных равен `null`. Ключ для неизвестного типа актора равен `"unknown"`.

Каждая метрика содержит целочисленные `numerator` и `denominator`, долю `value` от 0 до 1 и счётчики `coverage`. При нулевом знаменателе `value` равен `null`. В каждой группе и в итогах доля вычисляется из суммарных счётчиков соответствующих наблюдений.

| Метрика | Числитель / знаменатель | Ключи `coverage` |
|---|---|---|
| E1 | MR в состоянии `merged` / все MR | `opened`, `closed`, `merged` |
| E2 | MR с релизным тегом / все MR | `opened`, `closed`, `merged`, `released` |
| E3 | MR в состоянии `closed` / все MR | `opened`, `closed`, `merged` |
| E4 | Неразрешённые треды / учитываемые треды | `excluded`, `resolved`, `unresolved` |
| E5 | Треды, разрешённые автором MR / все разрешённые треды | `self`, `other`, `unknown` |
| E6 | Успешные lint / выполненные lint | `success`, `failed`, `missing`, `not_configured` |
| E7 | Успешные tests / выполненные tests | `success`, `failed`, `missing`, `not_configured` |
| E8 | Успешные SAST / выполненные SAST | `success`, `failed`, `missing`, `not_configured` |

Для E4 сумма счётчиков покрытия даёт число переданных тредов по выбранным MR, для E5 — число разрешённых. Покрытие каждой проверки суммируется до количества выбранных MR. Срез без тредов даёт нулевое покрытие E4 и E5. Из тредов в снимке невозможно вывести полноту их выгрузки.

## Допущения для согласования с У1 и У3

- **Состояние и релиз.** Период определяет только когорту MR. Для выбранного MR берётся состояние и релизный тег из снимка, независимо от даты слияния, релиза, обсуждения или запуска проверок. E3 использует состояние `closed`. По контракту У1 наличие релизного тега у `merged` означает попадание в релиз. Без тега MR считается невыпущенным. У1 проверяет соответствие тегов каталогу релизов. Ядро проверяет состояние MR и отвергает пустые и зарезервированные теги `all` и `unreleased`.
- **Учитываемые треды.** Из обсуждения берутся только заметки с `system=False` и `resolvable=True`. Если таких заметок нет, тред исключается. Если хотя бы одна из них открыта, весь тред считается неразрешённым. Это же правило применяется к треду из одной пользовательской заметки. Порядок заметок и число ответов на вес треда не влияют.
- **Самостоятельность.** У полностью разрешённого треда все учитываемые заметки должны указывать одного известного resolver. Для E5 его ID сравнивается с ID автора MR. Отсутствующий автор, пропущенный resolver хотя бы у одной заметки или разные resolver дают категорию `unknown` в покрытии E5. Такой разрешённый тред входит в знаменатель E5.
- **Атрибуция.** Треды и проверки наследуют разрезы автора и проекта MR. Служебный ID `0` из черновика контракта У1 приводится к `None` для автора и resolver. У MR без автора тип считается `unknown`, роль отсутствует. У известного автора без явного типа сохраняются ID и роль, а тип считается `unknown`.
- **Pipeline.** У1 передаёт максимум один итоговый результат на MR. Если в источнике появятся повторы или перезапуски, правило выбора итоговой записи нужно согласовать до интеграции. Запись pipeline целиком может отсутствовать, тогда все три проверки считаются `missing`. У1 передаёт `not_configured`, когда есть явный признак отсутствия настройки. Выполненными считаются только `success` и `failed`. Общий статус pipeline на отдельные проверки не распространяется.

Имена полей исходной выгрузки с одним `mr_iid` следует сопоставить с полным ключом MR на стороне У1. Публичный формат ядра использует полный ключ и сохраняет дроби и покрытие для вывода в У3.
