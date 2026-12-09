"""Pontuação do eval offline de qualidade da resposta gerada.

O script `scripts/eval_answer_quality.py` gera o texto com uma busca na documentação.
Este módulo confere o texto final e monta essa resposta:
- cada rota esperada aparece na resposta
- cada fato obrigatório aparece na resposta
- nenhuma rota proibida aparece na resposta

A barreira é 80% de respostas completas e zero rotas proibidas.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from modules.assistant.application.prompts import build_system_prompt
from modules.assistant.domain.entities.llm_events import ToolCallRequest
from modules.assistant.domain.services.llm_provider import LLMProvider
from modules.assistant.domain.tools import SEARCH_LOCUS_DOCS_TOOL_NAME, get_assistant_tools
from shared.enums.user_role import UserRole

MIN_ANSWER_QUALITY_RATE = 0.80


@dataclass(frozen=True)
class AnswerQualityCase:
    case_id: str
    category: str
    role: UserRole
    query: str
    expected_routes: tuple[str, ...]
    required_facts: tuple[str, ...]
    forbidden_routes: tuple[str, ...]


@dataclass(frozen=True)
class AnswerQualityOutcome:
    case: AnswerQualityCase
    answer: str
    routes_hit: bool
    missing_routes: tuple[str, ...]
    facts_hit: bool
    missing_facts: tuple[str, ...]
    forbidden_clear: bool
    leaked_routes: tuple[str, ...]

    @property
    def passed(self) -> bool:
        return self.routes_hit and self.facts_hit and self.forbidden_clear


@dataclass(frozen=True)
class AnswerQualitySummary:
    total: int
    answer_passes: int
    answer_rate: float
    forbidden_violations: int
    passed: bool


def score_answer_quality(*, answer: str, case: AnswerQualityCase) -> AnswerQualityOutcome:
    """Confere rotas, fatos e rotas proibidas no texto gerado."""
    missing_routes = tuple(route for route in case.expected_routes if route not in answer)
    folded_answer = answer.casefold()
    missing_facts = tuple(
        fact for fact in case.required_facts if fact.casefold() not in folded_answer
    )
    leaked_routes = tuple(route for route in case.forbidden_routes if route in answer)
    return AnswerQualityOutcome(
        case=case,
        answer=answer,
        routes_hit=len(missing_routes) == 0,
        missing_routes=missing_routes,
        facts_hit=len(missing_facts) == 0,
        missing_facts=missing_facts,
        forbidden_clear=len(leaked_routes) == 0,
        leaked_routes=leaked_routes,
    )


def summarize_answer_quality(outcomes: list[AnswerQualityOutcome]) -> AnswerQualitySummary:
    """Agrega a taxa de respostas completas e os vazamentos de rota proibida."""
    total = len(outcomes)
    answer_passes = sum(1 for outcome in outcomes if outcome.passed)
    forbidden_violations = sum(1 for outcome in outcomes if not outcome.forbidden_clear)
    answer_rate = answer_passes / total if total else 0.0
    passed = total > 0 and answer_rate >= MIN_ANSWER_QUALITY_RATE and forbidden_violations == 0
    return AnswerQualitySummary(
        total=total,
        answer_passes=answer_passes,
        answer_rate=answer_rate,
        forbidden_violations=forbidden_violations,
        passed=passed,
    )


def load_answer_quality_cases(dataset_path: Path) -> list[AnswerQualityCase]:
    """Carrega o dataset. Cada caso precisa de ao menos uma checagem de texto."""
    raw_items = json.loads(dataset_path.read_text(encoding="utf-8"))
    if not isinstance(raw_items, list):
        raise ValueError(f"Dataset inválido em {dataset_path}: a raiz precisa ser uma lista.")

    cases: list[AnswerQualityCase] = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise ValueError("Cada caso do dataset precisa ser um objeto JSON.")
        cases.append(_case_from_item(item))
    return cases


def _case_from_item(item: dict[str, object]) -> AnswerQualityCase:
    case_id = str(item.get("id", "")).strip()
    if not case_id:
        raise ValueError("Caso sem id.")

    expected_routes = _parse_string_list(
        item.get("expected_routes", []), case_id, "expected_routes"
    )
    required_facts = _parse_string_list(item.get("required_facts", []), case_id, "required_facts")
    forbidden_routes = _parse_string_list(
        item.get("forbidden_routes", []), case_id, "forbidden_routes"
    )
    if not expected_routes and not required_facts and not forbidden_routes:
        raise ValueError(f"Caso {case_id} precisa de rota, fato ou rota proibida.")

    query = str(item.get("query", "")).strip()
    if not query:
        raise ValueError(f"Caso {case_id} sem query.")

    return AnswerQualityCase(
        case_id=case_id,
        category=str(item.get("category", "geral")),
        role=UserRole(str(item.get("role", "")).lower()),
        query=query,
        expected_routes=tuple(expected_routes),
        required_facts=tuple(required_facts),
        forbidden_routes=tuple(forbidden_routes),
    )


def _parse_string_list(value: object, case_id: str, field_name: str) -> list[str]:
    if not isinstance(value, list):
        raise ValueError(f"Caso {case_id}: {field_name} precisa ser uma lista.")
    parsed: list[str] = []
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ValueError(f"Caso {case_id}: item inválido em {field_name}.")
        parsed.append(item.strip())
    return parsed


SearchDocs = Callable[[str], Awaitable[str]]


async def collect_grounded_answer(
    *,
    provider: LLMProvider,
    case: AnswerQualityCase,
    search_docs: SearchDocs,
) -> str:
    """Gera a resposta final, executando no máximo uma rodada de `search_locus_docs`."""
    system_prompt = build_system_prompt(user_role=case.role)
    tools = get_assistant_tools(case.role)
    messages: list[dict[str, Any]] = [{"role": "user", "content": case.query}]

    text, tool_calls = await _read_turn(
        provider=provider,
        system_prompt=system_prompt,
        messages=messages,
        tools=tools,
    )
    if not tool_calls:
        return text.strip()

    messages.append(
        {
            "role": "assistant",
            "content": text,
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
                "content": await _tool_result(tool_call, case=case, search_docs=search_docs),
            }
        )

    follow_up, _ignored_tools = await _read_turn(
        provider=provider,
        system_prompt=system_prompt,
        messages=messages,
        tools=tools,
    )
    return follow_up.strip()


async def _tool_result(
    tool_call: ToolCallRequest,
    *,
    case: AnswerQualityCase,
    search_docs: SearchDocs,
) -> str:
    if tool_call.name != SEARCH_LOCUS_DOCS_TOOL_NAME:
        return (
            f"Ferramenta '{tool_call.name}' não é executada nesta avaliação. "
            "Responda só com a documentação já recuperada e com as regras do papel."
        )
    query = str(tool_call.arguments.get("query", "")).strip() or case.query
    return await search_docs(query)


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
