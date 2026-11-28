import os
from pathlib import Path
from pydantic_settings import BaseSettings
from typing import Optional

ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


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

    # Render only hosts the API (Vercel hosts the frontend), so only serve
    # the HTML/CSS/JS from this process when running locally.
    SERVE_FRONTEND: bool = not os.getenv("RENDER")
    # Browser origins allowed to call the API (CORS).
    FRONTEND_URL: str = "https://stockvista-analysis-platform.vercel.app"
    CORS_ORIGINS: str = ""  # extra comma-separated origins
    # Comma-separated user ids allowed to change server-wide broker sessions.
    ADMIN_USER_IDS: str = ""
    
    # Database
    DATABASE_URL: str = "sqlite+aiosqlite:///./investors_eye.db"
    
    # Redis
    REDIS_URL: Optional[str] = None
    
    # Auth
    JWT_SECRET_KEY: str = "investors_eye_super_secret_jwt_key_2026"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 1440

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
    # Public market data (ticker, klines). api.binance.com geo-blocks US hosts
    # such as Render oregon, so default to Binance's public data mirror.
    BINANCE_DATA_URL: str = "https://data-api.binance.vision"

    UPSTOX_API_KEY: Optional[str] = None
    UPSTOX_API_SECRET: Optional[str] = None
    
    TELEGRAM_BOT_TOKEN: Optional[str] = None
    TELEGRAM_DEFAULT_CHAT_ID: Optional[str] = None
    
    class Config:
        env_file = str(ENV_FILE)
        extra = "allow"

    @property
    def admin_user_ids(self) -> set:
        return {u.strip() for u in self.ADMIN_USER_IDS.split(",") if u.strip()}

    @property
    def cors_origins(self) -> list:
        extra = [o.strip().rstrip("/") for o in self.CORS_ORIGINS.split(",") if o.strip()]
        local = [f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (8000, 3000, 5500, 5173)]
        return [self.FRONTEND_URL.rstrip("/")] + extra + local

settings = Settings()
