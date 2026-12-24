from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.config import settings
from api.routers import (
    actors,
    ai_share,
    effectiveness,
    exports,
    exports_effectiveness,
    health,
    metadata,
)

app = FastAPI(title="AI Code Share API (UC-4 + FR-4)", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(health.router)
app.include_router(metadata.router, prefix=settings.api_prefix)
app.include_router(ai_share.router, prefix=settings.api_prefix)
app.include_router(exports.router, prefix=settings.api_prefix)
app.include_router(actors.router, prefix=settings.api_prefix)
app.include_router(effectiveness.router, prefix=settings.api_prefix)
app.include_router(exports_effectiveness.router, prefix=settings.api_prefix)
