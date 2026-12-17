from uuid import uuid4

import pytest
from mcp import Client

from mcp_server.auth import McpAuthenticationError
from mcp_server.server import build_server
from modules.assistant.application.tool_executor import ToolExecutionContext
from modules.assistant.domain.entities.knowledge_chunk import RetrievedChunk
from modules.assistant.domain.tools import (
    SEARCH_LOCUS_DOCS_TOOL_NAME,
    format_retrieved_chunks_for_tool,
)
from shared.enums.user_role import UserRole


def _context(role: UserRole) -> ToolExecutionContext:
    return ToolExecutionContext(tenant_id=uuid4(), user_id=uuid4(), user_role=role)


def _chunk() -> RetrievedChunk:
    return RetrievedChunk(
        chunk_id=uuid4(),
        doc_slug="chamadas",
        section_title="Abrir chamada",
        content="O professor abre a chamada no painel.",
        routes=["/dashboard/chamadas/nova"],
        score=0.9,
    )


@pytest.mark.asyncio
async def test_staff_sees_search_and_call_uses_query_and_role() -> None:
    context = _context(UserRole.PROFESSOR)
    chunk = _chunk()
    seen: dict[str, object] = {}

    async def retrieve(query: str, role: UserRole) -> list[RetrievedChunk]:
        seen["query"] = query
        seen["role"] = role
        return [chunk]

    async def resolve_context() -> ToolExecutionContext:
        return context

    server = build_server(resolve_context=resolve_context, retrieve_knowledge=retrieve)
    async with Client(server, raise_exceptions=True) as client:
        listed = await client.list_tools()
        tool = next(item for item in listed.tools if item.name == SEARCH_LOCUS_DOCS_TOOL_NAME)
        result = await client.call_tool(
            SEARCH_LOCUS_DOCS_TOOL_NAME,
            {"query": "como abrir uma chamada"},
        )

    assert tool.annotations is not None
    assert tool.annotations.read_only_hint is True
    assert tool.annotations.destructive_hint is False
    assert tool.annotations.idempotent_hint is True
    assert tool.annotations.open_world_hint is False
    assert seen == {"query": "como abrir uma chamada", "role": UserRole.PROFESSOR}
    assert result.is_error is False
    assert result.content[0].text == format_retrieved_chunks_for_tool([chunk])


@pytest.mark.asyncio
async def test_student_does_not_see_search() -> None:
    async def resolve_context() -> ToolExecutionContext:
        raise McpAuthenticationError(
            McpAuthenticationError.FORBIDDEN_ROLE,
            "Acesso negado para aluno.",
        )

    async def retrieve(query: str, role: UserRole) -> list[RetrievedChunk]:
        raise AssertionError("aluno não consulta a documentação")

    server = build_server(resolve_context=resolve_context, retrieve_knowledge=retrieve)
    async with Client(server, raise_exceptions=True) as client:
        listed = await client.list_tools()

    assert SEARCH_LOCUS_DOCS_TOOL_NAME not in {tool.name for tool in listed.tools}


@pytest.mark.asyncio
async def test_retrieval_failure_is_error_and_server_stays_up() -> None:
    async def resolve_context() -> ToolExecutionContext:
        return _context(UserRole.COORDENADOR)

    async def retrieve(query: str, role: UserRole) -> list[RetrievedChunk]:
        raise RuntimeError("embedding indisponível")

    server = build_server(resolve_context=resolve_context, retrieve_knowledge=retrieve)
    async with Client(server, raise_exceptions=True) as client:
        result = await client.call_tool(SEARCH_LOCUS_DOCS_TOOL_NAME, {"query": "salas"})
        listed = await client.list_tools()

    assert result.is_error is True
    text = result.content[0].text
    assert "Traceback" not in text
    assert "embedding indisponível" not in text
    assert SEARCH_LOCUS_DOCS_TOOL_NAME in {tool.name for tool in listed.tools}
