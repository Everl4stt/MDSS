"""
app/services/chat_service.py

Оркестрирующий сервис чата. Реализует полный RAG pipeline из ВКР:

  Шаг 1. Получить или создать сессию диалога
  Шаг 2. Сохранить сообщение пользователя
  Шаг 3. Двухэтапный retrieval (bi-encoder + cross-encoder)
  Шаг 4. Если нет релевантных чанков → вернуть стандартный отказ
  Шаг 5. Сформировать prompt с пронумерованным контекстом из КР
  Шаг 6. Вызвать LLM (GigaChat или YandexGPT)
  Шаг 7. Сохранить ответ ассистента с привязкой к использованным chunk_id
  Шаг 8. Вернуть ChatResponse
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.exceptions import LLMUnavailableError
from app.repositories.chat_repo import ChatRepository
from app.services.llm_service import (
    NO_CONTEXT_ANSWER,
    SYSTEM_PROMPT,
    build_user_message,
    get_llm_provider,
)
from app.services.retrieval_service import RetrievalService, RetrievedChunk

log = logging.getLogger(__name__)
settings = get_settings()


@dataclass
class ChatResult:
    """Итог одного хода диалога — возвращается роутеру."""
    answer:            str
    session_key:       str
    sources:           list[RetrievedChunk]
    no_relevant_data:  bool
    llm_provider:      str | None
    prompt_tokens:     int | None
    completion_tokens: int | None


class ChatService:

    def __init__(self, db: AsyncSession):
        self.db         = db
        self.chat_repo  = ChatRepository(db)
        self.retrieval  = RetrievalService(db)

    async def ask(
        self,
        query:       str,
        session_key: str | None = None,
        user_id:     int | None = None,
    ) -> ChatResult:
        """
        Единственный публичный метод: принимает вопрос, возвращает ChatResult.
        """
        # ── Шаг 1-2: сессия и сохранение вопроса ─────────
        session = await self.chat_repo.get_or_create_session(session_key, user_id)
        await self.chat_repo.add_user_message(session.id, query)
        await self.db.flush()

        # ── Шаг 3: retrieval ──────────────────────────────
        log.info("[session=%s] Retrieval for query: %.80s...", session.session_key, query)
        try:
            chunks, no_data = await self.retrieval.retrieve(query)
        except Exception as e:
            log.exception("Retrieval failed")
            await self.db.rollback()
            raise LLMUnavailableError() from e

        # ── Шаг 4: нет данных -> стандартный отказ ────────
        if no_data or not chunks:
            log.info("[session=%s] No relevant data found", session.session_key)

            await self.chat_repo.add_assistant_message(
                session_id=session.id,
                content=NO_CONTEXT_ANSWER,
                chunk_ids=[],
                scores=[],
                llm_provider=None,
                prompt_tokens=None,
                completion_tokens=None,
            )
            await self.db.commit()

            return ChatResult(
                answer           = NO_CONTEXT_ANSWER,
                session_key      = session.session_key,
                sources          = [],
                no_relevant_data = True,
                llm_provider     = None,
                prompt_tokens    = None,
                completion_tokens = None,
            )

        # ── Шаг 5: формирование промпта ───────────────────
        user_message = build_user_message(query, chunks)
        log.debug(
            "[session=%s] Prompt built: %d chunks, ~%d chars",
            session.session_key, len(chunks), len(user_message),
        )

        # ── Шаг 6: вызов LLM ─────────────────────────────
        try:
            provider = get_llm_provider()
            llm_response = await provider.complete(
                system_prompt=SYSTEM_PROMPT,
                user_message=user_message,
            )
        except RuntimeError as e:
            # Конфиг LLM не настроен (нет credentials)
            log.error("LLM provider not configured: %s", e)
            raise LLMUnavailableError() from e
        except Exception as e:
            log.exception("LLM call failed")
            raise LLMUnavailableError() from e

        log.info(
            "[session=%s] LLM response: %d tokens",
            session.session_key,
            (llm_response.prompt_tokens or 0) + (llm_response.completion_tokens or 0),
        )

        # ── Шаг 7: сохранение ответа ─────────────────────
        await self.chat_repo.add_assistant_message(
            session_id        = session.id,
            content           = llm_response.content,
            chunk_ids         = [c.chunk_id for c in chunks],
            scores            = [c.display_score for c in chunks],
            llm_provider      = llm_response.model,
            prompt_tokens     = llm_response.prompt_tokens,
            completion_tokens = llm_response.completion_tokens,
        )
        await self.db.commit()

        # ── Шаг 8: возврат результата ─────────────────────
        return ChatResult(
            answer            = llm_response.content,
            session_key       = session.session_key,
            sources           = chunks,
            no_relevant_data  = False,
            llm_provider      = llm_response.model,
            prompt_tokens     = llm_response.prompt_tokens,
            completion_tokens = llm_response.completion_tokens,
        )