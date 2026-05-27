"""
app/api/v1/chat.py

Эндпоинты чата:
  POST /api/v1/chat              — отправить вопрос, получить ответ
  GET  /api/v1/chat/sessions     — список сессий (для переключения диалогов)
  GET  /api/v1/chat/{session_key}/history — история конкретной сессии
  DELETE /api/v1/chat/{session_key}       — удалить сессию
"""
from __future__ import annotations
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db_session
from app.exceptions import LLMUnavailableError
from app.models import ChatMessage, ChatSession, MessageRole
from app.repositories.chat_repo import ChatRepository
from app.services.chat_service import ChatService

router = APIRouter(prefix="/chat", tags=["chat"])


# ── Схемы ────────────────────────────────────────────────

class ChatRequest(BaseModel):
    query:       str       = Field(..., min_length=3, max_length=2000)
    session_key: str | None = Field(None)


class SourceChunkOut(BaseModel):
    chunk_id:      int
    document_id:   int
    doc_title:     str
    section_title: str | None
    chunk_text:    str
    page_start:    int | None
    page_end:      int | None
    udd_level:     int | None
    uur_level:     int | None
    source_url:    str | None
    year:          int | None
    score:         float
    bi_score:      float


class ChatResponse(BaseModel):
    answer:            str
    session_key:       str
    sources:           list[SourceChunkOut]
    no_relevant_data:  bool         = False
    llm_provider:      str | None   = None
    prompt_tokens:     int | None   = None
    completion_tokens: int | None   = None


class HistoryMessageOut(BaseModel):
    """Одно сообщение из истории — отдаётся фронту при восстановлении чата."""
    id:                 int
    role:               str          # "user" | "assistant"
    content:            str
    created_at:         str          # ISO datetime
    # Только для ответов ассистента:
    sources:            list[SourceHistoryChunk] = []
    no_relevant_data:   bool         = False
    llm_provider:       str | None   = None


class SourceHistoryChunk(BaseModel):
    """
    Облегчённый вариант источника для истории.
    Полные данные чанка подгружаем JOIN-ом из БД.
    """
    chunk_id:      int
    doc_title:     str
    section_title: str | None
    chunk_text:    str
    page_start:    int | None
    score:         float


# Pydantic требует forward-ref быть определён до использования
HistoryMessageOut.model_rebuild()


class SessionOut(BaseModel):
    session_key:  str
    created_at:   str
    updated_at:   str
    message_count: int


class HistoryResponse(BaseModel):
    session_key:  str
    messages:     list[HistoryMessageOut]


# ── Эндпоинты ────────────────────────────────────────────

@router.post("", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    db: AsyncSession = Depends(get_db_session),
):
    """Принимает вопрос, запускает RAG-pipeline, возвращает ответ с источниками."""
    svc    = ChatService(db)
    result = await svc.ask(
        query       = request.query,
        session_key = request.session_key,
        user_id     = None,
    )

    sources = [
        SourceChunkOut(
            chunk_id      = c.chunk_id,
            document_id   = c.document_id,
            doc_title     = c.doc_title,
            section_title = c.section_title,
            chunk_text    = c.chunk_text,
            page_start    = c.page_start,
            page_end      = c.page_end,
            udd_level     = c.udd_level,
            uur_level     = c.uur_level,
            source_url    = c.source_url,
            year          = c.year,
            score         = c.display_score,
            bi_score      = c.bi_score,
        )
        for c in result.sources
    ]

    return ChatResponse(
        answer            = result.answer,
        session_key       = result.session_key,
        sources           = sources,
        no_relevant_data  = result.no_relevant_data,
        llm_provider      = result.llm_provider,
        prompt_tokens     = result.prompt_tokens,
        completion_tokens = result.completion_tokens,
    )


@router.get("/sessions", response_model=list[SessionOut])
async def list_sessions(
    db: AsyncSession = Depends(get_db_session),
    limit: int = 20,
):
    """
    Список последних сессий — для отображения в боковой панели
    и переключения между диалогами.
    """
    result = await db.execute(
        select(ChatSession)
        .order_by(ChatSession.updated_at.desc())
        .limit(limit)
    )
    sessions = result.scalars().all()

    out = []
    for s in sessions:
        count_result = await db.execute(
            select(ChatMessage).where(ChatMessage.session_id == s.id)
        )
        count = len(count_result.scalars().all())
        out.append(SessionOut(
            session_key   = s.session_key,
            created_at    = s.created_at.isoformat(),
            updated_at    = s.updated_at.isoformat(),
            message_count = count,
        ))
    return out


