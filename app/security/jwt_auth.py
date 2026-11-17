from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import Depends, HTTPException, Request
# from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.security import APIKeyHeader

from app.core.config import Settings
from app.api.schemas import OrchestrateRequest
from app.security.token_decrypt import TokenDecryptError, decrypt_bearer_token
from jose import JWTError, jwt


_auth_header = APIKeyHeader(name="Authorization", auto_error=False)


class AuthError(HTTPException):
    def __init__(self, message: str = "Unauthorized") -> None:
        super().__init__(status_code=401, detail=message,headers={"WWW-Authenticate": "Authorization"})

import base64

def _b64url_decode(s: str) -> bytes:
    s = s.strip()
    s += "=" * (-len(s) % 4)  # add padding
    return base64.urlsafe_b64decode(s.encode("utf-8"))

def _get_verify_key(settings: Settings):
    alg = (settings.jwt_algorithm or "").upper()

    if alg.startswith("HS"):
        if not settings.jwt_secret:
            raise RuntimeError("JWT_SECRET is required for HS* algorithms")

        # if settings.jwt_secret_is_base64url:
        return _b64url_decode(settings.jwt_secret)  # <-- bytes key
        # return settings.jwt_secret  # <-- plain string key

    if alg.startswith("RS"):
        if not settings.jwt_public_key:
            raise RuntimeError("JWT_PUBLIC_KEY is required for RS* algorithms")
        return settings.jwt_public_key

    raise RuntimeError(f"Unsupported JWT_ALGORITHM: {settings.jwt_algorithm}")



def verify_jwt_token(settings: Settings, token: str) -> Dict[str, Any]:
    """
    Verify JWT signature + standard claims.
    """
    key = _get_verify_key(settings)
    options = {
        "verify_signature": True,
        "verify_exp": True,
        "verify_nbf": True,
        "verify_iat": False,
        "verify_aud": bool(settings.jwt_audience),
        "verify_iss": bool(settings.jwt_issuer),
    }
    # print(token)
    # print(key)
    try:
        claims = jwt.decode(
            token,
            key,
            algorithms=[settings.jwt_algorithm],
            audience=settings.jwt_audience,
            issuer=settings.jwt_issuer,
            options=options,
            # leeway=int(settings.jwt_leeway_seconds or 0),
        )
        if not isinstance(claims, dict):
            raise AuthError("Invalid token claims")
        return claims
    except JWTError:
        raise AuthError("Invalid or expired token")


def _strip_bearer(value: str) -> str:
    """The token without an optional 'Bearer ' scheme: browsers send 'Bearer <token>', other clients the bare token."""
    parts = value.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return value.strip()


def _maybe_match(value_from_req: Optional[str], value_from_claim: Optional[Any]) -> bool:
    if value_from_claim is None:
        return True  # nothing to match
    if value_from_req is None:
        return False
    return str(value_from_req) == str(value_from_claim)


def require_jwt(
    request: Request,
    token: str | None = Depends(_auth_header),
) -> Dict[str, Any]:
    """
    FastAPI dependency: validates JWT and stores claims on request.state.
    """
    settings: Settings = request.app.state.settings
    if not settings.auth_enabled:
        request.state.jwt_claims = None
        return {}
    if not token:
        raise AuthError("Missing Authorization token")

    # Decrypt wrapper token -> raw JWT BEFORE verifying
    try:
        raw_jwt = decrypt_bearer_token(settings, _strip_bearer(token))
    except TokenDecryptError:
        # Avoid leaking internal error details.
        raise AuthError("Invalid token")

    claims = verify_jwt_token(settings, raw_jwt)
    # print(claims)
    request.state.jwt_claims = claims
    return claims


def require_jwt_for_orchestrate(
    req: OrchestrateRequest,
    request: Request,
    claims: Dict[str, Any] = Depends(require_jwt),
) -> Dict[str, Any]:
    """
    Adds optional enforcement that OrchestrateRequest fields match JWT claims.
    """
    settings: Settings = request.app.state.settings

    if not settings.auth_enabled:
        return {}
    if settings.jwt_enforce_request_match:
        claim_org = claims.get("employer_id") or claims.get("org") or claims.get("tenant_id")
        claim_user = claims.get("sub") or claims.get("user_id")
        claim_role = claims.get("role")

        if not _maybe_match(req.employer_id, claim_org):
            raise AuthError("Token org_id does not match request org_id")
        if not _maybe_match(req.user_id, claim_user):
            raise AuthError("Token user does not match request user_id")
        if not _maybe_match(req.role, claim_role):
            raise AuthError("Token role does not match request role")

    return claims
