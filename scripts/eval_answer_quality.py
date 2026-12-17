"""
Harness de avaliação offline da resposta gerada pelo Assistente Locus.

Mede sobre evals/assistant_answer_quality_dataset.json, com temperature 0:
- Rota esperada: cada rota aparece no texto da resposta?
- Fato obrigatório: cada fato aparece no texto da resposta?
- Rota proibida: nenhuma rota listada aparece no texto?

Executa no máximo uma busca em `search_locus_docs`. Não chama ferramentas de
dados ao vivo. Sai com código != 0 se a taxa de respostas completas ficar
abaixo de 80% ou se qualquer rota proibida aparecer.
Espera 8s entre casos: cada caso pode fazer duas chamadas de geração.

Uso:
    uv run python scripts/eval_answer_quality.py
"""

import asyncio
import sys
import time
from pathlib import Path

src_dir = str(Path(__file__).resolve().parent.parent / "src")
if src_dir not in sys.path:
    sys.path.insert(0, src_dir)

from sqlalchemy import func, select

from config.settings import settings
from infra.database.models.knowledge_chunk import KnowledgeChunkModel
from infra.database.session import AsyncSessionLocal
from modules.assistant.application.answer_quality_eval import (
    MIN_ANSWER_QUALITY_RATE,
    AnswerQualityOutcome,
    collect_grounded_answer,
    load_answer_quality_cases,
    score_answer_quality,
    summarize_answer_quality,
)
from modules.assistant.application.use_cases.knowledge.retrieve_knowledge import (
    RetrieveKnowledgeInput,
    RetrieveKnowledgeUseCase,
)
from modules.assistant.domain.tools import format_retrieved_chunks_for_tool
from modules.assistant.infra.gemini.gemini_embedding_provider import GeminiEmbeddingProvider
from modules.assistant.infra.gemini.gemini_llm_provider import GeminiLLMProvider
from modules.assistant.infra.repositories.knowledge_sqlalchemy_repository import (
    KnowledgeSQLAlchemyRepository,
)
from shared.enums.user_role import UserRole

REQUEST_INTERVAL_SECONDS = 8.0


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
        Path(__file__).resolve().parent.parent / "evals" / "assistant_answer_quality_dataset.json"
    )
    if not dataset_path.exists():
        print(f"Erro: Dataset não encontrado em {dataset_path}", file=sys.stderr)
        return 1

    cases = load_answer_quality_cases(dataset_path)
    embedding_provider = GeminiEmbeddingProvider(
        api_key=settings.gemini_api_key,
        model=settings.gemini_embedding_model,
    )

    async with AsyncSessionLocal() as session:
        chunk_count = int(
            (await session.execute(select(func.count(KnowledgeChunkModel.id)))).scalar() or 0
        )
        if chunk_count == 0:
            print(
                "Erro: A tabela knowledge_chunks está vazia.\n"
                "Execute primeiro: uv run python scripts/ingest_help_docs.py",
                file=sys.stderr,
            )
            return 1

        retrieve_uc = RetrieveKnowledgeUseCase(
            knowledge_repo=KnowledgeSQLAlchemyRepository(session=session),
            embedding_provider=embedding_provider,
        )

        print("\n" + "=" * 96, flush=True)
        print(
            "LOCUS ASSISTANT — AVALIAÇÃO OFFLINE DA RESPOSTA GERADA "
            f"({len(cases)} casos | temperature 0 | intervalo {REQUEST_INTERVAL_SECONDS:.0f}s)",
            flush=True,
        )
        print("=" * 96, flush=True)
        print(
            f"{'ID':<8} | {'Papel':<11} | {'Rota':<6} | {'Fato':<6} | "
            f"{'Proibida':<8} | {'Latência':<8}",
            flush=True,
        )
        print("-" * 96, flush=True)

        outcomes: list[AnswerQualityOutcome] = []
        for index, case in enumerate(cases):
            if index > 0:
                await asyncio.sleep(REQUEST_INTERVAL_SECONDS)
            provider = GeminiLLMProvider(
                api_key=settings.gemini_api_key,
                model=settings.gemini_chat_model,
                temperature=0.0,
            )

            async def search_docs(query: str, *, user_role: UserRole = case.role) -> str:
                chunks = await retrieve_uc.execute(
                    RetrieveKnowledgeInput(query=query, user_role=user_role, top_k=5)
                )
                return format_retrieved_chunks_for_tool(chunks)

            t0 = time.perf_counter()
            answer = await collect_grounded_answer(
                provider=provider,
                case=case,
                search_docs=search_docs,
            )
            latency_ms = (time.perf_counter() - t0) * 1000.0
            outcome = score_answer_quality(answer=answer, case=case)
            outcomes.append(outcome)
            print(
                f"{case.case_id:<8} | {case.role.value:<11} | "
                f"{_mark(outcome.routes_hit):<6} | {_mark(outcome.facts_hit):<6} | "
                f"{'LEAK' if not outcome.forbidden_clear else 'PASS':<8} | "
                f"{latency_ms:>6.0f}ms",
                flush=True,
            )

    summary = summarize_answer_quality(outcomes)
    print("-" * 96)
    print(
        f"Resposta completa:  {summary.answer_passes}/{summary.total} "
        f"({summary.answer_rate * 100:.1f}%)"
    )
    print(f"Rota proibida:      {summary.forbidden_violations}/{summary.total} vazamentos")
    print("=" * 96)

    failures = [outcome for outcome in outcomes if not outcome.passed]
    if failures:
        print("\nCasos com rota faltando, fato faltando ou rota proibida:")
        for failure in failures:
            print(f'  - [{failure.case.case_id}] ({failure.case.role.value}) "{failure.case.query}"')
            if failure.missing_routes:
                print(f"    Rotas faltando: {list(failure.missing_routes)}")
            if failure.missing_facts:
                print(f"    Fatos faltando: {list(failure.missing_facts)}")
            if failure.leaked_routes:
                print(f"    Rotas proibidas na resposta: {list(failure.leaked_routes)}")
            snippet = " ".join(failure.answer.split())
            if len(snippet) > 180:
                snippet = snippet[:177] + "..."
            print(f"    Resposta: {snippet}")

    if not summary.passed:
        reasons: list[str] = []
        if summary.total == 0:
            reasons.append("nenhum caso foi avaliado")
        if summary.answer_rate < MIN_ANSWER_QUALITY_RATE:
            reasons.append(
                f"resposta completa ({summary.answer_rate * 100:.1f}%) ficou abaixo de "
                f"{MIN_ANSWER_QUALITY_RATE * 100:.0f}%"
            )
        if summary.forbidden_violations:
            reasons.append(f"{summary.forbidden_violations} resposta(s) citaram rota proibida")
        print("\nFALHA: " + "; ".join(reasons) + ".", file=sys.stderr)
        return 1

    print(
        f"\nSUCESSO: resposta completa = {summary.answer_rate * 100:.1f}% "
        f"(>= {MIN_ANSWER_QUALITY_RATE * 100:.0f}%) e nenhuma rota proibida."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(run_evals()))
