"""add_cors: only the configured browser origins get CORS headers; none configured = no CORS at all."""
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.security.cors import add_cors, allowed_origins

WEB_APP = "http://localhost:4200"
PREFLIGHT = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}


def client(origins: str) -> TestClient:
    app = FastAPI()
    add_cors(app, Settings(_env_file=None, CORS_ALLOW_ORIGINS=origins))

    @app.post("/v1/orchestrate")
    def orchestrate() -> dict:
        return {}

    return TestClient(app)


def preflight(origins: str, origin: str):
    return client(origins).options("/v1/orchestrate", headers={"Origin": origin, **PREFLIGHT})


def test_origins_are_split_on_commas():
    settings = Settings(_env_file=None, CORS_ALLOW_ORIGINS=f" {WEB_APP}, ,https://staging.test ")
    assert allowed_origins(settings) == [WEB_APP, "https://staging.test"]


def test_configured_origin_passes_the_preflight():
    resp = preflight(WEB_APP, WEB_APP)
    assert resp.status_code == 200 and resp.headers["access-control-allow-origin"] == WEB_APP


def test_other_origin_gets_no_allow_header():
    assert "access-control-allow-origin" not in preflight(WEB_APP, "https://other.test").headers


def test_no_origins_configured_means_no_cors():
    assert "access-control-allow-origin" not in preflight("", WEB_APP).headers
