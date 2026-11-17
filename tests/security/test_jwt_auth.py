"""require_jwt: the Authorization header may carry 'Bearer <token>' (browsers) or the bare token, wrapped or not."""
import base64
import time

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from jose import jwt

from app.core.config import Settings
from app.security.jwt_auth import require_jwt

SECRET = b"a-test-secret-long-enough-for-hs512-signing-0123456789-0123456789"
PRE, POST = "pre-", "-post"


def raw_token() -> str:
    return jwt.encode({"sub": "u-1", "exp": int(time.time()) + 300}, SECRET, algorithm="HS512")


def wrapped(token: str) -> str:
    return PRE + base64.b64encode(token.encode()).decode() + POST


def client() -> TestClient:
    app = FastAPI()
    app.state.settings = Settings(_env_file=None, AUTH_ENABLED=True, JWT_ALGORITHM="HS512",
                                  JWT_SECRET=base64.urlsafe_b64encode(SECRET).decode().rstrip("="),
                                  TOKEN_PRE_ENCRYPTION_KEY=PRE, TOKEN_POST_ENCRYPTION_KEY=POST)

    @app.get("/claims")
    def claims(c: dict = Depends(require_jwt)) -> dict:
        return c

    return TestClient(app)


@pytest.mark.parametrize("header", [raw_token(), f"Bearer {raw_token()}", f"bearer  {raw_token()}",
                                    wrapped(raw_token()), f"Bearer {wrapped(raw_token())}"])
def test_bare_and_bearer_tokens_are_accepted(header):
    resp = client().get("/claims", headers={"Authorization": header})
    assert resp.status_code == 200 and resp.json()["sub"] == "u-1"


@pytest.mark.parametrize("header", ["Bearer", "Bearer not-a-jwt", "Basic abc"])
def test_bad_tokens_are_401(header):
    assert client().get("/claims", headers={"Authorization": header}).status_code == 401
