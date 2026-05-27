from functools import lru_cache
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ------------------------------------------------------------------
    # Приложение
    # ------------------------------------------------------------------
    app_name: str = "MDSS"
    app_version: str = "0.1.0"
    debug: bool = True

    # ------------------------------------------------------------------
    # База данных
    # ------------------------------------------------------------------
    db_host: str = "localhost"
    db_port: int = 3306
    db_name: str = "mdss"
    db_user: str = "vista_user"
    db_password: str = "vista_password"
    db_pool_size: int = 10
    db_pool_recycle: int = 3600  # секунды

    @property
    def database_url(self) -> str:
        return (
            f"mysql+aiomysql://{self.db_user}:{self.db_password}"
            f"@{self.db_host}:{self.db_port}/{self.db_name}"
            f"?charset=utf8mb4"
        )

    # ------------------------------------------------------------------
    # JWT
    # ------------------------------------------------------------------
    jwt_secret_key: str = "SUPERSECRETVISTAJWTTOKEN"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 60 * 8  # 8 часов

    # ------------------------------------------------------------------
    # ML — embedding-модель
    # ------------------------------------------------------------------
    embedding_model_name: str = "intfloat/multilingual-e5-large-instruct"
    # embedding_model_name: str = "deepvk/USER-bge-m3"
    embedding_device: str = "cpu"       # | "cuda" при наличии GPU
    embedding_batch_size: int = 16
    embedding_dim: int = 1024

    # ------------------------------------------------------------------
    # RAG / поиск
    # ------------------------------------------------------------------
    retrieval_top_k: int = 20           # сколько чанков достать из БД
    retrieval_min_score: float = 0.60   # порог cosine similarity; ниже -> отказ
    rerank_top_n: int = 5               # сколько передать в LLM после ранжирования

    # ------------------------------------------------------------------
    # LLM (GigaChat / YandexGPT)
    # ------------------------------------------------------------------
    llm_provider: str = "gigachat"      # "gigachat" | "yandexgpt"

    # GigaChat
    gigachat_credentials: str = "MDE5ZTViNDctNDAyNi03MTEyLTkwMGQtNzM1NDlmZjcyYjc3OjY0ZjY0OTcxLTQyNTAtNDY0OS05YTQ5LTlhNWQ2ZTdhYWRmYg=="      # base64 Client ID:Client Secret
    gigachat_scope: str = "GIGACHAT_API_PERS"
    gigachat_model: str = "GigaChat-Pro"

    # YandexGPT
    yandexgpt_api_key: str = ""
    yandexgpt_folder_id: str = ""
    yandexgpt_model: str = "yandexgpt"

    # ------------------------------------------------------------------
    # Парсинг / индексация
    # ------------------------------------------------------------------
    max_chunk_tokens: int = 500
    chunk_overlap_tokens: int = 100
    upload_dir: str = "./uploads"         # куда сохраняются загружаемые PDF

    # ------------------------------------------------------------------
    # Валидация
    # ------------------------------------------------------------------
    @field_validator("llm_provider")
    @classmethod
    def validate_llm_provider(cls, v: str) -> str:
        allowed = {"gigachat", "yandexgpt"}
        if v not in allowed:
            raise ValueError(f"llm_provider должен быть одним из: {allowed}")
        return v


@lru_cache
def get_settings() -> Settings:
    """Синглтон настроек — читается один раз при первом вызове."""
    return Settings()