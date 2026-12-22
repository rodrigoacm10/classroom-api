from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from mcp import Client

from mcp_server.auth import McpAuthenticationError
from mcp_server.server import build_server
from modules.assistant.application.tool_executor import ToolExecutionContext
from modules.assistant.domain.tools import LIST_ROOMS_TOOL_NAME
from shared.enums.user_role import UserRole


def _context(role: UserRole) -> ToolExecutionContext:
    return ToolExecutionContext(tenant_id=uuid4(), user_id=uuid4(), user_role=role)


@asynccontextmanager
async def _closed_database():
    raise AssertionError("a tool de teste não pode abrir o banco")
    yield


@pytest.mark.asyncio
async def test_professor_sees_list_rooms_and_call_reaches_executor() -> None:
    context = _context(UserRole.PROFESSOR)
    seen: dict[str, object] = {}

    class _Executor:
        async def execute(self, *, ctx, tool_name, arguments):
            seen["ctx"] = ctx
            seen["tool_name"] = tool_name
            seen["arguments"] = arguments
            return "Sala Lab, raio 50m"

    @asynccontextmanager
    async def open_executor():
        yield _Executor()

    async def resolve_context():
        return context

    server = build_server(resolve_context=resolve_context, open_executor=open_executor)
    async with Client(server, raise_exceptions=True) as client:
        listed = await client.list_tools()
        tool = next(item for item in listed.tools if item.name == LIST_ROOMS_TOOL_NAME)
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False
        assert "tenant_id" not in tool.input_schema.get("properties", {})

        result = await client.call_tool(
            LIST_ROOMS_TOOL_NAME,
            {"search": "lab", "limit": 5},
        )

    assert result.is_error is False
    assert result.content[0].text == "Sala Lab, raio 50m"
    assert seen["ctx"] == context
    assert seen["tool_name"] == LIST_ROOMS_TOOL_NAME
    assert seen["arguments"] == {"search": "lab", "limit": 5}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("code", "message"),
    [
        (McpAuthenticationError.MISSING_TOKEN, "Token de acesso ausente."),
        (McpAuthenticationError.INVALID_TOKEN, "Token de acesso inválido."),
        (McpAuthenticationError.FORBIDDEN_ROLE, "Acesso negado para aluno."),
    ],
)
async def test_denied_identity_hides_tools_and_call_is_error(code: str, message: str) -> None:
    async def resolve_context():
        raise McpAuthenticationError(code, message)

    server = build_server(resolve_context=resolve_context, open_executor=_closed_database)
    async with Client(server, raise_exceptions=True) as client:
        listed = await client.list_tools()
        result = await client.call_tool(LIST_ROOMS_TOOL_NAME, {})

    assert listed.tools == []
    assert result.is_error is True
    # O SDK prefixa o ToolError com o nome da tool. A frase nossa continua em português.
    assert result.content[0].text == f"Error executing tool {LIST_ROOMS_TOOL_NAME}: {message}"
    assert "Traceback" not in result.content[0].text
