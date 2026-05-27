"""
app/parsers/chunker.py

Разбиение PageBlock-ов на фрагменты фиксированного размера с перекрытием.

Параметры из ВКР:
  - chunk_size   = 500 токенов
  - chunk_overlap = 100 токенов

Реализован рекурсивный сплиттер без зависимости от LangChain:
используем tiktoken для точного подсчёта токенов (cl100k_base — та же
кодировка, что у большинства современных LLM, достаточно для оценки).

Каждый чанк наследует метаданные (page_number, section_title) от
PageBlock, породившего его начало.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

import tiktoken

from app.parsers.pdf_parser import PageBlock


# ── Константы (переопределяются через Config) ─────────────
DEFAULT_CHUNK_TOKENS   = 500
DEFAULT_OVERLAP_TOKENS = 100

# Разделители в порядке приоритета (от грубых к мелким)
_SEPARATORS = ["\n\n", "\n", ". ", "! ", "? ", "; ", ", ", " ", ""]


@dataclass
class Chunk:
    """Один готовый фрагмент для индексации."""
    chunk_index:   int
    page_start:    int
    page_end:      int
    section_title: str | None
    text:          str
    text_norm:     str       # нижний регистр, без лишних символов
    token_count:   int


def split_into_chunks(
    page_blocks: list[PageBlock],
    chunk_tokens: int   = DEFAULT_CHUNK_TOKENS,
    overlap_tokens: int = DEFAULT_OVERLAP_TOKENS,
) -> list[Chunk]:
    """
    Принимает список PageBlock → возвращает список Chunk.

    Алгоритм:
      1. Конкатенирует все блоки, сохраняя позиции для обратного маппинга
         (какой блок -> какая страница / раздел).
      2. Рекурсивно разбивает по разделителям, пока не укладывается в лимит.
      3. Добавляет перекрытие из предыдущего чанка.
    """
    enc = _get_encoder()

    # Собираем «размеченный» текст: список (text, page_number, section_title)
    tagged: list[tuple[str, int, str | None]] = []
    for block in page_blocks:
        if not block.text.strip():
            continue
        tagged.append((block.text, block.page_number, block.section_title))

    if not tagged:
        return []

    # Плоский текст + карта позиций символов → (page, section)
    flat_text, position_map = _build_flat_text(tagged)

    # Разбиваем на сегменты
    segments = _recursive_split(flat_text, chunk_tokens, enc)

    chunks: list[Chunk] = []
    prev_tokens: list[str] = []  # для перекрытия

    for idx, segment in enumerate(segments):
        # Добавляем перекрытие из предыдущего чанка
        if prev_tokens and overlap_tokens > 0:
            overlap_text = _detokenize(enc, prev_tokens[-overlap_tokens:]) + " "
            full_text = overlap_text + segment
        else:
            full_text = segment

        full_text = full_text.strip()
        if not full_text:
            continue

        tokens = enc.encode(full_text)
        prev_tokens = tokens

        # Определяем страницу и раздел по начальному символу сегмента
        char_offset = flat_text.find(segment)
        page, section = _lookup_position(position_map, char_offset)

        # Конечная страница — по последнему символу
        end_offset = char_offset + len(segment)
        page_end, _ = _lookup_position(position_map, end_offset)

        chunks.append(Chunk(
            chunk_index   = idx,
            page_start    = page,
            page_end      = page_end,
            section_title = section,
            text          = full_text,
            text_norm     = _normalize(full_text),
            token_count   = len(tokens),
        ))

    return chunks


# ── Внутренние функции ────────────────────────────────────

def _get_encoder() -> tiktoken.Encoding:
    try:
        return tiktoken.get_encoding("cl100k_base")
    except Exception:
        return tiktoken.get_encoding("gpt2")


def _build_flat_text(
    tagged: list[tuple[str, int, str | None]]
) -> tuple[str, list[tuple[int, int, str | None]]]:
    """
    Склеивает блоки в единый текст.
    Возвращает (flat_text, position_map).
    position_map: список (start_char, page, section)
    """
    parts: list[str] = []
    position_map: list[tuple[int, int, str | None]] = []
    offset = 0

    for text, page, section in tagged:
        position_map.append((offset, page, section))
        parts.append(text)
        offset += len(text) + 2  # +2 за "\n\n"

    return "\n\n".join(parts), position_map


def _lookup_position(
    position_map: list[tuple[int, int, str | None]],
    char_offset: int,
) -> tuple[int, str | None]:
    """Находит (page, section) для символа по смещению."""
    page, section = position_map[0][1], position_map[0][2]
    for start, pg, sec in position_map:
        if start <= char_offset:
            page, section = pg, sec
        else:
            break
    return page, section


def _recursive_split(
    text: str,
    max_tokens: int,
    enc: tiktoken.Encoding,
    depth: int = 0,
) -> list[str]:
    """
    Рекурсивно делит текст по разделителям,
    пока каждый сегмент ≤ max_tokens.
    """
    if len(enc.encode(text)) <= max_tokens:
        return [text] if text.strip() else []

    sep = _SEPARATORS[min(depth, len(_SEPARATORS) - 1)]

    if sep:
        parts = text.split(sep)
    else:
        # Последний резерв: режем по байтам
        return _hard_split(text, max_tokens, enc)

    result: list[str] = []
    current = ""

    for part in parts:
        candidate = (current + sep + part) if current else part
        if len(enc.encode(candidate)) <= max_tokens:
            current = candidate
        else:
            if current.strip():
                result.extend(_recursive_split(current, max_tokens, enc, depth + 1))
            current = part

    if current.strip():
        result.extend(_recursive_split(current, max_tokens, enc, depth + 1))

    return result


def _hard_split(
    text: str,
    max_tokens: int,
    enc: tiktoken.Encoding,
) -> list[str]:
    """Разбиение по токенам без учёта разделителей (крайний случай)."""
    tokens = enc.encode(text)
    chunks = []
    for i in range(0, len(tokens), max_tokens):
        chunk_tokens = tokens[i : i + max_tokens]
        chunks.append(enc.decode(chunk_tokens))
    return chunks


def _detokenize(enc: tiktoken.Encoding, tokens: list[int]) -> str:
    return enc.decode(tokens)


_NORM_RE = re.compile(r"[^\w\s]", re.UNICODE)


def _normalize(text: str) -> str:
    """Нормализация для full-text поиска."""
    text = text.lower()
    text = _NORM_RE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip()