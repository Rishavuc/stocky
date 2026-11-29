import os
import secrets
from pathlib import Path
from typing import Annotated, List, Optional

from pydantic import field_validator
from pydantic_settings import BaseSettings, NoDecode

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"

# Remember whether a real secret was supplied before BaseSettings applies its
# development default. Production must never rely on a generated fallback.
_JWT_SECRET_SUPPLIED = bool(os.getenv("JWT_SECRET_KEY", "").strip())


def is_configured(value: Optional[str]) -> bool:
    """Treat blank, placeholder and 'none' strings as an unset credential."""
    if not value:
        return False
    lowered = value.strip().lower()
    return not (lowered.startswith("your_") or "placeholder" in lowered or lowered == "none")


class Settings(BaseSettings):
    APP_NAME: str = "StockVista Analysis Platform"
    APP_VERSION: str = "1.0.0"
    APP_ENV: str = "development"
    DEBUG: bool = True
    APP_HOST: str = "0.0.0.0"
    APP_PORT: int = 8000

    # Render hosts only the API; Vercel hosts the browser UI. Preserve local
    # static serving while keeping repository/backend files off the web.
    SERVE_FRONTEND: bool = not os.getenv("RENDER")
    FRONTEND_URL: str = "https://stockvista-analysis-platform.vercel.app"

    # Database. Production uses a managed PostgreSQL URL supplied by Render.
    DATABASE_URL: str = "sqlite+aiosqlite:///./investors_eye.db"
    ALLOW_SQLITE_PRODUCTION: bool = False

    # CORS: only explicitly approved browser origins may call the API with credentials.
    # NoDecode lets the validator accept a comma-separated environment string;
    # pydantic-settings otherwise tries to parse it as JSON before validation.
    CORS_ORIGINS: Annotated[List[str], NoDecode] = [
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:3000",
        "http://localhost:3000",
        "https://stockvista-analysis-platform.vercel.app",
    ]

    # Redis
    REDIS_URL: Optional[str] = None

    # Auth
    JWT_SECRET_KEY: str = ""
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

    # Comma-separated user IDs allowed to manage shared broker credentials.
    ADMIN_USER_IDS: str = ""

    # Google Sign-In (OAuth 2.0 Web client ID from Google Cloud Console).
    # Public value: it is sent to the browser to render the Google button.
    GOOGLE_CLIENT_ID: Optional[str] = None

    # External Broker & Feed Credentials
    ZERODHA_API_KEY: Optional[str] = None
    ZERODHA_API_SECRET: Optional[str] = None
    KITE_API_KEY: Optional[str] = None
    KITE_API_SECRET: Optional[str] = None
    KITE_ACCESS_TOKEN: Optional[str] = None

    BINANCE_API_KEY: Optional[str] = None
    BINANCE_API_SECRET: Optional[str] = None
    # Public market data mirror: api.binance.com geo-blocks Render's US hosts.
    BINANCE_DATA_URL: str = "https://data-api.binance.vision"

    UPSTOX_API_KEY: Optional[str] = None
    UPSTOX_API_SECRET: Optional[str] = None

    TELEGRAM_BOT_TOKEN: Optional[str] = None
    TELEGRAM_DEFAULT_CHAT_ID: Optional[str] = None

    # Alert worker. The web process can evaluate on a best-effort interval;
    # a separate worker/service is required for reliable delivery on Render's
    # free web tier because it can sleep.
    ALERT_WORKER_ENABLED: bool = True
    ALERT_CHECK_INTERVAL_SECONDS: int = 60
    ALERT_COOLDOWN_SECONDS: int = 300

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_cors_origins(cls, value):
        if isinstance(value, str):
            value = [item.strip() for item in value.split(",") if item.strip()]
        if not isinstance(value, list):
            return value
        cleaned = [str(item).strip().rstrip("/") for item in value if str(item).strip()]
        if "*" in cleaned:
            raise ValueError("CORS_ORIGINS must not contain '*' when credentials are enabled")
        return list(dict.fromkeys(cleaned))

    class Config:
        env_file = str(ENV_FILE)
        extra = "allow"


settings = Settings()

# FRONTEND_URL is the canonical browser origin and must stay allowed even when
# an operator overrides the extra CORS_ORIGINS list.
if settings.FRONTEND_URL:
    canonical = settings.FRONTEND_URL.rstrip("/")
    if canonical not in settings.CORS_ORIGINS:
        settings.CORS_ORIGINS.append(canonical)

# Local development gets an ephemeral secret so tokens still work out of the
# box. Production must supply JWT_SECRET_KEY explicitly (checked at startup).
if not settings.JWT_SECRET_KEY and settings.APP_ENV.lower() != "production":
    settings.JWT_SECRET_KEY = secrets.token_urlsafe(48)


def is_jwt_secret_supplied() -> bool:
    return _JWT_SECRET_SUPPLIED
