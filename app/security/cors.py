from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import Settings


def allowed_origins(settings: Settings) -> list[str]:
    """CORS_ALLOW_ORIGINS split on commas, blanks dropped."""
    return [origin.strip() for origin in settings.cors_allow_origins.split(",") if origin.strip()]


def add_cors(app: FastAPI, settings: Settings) -> None:
    """Let the configured browser origins call the HTTP endpoints. No origins configured = no CORS headers."""
    origins = allowed_origins(settings)
    if not origins:
        return
    # The web app authenticates with the Authorization header, not cookies, so credentials stay off.
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_methods=["*"], allow_headers=["*"],
                       expose_headers=["Content-Disposition"])
