from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from mcp import Client

from mcp_server.server import build_server
from modules.assistant.application.tool_executor import ToolExecutionContext
from modules.assistant.domain.tools import (
    GET_CLASS_ATTENDANCE_REPORT_TOOL_NAME,
    GET_DASHBOARD_OVERVIEW_TOOL_NAME,
    GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME,
    GET_SESSION_AUDIT_SUMMARY_TOOL_NAME,
    GET_STUDENT_ATTENDANCE_TOOL_NAME,
    LIST_ATTENDANCE_SESSIONS_TOOL_NAME,
    LIST_CLASSES_TOOL_NAME,
)
from shared.enums.user_role import UserRole

_CLASS_ID = str(uuid4())
_SESSION_ID = str(uuid4())

_STAFF_TOOLS = (
    GET_DASHBOARD_OVERVIEW_TOOL_NAME,
    LIST_CLASSES_TOOL_NAME,
    GET_CLASS_ATTENDANCE_REPORT_TOOL_NAME,
    LIST_ATTENDANCE_SESSIONS_TOOL_NAME,
    GET_SESSION_AUDIT_SUMMARY_TOOL_NAME,
    GET_STUDENT_ATTENDANCE_TOOL_NAME,
)

_CALLS = (
    (GET_DASHBOARD_OVERVIEW_TOOL_NAME, {"days": 7, "active_only": True}),
    (
        LIST_CLASSES_TOOL_NAME,
        {"search": "calc", "active": True, "has_active_session": False, "limit": 5},
    ),
    (
        GET_CLASS_ATTENDANCE_REPORT_TOOL_NAME,
        {"subject_class_id": _CLASS_ID, "only_at_risk": True, "limit": 3},
    ),
    (
        LIST_ATTENDANCE_SESSIONS_TOOL_NAME,
        {
            "status": "OPEN",
            "subject_class_id": _CLASS_ID,
            "search": "calc",
            "days": 2,
            "limit": 4,
        },
    ),
    (
        GET_SESSION_AUDIT_SUMMARY_TOOL_NAME,
        {
            "subject_class_id": _CLASS_ID,
            "session_id": _SESSION_ID,
            "status_filter": "IRREGULAR",
            "limit": 8,
        },
    ),
    (
        GET_STUDENT_ATTENDANCE_TOOL_NAME,
        {"search": "ana", "subject_class_id": _CLASS_ID, "limit": 2},
    ),
    (GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME, {"days": 10}),
)


def _context(role: UserRole) -> ToolExecutionContext:
    return ToolExecutionContext(tenant_id=uuid4(), user_id=uuid4(), user_role=role)


def _server(role: UserRole, seen: list[dict[str, object]]):
    context = _context(role)

    class _Executor:
        async def execute(self, *, ctx, tool_name, arguments):
            seen.append({"ctx": ctx, "tool_name": tool_name, "arguments": arguments})
            return f"ok {tool_name}"

    @asynccontextmanager
    async def open_executor():
        yield _Executor()

    async def resolve_context():
        return context

    return build_server(resolve_context=resolve_context, open_executor=open_executor), context


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("role", "includes_members"),
    [(UserRole.PROFESSOR, False), (UserRole.ADMIN, True)],
)
async def test_live_tool_list_follows_role(role: UserRole, includes_members: bool) -> None:
    server, _context_value = _server(role, [])
    async with Client(server, raise_exceptions=True) as client:
        listed = await client.list_tools()

    names = {tool.name for tool in listed.tools}
    assert set(_STAFF_TOOLS).issubset(names)
    assert (GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME in names) is includes_members
    expected = set(_STAFF_TOOLS)
    if includes_members:
        expected.add(GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME)
    published = [tool for tool in listed.tools if tool.name in expected]
    assert {tool.name for tool in published} == expected
    for tool in published:
        assert tool.annotations is not None
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.idempotent_hint is True
        assert tool.annotations.open_world_hint is False


@pytest.mark.asyncio
@pytest.mark.parametrize(("tool_name", "arguments"), _CALLS)
async def test_staff_call_forwards_only_declared_arguments(
    tool_name: str,
    arguments: dict[str, object],
) -> None:
    role = (
        UserRole.ADMIN
        if tool_name == GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME
        else UserRole.PROFESSOR
    )
    seen: list[dict[str, object]] = []
    server, context = _server(role, seen)
    async with Client(server, raise_exceptions=True) as client:
        result = await client.call_tool(tool_name, arguments)

    assert result.is_error is False
    assert result.content[0].text == f"ok {tool_name}"
    assert seen == [{"ctx": context, "tool_name": tool_name, "arguments": arguments}]


@pytest.mark.asyncio
async def test_professor_cannot_call_members_summary() -> None:
    seen: list[dict[str, object]] = []
    server, _context_value = _server(UserRole.PROFESSOR, seen)
    async with Client(server, raise_exceptions=True) as client:
        result = await client.call_tool(GET_INSTITUTION_MEMBERS_SUMMARY_TOOL_NAME, {"days": 10})

    assert result.is_error is True
    assert "Traceback" not in result.content[0].text
    assert seen == []
