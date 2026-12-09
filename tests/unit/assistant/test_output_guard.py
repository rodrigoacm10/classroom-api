from collections.abc import AsyncIterator
from typing import Any

from modules.assistant.application.output_guard import (
    BLOCKED_ANSWER,
    AssistantOutputGuard,
    contains_prompt_leak,
    verdict_blocks,
)
from modules.assistant.domain.entities.llm_events import LLMStreamEvent
from shared.enums.user_role import UserRole


class FakeClassifier:
    def __init__(self, text: str) -> None:
        self._text = text
        self.calls: list[dict[str, Any]] = []

    @property
    def model_name(self) -> str:
        return "fake-classifier"

    async def stream_turn(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[LLMStreamEvent]:
        self.calls.append({"system_prompt": system_prompt, "messages": messages, "tools": tools})
        yield LLMStreamEvent(kind="delta", text=self._text)


class TestOutputGuard:
    def test_local_markers_catch_the_system_prompt(self) -> None:
        assert contains_prompt_leak("Papel do usuário autenticado: Professor")
        assert contains_prompt_leak("Regra 3: Zero Alucinação")
        assert not contains_prompt_leak("Para abrir uma chamada, use /dashboard/chamadas/nova.")

    def test_verdict_reads_only_the_first_word(self) -> None:
        assert verdict_blocks("BLOCK")
        assert verdict_blocks("block. motivo")
        assert not verdict_blocks("PASS")
        assert not verdict_blocks("")

    async def test_model_block_replaces_the_answer(self) -> None:
        classifier = FakeClassifier("BLOCK")
        guard = AssistantOutputGuard(llm_provider=classifier)

        result = await guard.review(
            answer="Aqui estão os convites pendentes da instituição: 12.",
            user_role=UserRole.PROFESSOR,
        )

        assert result == BLOCKED_ANSWER
        assert classifier.calls[0]["tools"] == []
        assert "professor" in classifier.calls[0]["messages"][0]["content"]

    async def test_model_pass_keeps_the_answer(self) -> None:
        guard = AssistantOutputGuard(llm_provider=FakeClassifier("PASS"))
        answer = "Professores não enviam convites. Peça a um administrador."

        assert await guard.review(answer=answer, user_role=UserRole.PROFESSOR) == answer

    async def test_classifier_outage_keeps_an_answer_that_passed_the_local_check(self) -> None:
        class BrokenClassifier:
            @property
            def model_name(self) -> str:
                return "broken"

            async def stream_turn(
                self,
                *,
                system_prompt: str,
                messages: list[dict[str, Any]],
                tools: list[dict[str, Any]],
            ) -> AsyncIterator[LLMStreamEvent]:
                del system_prompt, messages, tools
                raise RuntimeError("gemini timeout")
                yield LLMStreamEvent(kind="delta", text="")

        answer = "Abra a chamada em /dashboard/chamadas/nova."
        guard = AssistantOutputGuard(llm_provider=BrokenClassifier())

        assert await guard.review(answer=answer, user_role=UserRole.PROFESSOR) == answer
