from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse


class AppException(HTTPException):
    """Базовый класс — позволяет добавлять произвольные поля."""

    def __init__(self, status_code: int, detail: str, code: str = "error"):
        super().__init__(status_code=status_code, detail=detail)
        self.code = code


class NotFoundError(AppException):
    def __init__(self, entity: str = "Объект"):
        super().__init__(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"{entity} не найден",
            code="not_found",
        )


class ConflictError(AppException):
    def __init__(self, detail: str = "Конфликт данных"):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail=detail,
            code="conflict",
        )


class ValidationError(AppException):
    def __init__(self, detail: str):
        super().__init__(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=detail,
            code="validation_error",
        )


class LLMUnavailableError(AppException):
    def __init__(self):
        super().__init__(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="LLM-провайдер временно недоступен",
            code="llm_unavailable",
        )


class NoRelevantDataError(AppException):
    """
    Поднимается, когда retrieval не нашёл чанков выше порога score.
    Это НЕ ошибка — это штатный ответ «данных нет».
    """
    def __init__(self, query: str = ""):
        super().__init__(
            status_code=status.HTTP_200_OK,
            detail="Данных по данному запросу нет в базе клинических рекомендаций",
            code="no_relevant_data",
        )


# ------------------------------------------------------------------
# Глобальный обработчик для AppException -> единый JSON-формат
# ------------------------------------------------------------------
async def app_exception_handler(request: Request, exc: AppException) -> JSONResponse:
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "ok": False,
            "code": exc.code,
            "detail": exc.detail,
        },
    )