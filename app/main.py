"""
СППВР — точка входа FastAPI-приложения.

Запуск для разработки:
    uvicorn app.main:app --reload --host 0.0.0.0 --port 8000

Запуск в Docker:
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2
"""
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
import structlog
from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from app.admin import router as admin_router
from app.api import api_router
from app.config import get_settings
from app.exceptions import AppException, app_exception_handler

log = structlog.get_logger()
settings = get_settings()


# ── Lifespan: действия при старте и остановке ────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Выполняется при старте и остановке сервера.
    Здесь можно инициализировать ML-модель, пул соединений и т.д.
    """
    log.info("Starting MDSS", version=settings.app_version, debug=settings.debug)

    # Создаём папку для загрузок, если не существует
    Path(settings.upload_dir).mkdir(parents=True, exist_ok=True)

    # Прогрев ML-моделей в отдельном потоке (не блокируем event loop)
    import asyncio
    def _warmup_models():
        try:
            from app.ml.embedder import get_embedder
            from app.ml.reranker import get_reranker
            get_embedder().warmup()
            # инициализация cross-encoder
            get_reranker()
            log.info("ML models warmed up successfully")
        except Exception as exc:
            log.warning("ML model warmup failed (non-fatal): %s", exc)

    asyncio.get_event_loop().run_in_executor(None, _warmup_models)

    log.info("MDSS started")
    yield

    log.info("MDSS shutting down")


# ── Создание приложения ───────────────────────────────────

app = FastAPI(
    title=settings.app_name,
    version=settings.app_version,
    docs_url="/api/docs" if settings.debug else None,   # Swagger только в dev
    redoc_url="/api/redoc" if settings.debug else None,
    lifespan=lifespan,
)

# ── Обработчики исключений ────────────────────────────────

app.add_exception_handler(AppException, app_exception_handler)  # type: ignore[arg-type]

# Отдельный обработчик для ConflictError → 409 JSON
from fastapi.responses import JSONResponse
from app.exceptions import ConflictError

@app.exception_handler(ConflictError)
async def conflict_handler(request, exc: ConflictError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"ok": False, "code": exc.code, "detail": exc.detail},
    )

# ── Маршруты ─────────────────────────────────────────────

# REST API
app.include_router(api_router)

# Jinja2-админка
app.include_router(admin_router)

# Статика админки: CSS, JS, изображения
_static_dir = Path(__file__).parent / "admin" / "static"
app.mount("/admin/static", StaticFiles(directory=str(_static_dir)), name="admin-static")

# Корень → редирект в админку
@app.get("/", include_in_schema=False)
async def root():
    return RedirectResponse(url="/admin/")

if __name__ == "__main__":
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=8067,
        reload=True
    )