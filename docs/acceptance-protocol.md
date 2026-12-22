# Протокол приёмки. Сценарий UC-4 «Отчёт по доле AI-кода»

Дата проверки: 23.12.2026

Команда проверки (из корня репозитория):

    py -m pytest tests/acceptance tests/unit/test_etl_load.py tests/unit/test_etl_dq.py tests/integration/test_etl_real_data.py

Проверяются расчётное ядро и загрузка данных. API, дашборд и экспорт этим протоколом не проверяются.

## Критерии UC-4 (ТЗ, раздел 7)

| № | Критерий | Чем проверено | Статус |
|---|---|---|---|
| 1 | Доли трёх категорий в сумме дают 100 % | test_shares_sum_to_100_and_groups_partition_total | выполнен |
| 2 | Состав учитываемых MR и способ измерения объёма определены в контракте | contracts/data-contract.v1.md | выполнен |
| 3 | По любому проценту можно восстановить список MR | test_percentage_can_be_traced_to_source_diffs | выполнен |

## Общие критерии (ТЗ, раздел 11)

| № | Критерий | Чем проверено | Статус |
|---|---|---|---|
| 1 | Корректность: значения совпадают с независимым эталоном | tests/acceptance/test_reference.py, test_breakdowns.py | выполнен |
| 2 | Полнота категорий | test_every_slice_matches_reference | выполнен |
| 3 | Атрибуция только по явной маркировке | test_bad_marking_never_becomes_ai_or_human, test_unmarked_bot_like_user_is_unknown | выполнен |
| 4 | Прослеживаемость до MR и файлов | test_percentage_can_be_traced_to_source_diffs | выполнен |
| 5 | Воспроизводимость: повторный расчёт и сбор не меняют данные | test_second_load_changes_nothing (два теста), test_repeated_collection_keeps_values, test_input_order_does_not_change_report | выполнен |
| 6 | Устойчивость к отсутствующим полям и неверным ссылкам | test_violation_is_detected, test_schema_violation_is_detected, test_empty_selection_is_no_data_not_crash | выполнен с оговоркой |
| 7 | Задокументированность: контракт, маркировка, спорные случаи | contracts/data-contract.v1.md | выполнен |

## Замечания

1. Бизнес-правило 7 (раздел 8), агрегация вложенных проектов на родительском уровне, не выполнено. Тест test_parent_group_includes_nested_projects помечен xfail.
2. Критерий 6 из раздела 11: при отсутствующем поле, пустом авторе или несуществующей ссылке загрузка отклоняется целиком, с отчётом о качестве данных, а не относит запись к «неизвестно». Аварийного завершения нет, но эту трактовку должна подтвердить команда.
