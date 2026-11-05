from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import audit, auth, matters, users, walls
from app.core.config import settings

app = FastAPI(
    title=f"{settings.APP_NAME} API",
    description="Matter-based legal document assistant — Phase 1: firms, users, matters, ethical walls.",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,  # needed for httpOnly auth cookies
    allow_methods=["*"],
    allow_headers=["*"],
)

for router in (auth.router, users.router, matters.router, walls.router, audit.router):
    app.include_router(router, prefix="/api")


@app.get("/api/health", tags=["health"])
async def health():
    return {"status": "ok"}
