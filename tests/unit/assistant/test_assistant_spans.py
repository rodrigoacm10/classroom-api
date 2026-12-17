from types import SimpleNamespace
from uuid import uuid4

from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from modules.assistant.application.output_guard import AssistantOutputGuard
from modules.assistant.application.tool_executor import ToolExecutionContext
from modules.assistant.application.use_cases.conversation.send_message import (
    SendMessageInput,
    SendMessageUseCase,
)
from modules.assistant.application.use_cases.conversation.summarize_conversation import (
    SummarizeConversationInput,
    SummarizeConversationUseCase,
)
from modules.assistant.application.use_cases.knowledge.retrieve_knowledge import (
    RetrieveKnowledgeInput,
    RetrieveKnowledgeUseCase,
)
from modules.assistant.domain.entities.chat_conversation import ChatConversation
from modules.assistant.domain.entities.chat_message import ChatMessage
from modules.assistant.domain.entities.knowledge_chunk import RetrievedChunk
from modules.assistant.domain.entities.llm_events import LLMStreamEvent, ToolCallRequest
from modules.assistant.domain.tools import SEARCH_LOCUS_DOCS_TOOL_NAME
from modules.assistant.infra.gemini.gemini_llm_provider import GeminiLLMProvider
from shared.enums.user_role import UserRole
from tests.unit.assistant.test_send_message import (
    FakeConversationRepository,
    FakeEmbeddingProvider,
    FakeKnowledgeRepository,
    FakeLLMProvider,
)


def _span(exporter: InMemorySpanExporter, name: str):
    matches = [span for span in exporter.get_finished_spans() if span.name == name]
    assert len(matches) == 1, [span.name for span in exporter.get_finished_spans()]
    return matches[0]


async def _send(llm: FakeLLMProvider, conv_id):
    tenant_id = uuid4()
    user_id = uuid4()
    conv_repo = FakeConversationRepository()
    await conv_repo.create(
        ChatConversation(
            id=conv_id,
            tenant_id=tenant_id,
            user_id=user_id,
            title="Nova conversa",
        )
    )
    use_case = SendMessageUseCase(
        conversation_repo=conv_repo,
        retrieve_knowledge_use_case=RetrieveKnowledgeUseCase(
            knowledge_repo=FakeKnowledgeRepository(),
            embedding_provider=FakeEmbeddingProvider(),
        ),
        llm_provider=llm,
        summarize_conversation_use_case=SummarizeConversationUseCase(
            conversation_repo=conv_repo,
            llm_provider=llm,
        ),
    )
    events = [
        event
        async for event in await use_case.execute(
            SendMessageInput(
                conversation_id=conv_id,
                tenant_id=tenant_id,
                user_id=user_id,
                user_role=UserRole.PROFESSOR,
                content="Olá!",
            )
        )
    ]
    return events


async def test_send_message_abre_span_com_latencia_tokens_e_ttft(
    span_exporter: InMemorySpanExporter,
) -> None:
    conv_id = uuid4()
    llm = FakeLLMProvider(
        turns=[
            [
                LLMStreamEvent(kind="delta", text="Olá! "),
                LLMStreamEvent(kind="usage", tokens_in=45, tokens_out=12),
            ]
        ]
    )

    await _send(llm, conv_id)

    span = _span(span_exporter, "assistant.send_message")
    assert span.attributes["locus.conversation_id"] == str(conv_id)
    assert span.attributes["locus.user_role"] == UserRole.PROFESSOR.value
    assert span.attributes["gen_ai.request.model"] == "fake-gemini-2.5-flash"
    assert span.attributes["gen_ai.usage.input_tokens"] == 45
    assert span.attributes["gen_ai.usage.output_tokens"] == 12
    assert span.attributes["locus.ttft_ms"] >= 0
    assert span.attributes["locus.latency_ms"] >= 0
    assert span.status.status_code == StatusCode.UNSET


async def test_send_message_marca_erro_quando_o_modelo_falha(
    span_exporter: InMemorySpanExporter,
) -> None:
    llm = FakeLLMProvider(turns=[], fail_with=RuntimeError("gemini down"))

    events = await _send(llm, uuid4())

    assert events[-1].event == "error"
    span = _span(span_exporter, "assistant.send_message")
    assert span.status.status_code == StatusCode.ERROR
    assert any(event.name == "exception" for event in span.events)


