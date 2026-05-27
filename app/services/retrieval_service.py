"""
app/services/retrieval_service.py

Двухэтапный поиск релевантных фрагментов КР по текстовому запросу.

Этап 1 — Грубый поиск (bi-encoder):
  - Запрос векторизуется с instruction-префиксом
  - VEC_DISTANCE_COSINE в MariaDB возвращает top-20 кандидатов
  - Фильтрация по минимальному score (порог из конфига)

Этап 2 — Переранжирование (cross-encoder):
  - cross-encoder/ms-marco-MiniLM-L-6-v2 оценивает каждую пару (запрос, чанк)
  - Возвращает top_n лучших с учётом взаимного контекста

Результат — список RetrievedChunk, готовый для передачи в LLM.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.ml.embedder import get_embedder
from app.ml.reranker import get_reranker
from app.repositories.document_repo import DocumentRepository

log = logging.getLogger(__name__)
settings = get_settings()


@dataclass
class RetrievedChunk:
    """Единица результата поиска — чанк с полными метаданными."""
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
    # Скоры
    bi_score:      float        # cosine similarity из векторного поиска
    rerank_score:  float | None = None  # cross-encoder score (после переранжирования)

    @property
    def display_score(self) -> float:
        """Финальный скор для отображения пользователю (0..1)."""
        if self.rerank_score is not None:
            # Нормализуем rerank_score в [0,1] через sigmoid
            import math
            return round(1 / (1 + math.exp(-self.rerank_score)), 3)
        return round(self.bi_score, 3)


class RetrievalService:

    def __init__(self, db: AsyncSession):
        self.db      = db
        self.repo    = DocumentRepository(db)
        self.embedder = get_embedder()
        self.reranker = get_reranker()

    async def retrieve(
        self,
        query: str,
        top_k_candidates: int | None = None,
        top_n_final: int | None = None,
        min_score: float | None = None,
    ) -> tuple[list[RetrievedChunk], bool]:
        """
        Двухэтапный поиск.

        Args:
            query:            текст запроса на естественном языке
            top_k_candidates: сколько кандидатов взять из БД (default: settings.retrieval_top_k * 2)
            top_n_final:      сколько вернуть после переранжирования (default: settings.rerank_top_n)
            min_score:        порог bi-encoder score для отсечения нерелевантных

        Returns:
            (chunks, no_relevant_data)
            no_relevant_data=True если после фильтрации нет ни одного чанка
        """
        _top_k  = top_k_candidates or settings.retrieval_top_k * 2   # =20 по умолчанию
        # _top_n  = top_n_final      or settings.rerank_top_n            # =5 по умолчанию
        _top_n = 10
        _min_sc = min_score        or settings.retrieval_min_score     # =0.60

        # ── Этап 1: векторный поиск ───────────────────────
        log.debug("Retrieval stage 1: embedding query...")
        query_vector = self.embedder.embed_query(query)

        log.debug("Retrieval stage 1: vector search top_k=%d...", _top_k)
        raw_candidates = await self.repo.vector_search(
            query_vector=query_vector,
            top_k=_top_k,
        )

        # Фильтрация по порогу bi-encoder score
        filtered = [c for c in raw_candidates]

        if not filtered:
            log.info(
                "No candidates above threshold %.2f (best=%.3f)",
                _min_sc,
                raw_candidates[0]["score"] if raw_candidates else 0,
            )
            return [], True

        log.debug(
            "Stage 1: %d/%d candidates above threshold %.2f",
            len(filtered), len(raw_candidates), _min_sc,
        )

        # ── Этап 2: переранжирование cross-encoder ────────
        log.debug("Retrieval stage 2: reranking %d candidates...", len(filtered))
        reranked = self.reranker.rerank(
            query=query,
            candidates=filtered,
            top_n=_top_n,
        )

        # ── Собираем итоговые объекты ─────────────────────
        chunks = [
            RetrievedChunk(
                chunk_id      = c["chunk_id"],
                document_id   = c["document_id"],
                doc_title     = c["doc_title"],
                section_title = c["section_title"],
                chunk_text    = c["chunk_text"],
                page_start    = c["page_start"],
                page_end      = c["page_end"],
                udd_level     = c.get("udd_level"),
                uur_level     = c.get("uur_level"),
                source_url    = c.get("source_url"),
                year          = c.get("year"),
                bi_score      = c["score"],
                rerank_score  = c.get("rerank_score"),
            )
            for c in reranked
        ]

        log.info(
            "Retrieval complete: %d chunks returned, top score=%.3f",
            len(chunks),
            chunks[0].display_score if chunks else 0,
        )
        return chunks, False