"""
app/parsers/pdf_parser.py

Парсер PDF клинических рекомендаций Минздрава РФ.
Использует PyMuPDF (fitz) — позволяет читать размер шрифта и начертание,
что критично для автоматического определения заголовков разделов КР.

Логика определения заголовка (из ВКР):
  - Блок с font_size > HEADING_FONT_SIZE_THRESHOLD
  - И флаг шрифта содержит Bold (fitz флаг 16)
  → записывается как section_title для последующих страниц
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

import fitz


# ── Константы ─────────────────────────────────────────────
HEADING_FONT_SIZE_THRESHOLD = 13.0
HEADING_FONT_FLAGS_BOLD = 16        # fitz: бит 4 = Bold
MIN_BLOCK_CHARS = 20                # игнорировать слишком короткие блоки
MAX_SECTION_TITLE_LEN = 300         # обрезать очень длинные «заголовки»


@dataclass
class PageBlock:
    """Текстовый блок, извлечённый с одной страницы PDF."""
    page_number: int          # 1-based
    section_title: str | None # заголовок раздела, действующий для этой страницы
    text: str                 # текст блока
    char_count: int           # для диагностики
    is_heading: bool = False  # был ли этот блок сам заголовком


@dataclass
class ParsedDocument:
    """Результат парсинга всего PDF."""
    page_blocks: list[PageBlock] = field(default_factory=list)
    total_pages: int = 0
    title: str | None = None   # попытка извлечь из метаданных или первой страницы
    parse_meta: dict = field(default_factory=dict)


def parse_pdf(file_bytes: bytes) -> ParsedDocument:
    """
    Главная функция парсинга.
    Принимает сырые байты PDF, возвращает ParsedDocument.
    """
    doc = fitz.open(stream=file_bytes, filetype="pdf")
    result = ParsedDocument(total_pages=len(doc))

    # Метаданные PDF
    meta = doc.metadata or {}
    result.title = _clean(meta.get("title")) or None
    result.parse_meta = {
        "pdf_author":   meta.get("author"),
        "pdf_subject":  meta.get("subject"),
        "pdf_keywords": meta.get("keywords"),
        "total_pages":  len(doc),
    }

    current_section: str | None = None

    for page_num, page in enumerate(doc, start=1):
        # Получаем блоки с детальной информацией о шрифте
        blocks = page.get_text("dict", flags=fitz.TEXT_PRESERVE_WHITESPACE)["blocks"]

        for block in blocks:
            if block.get("type") != 0:  # 0 = текстовый блок, 1 = изображение
                continue

            block_text, is_heading = _process_block(block)
            if not block_text or len(block_text) < MIN_BLOCK_CHARS:
                continue

            if is_heading:
                current_section = block_text[:MAX_SECTION_TITLE_LEN]

            result.page_blocks.append(PageBlock(
                page_number=page_num,
                section_title=current_section,
                text=block_text,
                char_count=len(block_text),
                is_heading=is_heading,
            ))

    doc.close()

    # Если заголовок не нашли в метаданных — берём первый крупный заголовок
    if result.title is None:
        for pb in result.page_blocks:
            if pb.is_heading and len(pb.text) > 10:
                result.title = pb.text[:200]
                break

    return result


def _process_block(block: dict) -> tuple[str, bool]:
    """
    Извлекает текст блока и определяет, является ли он заголовком.
    Возвращает (текст, is_heading).
    """
    lines_text: list[str] = []
    max_font_size: float = 0.0
    has_bold = False

    for line in block.get("lines", []):
        for span in line.get("spans", []):
            size: float = span.get("size", 0)
            flags: int  = span.get("flags", 0)
            text: str   = span.get("text", "")

            if size > max_font_size:
                max_font_size = size
            if flags & HEADING_FONT_FLAGS_BOLD:
                has_bold = True

            lines_text.append(text)

    full_text = _clean(" ".join(lines_text))
    is_heading = (
        max_font_size > HEADING_FONT_SIZE_THRESHOLD
        and has_bold
        and bool(full_text)
    )
    return full_text, is_heading


# ── Вспомогательные ──────────────────────────────────────

_WHITESPACE_RE = re.compile(r"\s+")


def _clean(text: str | None) -> str:
    """Нормализует пробельные символы."""
    if not text:
        return ""
    return _WHITESPACE_RE.sub(" ", text).strip()