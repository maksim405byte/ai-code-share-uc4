# Отчёт UC-4

Из каталога `web` на Node.js 22.18+ или 24:

```sh
npm ci
npm run dev
```

Открыть http://localhost:5173. Проверки — `npm test` и `npm run build`.

По умолчанию используются файлы из `public/demo`. Это снимки результатов
`compute_share` и `build_trend` на данных У1, сверенные с main (`0413170`).
Для подписей и детализации использованы представления v_mr_lines и
v_file_changes. Доли уже выражены в процентах. Клик по карточке, сегменту
или строке открывает файлы. График всегда показывает M1 для merged.
У невлитых MR нет релиза, поэтому «Все MR» расширяет только срез «Все релизы».
При подсчёте MR группировки по файлам и расширениям недоступны в ядре.

## Сверка демо с ядром

Из корня репозитория после установки зависимостей из `requirements.txt`
запустите `python -m unittest web.test.test_demo`. Проверка создаёт временную
БД из исходного JSON и сравнивает с ядром итоги и разбивки всех 27 срезов,
динамику, метаданные и строки детализации. Локальная БД не меняется.

## Подключение У3

`VITE_USE_API=true npm run dev` переключает клиент на /api/v1.
Vite проксирует /api на 127.0.0.1:8000. Другой префикс задаётся в VITE_API_BASE.
Экспорт CSV, XLSX и JSON доступен только в режиме API.

OpenAPI в main пока пуст. Перед приёмкой сверить в src/api/client.ts:

- GET /ai-share с coverage, release, measure, group_by. Для author и mr нужны
  actor_type и label, для mr также author, для author — role. Для project
  label содержит путь проекта. Базовые группы ядра этих подписей не содержат.
- GET /ai-share/trend возвращает points, /meta — metric_version,
  contract_version, dataset_sha256.
- GET /ai-share/explain принимает фильтры с actor_type либо group_by
  и group_key в JSON. В rows нужны iid и файлы с churn_lines и added_lines.
- GET /export/ai-share принимает те же фильтры и format. Сверить выгрузки
  с экраном по v1.1.0 и unreleased после подключения сервера.
- TODO(У4, согласовать с У1/matvey08): demo/meta.json всё ещё с contract_version
  1.0.0, из-за чего падает web/test/test_demo.py::DemoTest::test_trend_and_sources;
  обновить демо-метаданные до 1.1.0.
