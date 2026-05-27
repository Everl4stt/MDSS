"""
app/ml/embedder.py

Синглтон embedding-сервиса на базе intfloat/multilingual-e5-large-instruct.

Критичное требование из ВКР:
  - Документы (passages) индексируются БЕЗ префикса
    (multilingual-e5-large-instruct принимает инструкцию через аргумент,
     а не в тексте, в отличие от e5-base)
  - Запросы векторизуются с instruction-префиксом:
    "Instruct: Retrieve relevant clinical recommendation passage\nQuery: <текст>"

  Это специфика instruct-варианта модели. Нарушение снижает Recall@5
  на 8-12 пп (подтверждено в ВКР на e5-base версии).

Загрузка модели выполняется ОДИН РАЗ при первом вызове get_embedder().
Последующие вызовы возвращают кешированный экземпляр.
"""
from __future__ import annotations

import logging
from functools import lru_cache

import numpy as np
import torch
from sentence_transformers import SentenceTransformer

from app.config import get_settings

log = logging.getLogger(__name__)

# Инструкция для запросов (instruct-вариант модели)
_QUERY_INSTRUCTION = (
    "Instruct: Retrieve relevant clinical recommendation passage\nQuery: "
)


class EmbeddingService:
    """Потокобезопасный синглтон для получения эмбеддингов."""

    def __init__(self, model_name: str, device: str, batch_size: int):
        log.info("Loading embedding model %s on %s...", model_name, device)
        self.model = SentenceTransformer(model_name, device=device)
        self.batch_size = batch_size
        self.dim = self.model.get_sentence_embedding_dimension()
        log.info("Embedding model loaded. dim=%d", self.dim)

    # ── Публичный API ─────────────────────────────────────

    def embed_passages(self, texts: list[str]) -> list[list[float]]:
        """
        Векторизует тексты документов (passages).
        Для multilingual-e5-large-instruct — БЕЗ префикса в тексте,
        модель обрабатывает инструкцию через prompt_name=None.
        """
        if not texts:
            return []
        return self._encode(texts, is_query=False)

    def embed_query(self, text: str) -> list[float]:
        """
        Векторизует один поисковый запрос.
        Добавляет instruction-префикс, специфичный для instruct-модели.
        """
        result = self._encode([text], is_query=True)
        return result[0]

    def embed_queries(self, texts: list[str]) -> list[list[float]]:
        return self._encode(texts, is_query=True)

    # ── Внутренние методы ─────────────────────────────────

    def _encode(self, texts: list[str], is_query: bool) -> list[list[float]]:
        """
        Универсальный метод кодирования.
        is_query=True → добавляет instruction-префикс.
        """
        if is_query:
            # Для instruct-модели: добавляем инструкцию в текст запроса
            prepared = [_QUERY_INSTRUCTION + t for t in texts]
        else:
            prepared = texts

        all_vectors: list[np.ndarray] = []

        for batch_start in range(0, len(prepared), self.batch_size):
            batch = prepared[batch_start : batch_start + self.batch_size]

            with torch.no_grad():
                vectors: np.ndarray = self.model.encode(
                    batch,
                    normalize_embeddings=True,
                    show_progress_bar=False,
                    convert_to_numpy=True,
                )
            all_vectors.extend(vectors)

        return [v.tolist() for v in all_vectors]

    def warmup(self) -> None:
        """Прогрев: один прогон чтобы JIT-скомпилировать граф."""
        log.info("Warming up embedding model...")
        self.embed_passages(["warmup passage"])
        self.embed_query("warmup query")
        log.info("Embedding model is warm.")


@lru_cache(maxsize=1)
def get_embedder() -> EmbeddingService:
    """
    Возвращает синглтон EmbeddingService.
    Вызов lru_cache гарантирует единственную загрузку модели за время жизни процесса.
    """
    s = get_settings()
    return EmbeddingService(
        model_name=s.embedding_model_name,
        device=s.embedding_device,
        batch_size=s.embedding_batch_size,
    )