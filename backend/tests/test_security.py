import asyncio
from datetime import datetime

from fastapi.testclient import TestClient

from conftest import auth, create_user
from app.database import AsyncSessionLocal
from app.models.entities import AlertRule, UnifiedTrade
from app.schemas.schemas import QuoteResponse


def _verified_quote(price: float = 100.0, symbol: str = "RELIANCE"):
    return QuoteResponse(
        symbol=symbol, name="Verified Test Quote", price=price, change=1.0,
        change_pct=1.0, high_24h=price + 1, low_24h=price - 1, volume=1000,
        timestamp=datetime.utcnow(), source="test_verified",
    )


def test_protected_routes_require_a_token(client: TestClient):
    for path in (
        "/v1/alerts", "/v1/alerts/history", "/v1/trades",
        "/v1/portfolio/holdings", "/v1/paper/portfolio",
        "/v1/integrations/status", "/v1/auth/activity",
    ):
        response = client.get(path)
        assert response.status_code == 401, path
        assert "WWW-Authenticate" in response.headers


def test_users_cannot_read_or_delete_another_users_alerts(client: TestClient, monkeypatch):
    monkeypatch.setattr("app.services.alert_engine.market_ingest.get_quote",
                        lambda symbol: _verified_quote(symbol=symbol))
    alice = create_user("usr_alice", "alice@example.test")
    bob = create_user("usr_bob", "bob@example.test")

    created = client.post("/v1/alerts", headers=auth(alice), json={
        "symbol": "RELIANCE", "condition_type": "PRICE_CROSSES_ABOVE",
        "target_value": 150, "channels": "in_app",
    })
    assert created.status_code == 200
    rule_id = created.json()["id"]

    alice_rules = client.get("/v1/alerts", headers=auth(alice))
    bob_rules = client.get("/v1/alerts", headers=auth(bob))
    assert [r["id"] for r in alice_rules.json()] == [rule_id]
    assert bob_rules.json() == []

    assert client.delete(f"/v1/alerts/{rule_id}", headers=auth(bob)).status_code == 404
    assert client.get("/v1/alerts/history", headers=auth(bob)).json() == []


def test_users_cannot_read_another_users_trades_or_holdings(client: TestClient):
    alice = create_user("usr_trade_alice", "trade-alice@example.test")
    bob = create_user("usr_trade_bob", "trade-bob@example.test")

    async def _seed():
        async with AsyncSessionLocal() as db:
            db.add(UnifiedTrade(
                user_id="usr_trade_alice", broker="TEST", source_trade_id="t-1",
                symbol="RELIANCE", side="BUY", qty=1, price=100.0, traded_at=datetime.utcnow(),
            ))
            await db.commit()

    asyncio.run(_seed())

    assert [t["id"] for t in client.get("/v1/trades", headers=auth(alice)).json()] == [1]
    assert client.get("/v1/trades", headers=auth(bob)).json() == []
    bob_holdings = client.get("/v1/portfolio/holdings", headers=auth(bob)).json()["holdings"]
    assert "RELIANCE" not in bob_holdings


def test_non_admin_cannot_update_shared_kite_token(client: TestClient, monkeypatch):
    token = create_user("usr_regular", "regular@example.test")
    admin = create_user("usr_admin_test", "admin@example.test")
    monkeypatch.setattr(
        "app.services.market_ingest.market_ingest.generate_kite_session",
        lambda request_token: {"success": True, "data": {"access_token": "never-returned"}},
    )

    denied = client.post("/v1/integrations/kite/token", headers=auth(token),
                         json={"request_token": "abc"})
    assert denied.status_code == 403

    allowed = client.post("/v1/integrations/kite/token", headers=auth(admin),
                          json={"request_token": "abc"})
    assert allowed.status_code == 200
    assert "access_token" not in allowed.json()


def test_sensitive_repository_and_database_paths_are_not_served(client: TestClient):
    for path in (
        "/backend/app/config.py", "/app/config.py", "/.env", "/git/config",
        "/backend/investors_eye.db", "/server.log", "/db-viewer.log",
    ):
        response = client.get(path)
        assert response.status_code == 404, path


def test_cors_allows_only_configured_origin(client: TestClient):
    allowed = client.get("/health", headers={"Origin": "https://allowed.example"})
    assert allowed.headers.get("access-control-allow-origin") == "https://allowed.example"
    assert allowed.headers.get("access-control-allow-credentials") == "true"

    blocked = client.get("/health", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in blocked.headers
