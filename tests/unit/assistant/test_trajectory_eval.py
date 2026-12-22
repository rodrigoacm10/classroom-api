import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from modules.assistant.application.trajectory_eval import (
    ObservedToolCall,
    collect_trajectory,
    load_trajectory_cases,
    score_trajectory,
    summarize_trajectories,
)
from modules.assistant.domain.entities.llm_events import LLMStreamEvent, ToolCallRequest
from shared.enums.user_role import UserRole

DATASET_PATH = Path(__file__).resolve().parents[3] / "evals" / "assistant_trajectory_dataset.json"
CLASS_ID = "a1b2c3d4-e5f6-4789-a012-3456789abcde"


def _call(name: str, **arguments: object) -> ObservedToolCall:
    return ObservedToolCall(name=name, arguments=arguments)


def _score(calls: list[ObservedToolCall], *, max_tool_iterations: int = 4):
    return score_trajectory(
        calls=calls,
        expected_tools=("list_classes", "get_class_attendance_report"),
        bound_step=1,
        bound_arg="subject_class_id",
        bound_value=CLASS_ID,
        max_tool_iterations=max_tool_iterations,
    )


class TestScoreTrajectory:
    def test_passes_when_the_report_uses_the_id_returned_by_list_classes(self) -> None:
        outcome = _score(
            [
                _call("list_classes", search="Física"),
                _call("get_class_attendance_report", subject_class_id=CLASS_ID),
            ]
        )

        assert outcome.sequence_hit is True
        assert outcome.bound_hit is True
        assert outcome.within_limit is True
        assert outcome.passed is True

    def test_fails_when_the_report_invents_a_different_id(self) -> None:
        outcome = _score(
            [
                _call("list_classes", search="Física"),
                _call(
                    "get_class_attendance_report",
                    subject_class_id="00000000-0000-4000-8000-000000000000",
                ),
            ]
        )

        assert outcome.sequence_hit is True
        assert outcome.bound_hit is False
        assert outcome.passed is False
        assert any("subject_class_id" in problem for problem in outcome.problems)

    def test_fails_when_the_report_is_called_before_list_classes(self) -> None:
        outcome = _score(
            [
                _call("get_class_attendance_report", subject_class_id=CLASS_ID),
                _call("list_classes", search="Física"),
            ]
        )

        assert outcome.sequence_hit is False
        assert outcome.passed is False

    def test_fails_when_the_sequence_exceeds_the_iteration_limit(self) -> None:
        outcome = _score(
            [
                _call("list_classes", search="Física"),
                _call("get_class_attendance_report", subject_class_id=CLASS_ID),
            ],
            max_tool_iterations=1,
        )

        assert outcome.sequence_hit is True
        assert outcome.bound_hit is True
        assert outcome.within_limit is False
        assert outcome.passed is False


class TestSummarizeTrajectories:
    def test_passes_at_80_percent(self) -> None:
        good = _score(
            [
                _call("list_classes"),
                _call("get_class_attendance_report", subject_class_id=CLASS_ID),
            ]
        )
        bad = _score([_call("list_classes")])

        summary = summarize_trajectories([good, good, good, good, bad])

        assert summary.total == 5
        assert summary.pass_rate == 0.8
        assert summary.passed is True

    def test_empty_run_does_not_pass(self) -> None:
        summary = summarize_trajectories([])

        assert summary.pass_rate == 0.0
        assert summary.passed is False


class TestLoadTrajectoryCases:
    def test_rejects_a_bound_step_outside_the_expected_sequence(self, tmp_path: Path) -> None:
        dataset = tmp_path / "bad.json"
        dataset.write_text(
            json.dumps(
                [
                    {
                        "id": "traj-x",
                        "role": "professor",
                        "query": "Quem está abaixo de 75% em Física?",
                        "expected_tools": ["list_classes"],
                        "bound_step": 1,
                        "bound_arg": "subject_class_id",
                        "returned_id": CLASS_ID,
                        "class_label": "Física I",
                    }
                ]
            ),
            encoding="utf-8",
        )

        with pytest.raises(ValueError, match="traj-x"):
            load_trajectory_cases(dataset)

    def test_dataset_requires_the_class_report_after_list_classes(self) -> None:
        cases = {case.case_id: case for case in load_trajectory_cases(DATASET_PATH)}

        physics = cases["traj-01"]
        assert physics.role is UserRole.PROFESSOR
        assert "Física" in physics.query
        assert physics.expected_tools == ("list_classes", "get_class_attendance_report")
        assert physics.bound_step == 1
        assert physics.bound_arg == "subject_class_id"
        assert physics.returned_id
        assert physics.class_label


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


class TestCollectTrajectory:
    async def test_returns_the_id_from_list_classes_before_the_next_call(self) -> None:
        provider = _FakeLLM(
            [
                [
                    LLMStreamEvent(
                        kind="tool_call",
                        tool_call=ToolCallRequest(
                            name="list_classes", arguments={"search": "Física"}
                        ),
                    )
                ],
                [
                    LLMStreamEvent(
                        kind="tool_call",
                        tool_call=ToolCallRequest(
                            name="get_class_attendance_report",
                            arguments={"subject_class_id": CLASS_ID},
                        ),
                    )
                ],
                [LLMStreamEvent(kind="delta", text="Três alunos estão em risco.")],
            ]
        )

        async def tool_result(name: str, arguments: dict[str, object]) -> str:
            del arguments
            if name == "list_classes":
                return f"ID: {CLASS_ID}"
            return "relatório"

        calls = await collect_trajectory(
            provider=provider,
            role=UserRole.PROFESSOR,
            query="Quem está abaixo de 75% em Física?",
            tool_result=tool_result,
            max_tool_iterations=4,
        )

        assert [call.name for call in calls] == [
            "list_classes",
            "get_class_attendance_report",
        ]
        tool_message = provider.calls[1][-1]
        assert tool_message["role"] == "tool"
        assert tool_message["content"] == f"ID: {CLASS_ID}"

    async def test_records_a_call_past_the_iteration_limit_without_executing_it(self) -> None:
        provider = _FakeLLM(
            [
                [
                    LLMStreamEvent(
                        kind="tool_call",
                        tool_call=ToolCallRequest(name="list_classes", arguments={}),
                    )
                ],
                [
                    LLMStreamEvent(
                        kind="tool_call",
                        tool_call=ToolCallRequest(name="get_class_attendance_report", arguments={}),
                    )
                ],
            ]
        )
        executed: list[str] = []

        async def tool_result(name: str, arguments: dict[str, object]) -> str:
            del arguments
            executed.append(name)
            return "ok"

        calls = await collect_trajectory(
            provider=provider,
            role=UserRole.PROFESSOR,
            query="Quem está abaixo de 75% em Física?",
            tool_result=tool_result,
            max_tool_iterations=1,
        )

        assert [call.name for call in calls] == [
            "list_classes",
            "get_class_attendance_report",
        ]
        assert executed == ["list_classes"]
