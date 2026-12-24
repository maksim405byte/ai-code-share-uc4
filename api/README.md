# API UC-4 (FR-5) + UC-3

Запуск:

```bash
python -m etl.load                        # создаёт data/ai_share.db
uvicorn api.main:app --port 8000          # API
```

## UC-4 — AI Code Share

Эндпоинты:

- `GET /health` — liveness
- `GET /api/v1/meta` — версии и хеш датасета
- `GET /api/v1/ai-share?release=all&coverage=merged&measure=churn&group_by=project`
- `GET /api/v1/ai-share/trend`
- `GET /api/v1/ai-share/explain?release=all&coverage=merged&measure=churn&actor_type=ai_agent`
- `GET /api/v1/export/ai-share?release=v1.1.0&coverage=merged&measure=churn&format=csv`

Примеры:

```bash
curl -s http://localhost:8000/health
curl -s http://localhost:8000/api/v1/meta | python -m json.tool
curl -s "http://localhost:8000/api/v1/ai-share?release=all&coverage=merged&measure=churn&group_by=project" | python -m json.tool
curl -s "http://localhost:8000/api/v1/ai-share/explain?release=all&coverage=merged&measure=churn&actor_type=ai_agent" | python -m json.tool
curl -s "http://localhost:8000/api/v1/export/ai-share?release=v1.1.0&coverage=merged&measure=churn&format=csv"
```

## UC-3 — эффективность AI-агентов

Эндпоинты:

- `GET /api/v1/effectiveness` — отчёт по метрикам E1–E8 с группировкой
- `GET /api/v1/effectiveness/actors/{agent_id}` — профиль агента и сравнение с людьми/другими агентами
- `POST /api/v1/effectiveness/score` — расчёт скора по весам и порогам
- `GET /api/v1/effectiveness/explain` — детализация расчёта (MR, треды, пайплайны)
- `POST /api/v1/effectiveness/export?format=csv|xlsx|json` — экспорт скора
- `GET /api/v1/actors` — список акторов

Общие query-параметры (для `GET /effectiveness`, `/effectiveness/actors/{agent_id}`, `/effectiveness/explain`):

- `created_from`, `created_to` — ISO-даты
- `project_ids` — список int
- `author_ids` — список int
- `actor_types` — список строк (`ai_agent`, `human`, `unknown`)
- `roles` — список строк
- `group_by` — `author | actor_type | role | project`

`actor_types` в `GET /effectiveness/actors/{agent_id}` не принимается — профиль всегда про `agent_id`.
`thresholds` в `GET /effectiveness/actors/{agent_id}` — JSON-строка, напр. `{"E1":{"min_denominator":5}}`.
В `POST /effectiveness/score` и `POST /effectiveness/export` — объект `thresholds` в теле запроса.

`author_ids` в `GET /effectiveness/actors/{agent_id}` не принимается — профиль всегда про `agent_id`.

Примеры:

```bash
curl -s "http://localhost:8000/api/v1/effectiveness?group_by=actor_type" | python -m json.tool
curl -s "http://localhost:8000/api/v1/effectiveness/actors/42?weights=%7B%22E1%22%3A20%7D" | python -m json.tool
curl -s -X POST http://localhost:8000/api/v1/effectiveness/score \
  -H "Content-Type: application/json" \
  -d '{"weights":{"E1":20,"E2":15},"group_by":"actor_type"}' | python -m json.tool
curl -s "http://localhost:8000/api/v1/effectiveness/explain?group_by=actor_type&actor_type=ai_agent" | python -m json.tool
curl -s -X POST "http://localhost:8000/api/v1/effectiveness/export?format=csv" \
  -H "Content-Type: application/json" \
  -d '{"weights":{"E1":20,"E2":15},"group_by":"actor_type"}' -o effectiveness.csv
curl -s http://localhost:8000/api/v1/actors | python -m json.tool
```

Коды ошибок:

- `400` — некорректные параметры (`group_by`, `weights`, `format`, `ValueError` из сервиса)
- `404` — агент не найден (для `/effectiveness/actors/{agent_id}`)
- `422` — ошибка валидации FastAPI

Формат ошибки (для `400`/`404`): `{"code": "...", "message": "...", "details": {...}}`.

Контракт: `contracts/openapi.yaml`, `contracts/report.schema.json`, `contracts/effectiveness.schema.json`.

Фронт: `cd web && VITE_USE_API=true npm run dev`.