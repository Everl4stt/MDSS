from typing import Annotated

from fastapi import Cookie, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from jose import JWTError, jwt
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_db_session

# ------------------------------------------------------------------
# Переиспользуемые аннотации
# ------------------------------------------------------------------
DbSession = Annotated[AsyncSession, Depends(get_db_session)]
AppSettings = Annotated[Settings, Depends(get_settings)]

# ------------------------------------------------------------------
# JWT: схема для API-эндпоинтов (/api/v1/*)
# ------------------------------------------------------------------
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def _decode_token(token: str, settings: Settings) -> dict:
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret_key,
            algorithms=[settings.jwt_algorithm],
        )
        return payload
    except JWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Недействительный или просроченный токен",
            headers={"WWW-Authenticate": "Bearer"},
        )


async def get_current_user_id(
    settings: AppSettings,
    token: Annotated[str | None, Depends(oauth2_scheme)],
    cookie_token: Annotated[str | None, Cookie(alias="admin_token")] = None,
) -> int:
    """Для защищённых API-эндпоинтов (/api/v1/*)."""
    effective_token = token or cookie_token
    if effective_token is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Требуется аутентификация",
        )
    payload = _decode_token(effective_token, settings)
    user_id: int | None = payload.get("sub")
    if user_id is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Некорректный токен")
    return int(user_id)


async def get_current_admin_user_id(
    admin_token: Annotated[str | None, Cookie(alias="admin_token")] = None,
    settings: Settings = Depends(get_settings),
) -> int:
    """
    Для защищённых страниц Jinja2-админки.
    Токен читается из cookie (не из заголовка Authorization),
    потому что браузер не шлёт заголовки при обычной навигации.
    """
    if admin_token is None:
        raise HTTPException(
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Location": "/admin/login"},
        )
    payload = _decode_token(admin_token, settings)
    user_id: int | None = payload.get("sub")
    if user_id is None:
        raise HTTPException(
            status_code=status.HTTP_307_TEMPORARY_REDIRECT,
            headers={"Location": "/admin/login"},
        )
    return int(user_id)


# Удобные аннотации для инъекции в роутеры
CurrentUserId = Annotated[int, Depends(get_current_user_id)]
CurrentAdminUserId = Annotated[int, Depends(get_current_admin_user_id)]