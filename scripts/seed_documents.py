#!/usr/bin/env python
"""
scripts/seed_documents.py

Загружает клинические рекомендации с официального портала Минздрава РФ:
https://cr.minzdrav.gov.ru

Алгоритм:
  1. Получает список КР через публичный API портала (JSON)
  2. Для каждой КР скачивает PDF по прямой ссылке
  3. Проверяет дубль по SHA-256
  4. Создаёт запись + запускает индексацию

Использование:
    python scripts/seed_documents.py                    # все КР первой страницы
    python scripts/seed_documents.py --limit 10         # первые 10
    python scripts/seed_documents.py --mkb J45          # только по МКБ-коду
    python scripts/seed_documents.py --id 123           # конкретная КР по ID
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import logging
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.database import AsyncSessionLocal
from app.models import DocumentStatus
from app.repositories.document_repo import DocumentRepository
from app.services.indexing_service import IndexingService

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)

# ── Константы API Минздрава ───────────────────────────────
_BASE_URL   = "https://cr.minzdrav.gov.ru"
_LIST_URL   = f"{_BASE_URL}/api/rubricator/getClinrec"
_PDF_URL    = f"{_BASE_URL}/recomend/{{cr_id}}"  # Прямая ссылка на страницу КР

_HEADERS = {
    "User-Agent": "SPPVR-Indexer/1.0 (academic research)",
    "Accept":     "application/json",
}
_TIMEOUT = httpx.Timeout(30.0, read=60.0)


async def fetch_cr_list(
    client: httpx.AsyncClient,
    mkb_code: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> list[dict]:
    """Получает список КР с портала Минздрава."""
    params: dict = {"page": page, "pageSize": page_size}
    if mkb_code:
        params["mkbCode"] = mkb_code

    resp = await client.get(_LIST_URL, params=params, headers=_HEADERS)
    resp.raise_for_status()
    data = resp.json()

    # API возвращает {"data": [...], "total": N} или просто список
    if isinstance(data, dict):
        return data.get("data") or data.get("items") or []
    return data


async def fetch_pdf(client: httpx.AsyncClient, pdf_url: str) -> bytes | None:
    """Скачивает PDF по прямой ссылке."""
    try:
        resp = await client.get(pdf_url, headers=_HEADERS, follow_redirects=True)
        resp.raise_for_status()
        if "application/pdf" not in resp.headers.get("content-type", ""):
            log.warning("URL %s не вернул PDF (content-type: %s)",
                        pdf_url, resp.headers.get("content-type"))
            return None
        return resp.content
    except httpx.HTTPError as e:
        log.error("Ошибка скачивания PDF %s: %s", pdf_url, e)
        return None


async def seed_one(
    cr: dict,
    db_session,
    client: httpx.AsyncClient,
    dry_run: bool = False,
) -> str:
    """
    Обрабатывает одну КР. Возвращает: 'skipped' | 'indexed' | 'error'.
    """
    cr_id     = cr.get("id") or cr.get("clinrecId")
    title     = cr.get("name") or cr.get("title") or f"КР #{cr_id}"
    mkb_codes = cr.get("mkbCodes") or cr.get("mkb") or ""
    year      = cr.get("year") or cr.get("approvalYear")
    source_url = f"{_BASE_URL}/recomend/{cr_id}"

    # Ищем ссылку на PDF внутри объекта КР
    pdf_url = (
        cr.get("pdfUrl")
        or cr.get("fileUrl")
        or f"{_BASE_URL}/api/clinrec/{cr_id}/pdf"
    )

    log.info("[%s] %s", cr_id, title[:70])

    if dry_run:
        log.info("  DRY RUN — пропускаем скачивание")
        return "skipped"

    # Скачиваем PDF
    pdf_bytes = await fetch_pdf(client, pdf_url)
    if not pdf_bytes:
        return "error"

    repo = DocumentRepository(db_session)

    # Проверка дубля
    file_hash = hashlib.sha256(pdf_bytes).hexdigest()
    existing  = await repo.get_by_hash(file_hash)
    if existing:
        log.info("  Уже загружен (id=%d), пропускаем", existing.id)
        return "skipped"

    # Создаём запись
    if isinstance(mkb_codes, list):
        mkb_codes = ", ".join(mkb_codes)

    try:
        doc = await repo.create(
            title           = title,
            mkb_codes       = mkb_codes or None,
            year            = int(year) if year else None,
            source_url      = source_url,
            minzdrav_id     = str(cr_id),
            file_hash       = file_hash,
            file_size_bytes = len(pdf_bytes),
            status          = DocumentStatus.pending,
            uploaded_by     = None,
        )
        await db_session.commit()

        # Индексируем
        svc = IndexingService(db_session)
        await svc._run_indexing(doc.id, file_bytes=pdf_bytes, from_scratch=True)
        log.info("  ✓ Проиндексирован (id=%d)", doc.id)
        return "indexed"

    except Exception as e:
        await db_session.rollback()
        log.error("  ✗ Ошибка: %s", e)
        return "error"


async def run(
    limit:    int | None = None,
    mkb_code: str | None = None,
    cr_id:    int | None = None,
    dry_run:  bool = False,
) -> None:
    async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
        async with AsyncSessionLocal() as db:

            if cr_id:
                # Конкретная КР
                cr_list = [{"id": cr_id}]
            else:
                log.info("Получаем список КР с cr.minzdrav.gov.ru...")
                cr_list = await fetch_cr_list(
                    client,
                    mkb_code=mkb_code,
                    page_size=limit or 20,
                )
                if limit:
                    cr_list = cr_list[:limit]

            log.info("Найдено КР: %d", len(cr_list))

            stats = {"indexed": 0, "skipped": 0, "error": 0}
            for cr in cr_list:
                result = await seed_one(cr, db, client, dry_run=dry_run)
                stats[result] = stats.get(result, 0) + 1

            log.info(
                "Готово. Проиндексировано: %d, Пропущено: %d, Ошибок: %d",
                stats["indexed"], stats["skipped"], stats["error"],
            )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Загрузка КР с cr.minzdrav.gov.ru в базу СППВР"
    )
    parser.add_argument("--limit",   type=int,  default=None,
                        help="Максимальное количество КР (по умолчанию: 20)")
    parser.add_argument("--mkb",     default=None,
                        help="Фильтр по МКБ-10 коду, напр. J45")
    parser.add_argument("--id",      type=int,  default=None,
                        help="ID конкретной КР на портале Минздрава")
    parser.add_argument("--dry-run", action="store_true",
                        help="Только показать список, без скачивания")
    args = parser.parse_args()

    asyncio.run(run(
        limit    = args.limit,
        mkb_code = args.mkb,
        cr_id    = args.id,
        dry_run  = args.dry_run,
    ))


if __name__ == "__main__":
    main()