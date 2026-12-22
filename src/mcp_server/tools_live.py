from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import ToolAnnotations

from mcp_server.auth import McpAuthenticationError
from modules.assistant.application.tool_executor import AssistantToolExecutor, ToolExecutionContext
from modules.assistant.domain.tools import (
    GET_CLASS_ATTENDANCE_REPORT_TOOL_NAME,
    GET_DASHBOARD_OVERVIEW_TOOL_NAME,
    GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME,
    GET_SESSION_AUDIT_SUMMARY_TOOL_NAME,
    GET_STUDENT_ATTENDANCE_TOOL_NAME,
    LIST_ATTENDANCE_SESSIONS_TOOL_NAME,
    LIST_CLASSES_TOOL_NAME,
    LIST_ROOMS_TOOL_NAME,
    get_assistant_tools,
)

READ_ONLY = ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

ResolveContext = Callable[[], Awaitable[ToolExecutionContext]]
OpenExecutor = Callable[[], AbstractAsyncContextManager[AssistantToolExecutor]]


def register_live_tools(
    server: Any,
    *,
    resolve_context: ResolveContext,
    open_executor: OpenExecutor,
) -> None:
    """Registra as tools operacionais somente de leitura do executor."""

    @server.tool(name=LIST_ROOMS_TOOL_NAME, annotations=READ_ONLY, structured_output=False)
    async def list_rooms(search: str | None = None, limit: int = 15) -> str:
        """Lista as salas da instituição ativa, com nome e raio em metros.

        search filtra pelo nome. limit vai de 1 a 25; o padrão é 15.
        A instituição e o papel vêm do token, não destes argumentos.
        """
        return await _invoke(
            resolve_context,
            open_executor,
            LIST_ROOMS_TOOL_NAME,
            _arguments(search=search, limit=limit),
        )

    @server.tool(
        name=GET_DASHBOARD_OVERVIEW_TOOL_NAME,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def get_dashboard_overview(
        days: int | None = None,
        active_only: bool | None = None,
    ) -> str:
        """Resume turmas, alunos, frequência e chamadas da instituição do token.

        days vai de 1 a 365. active_only limita a turmas ativas ou inativas.
        """
        return await _invoke(
            resolve_context,
            open_executor,
            GET_DASHBOARD_OVERVIEW_TOOL_NAME,
            _arguments(days=days, active_only=active_only),
        )

    @server.tool(name=LIST_CLASSES_TOOL_NAME, annotations=READ_ONLY, structured_output=False)
    async def list_classes(
        search: str | None = None,
        active: bool | None = None,
        has_active_session: bool | None = None,
        limit: int | None = None,
    ) -> str:
        """Lista as turmas da instituição do token, com sala, alunos e frequência.

        limit vai de 1 a 25. O identificador da turma sai desta lista.
        """
        return await _invoke(
            resolve_context,
            open_executor,
            LIST_CLASSES_TOOL_NAME,
            _arguments(
                search=search,
                active=active,
                has_active_session=has_active_session,
                limit=limit,
            ),
        )

    @server.tool(
        name=GET_CLASS_ATTENDANCE_REPORT_TOOL_NAME,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def get_class_attendance_report(
        subject_class_id: str,
        only_at_risk: bool | None = None,
        limit: int | None = None,
    ) -> str:
        """Gera a frequência de uma turma, da menor para a maior.

        subject_class_id é o UUID da turma. limit vai de 1 a 30.
        """
        return await _invoke(
            resolve_context,
            open_executor,
            GET_CLASS_ATTENDANCE_REPORT_TOOL_NAME,
            _arguments(
                subject_class_id=subject_class_id,
                only_at_risk=only_at_risk,
                limit=limit,
            ),
        )

    @server.tool(
        name=LIST_ATTENDANCE_SESSIONS_TOOL_NAME,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def list_attendance_sessions(
        status: str | None = None,
        subject_class_id: str | None = None,
        search: str | None = None,
        days: int | None = None,
        limit: int | None = None,
    ) -> str:
        """Lista chamadas abertas, encerradas ou canceladas.

        status aceita OPEN, CLOSED ou CANCELLED. limit vai de 1 a 25.
        """
        return await _invoke(
            resolve_context,
            open_executor,
            LIST_ATTENDANCE_SESSIONS_TOOL_NAME,
            _arguments(
                status=status,
                subject_class_id=subject_class_id,
                search=search,
                days=days,
                limit=limit,
            ),
        )

    @server.tool(
        name=GET_SESSION_AUDIT_SUMMARY_TOOL_NAME,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def get_session_audit_summary(
        subject_class_id: str,
        session_id: str,
        status_filter: str | None = None,
        limit: int | None = None,
    ) -> str:
        """Resume a auditoria de uma chamada: presentes, irregulares, rejeitados e ausentes.

        status_filter aceita PRESENTE, IRREGULAR, REJEITADA ou AUSENTE. limit vai de 1 a 40.
        """
        return await _invoke(
            resolve_context,
            open_executor,
            GET_SESSION_AUDIT_SUMMARY_TOOL_NAME,
            _arguments(
                subject_class_id=subject_class_id,
                session_id=session_id,
                status_filter=status_filter,
                limit=limit,
            ),
        )

    @server.tool(
        name=GET_STUDENT_ATTENDANCE_TOOL_NAME,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def get_student_attendance(
        search: str,
        subject_class_id: str | None = None,
        limit: int | None = None,
    ) -> str:
        """Busca alunos por nome ou e-mail e devolve a frequência.

        limit vai de 1 a 20. subject_class_id detalha o aluno numa turma.
        """
        return await _invoke(
            resolve_context,
            open_executor,
            GET_STUDENT_ATTENDANCE_TOOL_NAME,
            _arguments(search=search, subject_class_id=subject_class_id, limit=limit),
        )

    @server.tool(
        name=GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME,
        annotations=READ_ONLY,
        structured_output=False,
    )
    async def get_institution_members_summary(days: int | None = None) -> str:
        """Resume membros e convites da instituição. Só administrador.

        days é a janela dos convites, de 1 a 365.
        """
        return await _invoke(
            resolve_context,
            open_executor,
            GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME,
            _arguments(days=days),
        )


def _arguments(**values: Any) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


async def _invoke(
    resolve_context: ResolveContext,
    open_executor: OpenExecutor,
    tool_name: str,
    arguments: dict[str, Any],
) -> str:
    ctx = await _require_context(resolve_context)
    allowed = {item["name"] for item in get_assistant_tools(ctx.user_role)}
    if tool_name not in allowed:
        raise ToolError("Ferramenta indisponível para o papel atual.")
    async with open_executor() as executor:
        return await executor.execute(ctx=ctx, tool_name=tool_name, arguments=arguments)


async def _require_context(resolve_context: ResolveContext) -> ToolExecutionContext:
    try:
        return await resolve_context()
    except McpAuthenticationError as exc:
        raise ToolError(str(exc)) from exc
