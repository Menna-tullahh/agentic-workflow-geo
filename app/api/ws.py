# app/api/ws.py
from __future__ import annotations

import json
import uuid
from typing import Any, Dict, Optional

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.api.schemas import OrchestrateRequest, OrchestrateResponse
from app.core.config import Settings
from app.memory.manager import StateMemoryManager
from app.orchestrator.audit_sink import FileAuditSink
from app.orchestrator.graph import build_orchestrator
from app.orchestrator.state import build_initial_state, state_get
from app.orchestrator.wizard_view import build_wizard_progress_view

# Reuse your auth building blocks (same behavior as HTTP route)
from app.security.jwt_auth import AuthError, verify_jwt_token  # type: ignore
from app.security.token_decrypt import TokenDecryptError, decrypt_bearer_token


router = APIRouter(prefix="/v1/ws", tags=["orchestrator-ws"])


def _maybe_match(value_from_req: Optional[str], value_from_claim: Optional[Any]) -> bool:
    # Same semantics as jwt_auth._maybe_match (kept local to avoid importing "private" helper)
    if value_from_claim is None:
        return True
    if value_from_req is None:
        return False
    return str(value_from_req) == str(value_from_claim)


def _extract_bearer_token_from_header(authorization: Optional[str]) -> str:
    """
    Expect: 'Bearer <token>'
    Returns '<token>' or raises AuthError
    """
    if not authorization:
        raise AuthError("Missing Authorization Bearer token")
    parts = authorization.strip().split()
    if len(parts) != 2 or parts[0].lower() != "bearer":
        raise AuthError("Missing Authorization Bearer token")
    return parts[1]

def _get_wrapped_token_from_ws(websocket: WebSocket) -> Optional[str]:
    """
    Priority:
    1) Authorization header (non-browser clients): "Bearer <wrapped>"
    2) Query param (browser clients): ?access_token=<wrapped>
    Returns the wrapped token string or None.
    """
    auth = websocket.headers.get("Authorization")
    if auth:
        return _extract_bearer_token_from_header(auth)

    token_qs = websocket.query_params.get("access_token")
    if token_qs:
        return token_qs

    return None


def ws_require_jwt_for_orchestrate(
    settings: Settings,
    req: OrchestrateRequest,
    authorization_header: Optional[str],
) -> Dict[str, Any]:
    """
    WebSocket equivalent of:
      require_jwt -> decrypt_bearer_token -> verify_jwt_token
      + (optional) require_jwt_for_orchestrate request↔claims match
    """
    if not settings.auth_enabled:
        return {}

    wrapped = authorization_header
    if not wrapped:
        raise AuthError("Missing Authorization Bearer token")
    # Decrypt wrapper token -> raw JWT BEFORE verifying (same as require_jwt)
    try:
        raw_jwt = decrypt_bearer_token(settings, wrapped)
    except TokenDecryptError:
        raise AuthError("Invalid token")

    claims = verify_jwt_token(settings, raw_jwt)

    # Optional enforcement that request fields match token claims (same as require_jwt_for_orchestrate)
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


