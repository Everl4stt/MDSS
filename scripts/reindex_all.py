#!/usr/bin/env python
"""
scripts/reindex_all.py

Переиндексирует все активные документы заново.
Полезно при смене embedding-модели или изменении параметров чанкинга.

Использование:
    python scripts/reindex_all.py
    python scripts/reindex_all.py --doc-id 42          # только один документ
    python scripts/reindex_all.py --status error       # только документы с ошибкой
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sqlalchemy import select

from app.database import AsyncSessionLocal
from app.models import Document, DocumentStatus
from app.services.indexing_service import IndexingService


async def reindex_all(
    doc_id: int | None = None,
    status_filter: str | None = None,
) -> None:
    async with AsyncSessionLocal() as db:
        stmt = select(Document).where(Document.status != DocumentStatus.deleted)

        if doc_id:
            stmt = stmt.where(Document.id == doc_id)
        elif status_filter:
            try:
                stmt = stmt.where(Document.status == DocumentStatus(status_filter))
            except ValueError:
                print(f"[ERROR] Неверный статус: {status_filter}")
                print(f"Допустимые: {[s.value for s in DocumentStatus]}")
                sys.exit(1)
        else:
            # По умолчанию — активные и с ошибкой
            stmt = stmt.where(
                Document.status.in_([DocumentStatus.active, DocumentStatus.error])
            )

        result = await db.execute(stmt)
        docs = result.scalars().all()

        if not docs:
            print("[INFO] Нет документов для переиндексации")
            return

        print(f"[INFO] Найдено документов: {len(docs)}")
        svc = IndexingService(db)

        success = 0
        errors  = 0

        for doc in docs:
            print(f"  → [{doc.id}] {doc.title[:60]}...", end=" ", flush=True)
            try:
                await svc.reindex(doc.id)
                print("✓")
                success += 1
            except Exception as e:
                print(f"✗ {e}")
                errors += 1

        print(f"\n[DONE] Успешно: {success}, Ошибок: {errors}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Переиндексация документов СППВР")
    parser.add_argument("--doc-id", type=int, default=None,
                        help="ID конкретного документа")
    parser.add_argument("--status", default=None,
                        help="Фильтр по статусу: active, error, pending")
    args = parser.parse_args()

    asyncio.run(reindex_all(doc_id=args.doc_id, status_filter=args.status))


if __name__ == "__main__":
    main()