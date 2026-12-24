from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api.config import settings
from api.routers import ai_share, exports, health, metadata

app = FastAPI(title="AI Code Share API (UC-4)", version="1.0.0")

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