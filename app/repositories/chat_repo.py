"""
app/repositories/chat_repo.py

SQL-операции для chat_sessions и chat_messages.
"""
from __future__ import annotations

import uuid
from datetime import date, datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ChatMessage, ChatSession, MessageRole


class ChatRepository:

    def __init__(self, db: AsyncSession):
        self.db = db

    # ── Sessions ──────────────────────────────────────────

    async def get_or_create_session(
        self,
        session_key: str | None,
        user_id: int | None = None,
    ) -> ChatSession:
        """
        Возвращает существующую сессию по ключу или создаёт новую.
        session_key — UUID строка, генерируется на фронте.
        """
        if session_key:
            result = await self.db.execute(
                select(ChatSession).where(ChatSession.session_key == session_key)
            )
            session = result.scalar_one_or_none()
            if session:
                return session

        # Создаём новую
        session = ChatSession(
            session_key=session_key or str(uuid.uuid4()),
            user_id=user_id,
        )
        self.db.add(session)
        await self.db.flush()
        return session

    # ── Messages ──────────────────────────────────────────

    async def add_user_message(
        self,
        session_id: int,
        content: str,
    ) -> ChatMessage:
        msg = ChatMessage(
            session_id=session_id,
            role=MessageRole.user,
            content=content,
        )
        self.db.add(msg)
        await self.db.flush()
        return msg

    async def add_assistant_message(
        self,
        session_id: int,
        content: str,
        chunk_ids: list[int],
        scores: list[float],
        llm_provider: str | None,
        prompt_tokens: int | None,
        completion_tokens: int | None,
    ) -> ChatMessage:
        msg = ChatMessage(
            session_id=session_id,
            role=MessageRole.assistant,
            content=content,
            retrieved_chunk_ids=chunk_ids,
            retrieval_scores=scores,
            llm_provider=llm_provider,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
        )
        self.db.add(msg)
        await self.db.flush()
        return msg

    async def get_session_history(
        self,
        session_id: int,
        limit: int = 20,
    ) -> list[ChatMessage]:
        """Последние N сообщений сессии в хронологическом порядке."""
        result = await self.db.execute(
            select(ChatMessage)
            .where(ChatMessage.session_id == session_id)
            .order_by(ChatMessage.id.desc())
            .limit(limit)
        )
        messages = list(reversed(result.scalars().all()))
        return messages

    # ── Stats ─────────────────────────────────────────────

    async def count_today(self) -> int:
        """Количество user-сообщений за сегодня (для дашборда)."""
        today_start = datetime.combine(date.today(), datetime.min.time())
        result = await self.db.execute(
            select(func.count(ChatMessage.id))
            .where(
                ChatMessage.role == MessageRole.user,
                ChatMessage.created_at >= today_start,
            )
        )
        return result.scalar_one()