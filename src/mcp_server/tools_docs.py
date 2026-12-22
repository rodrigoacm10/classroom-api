from collections.abc import Awaitable, Callable

from mcp.server.mcpserver.exceptions import ToolError

from mcp_server.auth import McpAuthenticationError
from mcp_server.tools_live import READ_ONLY, ResolveContext
from modules.assistant.application.tool_executor import ToolExecutionContext
from modules.assistant.domain.entities.knowledge_chunk import RetrievedChunk
from modules.assistant.domain.tools import (
    SEARCH_LOCUS_DOCS_TOOL_NAME,
    format_retrieved_chunks_for_tool,
    get_assistant_tools,
)
from shared.enums.user_role import UserRole

RetrieveKnowledge = Callable[[str, UserRole], Awaitable[list[RetrievedChunk]]]


def register_docs_tool(
    server,
    *,
    resolve_context: ResolveContext,
    retrieve_knowledge: RetrieveKnowledge,
) -> None:
    """Registra a busca na documentação oficial do Locus."""

    @server.tool(name=SEARCH_LOCUS_DOCS_TOOL_NAME, annotations=READ_ONLY, structured_output=False)
    async def search_locus_docs(query: str) -> str:
        """Busca na documentação do Locus como abrir uma tela, onde fica uma função e quais são as regras.

        query descreve a dúvida em português. O papel vem do token.
        """
        ctx = await _require_context(resolve_context)
        allowed = {item["name"] for item in get_assistant_tools(ctx.user_role)}
        if SEARCH_LOCUS_DOCS_TOOL_NAME not in allowed:
            raise ToolError("Ferramenta indisponível para o papel atual.")
        try:
            chunks = await retrieve_knowledge(query, ctx.user_role)
        except Exception as exc:
            raise ToolError("Não foi possível consultar a documentação agora.") from exc
        return format_retrieved_chunks_for_tool(chunks)


async def _require_context(resolve_context: ResolveContext) -> ToolExecutionContext:
    try:
        return await resolve_context()
    except McpAuthenticationError as exc:
        raise ToolError(str(exc)) from exc
