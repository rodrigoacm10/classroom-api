from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from mcp_server.auth import McpAuthenticationError, resolve_tool_context
from security.jwt import (
    create_access_token,
    create_refresh_token,
    create_reset_password_token,
)
from shared.enums.user_role import UserRole

_TOKEN_ENV = "LOCUS_ACCESS_TOKEN"


def _clean_revocation() -> AsyncMock:
    return AsyncMock(return_value=(False, False))


async def _resolve(monkeypatch: pytest.MonkeyPatch, token: str | None, check: AsyncMock):
    if token is None:
        monkeypatch.delenv(_TOKEN_ENV, raising=False)
    else:
        monkeypatch.setenv(_TOKEN_ENV, token)
    return await resolve_tool_context(check_revocation=check)


async def _failure(
    monkeypatch: pytest.MonkeyPatch,
    token: str | None,
    check: AsyncMock,
) -> McpAuthenticationError:
    with pytest.raises(McpAuthenticationError) as caught:
        await _resolve(monkeypatch, token, check)
    assert "Traceback" not in str(caught.value)
    return caught.value


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role",
    [UserRole.ADMIN, UserRole.COORDENADOR, UserRole.PROFESSOR],
)
async def test_staff_access_token_becomes_tool_context(
    monkeypatch: pytest.MonkeyPatch,
    role: UserRole,
) -> None:
    user_id = uuid4()
    tenant_id = uuid4()
    token = create_access_token(user_id=user_id, tenant_id=tenant_id, role=role.value)
    check = _clean_revocation()

    context = await _resolve(monkeypatch, token, check)

    assert context.user_id == user_id
    assert context.tenant_id == tenant_id
    assert context.user_role == role
    check.assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("token", "code"),
    [
        (None, McpAuthenticationError.MISSING_TOKEN),
        ("", McpAuthenticationError.MISSING_TOKEN),
        ("nao-e-um-jwt", McpAuthenticationError.INVALID_TOKEN),
    ],
)
async def test_missing_or_malformed_token_fails_before_revocation(
    monkeypatch: pytest.MonkeyPatch,
    token: str | None,
    code: str,
) -> None:
    check = _clean_revocation()

    failure = await _failure(monkeypatch, token, check)

    assert failure.code == code
    check.assert_not_awaited()


@pytest.mark.asyncio
async def test_expired_access_token_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    token = create_access_token(
        user_id=uuid4(),
        tenant_id=uuid4(),
        role=UserRole.PROFESSOR.value,
        expire_minutes=-1,
    )
    check = _clean_revocation()

    failure = await _failure(monkeypatch, token, check)

    assert failure.code == McpAuthenticationError.EXPIRED
    check.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "token",
    [
        create_refresh_token(
            user_id=uuid4(),
            tenant_id=uuid4(),
            role=UserRole.PROFESSOR.value,
        ),
        create_reset_password_token(user_id=uuid4()),
    ],
)
async def test_non_access_token_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    token: str,
) -> None:
    check = _clean_revocation()

    failure = await _failure(monkeypatch, token, check)

    assert failure.code == McpAuthenticationError.WRONG_TOKEN_TYPE
    check.assert_not_awaited()


@pytest.mark.asyncio
async def test_blacklisted_token_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    token = create_access_token(
        user_id=uuid4(),
        tenant_id=uuid4(),
        role=UserRole.ADMIN.value,
    )
    check = AsyncMock(return_value=(True, False))

    failure = await _failure(monkeypatch, token, check)

    assert failure.code == McpAuthenticationError.REVOKED
    check.assert_awaited_once()


@pytest.mark.asyncio
async def test_revoked_session_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    token = create_access_token(
        user_id=uuid4(),
        tenant_id=uuid4(),
        role=UserRole.COORDENADOR.value,
    )
    check = AsyncMock(return_value=(False, True))

    failure = await _failure(monkeypatch, token, check)

    assert failure.code == McpAuthenticationError.SESSION_REVOKED
    check.assert_awaited_once()


@pytest.mark.asyncio
async def test_token_without_tenant_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    token = create_access_token(user_id=uuid4(), role=UserRole.PROFESSOR.value)
    check = _clean_revocation()

    failure = await _failure(monkeypatch, token, check)

    assert failure.code == McpAuthenticationError.MISSING_TENANT
    check.assert_awaited_once()


@pytest.mark.asyncio
async def test_student_token_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    token = create_access_token(
        user_id=uuid4(),
        tenant_id=uuid4(),
        role=UserRole.ALUNO.value,
    )
    check = _clean_revocation()

    failure = await _failure(monkeypatch, token, check)

    assert failure.code == McpAuthenticationError.FORBIDDEN_ROLE
    check.assert_awaited_once()


@pytest.mark.asyncio
async def test_revocation_check_failure_is_not_skipped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    token = create_access_token(
        user_id=uuid4(),
        tenant_id=uuid4(),
        role=UserRole.PROFESSOR.value,
    )
    check = AsyncMock(side_effect=ConnectionError("redis down"))

    failure = await _failure(monkeypatch, token, check)

    assert failure.code == McpAuthenticationError.REVOCATION_UNAVAILABLE
    check.assert_awaited_once()