@router.get("/{session_key}/history", response_model=HistoryResponse)
async def get_history(
    session_key: str,
    db: AsyncSession = Depends(get_db_session),
    limit: int = 100,
):
    """
    История сообщений сессии.
    Для ответов ассистента подгружаем данные чанков JOIN-ом,
    чтобы фронт мог восстановить панель источников.
    """
    # Находим сессию
    sess_result = await db.execute(
        select(ChatSession).where(ChatSession.session_key == session_key)
    )
    session = sess_result.scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=404, detail="Сессия не найдена")

    # Получаем сообщения
    repo = ChatRepository(db)
    messages = await repo.get_session_history(session.id, limit=limit)

    out: list[HistoryMessageOut] = []
    for msg in messages:
        sources: list[SourceHistoryChunk] = []

        if (
            msg.role == MessageRole.assistant
            and msg.retrieved_chunk_ids
            and len(msg.retrieved_chunk_ids) > 0
        ):
            sources = await _load_chunk_sources(
                db,
                chunk_ids = msg.retrieved_chunk_ids,
                scores    = msg.retrieval_scores or [],
            )

        # Определяем no_relevant_data по отсутствию источников у ответа ассистента
        no_data = (
            msg.role == MessageRole.assistant
            and len(sources) == 0
            and msg.llm_provider is None
        )

        out.append(HistoryMessageOut(
            id               = msg.id,
            role             = msg.role.value,
            content          = msg.content,
            created_at       = msg.created_at.isoformat(),
            sources          = sources,
            no_relevant_data = no_data,
            llm_provider     = msg.llm_provider,
        ))

    return HistoryResponse(session_key=session_key, messages=out)


@router.delete("/{session_key}", status_code=204)
async def delete_session(
    session_key: str,
    db: AsyncSession = Depends(get_db_session),
):
    """Удаляет сессию со всеми сообщениями (CASCADE в БД)."""
    sess_result = await db.execute(
        select(ChatSession).where(ChatSession.session_key == session_key)
    )
    session = sess_result.scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=404, detail="Сессия не найдена")

    await db.execute(
        delete(ChatSession).where(ChatSession.id == session.id)
    )
    await db.commit()


# ── Вспомогательная функция ───────────────────────────────

async def _load_chunk_sources(
    db: AsyncSession,
    chunk_ids: list[int],
    scores: list[float],
) -> list[SourceHistoryChunk]:
    """
    Подгружает данные чанков и документов по сохранённым chunk_id.
    Используется при восстановлении истории.
    """
    from sqlalchemy import text

    if not chunk_ids:
        return []

    # Строим placeholders (:id0, :id1, ...) для безопасного IN-запроса
    placeholders = ", ".join(f":id{i}" for i in range(len(chunk_ids)))
    params = {f"id{i}": cid for i, cid in enumerate(chunk_ids)}

    rows = await db.execute(
        text(f"""
            SELECT
                c.id          AS chunk_id,
                c.section_title,
                c.chunk_text,
                c.page_start,
                d.title       AS doc_title
            FROM document_chunks c
            JOIN documents d ON c.document_id = d.id
            WHERE c.id IN ({placeholders})
        """),
        params,
    )

    # Восстанавливаем порядок chunk_ids (они хранятся в порядке relevance)
    chunk_map = {row["chunk_id"]: row for row in rows.mappings()}

    result = []
    for i, cid in enumerate(chunk_ids):
        row = chunk_map.get(cid)
        if row is None:
            continue  # чанк мог быть удалён вместе с документом
        score = scores[i] if i < len(scores) else 0.0
        result.append(SourceHistoryChunk(
            chunk_id      = cid,
            doc_title     = row["doc_title"],
            section_title = row["section_title"],
            chunk_text    = row["chunk_text"],
            page_start    = row["page_start"],
            score         = score,
        ))

    return result