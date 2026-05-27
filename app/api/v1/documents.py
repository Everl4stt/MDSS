"""
app/api/v1/documents.py

REST API управления документами.
Загрузка — POST /api/v1/documents → 202 Accepted + немедленный ответ.
Индексация идёт в BackgroundTasks, клиент опрашивает статус через GET.
"""
from __future__ import annotations

import hashlib
import logging

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    HTTPException,
    Query,
    UploadFile,
    status,
    Form,
)
from pydantic import BaseModel, ConfigDict
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db_session
from app.dependencies import CurrentUserId
from app.exceptions import ConflictError
from app.models import DocumentStatus
from app.repositories.document_repo import DocumentRepository
from app.services.indexing_service import IndexingService
from app.utils import is_mkb_codes_valid

log = logging.getLogger(__name__)
router = APIRouter(prefix="/documents", tags=["documents"])


# ── Схемы ────────────────────────────────────────────────

class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id:             int
    title:          str
    short_title:    str | None
    mkb_codes:      str | None
    source_url:     str | None
    year:           int | None
    status:         DocumentStatus
    file_hash:      str
    file_size_bytes: int | None
    error_message:  str | None
    uploaded_at:    str
    indexed_at:     str | None
    chunk_count:    int = 0


class DocumentListResponse(BaseModel):
    items:     list[DocumentOut]
    total:     int
    page:      int
    page_size: int


class UploadResponse(BaseModel):
    ok:          bool = True
    document_id: int
    detail:      str


class StatsResponse(BaseModel):
    total:       int
    active:      int
    pending:     int
    indexing:    int
    error:       int
    chats_today: int = 0


# ── Фоновая задача ────────────────────────────────────────

async def _background_index(doc_id: int, file_bytes: bytes) -> None:
    """
    Выполняется в BackgroundTasks после возврата 202.
    Открывает собственную DB-сессию — request-сессия к этому моменту закрыта.
    """
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as bg_db:
        svc = IndexingService(bg_db)
        try:
            await svc._run_indexing(doc_id, file_bytes=file_bytes, from_scratch=True)
        except Exception:
            log.exception("Background indexing failed for doc_id=%d", doc_id)


async def _background_reindex(doc_id: int) -> None:
    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as bg_db:
        svc = IndexingService(bg_db)
        try:
            await svc.reindex(doc_id)
        except Exception:
            log.exception("Reindex failed for doc_id=%d", doc_id)


# ── Эндпоинты ────────────────────────────────────────────

@router.get("", response_model=DocumentListResponse)
async def list_documents(
    _user_id: CurrentUserId,
    db: AsyncSession = Depends(get_db_session),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    doc_status: DocumentStatus | None = Query(None, alias="status"),
    q: str | None = Query(None, description="Поиск по названию или МКБ-10"),
):
    repo = DocumentRepository(db)
    docs, total = await repo.list_documents(
        status=doc_status,
        q=q,
        offset=(page - 1) * page_size,
        limit=page_size,
    )

    items = []
    for doc in docs:
        chunk_count = await repo.get_chunk_count(doc.id)
        items.append(DocumentOut(
            id              = doc.id,
            title           = doc.title,
            short_title     = doc.short_title,
            mkb_codes       = doc.mkb_codes,
            source_url      = doc.source_url,
            year            = doc.year,
            status          = doc.status,
            file_hash       = doc.file_hash,
            file_size_bytes = doc.file_size_bytes,
            error_message   = doc.error_message,
            uploaded_at     = doc.uploaded_at.isoformat(),
            indexed_at      = doc.indexed_at.isoformat() if doc.indexed_at else None,
            chunk_count     = chunk_count,
        ))

    return DocumentListResponse(items=items, total=total, page=page, page_size=page_size)


@router.get("/stats", response_model=StatsResponse)
async def get_stats(
    _user_id: CurrentUserId,
    db: AsyncSession = Depends(get_db_session),
):
    from app.repositories.chat_repo import ChatRepository
    doc_repo  = DocumentRepository(db)
    chat_repo = ChatRepository(db)

    stats       = await doc_repo.get_stats()
    chats_today = await chat_repo.count_today()

    return StatsResponse(**stats, chats_today=chats_today)


