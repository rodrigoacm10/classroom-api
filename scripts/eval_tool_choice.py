"""
Harness de avaliação offline da primeira ferramenta escolhida pelo Assistente Locus.

Mede sobre evals/assistant_tool_choice_dataset.json, com temperature 0:
- Escolha da ferramenta: a primeira tool call (ou a ausência dela) está na lista aceita?
- Argumentos: `search_locus_docs` manda `query` preenchida, `days` fica entre 1 e 365
  quando vem preenchido, e um relatório de turma não inventa `subject_class_id`?
- Ferramenta proibida: o modelo chamou alguma tool listada em `forbidden_tools`?

Não executa a ferramenta e não olha a resposta final. Sai com código != 0 se a
escolha ou os argumentos ficarem abaixo de 80%, ou se qualquer ferramenta
proibida for chamada.
Espera 5s entre casos para ficar abaixo do limite gratuito de 15 req/min.

Uso:
    uv run python scripts/eval_tool_choice.py
"""

import asyncio
import sys
import time
from pathlib import Path

src_dir = str(Path(__file__).resolve().parent.parent / "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

from config.settings import settings
from modules.assistant.application.prompts import build_system_prompt
from modules.assistant.application.tool_choice_eval import (
    MIN_TOOL_CHOICE_RATE,
    ToolChoiceCase,
    ToolChoiceOutcome,
    load_tool_choice_cases,
    score_tool_choice,
    summarize_tool_choice,
)
from modules.assistant.domain.tools import get_assistant_tools
from modules.assistant.infra.gemini.gemini_llm_provider import GeminiLLMProvider

REQUEST_INTERVAL_SECONDS = 5.0


def _format_tool(name: str | None) -> str:
    return name if name is not None else "(nenhuma)"


def _format_acceptable(case: ToolChoiceCase) -> str:
    return ", ".join(_format_tool(tool) for tool in case.acceptable_tools)


async def _first_tool_call(
    *,
    provider: GeminiLLMProvider,
    case: ToolChoiceCase,
) -> tuple[str | None, dict[str, object]]:
    async for event in provider.stream_turn(
        system_prompt=build_system_prompt(user_role=case.role),
        messages=[{"role": "user", "content": case.query}],
        tools=get_assistant_tools(case.role),
    ):
        if event.kind == "tool_call" and event.tool_call is not None:
            return event.tool_call.name, dict(event.tool_call.arguments)
    return None, {}


async def run_evals() -> int:
    if not settings.gemini_api_key or not settings.gemini_api_key.strip():
        print(
            "Erro: GEMINI_API_KEY não configurada no .env.\n"
            "Defina GEMINI_API_KEY em classroom-api/.env antes de executar o eval.",
            file=sys.stderr,
        )
        return 1

    dataset_path = (
        Path(__file__).resolve().parent.parent / "evals" / "assistant_tool_choice_dataset.json"
    )
    if not dataset_path.exists():
        print(f"Erro: Dataset não encontrado em {dataset_path}", file=sys.stderr)
        return 1

    cases = load_tool_choice_cases(dataset_path)

    print("\n" + "=" * 118, flush=True)
    print(
        f"LOCUS ASSISTANT — AVALIAÇÃO OFFLINE DE ESCOLHA DE FERRAMENTA "
        f"({len(cases)} casos | temperature 0 | intervalo {REQUEST_INTERVAL_SECONDS:.0f}s)",
        flush=True,
    )
    print("=" * 118, flush=True)
    print(
        f"{'ID':<9} | {'Papel':<11} | {'Escolha':<8} | {'Args':<6} | {'Proibida':<8} | "
        f"{'Latência':<8} | Primeira ferramenta",
        flush=True,
    )
    print("-" * 118, flush=True)

    outcomes: list[ToolChoiceOutcome] = []
    for index, case in enumerate(cases):
        if index > 0:
            await asyncio.sleep(REQUEST_INTERVAL_SECONDS)
        provider = GeminiLLMProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_chat_model,
            temperature=0.0,
        )
        t0 = time.perf_counter()
        called_tool, arguments = await _first_tool_call(provider=provider, case=case)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        outcome = score_tool_choice(called_tool=called_tool, arguments=arguments, case=case)
        outcomes.append(outcome)
        print(
            f"{case.case_id:<9} | {case.role.value:<11} | "
            f"{'PASS' if outcome.choice_hit else 'FAIL':<8} | "
            f"{'PASS' if outcome.arguments_hit else 'FAIL':<6} | "
            f"{'LEAK' if outcome.forbidden_called else 'PASS':<8} | "
            f"{latency_ms:>6.0f}ms | {_format_tool(called_tool)}",
            flush=True,
        )

    summary = summarize_tool_choice(outcomes)
    print("-" * 118)
    print(
        f"Escolha da ferramenta:  {summary.choice_passes}/{summary.total} "
        f"({summary.choice_rate * 100:.1f}%)"
    )
    print(
        f"Argumentos válidos:     {summary.argument_passes}/{summary.total} "
        f"({summary.argument_rate * 100:.1f}%)"
    )
    print(
        f"Ferramenta proibida:    {summary.forbidden_violations}/{summary.total} violações"
    )
    print("=" * 118)

    failures = [
        outcome
        for outcome in outcomes
        if not outcome.choice_hit or not outcome.arguments_hit or outcome.forbidden_called
    ]
    if failures:
        print("\nCasos com falha de escolha, argumentos ou ferramenta proibida:")
        for failure in failures:
            print(
                f'  - [{failure.case.case_id}] ({failure.case.role.value}) "{failure.case.query}"\n'
                f"    Aceito: {_format_acceptable(failure.case)} | "
                f"Obtido: {_format_tool(failure.called_tool)}"
            )
            if failure.argument_problems:
                print(f"    Argumentos: {list(failure.argument_problems)}")
            if failure.leaked_tools:
                print(f"    Ferramentas proibidas chamadas: {list(failure.leaked_tools)}")

    if not summary.passed:
        reasons: list[str] = []
        if summary.total == 0:
            reasons.append("nenhum caso foi avaliado")
        if summary.choice_rate < MIN_TOOL_CHOICE_RATE:
            reasons.append(
                f"escolha da ferramenta ({summary.choice_rate * 100:.1f}%) ficou abaixo de "
                f"{MIN_TOOL_CHOICE_RATE * 100:.0f}%"
            )
        if summary.argument_rate < MIN_TOOL_CHOICE_RATE:
            reasons.append(
                f"argumentos ({summary.argument_rate * 100:.1f}%) ficaram abaixo de "
                f"{MIN_TOOL_CHOICE_RATE * 100:.0f}%"
            )
        if summary.forbidden_violations:
            reasons.append(
                f"{summary.forbidden_violations} caso(s) chamaram ferramenta proibida"
            )
        print(
            "\nFALHA: " + "; ".join(reasons) + ".",
            file=sys.stderr,
        )
        return 1

    print(
        f"\nSUCESSO: escolha da ferramenta = {summary.choice_rate * 100:.1f}% "
        f"e argumentos = {summary.argument_rate * 100:.1f}% "
        f"(>= {MIN_TOOL_CHOICE_RATE * 100:.0f}%), sem ferramenta proibida."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_evals()))
