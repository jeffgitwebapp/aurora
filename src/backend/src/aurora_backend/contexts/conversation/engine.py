"""Escolhe o motor de conhecimento/resposta da conversa pelo ambiente.

AURORA_CHAT_ENGINE:
- fixtures (padrão): frases-fixture do protótipo (KnowledgeService + ChatResponseService);
- base: base curada vigente, só BM25, sem LLM (KnowledgeBaseService + SourceReplyService);
- llm: base curada com seleção de trechos pelo LLM do AURORA_LLM_PROVIDER (D-12/D-13).

AURORA_KB_SOURCE (motores base e llm; padrão snapshot, G4/T3):
- snapshot: o snapshot versionado no código, só BM25 (comportamento anterior);
- mongo: a versão ativa publicada pela equipe, por vetores (BM25 de reserva). Ligada na
  subida (lifespan) e exige Mongo e busca vetorial; sem eles o app não sobe.
  No motor fixtures a fonte não tem efeito (o log de subida avisa).

AURORA_AGENTIC_SEARCH (só no motor llm; padrão false): com true, o LLM pode pedir
até 2 buscas extras com termos técnicos antes de escolher os trechos (F4).

Triagem, escopo e oferta continuam determinísticos em todos os motores (U-01).
Configuração inválida impede a subida do app; nunca há troca silenciosa de motor.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

from aurora_backend.contexts.conversation.services.chat_response.port import (
    ChatResponseGenerator,
)
from aurora_backend.contexts.conversation.services.chat_response.service import (
    ChatResponseService,
)
from aurora_backend.contexts.conversation.services.chat_response.source_reply import (
    SourceReplyService,
)
from aurora_backend.contexts.conversation.services.knowledge.port import KnowledgeRetriever
from aurora_backend.contexts.conversation.services.knowledge.service import KnowledgeService

if TYPE_CHECKING:
    from aurora_backend.contexts.conversation.services.knowledge_base.service import (
        KnowledgeBaseService,
    )


class ChatEngine(StrEnum):
    FIXTURES = "fixtures"
    BASE = "base"
    LLM = "llm"


class KnowledgeSource(StrEnum):
    SNAPSHOT = "snapshot"
    MONGO = "mongo"


class ChatEngineConfigurationError(ValueError):
    """Motor desconhecido ou dependência do motor mal configurada."""


@dataclass(frozen=True)
class ConversationEngine:
    engine: ChatEngine
    knowledge_service: KnowledgeRetriever
    chat_response_service: ChatResponseGenerator
    description: str
    knowledge_source: KnowledgeSource = KnowledgeSource.SNAPSHOT
    # Serviço que a subida liga ao Mongo quando knowledge_source é mongo.
    knowledge_base: "KnowledgeBaseService | None" = None


def engine_from_env(env: Mapping[str, str] = os.environ) -> ChatEngine:
    raw = env.get("AURORA_CHAT_ENGINE", ChatEngine.FIXTURES.value).strip().lower()
    try:
        return ChatEngine(raw)
    except ValueError as exc:
        options = ", ".join(engine.value for engine in ChatEngine)
        raise ChatEngineConfigurationError(
            f"AURORA_CHAT_ENGINE inválido: {raw!r} (use {options})"
        ) from exc


def knowledge_source_from_env(env: Mapping[str, str] = os.environ) -> KnowledgeSource:
    raw = env.get("AURORA_KB_SOURCE", KnowledgeSource.SNAPSHOT.value).strip().lower()
    try:
        return KnowledgeSource(raw)
    except ValueError:
        options = ", ".join(source.value for source in KnowledgeSource)
        raise ChatEngineConfigurationError(
            f"AURORA_KB_SOURCE inválido: {raw!r} (use {options})"
        ) from None


def agentic_search_from_env(env: Mapping[str, str] = os.environ) -> bool:
    raw = env.get("AURORA_AGENTIC_SEARCH", "false").strip().lower()
    if raw in ("true", "1"):
        return True
    if raw in ("false", "0", ""):
        return False
    raise ChatEngineConfigurationError(
        f"AURORA_AGENTIC_SEARCH inválido: {raw!r} (use true ou false)"
    )


def build_conversation_engine(env: Mapping[str, str] = os.environ) -> ConversationEngine:
    engine = engine_from_env(env)
    source = knowledge_source_from_env(env)
    if engine is ChatEngine.FIXTURES:
        # As fixtures não consultam a base: a fonte não tem efeito, e o log diz isso
        # (o compose liga mongo por padrão e pode subir sem src/backend/.env).
        ignored = " (AURORA_KB_SOURCE ignorada)" if source is KnowledgeSource.MONGO else ""
        return ConversationEngine(
            engine=engine,
            knowledge_service=KnowledgeService(),
            chat_response_service=ChatResponseService(),
            description=f"fixtures do protótipo{ignored}",
        )

    from aurora_backend.contexts.conversation.services.knowledge_base.repository import (
        KnowledgeBaseRepository,
    )
    from aurora_backend.contexts.conversation.services.knowledge_base.service import (
        KnowledgeBaseService,
    )
    from aurora_backend.contexts.conversation.services.knowledge_base.source import (
        PendingSource,
    )

    if source is KnowledgeSource.MONGO:
        knowledge: Any = PendingSource()
        base_description = "base: versão ativa no Mongo, busca por vetores (BM25 de reserva)"
    else:
        knowledge = KnowledgeBaseRepository.from_file()
        base_description = f"base {knowledge.kb_version} (snapshot), BM25"
    if engine is ChatEngine.BASE:
        knowledge_base = KnowledgeBaseService(knowledge)
        return ConversationEngine(
            engine=engine,
            knowledge_service=knowledge_base,
            chat_response_service=SourceReplyService(),
            description=f"{base_description} sem LLM",
            knowledge_source=source,
            knowledge_base=knowledge_base,
        )

    from aurora_backend.contexts.conversation.services.answer_guardrail.service import (
        AnswerGuardrailService,
    )
    from aurora_backend.contexts.conversation.services.grounded_answer.service import (
        GroundedAnswerService,
    )
    from aurora_backend.contexts.conversation.services.knowledge_base.agentic_selector import (
        LanguageModelAgenticChunkSelector,
    )
    from aurora_backend.contexts.conversation.services.knowledge_base.selector import (
        LanguageModelChunkSelector,
    )
    from aurora_backend.contexts.conversation.services.language_model.factory import (
        LanguageModelConfigurationError,
        LanguageModelSettings,
        create_language_model,
    )

    agentic_search = agentic_search_from_env(env)
    try:
        settings = LanguageModelSettings.from_env(env)
        language_model = create_language_model(settings, env)
    except LanguageModelConfigurationError as exc:
        raise ChatEngineConfigurationError(f"AURORA_CHAT_ENGINE=llm: {exc}") from exc
    knowledge_base = KnowledgeBaseService(
        knowledge,
        selector=(
            LanguageModelAgenticChunkSelector(language_model)
            if agentic_search
            else LanguageModelChunkSelector(language_model)
        ),
    )
    return ConversationEngine(
        engine=engine,
        knowledge_service=knowledge_base,
        chat_response_service=GroundedAnswerService(language_model, AnswerGuardrailService()),
        knowledge_source=source,
        knowledge_base=knowledge_base,
        description=(
            f"{base_description} + seleção e redação por "
            f"{settings.provider}/{settings.model}"
            + (" com busca reformulada (até 2 buscas extras)" if agentic_search else "")
        ),
    )
