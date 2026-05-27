"""
app/ml/reranker.py

Cross-encoder для переранжирования кандидатов после bi-encoder поиска.
Из ВКР: cross-encoder/ms-marco-MiniLM-L-6-v2 — лёгкая, быстрая модель,
хорошо работает на русском за счёт multilingual fine-tuning.

Разница с bi-encoder:
  - bi-encoder кодирует запрос и фрагмент НЕЗАВИСИМО → быстро, но менее точно
  - cross-encoder получает [CLS] запрос [SEP] фрагмент → медленнее, но
    учитывает взаимный контекст → устраняет ложные совпадения
    (напр. "артериальное давление" vs "внутричерепное давление")

Используется только для top-20 кандидатов из векторного поиска,
поэтому latency остаётся приемлемой.
"""
from __future__ import annotations

import logging
from functools import lru_cache

from sentence_transformers import CrossEncoder

from app.config import get_settings

log = logging.getLogger(__name__)

_CROSS_ENCODER_MODEL = "cross-encoder/ms-marco-MiniLM-L-6-v2"


class RerankerService:

    def __init__(self, model_name: str):
        log.info("Loading cross-encoder %s...", model_name)
        self.model = CrossEncoder(model_name, max_length=512)
        log.info("Cross-encoder loaded.")

    def rerank(
        self,
        query: str,
        candidates: list[dict],
        top_n: int,
    ) -> list[dict]:
        """
        Переранжирует кандидатов с помощью cross-encoder.

        Args:
            query:      текст запроса
            candidates: список dict из vector_search (содержат 'chunk_text', 'score')
            top_n:      сколько вернуть после переранжирования

        Returns:
            Список top_n чанков, отсортированных по cross-encoder score (убывание).
            В каждый dict добавляется поле 'rerank_score'.
        """
        if not candidates:
            return []

        pairs = [(query, c["chunk_text"]) for c in candidates]
        scores: list[float] = self.model.predict(pairs).tolist()

        ranked = sorted(
            zip(candidates, scores),
            key=lambda x: x[1],
            reverse=True,
        )

        result = []
        for chunk, rerank_score in ranked[:top_n]:
            enriched = dict(chunk)
            enriched["rerank_score"] = rerank_score
            result.append(enriched)

        return result


@lru_cache(maxsize=1)
def get_reranker() -> RerankerService:
    """Синглтон — модель загружается один раз."""
    return RerankerService(_CROSS_ENCODER_MODEL)