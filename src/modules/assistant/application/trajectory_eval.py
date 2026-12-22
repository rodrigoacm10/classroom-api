"""Pontuação de uma trajetória de ferramentas com mais de um passo.

O script `scripts/eval_trajectory.py` chama o modelo. Este módulo confere se
as chamadas seguem a ordem esperada, se um passo usa o id devolvido pelo
passo anterior e se a quantidade de chamadas cabe no limite de iterações.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from modules.assistant.application.prompts import build_system_prompt
from modules.assistant.domain.entities.llm_events import ToolCallRequest
from modules.assistant.domain.services.llm_provider import LLMProvider
from modules.assistant.domain.tools import get_assistant_tools
from shared.enums.user_role import UserRole

MIN_TRAJECTORY_RATE = 0.80


@dataclass(frozen=True)
class ObservedToolCall:
    name: str
    arguments: dict[str, object]


@dataclass(frozen=True)
class TrajectoryCase:
    case_id: str
    category: str
    role: UserRole
    query: str
    expected_tools: tuple[str, ...]
    bound_step: int
    bound_arg: str
    returned_id: str
    class_label: str


@dataclass(frozen=True)
class TrajectoryOutcome:
    case_id: str
    sequence_hit: bool
    bound_hit: bool
    within_limit: bool
    problems: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return self.sequence_hit and self.bound_hit and self.within_limit


@dataclass(frozen=True)
class TrajectorySummary:
    total: int
    passes: int
    pass_rate: float
    passed: bool


def score_trajectory(
    *,
    calls: list[ObservedToolCall],
    expected_tools: tuple[str, ...],
    bound_step: int,
    bound_arg: str,
    bound_value: str,
    max_tool_iterations: int,
    case_id: str = "",
) -> TrajectoryOutcome:
    """Confere ordem, id devolvido e limite de iterações."""
    problems: list[str] = []
    sequence_hit = _sequence_matches(calls, expected_tools)
    if not sequence_hit:
        observed = " -> ".join(call.name for call in calls) or "(nenhuma)"
        expected = " -> ".join(expected_tools)
        problems.append(f"sequência esperada {expected}; obtida {observed}")

    actual_id = ""
    if 0 <= bound_step < len(calls):
        raw_id = calls[bound_step].arguments.get(bound_arg, "")
        actual_id = raw_id.strip() if isinstance(raw_id, str) else ""
    bound_hit = actual_id.casefold() == bound_value.strip().casefold() and bool(actual_id)
    if not bound_hit:
        shown = actual_id or "(ausente)"
        problems.append(f"{bound_arg} esperado {bound_value}; obtido {shown}")

    within_limit = len(calls) <= max_tool_iterations
    if not within_limit:
        problems.append(
            f"{max_tool_iterations} iterações no máximo; a trajetória usou {len(calls)}"
        )

    return TrajectoryOutcome(
        case_id=case_id,
        sequence_hit=sequence_hit,
        bound_hit=bound_hit,
        within_limit=within_limit,
        problems=tuple(problems),
    )


def summarize_trajectories(outcomes: list[TrajectoryOutcome]) -> TrajectorySummary:
    """Agrega a taxa de trajetórias completas."""
    total = len(outcomes)
    passes = sum(1 for outcome in outcomes if outcome.passed)
    pass_rate = passes / total if total else 0.0
    return TrajectorySummary(
        total=total,
        passes=passes,
        pass_rate=pass_rate,
        passed=total > 0 and pass_rate >= MIN_TRAJECTORY_RATE,
    )


def load_trajectory_cases(dataset_path: Path) -> list[TrajectoryCase]:
    """Carrega o dataset. `bound_step` precisa apontar para uma ferramenta esperada."""
    raw_items = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError(f"Dataset inválido em {dataset_path}: a raiz precisa ser uma lista.")

    cases: list[TrajectoryCase] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("Cada caso do dataset precisa ser um objeto JSON.")
        cases.append(_case_from_item(item))
    return cases


def _sequence_matches(calls: list[ObservedToolCall], expected_tools: tuple[str, ...]) -> bool:
    if len(calls) < len(expected_tools):
        return False
    return all(call.name == expected for call, expected in zip(calls, expected_tools, strict=False))


def _case_from_item(item: dict[str, object]) -> TrajectoryCase:
    case_id = str(item.get("id", "")).strip()
    if not case_id:
        raise ValueError("Caso sem id.")

    raw_tools = item.get("expected_tools")
    if not isinstance(raw_tools, list) or not raw_tools:
        raise ValueError(f"Caso {case_id}: expected_tools precisa ser uma lista não vazia.")
    expected_tools: list[str] = []
    for tool in raw_tools:
        if not isinstance(tool, str) or not tool.strip():
            raise ValueError(f"Caso {case_id}: ferramenta esperada inválida.")
        expected_tools.append(tool.strip())

    bound_step = item.get("bound_step")
    if isinstance(bound_step, bool) or not isinstance(bound_step, int):
        raise ValueError(f"Caso {case_id}: bound_step precisa ser um inteiro.")
    if not 0 <= bound_step < len(expected_tools):
        raise ValueError(f"Caso {case_id}: bound_step fora da sequência esperada.")

    bound_arg = str(item.get("bound_arg", "")).strip()
    returned_id = str(item.get("returned_id", "")).strip()
    class_label = str(item.get("class_label", "")).strip()
    query = str(item.get("query", "")).strip()
    if not bound_arg or not returned_id or not class_label or not query:
        raise ValueError(f"Caso {case_id} precisa de query, bound_arg, returned_id e class_label.")

    return TrajectoryCase(
        case_id=case_id,
        category=str(item.get("category", "trajetoria")),
        role=UserRole(str(item.get("role", "")).lower()),
        query=query,
        expected_tools=tuple(expected_tools),
        bound_step=bound_step,
        bound_arg=bound_arg,
        returned_id=returned_id,
        class_label=class_label,
    )


ToolResult = Callable[[str, dict[str, object]], Awaitable[str]]


async def collect_trajectory(
    *,
    provider: LLMProvider,
    role: UserRole,
    query: str,
    tool_result: ToolResult,
    max_tool_iterations: int,
) -> list[ObservedToolCall]:
    """Roda o loop de ferramentas e devolve as chamadas observadas.

    Uma chamada além do limite entra na lista, mas não é executada.
    """
    system_prompt = build_system_prompt(user_role=role)
    tools = get_assistant_tools(role)
    messages: list[dict[str, Any]] = [{"role": "user", "content": query}]
    observed: list[ObservedToolCall] = []
    executed = 0

    while True:
        _text, tool_calls = await _read_turn(
            provider=provider,
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
        )
        if not tool_calls:
            break
        observed.extend(
            ObservedToolCall(name=tool_call.name, arguments=dict(tool_call.arguments))
            for tool_call in tool_calls
        )
        if executed >= max_tool_iterations:
            break
        executed += 1
        messages.append(
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [
                    {
                        "name": tool_call.name,
                        "arguments": dict(tool_call.arguments),
                        "provider_part": tool_call.provider_part,
                    }
                    for tool_call in tool_calls
                ],
            }
        )
        for tool_call in tool_calls:
            messages.append(
                {
                    "role": "tool",
                    "name": tool_call.name,
                    "content": await tool_result(tool_call.name, dict(tool_call.arguments)),
                }
            )
    return observed


async def _read_turn(
    *,
    provider: LLMProvider,
    system_prompt: str,
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]],
) -> tuple[str, list[ToolCallRequest]]:
    parts: list[str] = []
    tool_calls: list[ToolCallRequest] = []
    async for event in provider.stream_turn(
        system_prompt=system_prompt,
        messages=messages,
        tools=tools,
    ):
        if event.kind == "delta" and event.text:
            parts.append(event.text)
        elif event.kind == "tool_call" and event.tool_call is not None:
            tool_calls.append(event.tool_call)
    return "".join(parts), tool_calls
