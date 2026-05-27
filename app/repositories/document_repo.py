"""
app/repositories/document_repo.py

Все SQL-операции с документами, сырыми текстами и чанками.
Никакой бизнес-логики — только запросы к БД.
"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import (
    Document,
    DocumentChunk,
    DocumentRaw,
    DocumentStatus,
)


class DocumentRepository:

    def __init__(self, db: AsyncSession):
        self.db = db

    # ── Documents ─────────────────────────────────────────

    async def get_by_id(self, doc_id: int) -> Document | None:
        return await self.db.get(Document, doc_id)

    async def get_by_hash(self, file_hash: str) -> Document | None:
        result = await self.db.execute(
            select(Document).where(Document.file_hash == file_hash)
        )
        return result.scalar_one_or_none()

    async def create(self, **kwargs) -> Document:
        doc = Document(**kwargs)
        self.db.add(doc)
        await self.db.flush()  # получаем id без commit
        return doc

    async def update_status(
        self,
        doc_id: int,
        status: DocumentStatus,
        error_message: str | None = None,
        indexed_at: datetime | None = None,
    ) -> None:
        # Используем ORM-паттерн: получаем объект и обновляем атрибуты.
        # Это гарантирует корректную инвалидацию identity map без lazy load.
        doc = await self.db.get(Document, doc_id)
        if doc is None:
            return
        doc.status = status
        if error_message is not None:
            doc.error_message = error_message
        if indexed_at is not None:
            doc.indexed_at = indexed_at
        await self.db.flush()

    async def soft_delete(self, doc_id: int) -> None:
        await self.update_status(doc_id, DocumentStatus.deleted)

    async def list_documents(
        self,
        status: DocumentStatus | None = None,
        q: str | None = None,
        offset: int = 0,
        limit: int = 20,
    ) -> tuple[list[Document], int]:
        stmt = select(Document).where(Document.status != DocumentStatus.deleted)

        if status:
            stmt = stmt.where(Document.status == status)
        if q:
            like = f"%{q}%"
            stmt = stmt.where(
                Document.title.ilike(like) | Document.mkb_codes.ilike(like)
            )

        count_stmt = select(func.count()).select_from(stmt.subquery())
        total = (await self.db.execute(count_stmt)).scalar_one()

        stmt = stmt.order_by(Document.uploaded_at.desc()).offset(offset).limit(limit)
        docs = (await self.db.execute(stmt)).scalars().all()

        return list(docs), total

    async def get_chunk_count(self, doc_id: int) -> int:
        result = await self.db.execute(
            select(func.count(DocumentChunk.id))
            .where(DocumentChunk.document_id == doc_id)
        )
        return result.scalar_one()

    async def get_stats(self) -> dict:
        rows = await self.db.execute(
            select(Document.status, func.count(Document.id))
            .where(Document.status != DocumentStatus.deleted)
            .group_by(Document.status)
        )
        counts = {row[0]: row[1] for row in rows}
        return {
            "total":    sum(counts.values()),
            "active":   counts.get(DocumentStatus.active, 0),
            "pending":  counts.get(DocumentStatus.pending, 0),
            "indexing": counts.get(DocumentStatus.indexing, 0),
            "error":    counts.get(DocumentStatus.error, 0),
        }

    # ── DocumentRaw ───────────────────────────────────────

    async def save_raw(
        self,
        doc_id: int,
        raw_pdf: bytes,
        extracted_text: str,
        parse_meta: dict,
    ) -> DocumentRaw:
        raw = DocumentRaw(
            document_id=doc_id,
            raw_pdf=raw_pdf,
            extracted_text=extracted_text,
            parse_meta=parse_meta,
        )
        self.db.add(raw)
        await self.db.flush()
        return raw

    async def get_raw(self, doc_id: int) -> DocumentRaw | None:
        result = await self.db.execute(
            select(DocumentRaw).where(DocumentRaw.document_id == doc_id)
        )
        return result.scalar_one_or_none()

    # ── DocumentChunks ────────────────────────────────────

    async def delete_chunks(self, doc_id: int) -> None:
        """Удаляет все чанки документа (перед переиндексацией)."""
        await self.db.execute(
            delete(DocumentChunk).where(DocumentChunk.document_id == doc_id)
        )

    async def bulk_save_chunks(
        self,
        doc_id: int,
        chunks_data: list[dict],
        vectors: list[list[float]],
    ) -> None:
        """
        Массовое сохранение чанков с эмбеддингами.

        vectors[i] — float32 вектор размерности 1024.
        MariaDB VECTOR хранит данные как бинарный little-endian float32.
        Мы используем raw SQL через text() так как SQLAlchemy не знает
        тип VECTOR — передаём вектор как HEX-строку через VEC_FromText().
        """
        if not chunks_data:
            return

        for chunk, vector in zip(chunks_data, vectors):
            vec_str = "[" + ",".join(f"{v:.8f}" for v in vector) + "]"
            await self.db.execute(
                text("""
                    INSERT INTO document_chunks
                        (document_id, chunk_index, page_start, page_end,
                         section_title, chunk_text, chunk_text_norm,
                         token_count, embedding)
                    VALUES
                        (:doc_id, :idx, :p_start, :p_end,
                         :section, :text, :text_norm,
                         :tokens, VEC_FromText(:vec))
                """),
                {
                    "doc_id":    doc_id,
                    "idx":       chunk["chunk_index"],
                    "p_start":   chunk["page_start"],
                    "p_end":     chunk["page_end"],
                    "section":   chunk.get("section_title"),
                    "text":      chunk["text"],
                    "text_norm": chunk["text_norm"],
                    "tokens":    chunk["token_count"],
                    "vec":       vec_str,
                },
            )

    async def vector_search(
        self,
        query_vector: list[float],
        top_k: int = 20,
        active_only: bool = True,
    ) -> list[dict]:
        """
        Косинусный поиск по VECTOR-индексу MariaDB 11.7.
        Возвращает top_k чанков с полями документа и score.
        """
        vec_str = "[" + ",".join(f"{v:.8f}" for v in query_vector) + "]"

        status_filter = "AND d.status = 'active'" if active_only else ""

        rows = await self.db.execute(
            text(f"""
                SELECT
                    c.id                    AS chunk_id,
                    c.document_id,
                    c.chunk_index,
                    c.page_start,
                    c.page_end,
                    c.section_title,
                    c.chunk_text,
                    c.udd_level,
                    c.uur_level,
                    d.title                 AS doc_title,
                    d.source_url,
                    d.year,
                    VEC_DISTANCE_COSINE(
                        c.embedding,
                        VEC_FromText(:vec)
                    )                       AS distance
                FROM document_chunks c
                JOIN documents d ON c.document_id = d.id
                WHERE c.embedding IS NOT NULL
                  {status_filter}
                ORDER BY distance ASC
                LIMIT :top_k
            """),
            {"vec": vec_str, "top_k": top_k},
        )

        results = []
        for row in rows.mappings():
            results.append({
                "chunk_id":      row["chunk_id"],
                "document_id":   row["document_id"],
                "chunk_index":   row["chunk_index"],
                "page_start":    row["page_start"],
                "page_end":      row["page_end"],
                "section_title": row["section_title"],
                "chunk_text":    f"...{row["chunk_text"]}...",
                "udd_level":     row["udd_level"],
                "uur_level":     row["uur_level"],
                "doc_title":     row["doc_title"],
                "source_url":    row["source_url"],
                "year":          row["year"],
                # cosine distance → similarity: score = 1 - distance
                "score":         float(1.0 - row["distance"]),
            })

        return results