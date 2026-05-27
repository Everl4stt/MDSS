"""
app/services/llm_service.py

Унифицированный интерфейс к LLM-провайдерам: GigaChat и YandexGPT.

Архитектура:
  - Абстрактный BaseLLMProvider с единственным методом complete()
  - GigaChatProvider  — официальный SDK gigachat
  - YandexGPTProvider — прямые запросы через httpx (REST API)
  - get_llm_service() — фабрика, возвращает нужный провайдер по конфигу

Prompt-engineering из ВКР:
  Системный промпт жёстко запрещает LLM использовать знания вне
  переданного контекста. Если ответить на основе контекста невозможно,
  модель должна явно сказать об этом — никаких галлюцинаций.

  Контекст формируется как нумерованный список фрагментов КР
  с указанием источника, раздела, страницы и уровней доказательности.
"""
from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass
from functools import lru_cache

import httpx
from tenacity import (
    retry,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.config import get_settings
from app.services.retrieval_service import RetrievedChunk

log = logging.getLogger(__name__)
settings = get_settings()

# ── Уровни доказательности для вставки в контекст ────────
_UDD_LABELS = {1: "УДД 1", 2: "УДД 2", 3: "УДД 3", 4: "УДД 4", 5: "УДД 5"}
_UUR_LABELS = {1: "УУР A", 2: "УУР B", 3: "УУР C"}

# ── Системный промпт (критично для anti-hallucination) ────
_SYSTEM_PROMPT = """Ты — медицинский информационный ассистент системы поддержки \
принятия врачебных решений (СППВР). Твоя задача — давать точные ответы \
исключительно на основе предоставленных фрагментов клинических рекомендаций \
Министерства здравоохранения Российской Федерации.

ОБЯЗАТЕЛЬНЫЕ ПРАВИЛА:
1. Используй ТОЛЬКО информацию из предоставленных фрагментов. Не добавляй \
знания из других источников.
2. Если в предоставленных фрагментах нет достаточной информации для ответа — \
прямо скажи об этом: «На основании имеющихся клинических рекомендаций ответить \
на данный вопрос не представляется возможным.»
3. При наличии уровней доказательности (УДД/УУР) — указывай их в ответе.
4. Ссылайся на источник: название КР и раздел.
5. Не давай личных медицинских рекомендаций и не заменяй консультацию врача.
6. Отвечай на русском языке, структурированно и лаконично."""

# _SYSTEM_PROMPT = """ Ты - ассистент в области выставлении счетов по ОМС в медицинских
# учреждениях. Твоя задача - давать точные ответы исключительно на основе предоставленных фрагментов
# тарифного соглашения Тер фонда РФ Краснодарского Края.
#
# Обязательные правила:
# 1. Используй ТОЛЬКО информацию из предоставленных фрагментов. Не добавляй \
# знания из других источников.
# 2. Если в предоставленных фрагментах нет достаточной информации для ответа — \
# прямо скажи об этом: «На основании имеющегося тарифного соглашения ответить \
# на данный вопрос не представляется возможным.»
# 3. Ссылайся на источник: название фрагмента и раздела.
# 4. Не давай личных медицинских рекомендаций и не заменяй консультацию врача.
# 5. Отвечай на русском языке, структурированно и лаконично.
# """

_NO_CONTEXT_ANSWER = (
    "На основании имеющихся клинических рекомендаций в базе данных "
    "ответить на данный вопрос не представляется возможным. "
    "Рекомендуется обратиться к актуальным клиническим рекомендациям "
    "Министерства здравоохранения Российской Федерации на сайте cr.minzdrav.gov.ru."
)


# ── Схема ответа провайдера ───────────────────────────────

@dataclass
class LLMResponse:
    content:          str
    prompt_tokens:    int | None
    completion_tokens: int | None
    model:            str


# ── Базовый класс ─────────────────────────────────────────

class BaseLLMProvider(ABC):

    @abstractmethod
    async def complete(
        self,
        system_prompt: str,
        user_message:  str,
    ) -> LLMResponse:
        """Выполняет запрос к LLM и возвращает ответ."""
        ...


# ── GigaChat ─────────────────────────────────────────────

class GigaChatProvider(BaseLLMProvider):
    """
    Использует официальный SDK gigachat.
    SDK синхронный — вызываем через asyncio.to_thread.
    """

    def __init__(self, credentials: str, scope: str, model: str):
        from gigachat import GigaChat
        self._client_kwargs = dict(
            credentials=credentials,
            scope=scope,
            model=model,
            verify_ssl_certs=False,  # сертификат Сбера часто не в доверенных
        )
        self._model = model
        # Ленивая инициализация — создаём клиент при первом вызове
        self._client: GigaChat | None = None

    def _get_client(self):
        if self._client is None:
            from gigachat import GigaChat
            self._client = GigaChat(**self._client_kwargs)
        return self._client

    @retry(
        retry=retry_if_exception_type(Exception),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True,
    )
    async def complete(self, system_prompt: str, user_message: str) -> LLMResponse:
        import asyncio
        from gigachat.models import Chat, Messages, MessagesRole

        def _sync_call() -> LLMResponse:
            client = self._get_client()
            payload = Chat(
                messages=[
                    Messages(role=MessagesRole.SYSTEM, content=system_prompt),
                    Messages(role=MessagesRole.USER,   content=user_message),
                ],
                temperature=0.1,   # низкая температура → детерминированность
                max_tokens=1500,
            )
            resp = client.chat(payload)
            choice = resp.choices[0]
            return LLMResponse(
                content           = choice.message.content,
                prompt_tokens     = resp.usage.prompt_tokens     if resp.usage else None,
                completion_tokens = resp.usage.completion_tokens if resp.usage else None,
                model             = self._model,
            )

        return await asyncio.to_thread(_sync_call)


# ── YandexGPT ────────────────────────────────────────────

class YandexGPTProvider(BaseLLMProvider):
    """
    Прямые запросы к Yandex Foundation Models REST API через httpx.
    Endpoint: https://llm.api.cloud.yandex.net/foundationModels/v1/completion
    """

    _ENDPOINT = "https://llm.api.cloud.yandex.net/foundationModels/v1/completion"

    def __init__(self, api_key: str, folder_id: str, model: str):
        self._api_key   = api_key
        self._folder_id = folder_id
        self._model_uri = f"gpt://{folder_id}/{model}/latest"
        self._model     = model

    @retry(
        retry=retry_if_exception_type(httpx.HTTPError),
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        reraise=True,
    )
    async def complete(self, system_prompt: str, user_message: str) -> LLMResponse:
        payload = {
            "modelUri": self._model_uri,
            "completionOptions": {
                "stream":      False,
                "temperature": 0.1,
                "maxTokens":   "1500",
            },
            "messages": [
                {"role": "system", "text": system_prompt},
                {"role": "user",   "text": user_message},
            ],
        }
        headers = {
            "Authorization": f"Api-Key {self._api_key}",
            "x-folder-id":   self._folder_id,
            "Content-Type":  "application/json",
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            resp = await client.post(self._ENDPOINT, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        result      = data["result"]
        alternative = result["alternatives"][0]
        usage       = result.get("usage", {})

        return LLMResponse(
            content           = alternative["message"]["text"],
            prompt_tokens     = int(usage.get("inputTextTokens", 0)) or None,
            completion_tokens = int(usage.get("completionTokens", 0)) or None,
            model             = self._model,
        )


# ── Построитель контекста для промпта ────────────────────

def build_context_block(chunks: list[RetrievedChunk]) -> str:
    """
    Формирует нумерованный блок контекста из найденных чанков.
    Вставляется в user_message перед вопросом.

    Формат каждого фрагмента:
      [1] Источник: <название КР> (<год>)
          Раздел: <section_title>  |  Стр. <page>  |  УДД X, УУР Y
          ---
          <текст чанка>
    """
    lines: list[str] = ["=== ФРАГМЕНТЫ КЛИНИЧЕСКИХ РЕКОМЕНДАЦИЙ ===\n"]

    for i, chunk in enumerate(chunks, start=1):
        # Метаданные источника
        source = chunk.doc_title
        if chunk.year:
            source += f" ({chunk.year})"

        meta_parts: list[str] = []
        if chunk.section_title:
            meta_parts.append(f"Раздел: {chunk.section_title}")
        if chunk.page_start:
            page_str = f"Стр. {chunk.page_start}"
            if chunk.page_end and chunk.page_end != chunk.page_start:
                page_str += f"–{chunk.page_end}"
            meta_parts.append(page_str)
        if chunk.udd_level and chunk.udd_level in _UDD_LABELS:
            meta_parts.append(_UDD_LABELS[chunk.udd_level])
        if chunk.uur_level and chunk.uur_level in _UUR_LABELS:
            meta_parts.append(_UUR_LABELS[chunk.uur_level])

        meta_str = "  |  ".join(meta_parts) if meta_parts else ""

        lines.append(f"[{i}] Источник: {source}")
        if meta_str:
            lines.append(f"    {meta_str}")
        lines.append("    ---")
        lines.append(f"    {chunk.chunk_text.strip()}")
        lines.append("")

    lines.append("=== КОНЕЦ ФРАГМЕНТОВ ===")
    return "\n".join(lines)


def build_user_message(query: str, chunks: list[RetrievedChunk]) -> str:
    """Собирает итоговый user_message: контекст + вопрос."""
    context = build_context_block(chunks)
    return (
        f"{context}\n\n"
        f"Вопрос: {query}\n\n"
        "Дай структурированный ответ, опираясь только на фрагменты выше. "
        "Для каждого утверждения укажи номер источника [N] и, если есть, "
        "уровень доказательности."
    )


# ── Фабрика ───────────────────────────────────────────────

@lru_cache(maxsize=1)
def get_llm_provider() -> BaseLLMProvider:
    """
    Возвращает нужный провайдер согласно LLM_PROVIDER в конфиге.
    Кешируется — создаётся один раз за время жизни процесса.
    """
    s = get_settings()
    if s.llm_provider == "gigachat":
        if not s.gigachat_credentials:
            raise RuntimeError(
                "GIGACHAT_CREDENTIALS не задан в .env. "
                "Получите токен на https://developers.sber.ru/gigachat"
            )
        return GigaChatProvider(
            credentials=s.gigachat_credentials,
            scope=s.gigachat_scope,
            model=s.gigachat_model,
        )
    elif s.llm_provider == "yandexgpt":
        if not s.yandexgpt_api_key or not s.yandexgpt_folder_id:
            raise RuntimeError(
                "YANDEXGPT_API_KEY и YANDEXGPT_FOLDER_ID не заданы в .env."
            )
        return YandexGPTProvider(
            api_key=s.yandexgpt_api_key,
            folder_id=s.yandexgpt_folder_id,
            model=s.yandexgpt_model,
        )
    else:
        raise RuntimeError(f"Неизвестный LLM провайдер: {s.llm_provider}")


# Экспортируем константы для использования в ChatService
SYSTEM_PROMPT       = _SYSTEM_PROMPT
NO_CONTEXT_ANSWER   = _NO_CONTEXT_ANSWER