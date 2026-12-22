import os
from collections.abc import Awaitable, Callable
from uuid import UUID

import jwt
from mcp.server.auth.middleware.auth_context import get_access_token

from modules.assistant.application.tool_executor import ToolExecutionContext
from security.blacklist import check_token_and_session_revocation
from security.jwt import decode_access_token
from shared.enums.user_role import UserRole

_TOKEN_ENV = "LOCUS_ACCESS_TOKEN"
_STAFF_ROLES = frozenset({UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR})

RevocationCheck = Callable[
    [str | None, UUID | str, int | float | None],
    Awaitable[tuple[bool, bool]],
]


class McpAuthenticationError(Exception):
    """Falha de autenticação do MCP. `code` identifica a causa; a mensagem não traz stack."""

    MISSING_TOKEN = "missing_token"
    EXPIRED = "expired"
    INVALID_TOKEN = "invalid_token"
    WRONG_TOKEN_TYPE = "wrong_token_type"
    REVOKED = "revoked"
    SESSION_REVOKED = "session_revoked"
    MISSING_TENANT = "missing_tenant"
    FORBIDDEN_ROLE = "forbidden_role"
    REVOCATION_UNAVAILABLE = "revocation_unavailable"

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def _fail(code: str, message: str) -> McpAuthenticationError:
    return McpAuthenticationError(code, message)


async def resolve_tool_context(
    *,
    check_revocation: RevocationCheck = check_token_and_session_revocation,
) -> ToolExecutionContext:
    """Lê o Bearer da requisição HTTP ou, no stdio, LOCUS_ACCESS_TOKEN."""
    presented = get_access_token()
    token = presented.token if presented is not None and presented.token else ""
    if not token:
        token = os.environ.get(_TOKEN_ENV, "").strip()
    if not token:
        raise _fail(
            McpAuthenticationError.MISSING_TOKEN,
            "Token de acesso ausente. Defina LOCUS_ACCESS_TOKEN e recarregue o MCP.",
        )

    try:
        payload = decode_access_token(token)
    except jwt.ExpiredSignatureError as exc:
        raise _fail(
            McpAuthenticationError.EXPIRED,
            "Token de acesso expirado. Gere outro no painel e atualize LOCUS_ACCESS_TOKEN.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise _fail(
            McpAuthenticationError.INVALID_TOKEN,
            "Token de acesso inválido.",
        ) from exc

    if payload.get("type") != "access":
        raise _fail(
            McpAuthenticationError.WRONG_TOKEN_TYPE,
            "O token informado não é um token de acesso.",
        )

    try:
        user_id = UUID(payload["sub"])
    except (KeyError, ValueError) as exc:
        raise _fail(
            McpAuthenticationError.INVALID_TOKEN,
            "Token de acesso inválido.",
        ) from exc

    try:
        is_blacklisted, is_session_revoked = await check_revocation(
            payload.get("jti"),
            user_id,
            payload.get("iat"),
        )
    except Exception as exc:
        raise _fail(
            McpAuthenticationError.REVOCATION_UNAVAILABLE,
            "Não foi possível confirmar se o token ainda é válido.",
        ) from exc

    if is_blacklisted:
        raise _fail(
            McpAuthenticationError.REVOKED,
            "Token revogado. Faça login novamente.",
        )
    if is_session_revoked:
        raise _fail(
            McpAuthenticationError.SESSION_REVOKED,
            "Sessão encerrada. Faça login novamente.",
        )

    raw_tenant_id = payload.get("tenant_id")
    if not raw_tenant_id:
        raise _fail(
            McpAuthenticationError.MISSING_TENANT,
            "Nenhuma instituição selecionada. Use o token de depois da troca de instituição.",
        )
    try:
        tenant_id = UUID(raw_tenant_id)
    except ValueError as exc:
        raise _fail(
            McpAuthenticationError.INVALID_TOKEN,
            "Token de acesso inválido.",
        ) from exc

    try:
        role = UserRole(payload["role"]) if payload.get("role") else None
    except ValueError:
        role = None
    if role not in _STAFF_ROLES:
        raise _fail(
            McpAuthenticationError.FORBIDDEN_ROLE,
            "Acesso negado: esta consulta é restrita a administradores, "
            "coordenadores e professores.",
        )

    return ToolExecutionContext(tenant_id=tenant_id, user_id=user_id, user_role=role)
