"""
Application settings loaded from environment variables / .env file.
"""

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=True,
    )

    # ── App ──
    APP_NAME: str = "Email AI Agent"
    BACKEND_URL: str = "http://localhost:8000"
    FRONTEND_URL: str = "http://localhost:3000"

    # ── Google OAuth ──
    GOOGLE_CLIENT_ID: str = ""
    GOOGLE_CLIENT_SECRET: str = ""

    # ── LLM (Groq) ──
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "openai/gpt-oss-120b"

    # ── Database (MongoDB) ──
    MONGODB_URI: str = "mongodb://localhost:27017/email_agent"

    # ── Redis ──
    REDIS_URL: str = "redis://localhost:6379/0"

    # ── Token encryption (Fernet) ──
    TOKEN_ENCRYPTION_KEY: str = ""

    # ── JWT session ──
    JWT_SECRET: str = ""
    JWT_EXPIRY_HOURS: int = 168  # 7 days

    # ── Derived helpers ──
    @property
    def is_prod(self) -> bool:
        return self.BACKEND_URL.startswith("https://")

    @property
    def cookie_secure(self) -> bool:
        return self.is_prod


settings = Settings()
