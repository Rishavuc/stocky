"""Test configuration.

Environment variables must be set before importing app modules because the
database engine and settings are created at import time.
"""
import asyncio
import os
import tempfile
import uuid

_TEST_DB = os.path.join(tempfile.gettempdir(), f"stockvista_test_{uuid.uuid4().hex}.db")
os.environ.update({
    "APP_ENV": "testing",
    "DATABASE_URL": f"sqlite+aiosqlite:///{_TEST_DB}",
    "JWT_SECRET_KEY": "test_only_secret_key_with_at_least_32_characters",
    "ADMIN_USER_IDS": "usr_admin_test",
    "CORS_ORIGINS": "https://allowed.example",
    "ALERT_WORKER_ENABLED": "false",
    "TELEGRAM_BOT_TOKEN": "",
    "TELEGRAM_DEFAULT_CHAT_ID": "",
})

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import AsyncSessionLocal, init_db  # noqa: E402
from app.main import app  # noqa: E402
from app.models.entities import User  # noqa: E402
from app.security import issue_session_token  # noqa: E402


@pytest.fixture(scope="session", autouse=True)
def _database_schema():
    # Some unit tests exercise services directly without TestClient's lifespan.
    asyncio.run(init_db())
    yield
    try:
        os.remove(_TEST_DB)
    except OSError:
        pass


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as test_client:
        yield test_client


def create_user(user_id: str, email: str) -> str:
    """Insert a test account and return a valid session token."""
    import asyncio

    async def _insert():
        async with AsyncSessionLocal() as db:
            db.add(User(
                user_id=user_id,
                name=user_id,
                email=email,
                hashed_password="test-hash",
                salt="test-salt",
            ))
            await db.commit()

    asyncio.run(_insert())
    return issue_session_token(user_id)


def auth(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
