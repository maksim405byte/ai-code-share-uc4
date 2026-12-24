# API UC-4 (FR-5)

Запуск:

```bash
python -m etl.load                        # создаёт data/ai_share.db
uvicorn api.main:app --port 8000          # API
```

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

Контракт: `contracts/openapi.yaml`, `contracts/report.schema.json`.

Фронт: `cd web && VITE_USE_API=true npm run dev`.