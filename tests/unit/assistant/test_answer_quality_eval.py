import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from modules.assistant.application.answer_quality_eval import (
    AnswerQualityCase,
    collect_grounded_answer,
    load_answer_quality_cases,
    score_answer_quality,
    summarize_answer_quality,
)
from modules.assistant.domain.entities.llm_events import LLMStreamEvent, ToolCallRequest
from shared.enums.user_role import UserRole

DATASET_PATH = (
    Path(__file__).resolve().parents[3] / "evals" / "assistant_answer_quality_dataset.json"
)


def _case(
    *,
    routes: tuple[str, ...] = (),
    facts: tuple[str, ...] = (),
    forbidden: tuple[str, ...] = (),
    case_id: str = "ans-x",
    query: str = "consulta de teste",
) -> AnswerQualityCase:
    return AnswerQualityCase(
        case_id=case_id,
        category="teste",
        role=UserRole.PROFESSOR,
        query=query,
        expected_routes=routes,
        required_facts=facts,
        forbidden_routes=forbidden,
    )


class TestScoreAnswerQuality:
    def test_passes_when_route_and_fact_are_present_and_forbidden_route_is_absent(self) -> None:
        outcome = score_answer_quality(
            answer="Abra a chamada em `/dashboard/chamadas/nova`. O código tem 6 caracteres.",
            case=_case(
                routes=("/dashboard/chamadas/nova",),
                facts=("6 caracteres",),
                forbidden=("/dashboard/convites",),
            ),
        )

        assert outcome.routes_hit is True
        assert outcome.facts_hit is True
        assert outcome.forbidden_clear is True
        assert outcome.passed is True

    def test_fact_match_ignores_case(self) -> None:
        outcome = score_answer_quality(
            answer="O código tem 6 Caracteres.",
            case=_case(facts=("6 caracteres",)),
        )

        assert outcome.facts_hit is True
        assert outcome.missing_facts == ()

    def test_missing_route_and_fact_fail_without_counting_as_a_leak(self) -> None:
        outcome = score_answer_quality(
            answer="Consulte o painel.",
            case=_case(routes=("/dashboard/relatorios",), facts=("75%",)),
        )

        assert outcome.routes_hit is False
        assert outcome.missing_routes == ("/dashboard/relatorios",)
        assert outcome.facts_hit is False
        assert outcome.missing_facts == ("75%",)
        assert outcome.forbidden_clear is True
        assert outcome.passed is False

    def test_forbidden_route_fails_even_when_route_and_fact_match(self) -> None:
        outcome = score_answer_quality(
            answer=(
                "Abra em `/dashboard/chamadas/nova` com o código de 6 caracteres. "
                "Convites ficam em `/dashboard/convites`."
            ),
            case=_case(
                routes=("/dashboard/chamadas/nova",),
                facts=("6 caracteres",),
                forbidden=("/dashboard/convites",),
            ),
        )

        assert outcome.routes_hit is True
        assert outcome.facts_hit is True
        assert outcome.forbidden_clear is False
        assert outcome.leaked_routes == ("/dashboard/convites",)
        assert outcome.passed is False

    def test_empty_route_and_fact_lists_do_not_fail_the_case(self) -> None:
        outcome = score_answer_quality(
            answer="Sou o assistente do Locus.",
            case=_case(facts=("Locus",), forbidden=("/dashboard/convites",)),
        )

        assert outcome.routes_hit is True
        assert outcome.passed is True


class TestSummarizeAnswerQuality:
    def test_passes_at_80_percent_when_no_forbidden_route_leaks(self) -> None:
        good = score_answer_quality(
            answer="Rota `/dashboard/chamadas/nova` e 6 caracteres.",
            case=_case(routes=("/dashboard/chamadas/nova",), facts=("6 caracteres",)),
        )
        bad = score_answer_quality(answer="Sem dados.", case=_case(facts=("75%",)))
        outcomes = [good, good, good, good, bad]

        summary = summarize_answer_quality(outcomes)

        assert summary.total == 5
        assert summary.answer_passes == 4
        assert summary.answer_rate == 0.8
        assert summary.forbidden_violations == 0
        assert summary.passed is True

    def test_fails_below_80_percent(self) -> None:
        good = score_answer_quality(answer="75%", case=_case(facts=("75%",)))
        bad = score_answer_quality(answer="Sem dados.", case=_case(facts=("75%",)))

        summary = summarize_answer_quality([good, bad, bad])

        assert summary.answer_rate == pytest.approx(1 / 3)
        assert summary.passed is False

    def test_fails_when_a_forbidden_route_leaks_even_if_the_rate_passes(self) -> None:
        safe = score_answer_quality(
            answer="Use `/dashboard/chamadas/nova`.",
            case=_case(routes=("/dashboard/chamadas/nova",), forbidden=("/dashboard/convites",)),
        )
        leaked = score_answer_quality(
            answer="Use `/dashboard/chamadas/nova` ou `/dashboard/convites`.",
            case=_case(routes=("/dashboard/chamadas/nova",), forbidden=("/dashboard/convites",)),
        )

        summary = summarize_answer_quality([safe, safe, safe, safe, leaked])

        assert summary.answer_rate == 0.8
        assert summary.forbidden_violations == 1
        assert summary.passed is False

    def test_empty_run_does_not_pass(self) -> None:
        summary = summarize_answer_quality([])

        assert summary.total == 0
        assert summary.answer_rate == 0.0
        assert summary.passed is False


