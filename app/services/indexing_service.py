"""
app/services/indexing_service.py

Оркестрирующий сервис индексации документа.
Реализует pipeline из ВКР:
  Шаг 1. Валидация + проверка дубля (SHA-256)
  Шаг 2. Сохранение метаданных со статусом 'indexing'
  Шаг 3. Парсинг PDF → PageBlock-и → DocumentRaw
  Шаг 4. Разбиение на чанки (RecursiveCharacterTextSplitter-like)
  Шаг 5. Векторизация пакетами + сохранение в document_chunks
  → статус 'active'

При ошибке на любом шаге — статус 'error', exception пробрасывается.
При реиндексации — шаг 3 пропускается (сырые тексты уже в document_raws).
"""
from __future__ import annotations

import hashlib
import logging
from datetime import datetime, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.exceptions import ConflictError
from app.ml.embedder import get_embedder
from app.models import DocumentStatus
from app.parsers.chunker import split_into_chunks
from app.parsers.pdf_parser import ParsedDocument, parse_pdf
from app.repositories.document_repo import DocumentRepository

log = logging.getLogger(__name__)
settings = get_settings()


class IndexingService:

    def __init__(self, db: AsyncSession):
        self.db    = db
        self.repo  = DocumentRepository(db)
        self.embed = get_embedder()

    # ── Публичный API ─────────────────────────────────────

    async def create_and_index(
        self,
        file_bytes: bytes,
        title:       str | None = None,
        mkb_codes:   str | None = None,
        year:        int | None = None,
        source_url:  str | None = None,
        minzdrav_id: str | None = None,
        uploaded_by: int | None = None,
    ) -> int:
        """
        Полный pipeline: валидация → создание записи → индексация.
        Возвращает document_id.
        Вызывается из BackgroundTasks — не вызывать напрямую в route.
        """
        file_hash = _sha256(file_bytes)
        file_size = len(file_bytes)

        # ── Шаг 1: проверка дубля ─────────────────────────
        existing = await self.repo.get_by_hash(file_hash)
        if existing is not None:
            raise ConflictError(
                f"Документ с таким содержимым уже существует (id={existing.id})"
            )

        # ── Шаг 2: создание записи ────────────────────────
        doc = await self.repo.create(
            title        = title or "Без названия",
            mkb_codes    = mkb_codes,
            year         = year,
            source_url   = source_url,
            minzdrav_id  = minzdrav_id,
            file_hash    = file_hash,
            file_size_bytes = file_size,
            status       = DocumentStatus.indexing,
            uploaded_by  = uploaded_by,
        )
        doc_id = doc.id
        await self.db.commit()

        log.info("Document created id=%d, starting indexing...", doc_id)

        try:
            await self._run_indexing(doc_id, file_bytes, from_scratch=True)
        except Exception as exc:
            log.exception("Indexing failed for doc_id=%d", doc_id)
            await self.repo.update_status(
                doc_id,
                DocumentStatus.error,
                error_message=str(exc)[:2000],
            )
            await self.db.commit()
            raise

        return doc_id

    async def reindex(self, doc_id: int) -> None:
        """
        Переиндексация: пропускает парсинг PDF (берёт из document_raws),
        заново нарезает чанки и векторизует.
        Используется при смене модели эмбеддингов.
        """
        doc = await self.repo.get_by_id(doc_id)
        if doc is None:
            raise ValueError(f"Документ {doc_id} не найден")

        await self.repo.update_status(doc_id, DocumentStatus.indexing)
        await self.db.commit()

        try:
            await self._run_indexing(doc_id, file_bytes=None, from_scratch=False)
        except Exception as exc:
            log.exception("Re-indexing failed for doc_id=%d", doc_id)
            await self.repo.update_status(
                doc_id,
                DocumentStatus.error,
                error_message=str(exc)[:2000],
            )
            await self.db.commit()
            raise

    # ── Внутренняя логика ─────────────────────────────────

    async def _run_indexing(
        self,
        doc_id: int,
        file_bytes: bytes | None,
        from_scratch: bool,
    ) -> None:
        """Шаги 3-5 pipeline."""

        if from_scratch:
            # ── Шаг 3: парсинг PDF ────────────────────────
            assert file_bytes is not None
            log.info("[doc=%d] Step 3: parsing PDF (%d bytes)...", doc_id, len(file_bytes))
            parsed: ParsedDocument = parse_pdf(file_bytes)

            # Обновляем название документа если не было передано явно
            doc = await self.repo.get_by_id(doc_id)
            if doc and doc.title == "Без названия" and parsed.title:
                doc.title = parsed.title

            # Сохраняем сырой текст
            existed_doc = await self.repo.get_raw(doc_id)
            if not existed_doc:
                extracted_text = "\n\n".join(pb.text for pb in parsed.page_blocks)
                await self.repo.save_raw(
                    doc_id        = doc_id,
                    raw_pdf       = file_bytes,
                    extracted_text = extracted_text,
                    parse_meta    = parsed.parse_meta,
                )
                await self.db.commit()

            page_blocks = parsed.page_blocks
            log.info(
                "[doc=%d] Parsed %d pages, %d blocks",
                doc_id, parsed.total_pages, len(page_blocks)
            )
        else:
            # Реиндексация: берём сырые тексты из БД
            log.info("[doc=%d] Step 3: loading raw text from DB...", doc_id)
            raw = await self.repo.get_raw(doc_id)
            if raw is None:
                raise RuntimeError(
                    f"Нет сырых данных для doc_id={doc_id}. "
                    "Переиндексация невозможна — загрузите файл заново."
                )
            # Восстанавливаем PageBlock-и из сохранённого текста
            from app.parsers.pdf_parser import PageBlock
            page_blocks = [
                PageBlock(
                    page_number   = 1,
                    section_title = None,
                    text          = raw.extracted_text or "",
                    char_count    = len(raw.extracted_text or ""),
                )
            ]

        # ── Шаг 4: нарезка на чанки ──────────────────────
        log.info("[doc=%d] Step 4: chunking...", doc_id)
        chunks = split_into_chunks(
            page_blocks,
            chunk_tokens   = settings.max_chunk_tokens,
            overlap_tokens = settings.chunk_overlap_tokens,
        )
        log.info("[doc=%d] Got %d chunks", doc_id, len(chunks))

        if not chunks:
            raise RuntimeError("PDF не содержит извлекаемого текста")

        # ── Шаг 5: векторизация и сохранение ─────────────
        log.info("[doc=%d] Step 5: embedding %d chunks...", doc_id, len(chunks))

        # Удаляем старые чанки (при реиндексации)
        await self.repo.delete_chunks(doc_id)

        texts = [c.text for c in chunks]
        vectors = self.embed.embed_passages(texts)

        chunks_data = [
            {
                "chunk_index":   c.chunk_index,
                "page_start":    c.page_start,
                "page_end":      c.page_end,
                "section_title": c.section_title,
                "text":          c.text,
                "text_norm":     c.text_norm,
                "token_count":   c.token_count,
            }
            for c in chunks
        ]

        await self.repo.bulk_save_chunks(doc_id, chunks_data, vectors)

        # ── Финал: статус active ─────────────────────────
        await self.repo.update_status(
            doc_id,
            DocumentStatus.active,
            indexed_at=datetime.now(timezone.utc),
        )
        await self.db.commit()
        log.info("[doc=%d] Indexing complete. %d chunks saved.", doc_id, len(chunks))


# ── Утилиты ──────────────────────────────────────────────

def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()