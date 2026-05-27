from fastapi import APIRouter

from app.api.v1 import auth, chat, documents, health
from app.admin import router as admin_router

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(documents.router)
api_router.include_router(chat.router)
api_router.include_router(admin_router)