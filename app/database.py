"""
app/database.py

Lazy SQLAlchemy engine — создаётся при первом вызове, а не при импорте.
Это позволяет тестам подменить get_settings() до инициализации движка.
"""
from __future__ import annotations

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


_engine = None
_session_factory = None


def _init_engine():
    """Инициализирует движок при первом вызове. Thread-safe для asyncio."""
    global _engine, _session_factory
    if _engine is not None:
        return

    from app.config import get_settings
    settings = get_settings()

    _engine = create_async_engine(
        settings.database_url,
        pool_size=settings.db_pool_size,
        pool_recycle=settings.db_pool_recycle,
        pool_pre_ping=False,
        echo=settings.debug,
    )
    _session_factory = async_sessionmaker(
        bind=_engine,
        class_=AsyncSession,
        expire_on_commit=False,
        autoflush=False,
        autocommit=False,
    )


def AsyncSessionLocal() -> AsyncSession:
    """
    Возвращает новую сессию как context manager.
    Используется в background tasks:
        async with AsyncSessionLocal() as db: ...
    """
    _init_engine()
    return _session_factory()


async def get_db_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: открывает сессию на время запроса."""
    _init_engine()
    async with _session_factory() as session:
        try:
            yield session
            await session.commit()
        except Exception:
            await session.rollback()
            raise