@router.websocket("/orchestrate")
async def ws_orchestrate(websocket: WebSocket) -> None:
    """
    WebSocket equivalent of POST /v1/orchestrate.

    Client sends (per message): JSON matching OrchestrateRequest
    Server returns: JSON matching OrchestrateResponse
    Auth: Enforced via Authorization header in the WebSocket handshake.
    """
    await websocket.accept()

    await websocket.send_text(
        json.dumps(
            {
                "type": "connected",
                "connection_id": str(uuid.uuid4()),
            }
        )
    )

    try:
        while True:
            raw = await websocket.receive_text()

            # IDs for this exchange (keep stable even if parsing fails)
            request_id = str(uuid.uuid4())
            trace_id = str(uuid.uuid4())

            # Parse JSON
            try:
                payload = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_text(
                    OrchestrateResponse(
                        request_id=request_id,
                        trace_id=trace_id,
                        response_text="",
                        intent={},
                        command={},
                        wizard=None,
                        error="Invalid JSON",
                    ).model_dump_json()
                )
                continue

            # Validate schema (Pydantic)
            try:
                req = OrchestrateRequest.model_validate(payload)
            except Exception as e:
                await websocket.send_text(
                    OrchestrateResponse(
                        request_id=request_id,
                        trace_id=trace_id,
                        response_text="",
                        intent={},
                        command={},
                        wizard=None,
                        error=f"Invalid OrchestrateRequest schema: {str(e)}",
                    ).model_dump_json()
                )
                continue

            # App deps
            settings: Settings = websocket.app.state.settings
            module_registry = websocket.app.state.module_registry
            memory_mgr: StateMemoryManager = websocket.app.state.state_memory_manager

            # Authorization from WS handshake headers
            # --- AUTH ENFORCEMENT (STRICT) ---
            try:
                wrapped_token = _get_wrapped_token_from_ws(websocket)

                _claims = ws_require_jwt_for_orchestrate(
                    settings=settings,
                    req=req,
                    authorization_header=wrapped_token,
                )

            except AuthError as e:
                await websocket.send_text(
                    OrchestrateResponse(
                        request_id=request_id,
                        trace_id=trace_id,
                        response_text="",
                        intent={},
                        command={},
                        wizard=None,
                        error=str(getattr(e, "detail", "Unauthorized")),
                    ).model_dump_json()
                )
                await websocket.close(code=4401)
                return

            # --- AUTH ENFORCEMENT (STRICT) ---
            try:
                _claims = ws_require_jwt_for_orchestrate(settings, req, wrapped_token)

            except AuthError as e:
                # Mirror HTTP: unauthorized -> error
                await websocket.send_text(
                    OrchestrateResponse(
                        request_id=request_id,
                        trace_id=trace_id,
                        response_text="",
                        intent={},
                        command={},
                        wizard=None,
                        error=str(getattr(e, "detail", "Unauthorized")),
                    ).model_dump_json()
                )
                # Close the socket so client must reconnect with valid auth
                await websocket.close(code=4401)
                return
            except Exception as e:
                # await websocket.send_text(
                #     OrchestrateResponse(
                #         request_id=request_id,
                #         trace_id=trace_id,
                #         response_text="",
                #         intent={},
                #         command={},
                #         wizard=None,
                #         error=f"Auth failure: {repr(e)}",
                #     ).model_dump_json()
                # )
                print(e)
                await websocket.close(code=4401)
                return

            # Thread id + memory (same as HTTP)
            thread_id = memory_mgr.build_thread_id(
                employer_id=req.employer_id,
                user_id=req.user_id,
                channel=req.channel,
                conversation_id=req.conversation_id,
            )
            state_memory = memory_mgr.load(thread_id)

            # Build initial state (same as HTTP)
            initial_state = build_initial_state(
                message=req.message,
                employer_id=req.employer_id,
                user_id=req.user_id,
                role=req.role,
                timezone=req.timezone,
                locale=req.locale,
                # Forwarded as-is, like the HTTP route does: the GeoInTime gateway rejects a "Bearer " prefix.
                authorization=wrapped_token or None,
                workplan_api_base_url=settings.workplan_api_base_url,
                workstyle_confirmation=None,
                thread_id=thread_id,
                state_memory=state_memory,
                workplan_offices_path=settings.workplan_offices_path,
                office_match_min_ratio=settings.office_match_min_ratio,
                employee_api_base_url=getattr(settings, "employee_api_base_url", None),
                shift_api_base_url=getattr(settings, "shift_api_base_url", None),
                taskmgmt_api_base_url=settings.taskmgmt_api_base_url,
            )

            # Run orchestrator
            graph = build_orchestrator(settings, module_registry)
            try:
                final_state = graph.invoke(initial_state)
            except Exception as e:
                await websocket.send_text(
                    OrchestrateResponse(
                        request_id=request_id,
                        trace_id=trace_id,
                        response_text="",
                        intent={},
                        command={},
                        wizard=None,
                        error=f"Orchestrator execution failed: {repr(e)}",
                    ).model_dump_json()
                )
                continue

            # Persist memory
            final_memory = final_state.get("state_memory") or state_memory
            memory_mgr.persist(thread_id, final_memory)

            # Audit sink (if enabled)
            if settings.audit_to_file:
                sink = FileAuditSink(settings.audit_file_path)
                sink.write_events(final_state.get("audit_log") or [])

            # Wizard view
            wizard_view = build_wizard_progress_view(final_memory)

            # Response (same shape as HTTP)
            resp = OrchestrateResponse(
                request_id=state_get(final_state, "request_id") or request_id,
                trace_id=state_get(final_state, "trace_id") or trace_id,
                response_text=state_get(final_state, "response_text") or "",
                intent=state_get(final_state, "intent") or {},
                command=state_get(final_state, "command") or {},
                result=state_get(final_state, "result") or {},
                wizard=wizard_view,
                error=state_get(final_state, "error"),
            )
            await websocket.send_text(resp.model_dump_json())

    except WebSocketDisconnect:
        return
