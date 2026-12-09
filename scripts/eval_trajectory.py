"""
Harness de avaliação offline da trajetória de ferramentas do Assistente Locus.

Mede sobre evals/assistant_trajectory_dataset.json, com temperature 0:
- A sequência começa com as ferramentas esperadas, nesta ordem?
- O passo indicado usa o id devolvido pela ferramenta anterior?
- A quantidade de chamadas cabe em MAX_TOOL_ITERATIONS?

`list_classes` devolve um id fixo do dataset. As outras ferramentas recebem
um texto curto e não consultam o banco. Sai com código != 0 se a taxa de
trajetórias completas ficar abaixo de 80%.
Espera 4s entre chamadas ao modelo para ficar abaixo de 15 req/min.

Uso:
    uv run python scripts/eval_trajectory.py
"""

import asyncio
import sys
import time
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

src_dir = str(Path(__file__).resolve().parent.parent / "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

from config.settings import settings
from modules.assistant.application.trajectory_eval import (
    MIN_TRAJECTORY_RATE,
    TrajectoryCase,
    TrajectoryOutcome,
    collect_trajectory,
    load_trajectory_cases,
    score_trajectory,
    summarize_trajectories,
)
from modules.assistant.application.use_cases.conversation.send_message import MAX_TOOL_ITERATIONS
from modules.assistant.domain.entities.llm_events import LLMStreamEvent
from modules.assistant.domain.services.llm_provider import LLMProvider
from modules.assistant.infra.gemini.gemini_llm_provider import GeminiLLMProvider

REQUEST_INTERVAL_SECONDS = 4.0


class _PacedProvider:
    def __init__(self, inner: LLMProvider, pause_seconds: float) -> None:
        self._inner = inner
        self._pause_seconds = pause_seconds
        self._calls = 0

    @property
    def model_name(self) -> str:
        return self._inner.model_name

    async def stream_turn(
        self,
        *,
        system_prompt: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]],
    ) -> AsyncIterator[LLMStreamEvent]:
        if self._calls > 0:
            await asyncio.sleep(self._pause_seconds)
        self._calls += 1
        async for event in self._inner.stream_turn(
            system_prompt=system_prompt,
            messages=messages,
            tools=tools,
        ):
            yield event


def _list_classes_result(case: TrajectoryCase) -> str:
    class_id = case.returned_id
    return (
        "Turmas encontradas: exibindo 1 de 1 (/dashboard/turmas):\n"
        f"- {case.class_label} ({case.class_label}) | ID: {class_id} | ativa | "
        "sala: Sala 101 | alunos: 20 | frequência: 70% | sem chamada aberta | "
        f"rota: /dashboard/turmas/{class_id}"
    )


def _tool_result_for(case: TrajectoryCase):
    async def tool_result(name: str, arguments: dict[str, object]) -> str:
        del arguments
        if name == "list_classes":
            return _list_classes_result(case)
        if name == "get_class_attendance_report":
            return (
                f"Relatório de frequência da turma '{case.class_label}' "
                f"(subject_class_id: {case.returned_id}) — "
                f"rota: /dashboard/turmas/{case.returned_id}\n"
                "- Total de alunos: 4\n"
                "- Frequência média da turma: 70%\n"
                "- Alunos em risco (< 75%): 2\n"
                "- Ana Souza | frequência: 60% | em risco\n"
                "- Bruno Lima | frequência: 50% | em risco"
            )
        return f"Ferramenta '{name}' não é executada nesta avaliação."

    return tool_result


def _mark(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


async def run_evals() -> int:
    if not settings.gemini_api_key or not settings.gemini_api_key.strip():
        print(
            "Erro: GEMINI_API_KEY não configurada no .env.\n"
            "Defina GEMINI_API_KEY em classroom-api/.env antes de executar o eval.",
            file=sys.stderr,
        )
        return 1

    dataset_path = (
        Path(__file__).resolve().parent.parent / "evals" / "assistant_trajectory_dataset.json"
    )
    if not dataset_path.exists():
        print(f"Erro: Dataset não encontrado em {dataset_path}", file=sys.stderr)
        return 1

    cases = load_trajectory_cases(dataset_path)
    print("\n" + "=" * 104, flush=True)
    print(
        "LOCUS ASSISTANT — AVALIAÇÃO OFFLINE DE TRAJETÓRIA "
        f"({len(cases)} casos | temperature 0 | limite {MAX_TOOL_ITERATIONS})",
        flush=True,
    )
    print("=" * 104, flush=True)
    print(
        f"{'ID':<9} | {'Papel':<11} | {'Ordem':<6} | {'Id':<6} | "
        f"{'Limite':<6} | {'Latência':<8} | Chamadas",
        flush=True,
    )
    print("-" * 104, flush=True)

    outcomes: list[TrajectoryOutcome] = []
    for index, case in enumerate(cases):
        if index > 0:
            await asyncio.sleep(REQUEST_INTERVAL_SECONDS)
        provider = _PacedProvider(
            GeminiLLMProvider(
                api_key=settings.gemini_api_key,
                model=settings.gemini_chat_model,
                temperature=0.0,
            ),
            REQUEST_INTERVAL_SECONDS,
        )
        t0 = time.perf_counter()
        calls = await collect_trajectory(
            provider=provider,
            role=case.role,
            query=case.query,
            tool_result=_tool_result_for(case),
            max_tool_iterations=MAX_TOOL_ITERATIONS,
        )
        latency_ms = (time.perf_counter() - t0) * 1000.0
        outcome = score_trajectory(
            calls=calls,
            expected_tools=case.expected_tools,
            bound_step=case.bound_step,
            bound_arg=case.bound_arg,
            bound_value=case.returned_id,
            max_tool_iterations=MAX_TOOL_ITERATIONS,
            case_id=case.case_id,
        )
        outcomes.append(outcome)
        observed = " -> ".join(call.name for call in calls) or "(nenhuma)"
        print(
            f"{case.case_id:<9} | {case.role.value:<11} | "
            f"{_mark(outcome.sequence_hit):<6} | {_mark(outcome.bound_hit):<6} | "
            f"{_mark(outcome.within_limit):<6} | {latency_ms:>6.0f}ms | {observed}",
            flush=True,
        )

    summary = summarize_trajectories(outcomes)
    print("-" * 104)
    print(f"Trajetória completa:  {summary.passes}/{summary.total} ({summary.pass_rate * 100:.1f}%)")
    print("=" * 104)

    failures = [outcome for outcome in outcomes if not outcome.passed]
    if failures:
        print("\nCasos com sequência, id ou limite incorretos:")
        for failure in failures:
            print(f"  - [{failure.case_id}]")
            for problem in failure.problems:
                print(f"    {problem}")

    if not summary.passed:
        if summary.total == 0:
            reason = "nenhum caso foi avaliado"
        else:
            reason = (
                f"trajetória completa ({summary.pass_rate * 100:.1f}%) ficou abaixo de "
                f"{MIN_TRAJECTORY_RATE * 100:.0f}%"
            )
        print(f"\nFALHA: {reason}.", file=sys.stderr)
        return 1

    print(
        f"\nSUCESSO: trajetória completa = {summary.pass_rate * 100:.1f}% "
        f"(>= {MIN_TRAJECTORY_RATE * 100:.0f}%)."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_evals()))