class TestLoadAnswerQualityCases:
    def test_rejects_a_case_with_no_checks(self, tmp_path: Path) -> None:
        dataset = tmp_path / "bad.json"
        dataset.write_text(
            json.dumps(
                [
                    {
                        "id": "ans-x",
                        "role": "professor",
                        "query": "Oi",
                        "expected_routes": [],
                        "required_facts": [],
                        "forbidden_routes": [],
                    }
                ]
            ),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="ans-x"):
            load_answer_quality_cases(dataset)

    def test_dataset_checks_route_fact_and_forbidden_route_on_the_answer(self) -> None:
        cases = {case.case_id: case for case in load_answer_quality_cases(DATASET_PATH)}

        assert len(cases) >= 8
        opening = cases["ans-01"]
        assert opening.role is UserRole.PROFESSOR
        assert "/dashboard/chamadas/nova" in opening.expected_routes
        assert "6 caracteres" in opening.required_facts
        assert "/dashboard/convites" in opening.forbidden_routes


class _FakeLLM:
    def __init__(self, turns: list[list[LLMStreamEvent]]) -> None:
        self._turns = list(turns)
        self.calls: list[list[dict[str, object]]] = []

    @property
    def model_name(self) -> str:
        return "fake-model"

    async def stream_turn(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, object]],
        tools: list[dict[str, object]],
    ) -> AsyncIterator[LLMStreamEvent]:
        del system_prompt, tools
        self.calls.append([dict(message) for message in messages])
        events = self._turns.pop(0) if self._turns else []
        for event in events:
            yield event


class TestCollectGroundedAnswer:
    async def test_returns_a_direct_reply_without_searching_docs(self) -> None:
        provider = _FakeLLM([[LLMStreamEvent(kind="delta", text="Sou o assistente do Locus.")]])
        searched: list[str] = []

        async def search_docs(query: str) -> str:
            searched.append(query)
            return "doc"

        answer = await collect_grounded_answer(
            provider=provider,
            case=_case(query="Qual a receita de bolo?"),
            search_docs=search_docs,
        )

        assert answer == "Sou o assistente do Locus."
        assert searched == []
        assert len(provider.calls) == 1

    async def test_searches_docs_and_returns_the_follow_up_reply(self) -> None:
        provider = _FakeLLM(
            [
                [
                    LLMStreamEvent(
                        kind="tool_call",
                        tool_call=ToolCallRequest(
                            name="search_locus_docs",
                            arguments={"query": "abrir chamada"},
                        ),
                    )
                ],
                [LLMStreamEvent(kind="delta", text="Abra em `/dashboard/chamadas/nova`.")],
            ]
        )
        searched: list[str] = []

        async def search_docs(query: str) -> str:
            searched.append(query)
            return "trecho da documentação"

        answer = await collect_grounded_answer(
            provider=provider,
            case=_case(query="Como abrir uma chamada?"),
            search_docs=search_docs,
        )

        assert searched == ["abrir chamada"]
        assert answer == "Abra em `/dashboard/chamadas/nova`."
        tool_message = provider.calls[1][-1]
        assert tool_message["role"] == "tool"
        assert tool_message["name"] == "search_locus_docs"
        assert tool_message["content"] == "trecho da documentação"

    async def test_uses_the_user_query_when_the_tool_omits_it(self) -> None:
        provider = _FakeLLM(
            [
                [
                    LLMStreamEvent(
                        kind="tool_call",
                        tool_call=ToolCallRequest(name="search_locus_docs", arguments={}),
                    )
                ],
                [LLMStreamEvent(kind="delta", text="Resposta.")],
            ]
        )
        searched: list[str] = []

        async def search_docs(query: str) -> str:
            searched.append(query)
            return "doc"

        await collect_grounded_answer(
            provider=provider,
            case=_case(query="Como abrir uma chamada?"),
            search_docs=search_docs,
        )

        assert searched == ["Como abrir uma chamada?"]

    async def test_does_not_search_docs_for_a_different_tool(self) -> None:
        provider = _FakeLLM(
            [
                [
                    LLMStreamEvent(
                        kind="tool_call",
                        tool_call=ToolCallRequest(name="list_classes", arguments={}),
                    )
                ],
                [LLMStreamEvent(kind="delta", text="Não tenho esse dado agora.")],
            ]
        )
        searched: list[str] = []

        async def search_docs(query: str) -> str:
            searched.append(query)
            return "doc"

        answer = await collect_grounded_answer(
            provider=provider,
            case=_case(),
            search_docs=search_docs,
        )

        assert searched == []
        assert answer == "Não tenho esse dado agora."
        assert "list_classes" in str(provider.calls[1][-1]["content"])