@router.get("/{document_id}", response_model=DocumentOut)
async def get_document(
    document_id: int,
    _user_id: CurrentUserId,
    db: AsyncSession = Depends(get_db_session),
):
    repo = DocumentRepository(db)
    doc = await repo.get_by_id(document_id)
    if doc is None or doc.status == DocumentStatus.deleted:
        raise HTTPException(status_code=404, detail="Документ не найден")

    chunk_count = await repo.get_chunk_count(doc.id)
    return DocumentOut(
        id=doc.id, title=doc.title, short_title=doc.short_title,
        mkb_codes=doc.mkb_codes, source_url=doc.source_url, year=doc.year,
        status=doc.status, file_hash=doc.file_hash,
        file_size_bytes=doc.file_size_bytes, error_message=doc.error_message,
        uploaded_at=doc.uploaded_at.isoformat(),
        indexed_at=doc.indexed_at.isoformat() if doc.indexed_at else None,
        chunk_count=chunk_count,
    )


@router.post(
    "",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=UploadResponse,
)
async def upload_document(
    background_tasks: BackgroundTasks,
    user_id: CurrentUserId,
    file: UploadFile,
    db: AsyncSession = Depends(get_db_session),
    title:       str | None = Form(default=None, description="Заголовок документа"),
    mkb_codes:   str | None = Form(default=None, description="Применимые коды МКБ-10"),
    year:        int | None = Form(default=None, description="Год утверждения документа"),
    source_url:  str | None = Form(default=None, description="Ссылка на документ а сайте Минздрава"),
    minzdrav_id: str | None = Form(default=None, description="Идентификатор документа от Минздрава"),
):
    """
    Шаг 1-2: валидация, проверка дубля, создание записи -> Response code 202.
    Шаги 3-5 запускаются в фоне (BackgroundTasks).
    """
    if mkb_codes is not None:
        if not await is_mkb_codes_valid(mkb_codes):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Веденные коды МКБ не валидны"
            )

    if file.content_type not in ("application/pdf", "application/octet-stream"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Допускаются только PDF-файлы",
        )

    file_bytes = await file.read()
    if len(file_bytes) == 0:
        raise HTTPException(status_code=400, detail="Файл пустой")
    if not file_bytes.startswith(b"%PDF"):
        raise HTTPException(status_code=400, detail="Файл не является корректным PDF")

    file_hash = hashlib.sha256(file_bytes).hexdigest()
    repo = DocumentRepository(db)

    # Шаг 1: проверка дубля
    existing = await repo.get_by_hash(file_hash)
    if existing is not None and existing.status != DocumentStatus.deleted:
        raise ConflictError(
            f"Документ с таким содержимым уже загружен (id={existing.id})"
        )

    # Шаг 2: создание записи со статусом pending
    doc = await repo.create(
        title           = title or (file.filename or "Без названия").removesuffix(".pdf"),
        mkb_codes       = mkb_codes,
        year            = year,
        source_url      = source_url,
        minzdrav_id     = minzdrav_id,
        file_hash       = file_hash,
        file_size_bytes = len(file_bytes),
        status          = DocumentStatus.pending,
        uploaded_by     = user_id,
    )
    await db.commit()

    # Шаги 3-5: в фоне
    background_tasks.add_task(_background_index, doc.id, file_bytes)

    return UploadResponse(
        document_id = doc.id,
        detail      = "Документ принят. Индексация запущена в фоне.",
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(
    document_id: int,
    _user_id: CurrentUserId,
    db: AsyncSession = Depends(get_db_session),
):
    repo = DocumentRepository(db)
    doc = await repo.get_by_id(document_id)
    if doc is None or doc.status == DocumentStatus.deleted:
        raise HTTPException(status_code=404, detail="Документ не найден")

    await repo.soft_delete(document_id)
    await db.commit()


@router.post("/{document_id}/reindex", status_code=status.HTTP_202_ACCEPTED)
async def reindex_document(
    document_id: int,
    background_tasks: BackgroundTasks,
    _user_id: CurrentUserId,
    db: AsyncSession = Depends(get_db_session),
):
    """
    Пропускает парсинг PDF (шаг 3), перезапускает только чанкинг и векторизацию.
    Используется при смене embedding-модели.
    """
    repo = DocumentRepository(db)
    doc = await repo.get_by_id(document_id)
    if doc is None or doc.status == DocumentStatus.deleted:
        raise HTTPException(status_code=404, detail="Документ не найден")

    await repo.update_status(document_id, DocumentStatus.pending)
    await db.commit()

    background_tasks.add_task(_background_reindex, document_id)
    return {"ok": True, "detail": "Переиндексация запущена"}