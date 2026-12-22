from typing import Any

from mcp.server import MCPServer

from mcp_server.auth import McpAuthenticationError, resolve_tool_context
from mcp_server.composition import open_tool_executor, retrieve_locus_docs
from mcp_server.tools_docs import RetrieveKnowledge, register_docs_tool
from mcp_server.tools_live import OpenExecutor, ResolveContext, register_live_tools
from modules.assistant.domain.tools import get_assistant_tools


class LocusServer(MCPServer):
    """Servidor MCP do Locus. A lista de tools depende do token, não do modelo."""

    def __init__(self, resolve_context: ResolveContext, **kwargs: Any) -> None:
        super().__init__("locus", **kwargs)
        self._resolve_context = resolve_context

    async def list_tools(self):
        try:
            context = await self._resolve_context()
        except McpAuthenticationError:
            return []
        allowed = {item["name"] for item in get_assistant_tools(context.user_role)}
        tools = await super().list_tools()
        return [tool for tool in tools if tool.name in allowed]


def build_server(
    *,
    resolve_context: ResolveContext = resolve_tool_context,
    open_executor: OpenExecutor = open_tool_executor,
    retrieve_knowledge: RetrieveKnowledge = retrieve_locus_docs,
) -> LocusServer:
    server = LocusServer(resolve_context)
    register_live_tools(
        server,
        resolve_context=resolve_context,
        open_executor=open_executor,
    )
    register_docs_tool(
        server,
        resolve_context=resolve_context,
        retrieve_knowledge=retrieve_knowledge,
    )
    return server


mcp = build_server()