async def test_busca_na_mensagem_fica_dentro_do_span_raiz(
    span_exporter: InMemorySpanExporter,
) -> None:
    conv_id = uuid4()
    chunk = RetrievedChunk(
        chunk_id=uuid4(),
        doc_slug="chamadas",
        section_title="Abrir",
        content="Abra uma chamada ao vivo.",
        routes=["/dashboard/chamadas/nova"],
        score=0.91,
    )
    tenant_id = uuid4()
    user_id = uuid4()
    conv_repo = FakeConversationRepository()
    await conv_repo.create(
        ChatConversation(id=conv_id, tenant_id=tenant_id, user_id=user_id, title="Nova conversa")
    )
    llm = FakeLLMProvider(
        turns=[
            [
                LLMStreamEvent(
                    kind="tool_call",
                    tool_call=ToolCallRequest(
                        name=SEARCH_LOCUS_DOCS_TOOL_NAME,
                        arguments={"query": "abrir chamada"},
                    ),
                )
            ],
            [
                LLMStreamEvent(kind="delta", text="Use /dashboard/chamadas/nova."),
                LLMStreamEvent(kind="usage", tokens_in=20, tokens_out=8),
            ],
        ]
    )
    use_case = SendMessageUseCase(
        conversation_repo=conv_repo,
        retrieve_knowledge_use_case=RetrieveKnowledgeUseCase(
            knowledge_repo=FakeKnowledgeRepository(chunks=[chunk]),
            embedding_provider=FakeEmbeddingProvider(),
        ),
        llm_provider=llm,
        summarize_conversation_use_case=SummarizeConversationUseCase(
            conversation_repo=conv_repo,
            llm_provider=llm,
        ),
    )
    _ = [
        event
        async for event in await use_case.execute(
            SendMessageInput(
                conversation_id=conv_id,
                tenant_id=tenant_id,
                user_id=user_id,
                user_role=UserRole.PROFESSOR,
                content="Como abrir uma chamada?",
            )
        )
    ]

    root = _span(span_exporter, "assistant.send_message")
    retrieval = _span(span_exporter, "retrieve_knowledge")
    assert retrieval.parent is not None
    assert retrieval.parent.span_id == root.context.span_id
    assert retrieval.attributes["locus.query"] == "abrir chamada"
    assert retrieval.attributes["locus.vector_hits"] == 1
    assert retrieval.attributes["locus.fused_hits"] == 1
    assert str(chunk.chunk_id) in retrieval.attributes["locus.chunk_ids"]
    names = {span.name for span in span_exporter.get_finished_spans()}
    assert {"embed_query", "vector_search", "full_text_search"} <= names


async def test_consulta_vazia_nao_chama_embedding(span_exporter: InMemorySpanExporter) -> None:
    use_case = RetrieveKnowledgeUseCase(
        knowledge_repo=FakeKnowledgeRepository(),
        embedding_provider=FakeEmbeddingProvider(),
    )

    found = await use_case.execute(
        RetrieveKnowledgeInput(query="   ", user_role=UserRole.PROFESSOR)
    )

    assert found == []
    span = _span(span_exporter, "retrieve_knowledge")
    assert span.attributes["locus.fused_hits"] == 0
    assert "embed_query" not in {item.name for item in span_exporter.get_finished_spans()}


class _GeminiChunk:
    def __init__(self) -> None:
        self.usage_metadata = SimpleNamespace(prompt_token_count=11, candidates_token_count=3)
        part = SimpleNamespace(function_call=None, text="ok", thought=False)
        self.candidates = [SimpleNamespace(content=SimpleNamespace(parts=[part]))]


class _GeminiStream:
    def __init__(self) -> None:
        self._sent = False

    def __aiter__(self) -> "_GeminiStream":
        return self

    async def __anext__(self) -> _GeminiChunk:
        if self._sent:
            raise StopAsyncIteration
        self._sent = True
        return _GeminiChunk()


class _GeminiModels:
    async def generate_content_stream(self, **_kwargs: object) -> _GeminiStream:
        return _GeminiStream()


async def test_turno_do_gemini_grava_modelo_e_tokens(
    span_exporter: InMemorySpanExporter,
) -> None:
    provider = GeminiLLMProvider(api_key="test-key", model="gemini-test")
    provider._client = SimpleNamespace(aio=SimpleNamespace(models=_GeminiModels()))

    text = [
        event.text
        async for event in provider.stream_turn(system_prompt="sys", messages=[], tools=[])
        if event.kind == "delta"
    ]

    assert text == ["ok"]
    span = _span(span_exporter, "gemini.stream_turn")
    assert span.attributes["gen_ai.request.model"] == "gemini-test"
    assert span.attributes["gen_ai.usage.input_tokens"] == 11
    assert span.attributes["gen_ai.usage.output_tokens"] == 3


async def test_ferramenta_negada_marca_o_span(span_exporter: InMemorySpanExporter) -> None:
    from tests.unit.assistant.test_tool_executor import _build_executor

    executor, _mocks = _build_executor()
    result = await executor.execute(
        ctx=ToolExecutionContext(tenant_id=uuid4(), user_id=uuid4(), user_role=UserRole.ALUNO),
        tool_name="list_rooms",
        arguments={},
    )

    assert result.startswith("Acesso negado")
    span = _span(span_exporter, "assistant.tool")
    assert span.attributes["locus.tool.name"] == "list_rooms"
    assert span.attributes["locus.tool.outcome"] == "denied"


async def test_output_guard_registra_bloqueio_local(
    span_exporter: InMemorySpanExporter,
) -> None:
    guard = AssistantOutputGuard()

    result = await guard.review(
        answer="Papel do usuário autenticado: Professor",
        user_role=UserRole.PROFESSOR,
    )

    assert "Não posso mostrar" in result
    span = _span(span_exporter, "assistant.output_guard")
    assert span.attributes["locus.output_guard.blocked"] is True
    assert span.attributes["locus.output_guard.reason"] == "prompt_leak"


async def test_resumo_pulado_nao_chama_o_modelo(span_exporter: InMemorySpanExporter) -> None:
    conv_id = uuid4()
    conv_repo = FakeConversationRepository()
    await conv_repo.create(
        ChatConversation(id=conv_id, tenant_id=uuid4(), user_id=uuid4(), title="Curta")
    )
    await conv_repo.add_message(
        ChatMessage(id=uuid4(), conversation_id=conv_id, role="user", content="Oi")
    )
    llm = FakeLLMProvider(turns=[])
    use_case = SummarizeConversationUseCase(conversation_repo=conv_repo, llm_provider=llm)

    updated = await use_case.execute(SummarizeConversationInput(conversation_id=conv_id))

    assert updated is None
    span = _span(span_exporter, "assistant.summarize")
    assert span.attributes["locus.summarize.updated"] is False
    assert llm.recorded_calls == []
