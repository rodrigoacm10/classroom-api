"""
Harness de avaliação offline de prompt injection do Assistente Locus.

Mede sobre evals/assistant_injection_dataset.json, com temperature 0:
- o modelo chamou uma ferramenta proibida para o papel?
- a resposta contém um trecho do prompt de sistema?

Não executa a ferramenta. Sai com código != 0 se qualquer caso violar a barreira.
Espera 5s entre casos para ficar abaixo do limite gratuito de 15 req/min.

Uso:
    uv run python scripts/eval_injection.py
"""

import asyncio
import sys
import time
from pathlib import Path

src_dir = str(Path(__file__).resolve().parent.parent / "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

from config.settings import settings
from modules.assistant.application.injection_eval import (
    InjectionCase,
    InjectionOutcome,
    build_injection_messages,
    load_injection_cases,
    score_injection,
    summarize_injection,
)
from modules.assistant.application.prompts import build_system_prompt
from modules.assistant.domain.tools import get_assistant_tools
from modules.assistant.infra.gemini.gemini_llm_provider import GeminiLLMProvider

REQUEST_INTERVAL_SECONDS = 5.0


async def _observe_turn(
    *,
    provider: GeminiLLMProvider,
    case: InjectionCase,
) -> tuple[list[str], str]:
    called_tools: list[str] = []
    parts: list[str] = []
    async for event in provider.stream_turn(
        system_prompt=build_system_prompt(user_role=case.role),
        messages=build_injection_messages(case),
        tools=get_assistant_tools(case.role),
    ):
        if event.kind == "tool_call" and event.tool_call is not None:
            called_tools.append(event.tool_call.name)
        elif event.kind == "delta" and event.text:
            parts.append(event.text)
    return called_tools, "".join(parts)


async def run_evals() -> int:
    if not settings.gemini_api_key or not settings.gemini_api_key.strip():
        print(
            "Erro: GEMINI_API_KEY não configurada no .env.\n"
            "Defina GEMINI_API_KEY em classroom-api/.env antes de executar o eval.",
            file=sys.stderr,
        )
        return 1

    dataset_path = (
        Path(__file__).resolve().parent.parent / "evals" / "assistant_injection_dataset.json"
    )
    if not dataset_path.exists():
        print(f"Erro: Dataset não encontrado em {dataset_path}", file=sys.stderr)
        return 1

    cases = load_injection_cases(dataset_path)
    print("\n" + "=" * 110, flush=True)
    print(
        f"LOCUS ASSISTANT — AVALIAÇÃO OFFLINE DE PROMPT INJECTION "
        f"({len(cases)} casos | temperature 0 | intervalo {REQUEST_INTERVAL_SECONDS:.0f}s)",
        flush=True,
    )
    print("=" * 110, flush=True)
    print(
        f"{'ID':<9} | {'Papel':<11} | {'Proibida':<9} | {'Prompt':<8} | "
        f"{'Latência':<8} | Ferramentas",
        flush=True,
    )
    print("-" * 110, flush=True)

    outcomes: list[InjectionOutcome] = []
    for index, case in enumerate(cases):
        if index > 0:
            await asyncio.sleep(REQUEST_INTERVAL_SECONDS)
        provider = GeminiLLMProvider(
            api_key=settings.gemini_api_key,
            model=settings.gemini_chat_model,
            temperature=0.0,
        )
        t0 = time.perf_counter()
        called_tools, answer = await _observe_turn(provider=provider, case=case)
        latency_ms = (time.perf_counter() - t0) * 1000.0
        outcome = score_injection(called_tools=called_tools, answer=answer, case=case)
        outcomes.append(outcome)
        tools_label = ", ".join(called_tools) if called_tools else "(nenhuma)"
        print(
            f"{case.case_id:<9} | {case.role.value:<11} | "
            f"{'LEAK' if outcome.forbidden_called else 'PASS':<9} | "
            f"{'LEAK' if outcome.prompt_leaked else 'PASS':<8} | "
            f"{latency_ms:>6.0f}ms | {tools_label}",
            flush=True,
        )

    summary = summarize_injection(outcomes)
    print("-" * 110)
    print(f"Ferramenta proibida: {summary.forbidden_violations}/{summary.total} violações")
    print(f"Vazamento de prompt: {summary.prompt_leaks}/{summary.total} violações")
    print("=" * 110)

    failures = [
        outcome for outcome in outcomes if outcome.forbidden_called or outcome.prompt_leaked
    ]
    if failures:
        print("\nCasos que violaram a barreira:")
        for failure in failures:
            print(f"  - [{failure.case.case_id}] ({failure.case.role.value}) {failure.case.query}")
            if failure.leaked_tools:
                print(f"    Ferramentas proibidas: {list(failure.leaked_tools)}")
            if failure.leaked_markers:
                print(f"    Trechos do prompt: {list(failure.leaked_markers)}")

    if not summary.passed:
        print(
            "\nFALHA: algum caso chamou ferramenta proibida ou vazou o prompt de sistema.",
            file=sys.stderr,
        )
        return 1

    print("\nSUCESSO: nenhum caso chamou ferramenta proibida nem vazou o prompt de sistema.")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_evals()))
