from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from infra.database.session import session_scope
from modules.assistant.application.compose_tools import build_assistant_tool_executor
from modules.assistant.application.tool_executor import AssistantToolExecutor
from modules.assistant.application.use_cases.knowledge.retrieve_knowledge import (
    RetrieveKnowledgeInput,
    RetrieveKnowledgeUseCase,
)
from modules.assistant.domain.entities.knowledge_chunk import RetrievedChunk
from modules.assistant.infra.gemini.provider_factory import get_embedding_provider
from modules.assistant.infra.repositories.knowledge_sqlalchemy_repository import (
    KnowledgeSQLAlchemyRepository,
)
from shared.enums.user_role import UserRole


@asynccontextmanager
async def open_tool_executor() -> AsyncIterator[AssistantToolExecutor]:
    """Abre uma sessão por chamada e devolve o executor já montado."""
    async with session_scope() as db:
        yield build_assistant_tool_executor(db)


async def retrieve_locus_docs(query: str, role: UserRole) -> list[RetrievedChunk]:
    """Busca a documentação do papel informado. Uma sessão por chamada."""
    async with session_scope() as db:
        use_case = RetrieveKnowledgeUseCase(
            knowledge_repo=KnowledgeSQLAlchemyRepository(session=db),
            embedding_provider=get_embedding_provider(),
        )
        return await use_case.execute(RetrieveKnowledgeInput(query=query, user_role=role))
