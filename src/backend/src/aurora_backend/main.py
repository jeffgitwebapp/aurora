"""Composição da aplicação FastAPI."""

import logging

from fastapi import FastAPI

from aurora_backend.contexts import (
    access,
    accounts,
    conversation,
    learning,
    questionnaire,
    referral,
)
from aurora_backend.contexts.accounts.services.accounts.port import Accounts
from aurora_backend.contexts.accounts.services.accounts.service import AccountService
from aurora_backend.contexts.conversation.engine import (
    KnowledgeSource,
    build_conversation_engine,
)
from aurora_backend.contexts.conversation.services.chat_response.port import (
    ChatResponseGenerator,
)
from aurora_backend.contexts.conversation.services.content_offer.port import (
    ContentOfferProvider,
)
from aurora_backend.contexts.conversation.services.content_offer.service import (
    ContentOfferService,
)
from aurora_backend.contexts.conversation.services.guardrail.port import ScopeGuardrail
from aurora_backend.contexts.conversation.services.guardrail.service import GuardrailService
from aurora_backend.contexts.conversation.services.knowledge.port import KnowledgeRetriever
from aurora_backend.contexts.conversation.services.triage.port import TriageEvaluator
from aurora_backend.contexts.conversation.services.triage.service import TriageService
from aurora_backend.contexts.knowledge_admin import features as knowledge_admin_features
from aurora_backend.contexts.learning.services.modules.port import ModuleCatalog
from aurora_backend.contexts.learning.services.modules.service import ModuleCatalogService
from aurora_backend.contexts.learning.services.safety_guide.port import SafetyGuide
from aurora_backend.contexts.learning.services.safety_guide.service import SafetyGuideService
from aurora_backend.contexts.questionnaire.services.questionnaire.port import Questionnaire
from aurora_backend.contexts.questionnaire.services.questionnaire.service import (
    QuestionnaireService,
)
from aurora_backend.contexts.referral.services.catalog.port import ServiceCatalog
from aurora_backend.contexts.referral.services.catalog.service import CatalogService
from aurora_backend.lifespan import Lifespan, infrastructure_lifespan

# Filho de "uvicorn.error" para que o motor ativo apareça no log de subida do uvicorn.
logger = logging.getLogger("uvicorn.error.aurora")


def create_app(
    *,
    triage_service: TriageEvaluator | None = None,
    guardrail_service: ScopeGuardrail | None = None,
    offer_service: ContentOfferProvider | None = None,
    knowledge_service: KnowledgeRetriever | None = None,
    chat_response_service: ChatResponseGenerator | None = None,
    catalog_service: ServiceCatalog | None = None,
    questionnaire_service: Questionnaire | None = None,
    account_service: Accounts | None = None,
    module_catalog: ModuleCatalog | None = None,
    safety_guide: SafetyGuide | None = None,
    lifespan: Lifespan | None = None,
) -> FastAPI:
    application = FastAPI(
        # Mongo e busca vetorial abertos na subida e fechados no desligamento; opcionais.
        lifespan=lifespan if lifespan is not None else infrastructure_lifespan(),
        title="Aurora (protótipo local)",
        description=(
            "Protótipo com serviços de triagem, limite de escopo, conhecimento, "
            "resposta, catálogo, questionário, contas e módulos usando dados estáticos ou "
            "em memória. As fixtures não avaliam risco nem escopo reais; fontes e "
            "serviços são demonstrativos, contas não são protegidas para uso real "
            "e a resposta não é aconselhamento nem atendimento."
        ),
        version="0.1.0",
    )
    composed_triage_service = triage_service if triage_service is not None else TriageService()
    composed_guardrail_service = (
        guardrail_service if guardrail_service is not None else GuardrailService()
    )
    # Com AURORA_KB_SOURCE=mongo, a subida liga este serviço à versão ativa (G4/T3).
    application.state.published_knowledge = None
    if knowledge_service is None or chat_response_service is None:
        # AURORA_CHAT_ENGINE escolhe fixtures, base ou llm; serviços injetados têm precedência.
        conversation_engine = build_conversation_engine()
        logger.info("aurora.chat_engine: %s", conversation_engine.description)
        if conversation_engine.knowledge_source is KnowledgeSource.MONGO:
            application.state.published_knowledge = conversation_engine.knowledge_base
        knowledge_service = knowledge_service or conversation_engine.knowledge_service
        chat_response_service = chat_response_service or conversation_engine.chat_response_service
    composed_knowledge_service = knowledge_service
    composed_chat_response_service = chat_response_service
    for router in conversation.create_routers(
        triage_service=composed_triage_service,
        guardrail_service=composed_guardrail_service,
        offer_service=offer_service if offer_service is not None else ContentOfferService(),
        knowledge_service=composed_knowledge_service,
        chat_response_service=composed_chat_response_service,
    ):
        application.include_router(router)
    for router in referral.create_routers(
        catalog_service=catalog_service if catalog_service is not None else CatalogService(),
    ):
        application.include_router(router)
    for router in questionnaire.create_routers(
        questionnaire_service=(
            questionnaire_service if questionnaire_service is not None else QuestionnaireService()
        ),
    ):
        application.include_router(router)
    if account_service is None:
        account_service = AccountService()
    # O lifespan liga as contas ao Mongo (ou à memória) quando o serviço é o nosso.
    application.state.account_service = account_service
    for exception, handler in accounts.EXCEPTION_HANDLERS.items():
        application.add_exception_handler(exception, handler)
    for router in accounts.create_routers(account_service=account_service):
        application.include_router(router)
    for router in learning.create_routers(
        module_catalog=module_catalog if module_catalog is not None else ModuleCatalogService(),
        safety_guide=safety_guide if safety_guide is not None else SafetyGuideService(),
    ):
        application.include_router(router)
    for router in access.create_routers():
        application.include_router(router)
    for router in knowledge_admin_features.create_routers():
        application.include_router(router)
    return application


app = create_app()
