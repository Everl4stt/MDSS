"""
Роутер Jinja2-админки.
Все страницы рендерятся на сервере; JS в статике только для UI-интерактивности.
Аутентификация — через cookie «admin_token» (JWT).
"""
from pathlib import Path

from fastapi import APIRouter, Depends, Form, Request, Response, status
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates
from jose import JWTError, jwt
from passlib.context import CryptContext
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings, get_settings
from app.database import get_db_session
from app.dependencies import get_current_admin_user_id
from app.models import User

router = APIRouter(prefix="/admin", tags=["admin"])

_templates_dir = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(_templates_dir))

_pwd_ctx = CryptContext(schemes=["bcrypt_sha256"], deprecated="auto")


def _create_access_token(user_id: int, settings: Settings) -> str:
    from datetime import datetime, timedelta, timezone

    expire = datetime.now(timezone.utc) + timedelta(
        minutes=settings.jwt_access_token_expire_minutes
    )
    return jwt.encode(
        {"sub": str(user_id), "exp": expire},
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )


# ------------------------------------------------------------------
# Страница входа
# ------------------------------------------------------------------
@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return templates.TemplateResponse("login.html", {"request": request, "error": None})


@router.post("/login")
async def login_submit(
    request: Request,
    response: Response,
    username: str = Form(...),
    password: str = Form(...),
    db: AsyncSession = Depends(get_db_session),
    settings: Settings = Depends(get_settings),
):
    result = await db.execute(select(User).where(User.username == username))
    user: User | None = result.scalar_one_or_none()

    if user is None or not _pwd_ctx.verify(password, user.password_hash):
        return templates.TemplateResponse(
            "login.html",
            {"request": request, "error": "Неверный логин или пароль"},
            status_code=status.HTTP_401_UNAUTHORIZED,
        )

    token = _create_access_token(user.id, settings)
    redirect = RedirectResponse(url="/admin/", status_code=status.HTTP_302_FOUND)
    redirect.set_cookie(
        key="admin_token",
        value=token,
        httponly=True,
        samesite="lax",
        max_age=settings.jwt_access_token_expire_minutes * 60,
    )
    return redirect


@router.get("/logout")
async def logout():
    redirect = RedirectResponse(url="/admin/login", status_code=status.HTTP_302_FOUND)
    redirect.delete_cookie("admin_token")
    return redirect


# ------------------------------------------------------------------
# Дашборд (главная)
# ------------------------------------------------------------------
@router.get("/", response_class=HTMLResponse)
async def dashboard(
    request: Request,
    _user_id: int = Depends(get_current_admin_user_id),
):
    return templates.TemplateResponse("dashboard.html", {"request": request})


# ------------------------------------------------------------------
# Список документов
# ------------------------------------------------------------------
@router.get("/documents", response_class=HTMLResponse)
async def documents_page(
    request: Request,
    _user_id: int = Depends(get_current_admin_user_id),
):
    return templates.TemplateResponse("documents.html", {"request": request})


# ------------------------------------------------------------------
# Тестовый чат
# ------------------------------------------------------------------
@router.get("/chat", response_class=HTMLResponse)
async def chat_page(
    request: Request,
    _user_id: int = Depends(get_current_admin_user_id),
):
    return templates.TemplateResponse("chat.html", {"request": request})