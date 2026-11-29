import asyncio
from datetime import datetime

from app.config import settings
from app.database import AsyncSessionLocal
from app.models.entities import AlertEvent, AlertRule
from app.services.alert_engine import alert_engine
from app.services.market_ingest import MarketIngestService


def test_alert_crosses_once_rearms_and_stores_delivery_status(monkeypatch):
    from conftest import create_user

    create_user("usr_alert", "alert@example.test")
    prices = [99.0]

    monkeypatch.setattr(
        "app.services.alert_engine.market_ingest.get_quote",
        lambda symbol: _quote(prices[0], symbol),
    )

    async def _exercise():
        async with AsyncSessionLocal() as db:
            db.add(AlertRule(
                user_id="usr_alert", symbol="RELIANCE",
                condition_type="PRICE_CROSSES_ABOVE", target_value=100.0,
                channels="in_app", active=True, last_price=99.0, armed=True,
                cooldown_seconds=0,
            ))
            await db.commit()

        # 99 -> 101: cross fires, then a second poll must not repeat it.
        prices[0] = 101.0
        async with AsyncSessionLocal() as db:
            assert len(await alert_engine.evaluate_all(db)) == 1
        async with AsyncSessionLocal() as db:
            assert await alert_engine.evaluate_all(db) == []

        # Price returning below target re-arms; the next cross fires again.
        prices[0] = 98.0
        async with AsyncSessionLocal() as db:
            await alert_engine.evaluate_all(db)
        prices[0] = 102.0
        async with AsyncSessionLocal() as db:
            fired = await alert_engine.evaluate_all(db)
        assert len(fired) == 1
        assert fired[0]["event"]["status"] == "IN_APP_DELIVERED"

        async with AsyncSessionLocal() as db:
            events = (await db.execute(
                __import__("sqlalchemy").select(AlertEvent).where(AlertEvent.user_id == "usr_alert")
            )).scalars().all()
            assert len(events) == 2
            assert all(e.trigger_price and e.fired_at for e in events)
            rule = (await db.execute(
                __import__("sqlalchemy").select(AlertRule).where(AlertRule.user_id == "usr_alert")
            )).scalar_one()
            assert rule.trigger_count == 2

    asyncio.run(_exercise())


def test_telegram_channel_reports_missing_configuration(monkeypatch):
    from conftest import create_user

    create_user("usr_telegram", "telegram@example.test")
    monkeypatch.setattr(settings, "TELEGRAM_BOT_TOKEN", None)
    monkeypatch.setattr(settings, "TELEGRAM_DEFAULT_CHAT_ID", None)
    monkeypatch.setattr(
        "app.services.alert_engine.market_ingest.get_quote",
        lambda symbol: _quote(101.0, symbol),
    )

    async def _exercise():
        async with AsyncSessionLocal() as db:
            db.add(AlertRule(
                user_id="usr_telegram", symbol="BTCUSDT",
                condition_type="PRICE_CROSSES_ABOVE", target_value=100.0,
                channels="telegram", active=True, last_price=99.0, armed=True,
                cooldown_seconds=0,
            ))
            await db.commit()
        async with AsyncSessionLocal() as db:
            fired = await alert_engine.evaluate_all(db)
        assert fired[0]["event"]["status"] == "TELEGRAM_NOT_CONFIGURED"

    asyncio.run(_exercise())


def test_inr_crypto_uses_live_fx_or_no_quote(monkeypatch):
    service = MarketIngestService()
    monkeypatch.setattr(service, "fetch_binance_ticker", lambda pair: {
        "lastPrice": "100.00", "highPrice": "110.00", "lowPrice": "90.00",
        "priceChangePercent": "2.5", "volume": "1000",
    })
    monkeypatch.setattr(service, "get_usd_inr_rate", lambda: 85.0)
    assert service.get_quote("BTCINR").price == 8500.0

    monkeypatch.setattr(service, "get_usd_inr_rate", lambda: None)
    assert service.get_quote("BTCINR") is None


def test_inr_crypto_candles_require_verified_fx(monkeypatch):
    service = MarketIngestService()
    candles = [__import__("app.schemas.schemas", fromlist=["CandleResponse"]).CandleResponse(
        time="2026-01-01", open=100.0, high=110.0, low=90.0, close=105.0,
        volume=10.0, source="binance_live",
    )]
    monkeypatch.setattr(service, "fetch_binance_candles", lambda *a, **kw: candles)
    monkeypatch.setattr(service, "get_usd_inr_rate", lambda: None)
    assert service.get_candles("BTCINR", "1d", 1) == []

    monkeypatch.setattr(service, "get_usd_inr_rate", lambda: 80.0)
    converted = service.get_candles("BTCINR", "1d", 1)
    assert len(converted) == 1
    assert converted[0].close == 8400.0
    assert converted[0].source == "binance_live_fx_verified"


def test_currency_quotes_come_from_verified_feed_only(monkeypatch):
    service = MarketIngestService()
    monkeypatch.setattr(service, "get_currencies_catalog", lambda: [{
        "symbol": "USDINR", "name": "USD / INR", "price": 86.5,
        "change": 0.1, "change_pct": 0.12, "api_source": "Frankfurter (ECB reference rates)",
    }])
    quote = service.get_quote("USDINR")
    assert quote is not None
    assert quote.price == 86.5
    assert "frankfurter" in quote.source.lower()

    monkeypatch.setattr(service, "get_currencies_catalog", lambda: [])
    assert service.get_quote("USDINR") is None


def test_fii_dii_feed_unavailable_has_no_fake_flows(monkeypatch):
    service = MarketIngestService()
    service._fii_cache = {}
    service._fii_cache_time = 0
    monkeypatch.setattr(service, "_fetch_fii_dii", lambda: None)
    result = service.get_fii_dii_flows()
    assert result["available"] is False
    for field in ("fii_net", "fii_buy", "fii_sell", "dii_net", "dii_buy", "dii_sell"):
        assert result[field] is None


def test_catalogs_report_unavailable_prices_without_fabricated_values(monkeypatch):
    service = MarketIngestService()
    monkeypatch.setattr(service, "get_quote", lambda symbol: None)
    monkeypatch.setattr(service, "get_usd_inr_rate", lambda: None)
    monkeypatch.setattr(service, "fetch_binance_candles", lambda *args, **kwargs: [])

    stocks = service.get_stocks_catalog()
    assert stocks
    assert all(row["price"] is None for row in stocks)
    assert all(row["price_available"] is False for row in stocks)
    assert all(row["sparkline"] == [] for row in stocks)

    crypto = service.get_crypto_catalog()
    assert crypto
    assert all(row["price"] is None for row in crypto)
    assert all(row["price_usdt"] is None for row in crypto)
    assert all(row["price_inr"] is None for row in crypto)
    assert all(row["sparkline"] == [] for row in crypto)


def test_kite_quote_without_verified_price_is_rejected():
    class FakeKite:
        @staticmethod
        def quote(symbols):
            return {"NSE:RELIANCE": {"ohlc": {"close": 100.0}}}

    service = MarketIngestService()
    service.kite_client = FakeKite()
    service.kite_access_token = "test-token"
    assert service.fetch_kite_quote("RELIANCE") is None


def _quote(price: float, symbol: str):
    from app.schemas.schemas import QuoteResponse

    return QuoteResponse(
        symbol=symbol, name="Test", price=price, change=0.0, change_pct=0.0,
        high_24h=price, low_24h=price, volume=1.0, timestamp=datetime.utcnow(),
        source="test_verified",
    )
